import asyncio
import itertools
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from telethon import TelegramClient, functions, types, utils
from telethon.errors import (FloodWaitError, SessionPasswordNeededError, PhoneCodeInvalidError,
                             PhoneCodeExpiredError, PasswordHashInvalidError)
from telethon.sessions import StringSession

from . import i18n
from .storage import INSERT_MSG, kv_get, pack

try:
    from zoneinfo import ZoneInfo
    AMS = ZoneInfo("Europe/Amsterdam")
except Exception:
    AMS = None  # no time zone data (often on Windows): use the computer's own local time

LIMIT_PER_QUERY = 100
DAYS_FILTER = 7
LINK_RE = re.compile(r"^https://t\.me/(\+?[A-Za-z0-9_\-]{3,64}|joinchat/[A-Za-z0-9_\-]+)$")


PRIVATE_PREFIX = "private:"
INVITE_RE = re.compile(r"(?:t\.me|telegram\.me)/(?:\+|joinchat/)([A-Za-z0-9_\-]{10,64})")


def private_link(entity):
    """Stable key for a group the account is a member of: private:c:<id> (channel/supergroup) or private:g:<id>."""
    return f"{PRIVATE_PREFIX}{'c' if isinstance(entity, types.Channel) else 'g'}:{entity.id}"


def parse_invite_hash(raw):
    m = INVITE_RE.search((raw or "").strip())
    return m.group(1) if m else None


async def resolve_entity(client, link, store=None, uid=None):
    """Open a stored group. First from the remembered id (no lookup, no daily budget), otherwise public groups by
    link (costs one of the daily name lookups) and private groups (member only) by id via the dialog list."""
    ip = _stored_peer(store, uid, link)
    if ip is not None:
        try:
            ent = await client.get_entity(ip)
            remember_peer(store, uid, link, ent)
            return ent
        except FloodWaitError:
            raise
        except Exception:
            with store.user(uid) as c:  # gone, renamed into something else, or no longer accessible: look up again
                c.execute("DELETE FROM peers WHERE key=?", (_peer_key(link),))
    if not (link or "").startswith(PRIVATE_PREFIX):
        if store is not None and not budget_take(store, uid, "resolve"):
            name = _peer_key(link)
            async for d in client.iter_dialogs():
                if (getattr(d.entity, "username", "") or "").casefold() == name:
                    remember_peer(store, uid, link, d.entity)
                    return d.entity
            raise TgError("tg.budget_resolve", DAY_BUDGET["resolve"])
        try:
            ent = await client.get_entity(link)
            remember_peer(store, uid, link, ent)
            return ent
        except FloodWaitError:
            # Telegram limits looking up links by name per day. A group you are a member of is still in your
            # own chat list, so look there instead of waiting hours.
            name = re.sub(r"^(https?://)?(www\.)?(t\.me|telegram\.me)/", "", link or "").strip("/@").split("/")[0].casefold()
            async for d in client.iter_dialogs():
                if (getattr(d.entity, "username", "") or "").casefold() == name:
                    return d.entity
            raise
    kind, _, cid = link[len(PRIVATE_PREFIX):].partition(":")
    want = types.Channel if kind == "c" else types.Chat
    async for d in client.iter_dialogs():
        if isinstance(d.entity, want) and str(d.entity.id) == cid:
            remember_peer(store, uid, link, d.entity)
            return d.entity
    raise TgError("tg.private_not_member")


class TgError(Exception):
    def __init__(self, key, *args):
        super().__init__(key)
        self.spec = (key,) + args


def normalize_link(raw: str):
    raw = (raw or "").strip()
    if not raw:
        return None
    raw = re.sub(r"^(https?://)?(www\.)?(t\.me/|telegram\.me/)", "", raw).lstrip("@").strip("/")
    link = "https://t.me/" + raw
    return link if LINK_RE.match(link) else None


def get_creds(conn, vault):
    api_id, api_hash = kv_get(conn, vault, "api_id"), kv_get(conn, vault, "api_hash")
    if not api_id or not api_hash:
        raise TgError("tg.api_first")
    return {"api_id": int(api_id), "api_hash": api_hash, "phone": kv_get(conn, vault, "phone"),
            "session": kv_get(conn, vault, "tg_session", "")}


# ---- Staying within Telegram's limits (so the account is not limited or banned) ----
# 1. Every request of every job goes through a gate. Telegram counts its limits per kind of request, so each kind
#    (reading messages, reading members, group details, ...) has its own pace: at most one per MIN_GAP seconds for
#    the whole tool, also when several jobs and the mail run at the same time. Different kinds don't wait for each
#    other, so jobs that do different things run side by side at full speed. On top, all requests together stay
#    under one per MIN_GAP_ALL seconds.
# 2. Looking up a group by its name (ResolveUsername) has a small daily budget at Telegram (roughly 200). Groups that
#    were opened once are remembered (id + access hash, table peers), so later rounds open them without a lookup.
# 3. Lookups that do cost budget are counted per day (table budget) and stop well below Telegram's limit.
MIN_GAP = 0.35
MIN_GAP_ALL = 0.08
DAY_BUDGET = {"resolve": 60, "invite": 40, "import": 50}
_gate, _last = threading.Lock(), {}


async def _wait_turn(kind="any"):
    while True:
        with _gate:
            now = time.monotonic()
            wait = max(_last.get(kind, 0.0) + MIN_GAP, _last.get("*", 0.0) + MIN_GAP_ALL) - now
            if wait <= 0:
                _last[kind] = _last["*"] = now
                return
        await asyncio.sleep(wait)


class Client(TelegramClient):
    async def __call__(self, request, ordered=False, flood_sleep_threshold=None):
        await _wait_turn(type(request).__name__)
        return await super().__call__(request, ordered, flood_sleep_threshold)


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def budget_left(store, uid, kind):
    with store.user(uid) as c:
        r = c.execute("SELECT n FROM budget WHERE day=? AND kind=?", (_today(), kind)).fetchone()
    return DAY_BUDGET[kind] - (r[0] if r else 0)


_budget_lock = threading.Lock()


def budget_take(store, uid, kind):
    """Take one unit of today's budget if there is one left. Check and count happen together (also when several
    tasks run at the same time), so the daily limit can never be passed. Returns True if taken."""
    with _budget_lock:
        if budget_left(store, uid, kind) <= 0:
            return False
        budget_use(store, uid, kind)
        return True


def budget_use(store, uid, kind, n=1):
    with store.user(uid) as c:
        c.execute("DELETE FROM budget WHERE day<?", ((datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d"),))
        c.execute("INSERT INTO budget(day,kind,n) VALUES(?,?,?) ON CONFLICT(day,kind) DO UPDATE SET n=n+excluded.n",
                  (_today(), kind, n))


def _peer_key(link):
    if (link or "").startswith(PRIVATE_PREFIX):
        return link
    return re.sub(r"^(https?://)?(www\.)?(t\.me|telegram\.me)/", "", link or "").strip("/@").split("/")[0].casefold()


def remember_peer(store, uid, link, entity):
    if store is None or entity is None:
        return
    if isinstance(entity, types.Channel) and getattr(entity, "access_hash", None) and not getattr(entity, "min", False):
        row = ("c", entity.id, entity.access_hash)
    elif isinstance(entity, types.Chat):
        row = ("g", entity.id, 0)
    else:
        return
    with store.user(uid) as c:
        c.execute("INSERT OR REPLACE INTO peers VALUES(?,?,?,?,?)", (_peer_key(link), *row, now_iso()))


def _stored_peer(store, uid, link):
    if store is None:
        return None
    with store.user(uid) as c:
        r = c.execute("SELECT kind, id, hash FROM peers WHERE key=?", (_peer_key(link),)).fetchone()
    if not r:
        return None
    return types.InputPeerChannel(r[1], r[2]) if r[0] == "c" else types.InputPeerChat(r[1])


def make_client(creds, session=None):
    return Client(StringSession(creds["session"] if session is None else session),
                  creds["api_id"], creds["api_hash"], connection_retries=1, retry_delay=1, timeout=8)


async def send_code(creds):
    client = make_client(creds, "")
    await client.connect()
    try:
        sent = await client.send_code_request(creds["phone"])
        return client.session.save(), sent.phone_code_hash
    finally:
        await client.disconnect()


async def sign_in(creds, pending, code, password=""):
    client = make_client(creds, pending["session"])
    await client.connect()
    try:
        try:
            await client.sign_in(phone=creds["phone"], code=code, phone_code_hash=pending["hash"])
        except SessionPasswordNeededError:
            if not password:
                return "password_needed", None
            await client.sign_in(password=password)
        except (PhoneCodeInvalidError, PhoneCodeExpiredError):
            raise TgError("tg.code_bad")
        except PasswordHashInvalidError:
            raise TgError("tg.pw_bad")
        return "ok", client.session.save()
    finally:
        await client.disconnect()


async def log_out(creds):
    client = make_client(creds)
    await client.connect()
    try:
        if await client.is_user_authorized():
            await client.log_out()
            return True
        return False
    finally:
        await client.disconnect()


async def connected_client(creds):
    client = make_client(creds)
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise TgError("tg.not_logged_in")
    return client


def now_iso():
    return datetime.now(timezone.utc).isoformat()


async def update_groups(creds, store, uid, group_ids, log, progress, cancelled):
    from telethon.tl.functions.channels import GetFullChannelRequest
    with store.user(uid) as c:
        q = "SELECT id, telegram_link, title, username, about, members_count, status_message FROM groups"
        rows = c.execute(q).fetchall() if not group_ids else [
            r for r in c.execute(q).fetchall() if r["id"] in set(group_ids)]
    if not rows:
        raise TgError("tg.no_groups_update")
    client = await connected_client(creds)
    try:
        for i, row in enumerate(rows, 1):
            if cancelled():
                log("log.cancelled")
                break
            progress(i - 1, len(rows))
            link, gid = row["telegram_link"], row["id"]
            try:
                entity = await resolve_entity(client, link, store, uid)
                title, uname = getattr(entity, "title", None), getattr(entity, "username", None)
                total, about = 0, None
                try:
                    full = await client(GetFullChannelRequest(entity))
                    total = getattr(full.full_chat, "participants_count", 0) or 0
                    about = getattr(full.full_chat, "about", None)
                except Exception:
                    try:
                        full = await client(functions.messages.GetFullChatRequest(entity.id))
                        about = getattr(full.full_chat, "about", None)
                    except Exception:
                        pass
                if not total:
                    total = getattr(entity, "participants_count", 0) or 0
                was_full = (row["status_message"] or "").startswith("st.all")
                with store.user(uid) as c:
                    before = {r[0]: r[1] for r in c.execute(
                        "SELECT telegram_user_id, COALESCE(NULLIF(TRIM(COALESCE(first_name,'')||' '||COALESCE(last_name,'')),''), username, '') "
                        "FROM members WHERE group_id=?", (gid,))}
                seen, now_ids, names = 0, set(), {}
                try:
                    batch, hashes = [], []
                    async for u in client.iter_participants(entity):
                        if cancelled():
                            break
                        batch.append((gid, u.id, u.username, u.first_name, u.last_name, now_iso()))
                        if getattr(u, "access_hash", None) and not getattr(u, "min", False):
                            hashes.append((u.id, u.access_hash))
                        now_ids.add(u.id)
                        names[u.id] = display_name(u)
                        seen += 1
                        if len(batch) >= 500:
                            _save_members(store, uid, batch, hashes)
                            batch, hashes = [], []
                    _save_members(store, uid, batch, hashes)
                    with store.user(uid) as c:  # earlier deep searches may have found more than this list shows
                        stored = c.execute("SELECT COUNT(*) FROM members WHERE group_id=?", (gid,)).fetchone()[0]
                    if total and max(seen, stored) < total:
                        status = ("st.partial", max(seen, stored), total)
                    else:
                        status = ("st.all", seen, total or seen)
                    visible = 1 if seen else 0
                except FloodWaitError:
                    raise
                except Exception:
                    status, visible, seen = ("st.hidden", total), 0, 0
                at, ch = now_iso(), []
                if row["title"] and title and row["title"] != title:
                    ch.append(("title", f"{row['title']} → {title}", None, None))
                if row["username"] and (uname or "") != (row["username"] or "") and not link.startswith(PRIVATE_PREFIX):
                    ch.append(("username", f"@{row['username']} → @{uname or '-'}", None, None))
                if about is not None and row["about"] is not None and about != row["about"]:
                    ch.append(("about", about[:500], None, None))
                if row["members_count"] and total and total != row["members_count"]:
                    ch.append(("count", f"{row['members_count']} → {total}", None, None))
                complete = status[0] == "st.all" and not cancelled()
                if was_full and before and complete:
                    ch += [("joined", "", x, names.get(x, "")) for x in now_ids - before.keys()]
                    left = before.keys() - now_ids
                    ch += [("left", "", x, before[x]) for x in left]
                    if left:
                        with store.user(uid) as c:
                            c.executemany("DELETE FROM members WHERE group_id=? AND telegram_user_id=?", [(gid, x) for x in left])
                with store.user(uid) as c:
                    if about is not None:
                        c.execute("UPDATE groups SET about=? WHERE id=?", (about, gid))
                    c.executemany("INSERT OR IGNORE INTO changes(group_id,at,kind,detail,who_id,who,msg_id) VALUES(?,?,?,?,?,?,NULL)",
                                  [(gid, at, k, d, w, n) for k, d, w, n in ch])
                if ch:
                    log("log.changes_found", title or link, len(ch))
                _save_group(store, uid, gid, title, uname, total, visible, status[1] if status[0] != "st.hidden" else seen,
                            i18n.encode(*status))
                log("log.group_line", title or link, status)
            except FloodWaitError as e:
                log("log.flood_skipped", link, e.seconds)
                if e.seconds <= 60:
                    await asyncio.sleep(e.seconds)
            except Exception as e:
                _save_group(store, uid, gid, None, None, 0, 0, 0, i18n.encode("st.error", type(e).__name__))
                log("log.group_error", link, type(e).__name__)
        progress(len(rows), len(rows))
    finally:
        await client.disconnect()


MEDIA_KINDS = ("photo", "video", "voice", "document")
MEDIA_EXT = {"photo": ".jpg", "voice": ".ogg", "videonote": ".mp4", "video": ".mp4", "audio": ".mp3"}


def media_kind(m):
    """Short label for the media in a message, or '' for text only."""
    if getattr(m, "photo", None):
        return "photo"
    if getattr(m, "voice", None):
        return "voice"
    if getattr(m, "video_note", None):
        return "videonote"
    if getattr(m, "gif", None):
        return "gif"
    if getattr(m, "video", None):
        return "video"
    if getattr(m, "audio", None):
        return "audio"
    if getattr(m, "sticker", None):
        return "sticker"
    if getattr(m, "poll", None):
        return "poll"
    if getattr(m, "geo", None):
        return "location"
    if getattr(m, "contact", None):
        return "contact"
    if getattr(m, "document", None):
        return "document"
    return ""


def media_group(kind):
    """Which download option covers this kind of media."""
    return {"photo": "photo", "video": "video", "videonote": "video", "gif": "video",
            "voice": "voice", "audio": "voice", "document": "document"}.get(kind)


def display_name(e):
    if e is None:
        return ""
    return " ".join(x for x in (getattr(e, "first_name", None), getattr(e, "last_name", None)) if x) \
        or getattr(e, "title", None) or ""


def peer_id(peer):
    try:
        return utils.get_peer_id(peer)
    except Exception:
        return None


def reply_target(m):
    r = getattr(m, "reply_to", None)
    if r is None or getattr(r, "reply_to_peer_id", None) is not None:
        return None
    # In forum groups every message "replies" to its topic; that is not a real reply.
    if getattr(r, "forum_topic", False) and not getattr(r, "reply_to_top_id", None):
        return None
    return getattr(r, "reply_to_msg_id", None)


def forward_info(m):
    """(source id, source name, link to the original post) for a forwarded message."""
    f = getattr(m, "fwd_from", None)
    if f is None:
        return None, "", ""
    fid = peer_id(f.from_id) if getattr(f, "from_id", None) is not None else None
    fw = getattr(m, "forward", None)
    ent = (getattr(fw, "chat", None) or getattr(fw, "sender", None)) if fw is not None else None
    name = display_name(ent) or getattr(f, "from_name", None) or getattr(f, "post_author", None) or ""
    link = ""
    uname = getattr(ent, "username", None)
    if uname and getattr(f, "channel_post", None):
        link = f"https://t.me/{uname}/{f.channel_post}"
    return fid, name[:200], link


def emoji_of(reaction):
    return getattr(reaction, "emoticon", None) or ("custom" if reaction is not None else "")


async def fetch_reactors(client, entity, msg_id, cap=300):
    """Everyone who reacted to one message (only when Telegram allows the list to be seen)."""
    out, people, offset = [], {}, None
    while len(out) < cap:
        r = await client(functions.messages.GetMessageReactionsListRequest(peer=entity, id=msg_id, limit=100, offset=offset))
        for u in getattr(r, "users", []):
            people[u.id] = (u.id, getattr(u, "username", None) or "", display_name(u))
        for x in getattr(r, "reactions", []):
            uid = peer_id(x.peer_id)
            if uid is not None:
                out.append((uid, emoji_of(x.reaction)))
        offset = getattr(r, "next_offset", None)
        if not offset:
            break
    return out, list(people.values())


def pick_photo_size(photo, small):
    if not small:
        return None
    sizes = [s for s in getattr(photo, "sizes", []) if getattr(s, "type", "") in ("x", "m")]
    pref = next((s for s in sizes if s.type == "x"), None) or next(iter(sizes), None)
    return pref


LATIN = "abcdefghijklmnopqrstuvwxyz"
CYRILLIC = "абвгдежзийклмнопрстуфхцчшщэюя"
DIGITS = "0123456789"


def _alphabet(q):
    return CYRILLIC if q and "а" <= q[0] <= "я" else LATIN + DIGITS


async def deep_members(creds, store, uid, gid, log, progress, cancelled, pause=2.0):
    """Keep looking for members that the normal member list does not show.
    Telegram shows at most about 10,000 members per list, so this searches by name: a, b, c, ... and,
    where a letter gives many hits, aa, ab, ... It goes slowly (a pause between searches) to stay
    within Telegram's limits, and remembers where it was, so pressing the button again continues."""
    import json
    from telethon.tl.functions.channels import GetFullChannelRequest
    with store.user(uid) as c:
        row = c.execute("SELECT telegram_link, title, members_count, deep_state FROM groups WHERE id=?", (gid,)).fetchone()
        if not row:
            raise TgError("tg.group_not_found")
        known = {r[0] for r in c.execute("SELECT telegram_user_id FROM members WHERE group_id=?", (gid,))}
    try:
        st = json.loads(row["deep_state"] or "{}")
    except ValueError:
        st = {}
    queue = st.get("queue") or [""] + list(LATIN + DIGITS + CYRILLIC)
    done = st.get("done", 0)
    name = row["title"] or row["telegram_link"]
    client = await connected_client(creds)
    found_new = 0
    try:
        entity = await resolve_entity(client, row["telegram_link"], store, uid)
        total = row["members_count"] or 0
        try:
            total = (await client(GetFullChannelRequest(entity))).full_chat.participants_count or total
        except Exception:
            pass
        log("log.deep_start", name, len(known), total or "?")

        def save_state():
            with store.user(uid) as c:
                c.execute("UPDATE groups SET deep_state=?, visible_members_count=(SELECT COUNT(*) FROM members WHERE group_id=?), "
                          "members_count=MAX(members_count, ?), last_updated=? WHERE id=?",
                          (json.dumps({"queue": queue, "done": done}), gid, total, now_iso(), gid))
        while queue:
            if cancelled():
                log("log.deep_paused", len(known), total or "?")
                break
            if total and len(known) >= total:
                break
            q = queue[0]
            hits, batch, hashes = 0, [], []
            try:
                async for u in client.iter_participants(entity, search=q):
                    if cancelled():
                        break
                    hits += 1
                    if u.id not in known:
                        known.add(u.id)
                        found_new += 1
                        batch.append((gid, u.id, u.username, u.first_name, u.last_name, now_iso()))
                        if getattr(u, "access_hash", None) and not getattr(u, "min", False):
                            hashes.append((u.id, u.access_hash))
                    if len(batch) >= 200:
                        _save_members(store, uid, batch, hashes)
                        batch, hashes = [], []
            except FloodWaitError as e:
                _save_members(store, uid, batch, hashes)
                save_state()
                if e.seconds > 900:
                    log("log.deep_flood_stop", e.seconds // 60)
                    break
                log("log.deep_flood_wait", e.seconds)
                for _ in range(e.seconds + 5):
                    if cancelled():
                        break
                    await asyncio.sleep(1)
                continue  # try the same search again
            except Exception:
                hits = 0  # Telegram refused this search; skip it
            _save_members(store, uid, batch, hashes)
            if cancelled():
                break
            queue.pop(0)
            done += 1
            # many hits means the search was cut off: search one letter deeper
            if hits >= 180 and len(q) < 3 and q and done + len(queue) < 3000:
                queue[0:0] = [q + ch for ch in _alphabet(q)]
            progress(done, done + len(queue))
            if done % 10 == 0:
                log("log.deep_progress", done, len(queue), len(known), total or "?")
                save_state()
            for _ in range(int(pause * 10)):
                if cancelled():
                    break
                await asyncio.sleep(0.1)
        if not queue:
            log("log.deep_finished", len(known), total or "?")
        save_state()
        with store.user(uid) as c:
            n = c.execute("SELECT COUNT(*) FROM members WHERE group_id=?", (gid,)).fetchone()[0]
            status = ("st.partial", n, total) if total and n < total else ("st.all", n, total or n)
            c.execute("UPDATE groups SET status_message=?, members_visible=1 WHERE id=?", (i18n.encode(*status), gid))
        log("log.deep_new", found_new)
    finally:
        await client.disconnect()


async def download_one(client, m, kind, kinds, mdir, max_bytes, small_photos, video_thumbs, log):
    """Download the media of one message if its kind was chosen. Returns (file name, bytes) or None.
    Photos can be saved in a smaller size and videos as a single preview image, to save space."""
    grp = media_group(kind)
    if not grp or grp not in kinds:
        return None
    size = getattr(getattr(m, "file", None), "size", 0) or 0
    thumb_only = grp == "video" and video_thumbs
    if size > max_bytes and not thumb_only:
        return None
    try:
        mdir.mkdir(parents=True, exist_ok=True)
        if thumb_only:
            target = mdir / f"{m.id}.jpg"
            path = await client.download_media(m, file=str(target), thumb=-1)
        else:
            ext = "." + re.sub(r"[^A-Za-z0-9]", "", getattr(getattr(m, "file", None), "ext", None) or MEDIA_EXT.get(kind) or "")[:7]
            ext = ext if len(ext) > 1 else ".bin"
            target = mdir / f"{m.id}{ext}"
            thumb = pick_photo_size(m.photo, small_photos) if kind == "photo" else None
            path = await client.download_media(m, file=str(target), thumb=thumb) if thumb is not None \
                else await client.download_media(m, file=str(target))
        if path:
            return os.path.basename(path), os.path.getsize(path)
    except FloodWaitError as e:
        log("log.media_flood", e.seconds)
        if e.seconds <= 30:
            await asyncio.sleep(e.seconds)
    except Exception:
        pass
    return None


SERVICE = {"MessageActionChatAddUser": "joined", "MessageActionChatJoinedByLink": "joined",
           "MessageActionChatJoinedByRequest": "joined", "MessageActionChatDeleteUser": "left",
           "MessageActionChatEditTitle": "title", "MessageActionChatEditPhoto": "photo",
           "MessageActionChatDeletePhoto": "photo", "MessageActionPinMessage": "pinned",
           "MessageActionChannelCreate": "created", "MessageActionChatCreate": "created"}


def service_changes(gid, m, date):
    """Telegram service messages (joined, left, new title, ...) as rows for the changes table."""
    a = getattr(m, "action", None)
    kind = SERVICE.get(type(a).__name__)
    if not kind:
        return []
    snd = getattr(m, "sender", None)
    actor = (m.sender_id, display_name(snd))
    if kind in ("joined", "left"):
        ents = {getattr(e, "id", None): display_name(e) for e in (getattr(m, "action_entities", None) or [])}
        ids = list(getattr(a, "users", None) or []) or ([a.user_id] if getattr(a, "user_id", None) else [actor[0]])
        out = []
        for x in ids:
            by = actor[1] if x != actor[0] and actor[0] else ""
            out.append((gid, date, kind, by, x, ents.get(x) or (actor[1] if x == actor[0] else ""), m.id))
        return out
    detail = getattr(a, "title", None) or ""
    if kind == "pinned":
        detail = str(reply_target(m) or "")
    return [(gid, date, kind, detail, actor[0], actor[1], m.id)]


async def fetch_messages(creds, store, uid, gid, limit, log, progress, cancelled, days=0, media=None, reactions=False,
                         only_new=False):
    """Read messages of one group. Also stores replies, forwards and reactions (for the network view),
    and optionally downloads media. media = {"kinds": [...], "max_mb": n, "small_photos": bool}."""
    media = media or {}
    kinds = {k for k in media.get("kinds", []) if k in MEDIA_KINDS}
    max_bytes = int(media.get("max_mb") or 20) * 1024 * 1024
    small_photos = bool(media.get("small_photos", True))
    video_thumbs = bool(media.get("video_thumbs", False))
    with store.user(uid) as c:
        row = c.execute("SELECT telegram_link, title FROM groups WHERE id=?", (gid,)).fetchone()
    if not row:
        raise TgError("tg.group_not_found")
    client = await connected_client(creds)
    try:
        try:
            entity = await resolve_entity(client, row["telegram_link"], store, uid)
        except TgError:
            raise
        except Exception as e:
            raise TgError("tg.group_open_failed", type(e).__name__)
        min_id = 0
        if only_new:
            with store.user(uid) as c:
                min_id = c.execute("SELECT COALESCE(MAX(msg_id),0) FROM messages WHERE group_id=?", (gid,)).fetchone()[0]
        with store.user(uid) as c:
            c.execute("UPDATE groups SET tg_id=?, is_channel=?, username=COALESCE(?,username), title=COALESCE(title,?) WHERE id=?",
                      (entity.id, 1 if isinstance(entity, types.Channel) else 0, getattr(entity, "username", None),
                       getattr(entity, "title", None), gid))
        total = 0
        try:
            total = (await client.get_messages(entity, limit=0)).total or 0
        except Exception:
            pass
        want = min(limit, total) if (limit and total) else (limit or total)
        name = row["title"] or getattr(entity, "title", None) or row["telegram_link"]
        if min_id:
            want = 0
            log("log.only_new", name)
        elif want:
            log("log.fetching", name, want)
        else:
            log("log.fetching_all", name)
        if kinds:
            log("log.media_on", ", ".join(sorted(kinds)), max_bytes // (1024 * 1024))
        progress(0, want or 0)
        batch, reacts, people, files, changes, hashes = [], [], {}, [], [], {}
        n = skipped = n_media = media_bytes = n_react_lists = 0
        restricted, kept = set(), [0]
        react_list_ok = bool(reactions)
        mdir = store.media_dir(uid, gid)

        def flush():
            nonlocal batch, reacts, people, files, changes, hashes
            if batch or reacts or people or files or changes:
                with store.user(uid) as c:
                    c.executemany("INSERT OR IGNORE INTO changes(group_id,at,kind,detail,who_id,who,msg_id) VALUES(?,?,?,?,?,?,?)", changes)
                    c.executemany("INSERT OR REPLACE INTO hashes VALUES(?,?)", list(hashes.items()))
                    if batch:
                        # Telegram hides the text of blocked messages (e.g. copyright) and sends a notice instead.
                        # If we stored the real text before the block, keep it: never overwrite evidence with the notice.
                        for i, b in enumerate(batch):
                            if b[1] in restricted:
                                old = c.execute("SELECT text FROM messages WHERE group_id=? AND msg_id=?", (gid, b[1])).fetchone()
                                if old and old[0] is not None:
                                    batch[i] = b[:6] + (old[0],) + b[7:]
                                    kept[0] += 1
                        c.executemany("DELETE FROM reactions WHERE group_id=? AND msg_id=?", [(gid, b[1]) for b in batch])
                        c.executemany(INSERT_MSG, batch)
                    c.executemany("INSERT OR IGNORE INTO reactions VALUES(?,?,?,?)", reacts)
                    c.executemany("INSERT INTO people VALUES(?,?,?) ON CONFLICT(telegram_user_id) DO UPDATE SET "
                                  "username=COALESCE(NULLIF(excluded.username,''),username), name=COALESCE(NULLIF(excluded.name,''),name)",
                                  list(people.values()))
                    c.executemany("INSERT OR REPLACE INTO media VALUES(?,?,?,?,?)", files)
                batch, reacts, people, files, changes, hashes = [], [], {}, [], [], {}
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days) if days else None
            async for m in client.iter_messages(entity, limit=limit or None, **({'min_id': min_id} if min_id else {})):
                if cancelled():
                    log("log.cancelled")
                    break
                if cutoff and getattr(m, "date", None) and m.date < cutoff:
                    break
                n += 1
                if getattr(m, "action", None) is not None:
                    skipped += 1
                    changes.extend(service_changes(gid, m, m.date.astimezone(AMS).isoformat() if getattr(m, "date", None) else now_iso()))
                else:
                    snd = getattr(m, "sender", None)
                    if isinstance(snd, types.User) and snd.access_hash and not snd.min:
                        hashes[snd.id] = snd.access_hash
                    d = m.date.astimezone(AMS).isoformat() if getattr(m, "date", None) else ""
                    fid, fname, flink = forward_info(m)
                    kind = media_kind(m)
                    # reactions: the total is always known; who reacted only if Telegram shows the list
                    rx = getattr(m, "reactions", None)
                    rcount = sum(getattr(x, "count", 0) or 0 for x in (getattr(rx, "results", None) or []))
                    seen = set()
                    for x in (getattr(rx, "recent_reactions", None) or []):
                        rid = peer_id(x.peer_id)
                        if rid is not None:
                            seen.add((rid, emoji_of(x.reaction)))
                    if react_list_ok and rcount > len(seen) and getattr(rx, "can_see_list", False):
                        try:
                            got, ppl = await fetch_reactors(client, entity, m.id)
                            seen.update(got)
                            for p_ in ppl:
                                people[p_[0]] = p_
                            n_react_lists += 1
                        except FloodWaitError as e:
                            if e.seconds > 30:
                                react_list_ok = False
                                log("log.react_flood", e.seconds)
                            else:
                                await asyncio.sleep(e.seconds)
                        except Exception:
                            pass
                    reacts.extend((gid, m.id, rid, emo) for rid, emo in seen)
                    if getattr(m, "restriction_reason", None):
                        restricted.add(m.id)
                    batch.append((gid, m.id, m.sender_id, display_name(snd), getattr(snd, "username", None) or "", d,
                                  pack((m.raw_text or "").strip()[:4000]), reply_target(m), fid, fname, flink, kind, rcount))
                    got = await download_one(client, m, kind, kinds, mdir, max_bytes, small_photos, video_thumbs, log)
                    if got:
                        files.append((gid, m.id, kind, got[0], got[1]))
                        n_media += 1
                        media_bytes += got[1]
                if len(batch) + len(changes) >= 300:
                    flush()
                if n % 200 == 0:
                    progress(n, max(want, n))
                    log("log.processed", n)
        except FloodWaitError as e:
            log("log.flood_stopped", e.seconds)
        flush()
        if restricted:
            log("log.restricted", len(restricted))
            if kept[0]:
                log("log.restricted_kept", kept[0])
        progress(n, max(want, n))
        log("log.done_messages", n)
        if skipped:
            log("log.skipped_service", skipped)
        if n_media:
            log("log.media_done", n_media, round(media_bytes / 1024 / 1024, 1))
        if n_react_lists:
            log("log.react_done", n_react_lists)
    finally:
        await client.disconnect()


def _status_text(st):
    n = type(st).__name__
    if n == "UserStatusOnline":
        return i18n.encode("ustat.online")
    if n == "UserStatusOffline":
        d = getattr(st, "was_online", None)
        if d:
            return i18n.encode("ustat.offline", d.astimezone(AMS).strftime("%Y-%m-%d %H:%M"))
        return i18n.encode("ustat.offline_unknown")
    return i18n.encode({"UserStatusRecently": "ustat.recently", "UserStatusLastWeek": "ustat.last_week",
                        "UserStatusLastMonth": "ustat.last_month"}.get(n, "ustat.hidden"))


async def _resolve_user(client, store, uid, tid, log, cancelled):
    """Find a Telegram user by id, fastest way first: a stored access hash, the username,
    a message they sent in a stored group, a name search in a group, and only then a member list."""
    with store.user(uid) as c:
        h = c.execute("SELECT access_hash FROM hashes WHERE telegram_user_id=?", (tid,)).fetchone()
        r = c.execute("SELECT username, first_name FROM members WHERE telegram_user_id=? AND (username<>'' OR first_name<>'') LIMIT 1", (tid,)).fetchone()
        if not r:
            r = c.execute("SELECT sender_username, sender_name FROM messages WHERE sender_id=? AND (sender_username<>'' OR sender_name<>'') LIMIT 1", (tid,)).fetchone()
        if not r:
            r = c.execute("SELECT username, name FROM people WHERE telegram_user_id=? LIMIT 1", (tid,)).fetchone()
        uname, first = (r[0] or "", r[1] or "") if r else ("", "")
        sent = c.execute("SELECT g.telegram_link, MAX(m.msg_id) FROM messages m JOIN groups g ON g.id=m.group_id "
                         "WHERE m.sender_id=? AND g.is_channel=1 GROUP BY g.id LIMIT 2", (tid,)).fetchall()
        links = [x[0] for x in c.execute(
            "SELECT DISTINCT g.telegram_link FROM groups g WHERE g.id IN (SELECT group_id FROM members WHERE telegram_user_id=? "
            "UNION SELECT group_id FROM messages WHERE sender_id=?) LIMIT 5", (tid, tid))]
    if h:
        try:
            return await client.get_entity(types.InputPeerUser(tid, h[0]))
        except Exception:
            pass
    if uname and budget_take(store, uid, "resolve"):
        try:
            e = await client.get_entity(uname)
            if getattr(e, "id", None) == tid:
                return e
        except Exception:
            pass
    for link, mid in sent:
        if cancelled():
            return None
        try:
            ent = await resolve_entity(client, link, store, uid)
            peer = await client.get_input_entity(ent)
            return await client.get_entity(types.InputPeerUserFromMessage(peer, mid, tid))
        except Exception:
            continue
    for link in links:
        if cancelled():
            return None
        try:
            ent = await resolve_entity(client, link, store, uid)
        except Exception:
            continue
        log("log.lookup_via", getattr(ent, "title", link))
        try:
            for term in [t for t in dict.fromkeys((uname, first.split(" ")[0] if first else "")) if t]:
                async for u in client.iter_participants(ent, search=term, limit=200):
                    if u.id == tid:
                        return u
            async for u in client.iter_participants(ent, limit=5000):
                if cancelled():
                    return None
                if u.id == tid:
                    return u
        except FloodWaitError:
            raise
        except Exception:
            continue
    return None


async def _profile_data(client, user, tid):
    """Full profile of a resolved user: (user, data dict, small photo bytes or None)."""
    from telethon.tl.functions.users import GetFullUserRequest
    try:
        full = await client(GetFullUserRequest(user))
    except FloodWaitError as e:
        raise TgError("tg.flood", e.seconds)
    fu = getattr(full, "full_user", None)
    u = next((x for x in getattr(full, "users", []) if getattr(x, "id", None) == tid), user)
    g = lambda o, k, d=None: getattr(o, k, d)
    bd = g(fu, "birthday")
    photos_total, photo = 0, None
    if g(u, "photo"):
        try:
            photos_total = (await client.get_profile_photos(user, limit=0)).total or 0
        except Exception:
            pass
        try:
            photo = await client.download_profile_photo(user, file=bytes, download_big=False)
        except Exception:
            photo = None
        if photo and len(photo) > 2_000_000:
            photo = None
    data = {
        "name": " ".join(x for x in (g(u, "first_name"), g(u, "last_name")) if x) or g(u, "title") or "",
        "username": g(u, "username") or "",
        "usernames": [x.username for x in (g(u, "usernames") or []) if g(x, "username")],
        "phone": g(u, "phone") or "",
        "about": g(fu, "about") or "",
        "status": _status_text(g(u, "status")),
        "lang_code": g(u, "lang_code") or "",
        "common_chats": g(fu, "common_chats_count"),
        "premium": bool(g(u, "premium")), "verified": bool(g(u, "verified")), "bot": bool(g(u, "bot")),
        "scam": bool(g(u, "scam")), "fake": bool(g(u, "fake")), "deleted": bool(g(u, "deleted")),
        "restricted": bool(g(u, "restricted")), "contact": bool(g(u, "contact")), "mutual_contact": bool(g(u, "mutual_contact")),
        "has_photo": bool(g(u, "photo")), "photos_total": photos_total,
        "blocked": bool(g(fu, "blocked")), "calls": bool(g(fu, "phone_calls_available")), "video_calls": bool(g(fu, "video_calls_available")),
        "voice_forbidden": bool(g(fu, "voice_messages_forbidden")), "personal_channel": g(fu, "personal_channel_id"),
        "restriction": "; ".join(f"{g(x, 'platform', '')}: {g(x, 'text', '')}" for x in (g(u, "restriction_reason") or [])),
        "birthday": (f"{g(bd, 'day')}-{g(bd, 'month')}" + (f"-{g(bd, 'year')}" if g(bd, "year") else "")) if bd else "",
    }
    return u, data, photo


def _store_profile(store, uid, tid, u, data, photo):
    import json
    with store.user(uid) as c:
        c.execute("INSERT OR REPLACE INTO profiles VALUES(?,?,?)", (tid, json.dumps(data), now_iso()))
        if getattr(u, "access_hash", None) and not getattr(u, "min", False):
            c.execute("INSERT OR REPLACE INTO hashes VALUES(?,?)", (tid, u.access_hash))
        c.execute("DELETE FROM profile_photos WHERE telegram_user_id=?", (tid,))
        if photo:
            c.execute("INSERT INTO profile_photos VALUES(?,?)", (tid, photo))


async def fetch_profile(creds, store, uid, tid, log, progress, cancelled):
    client = await connected_client(creds)
    try:
        progress(0, 2)
        user = await _resolve_user(client, store, uid, tid, log, cancelled)
        if user is None:
            raise TgError("tg.person_not_found")
        progress(1, 2)
        log("log.profile_fetching")
        u, data, photo = await _profile_data(client, user, tid)
        _store_profile(store, uid, tid, u, data, photo)
        progress(2, 2)
        log("log.profile_saved")
    finally:
        await client.disconnect()


# ---- Phone number check ----
PHONE_PAUSE = 3.0
PHONE_CAP = 50
PHONE_RE = re.compile(r"^\+\d{6,16}$")


def normalize_phone(raw):
    s = re.sub(r"[\s\-().]", "", raw or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    return s if PHONE_RE.match(s) else None


def parse_phones(text):
    """Split pasted text into valid numbers (deduplicated, in order) and invalid entries."""
    ok, bad = [], []
    for part in re.split(r"[,;\n\r\t]+", text or ""):
        part = part.strip()
        if not part:
            continue
        n = normalize_phone(part)
        if n:
            if n not in ok:
                ok.append(n)
        elif part not in bad:
            bad.append(part[:40])
    return ok, bad


def _save_phone(store, uid, phone, tid, note):
    with store.user(uid) as c:
        c.execute("INSERT OR REPLACE INTO phone_checks(phone, telegram_user_id, found, note, checked_at) VALUES(?,?,?,?,?)",
                  (phone, tid, 1 if tid else 0, note, now_iso()))


async def check_phones(creds, store, uid, phones, log, progress, cancelled):
    """Add each number briefly as a contact, read the account, remove the contact again,
    and store the full profile. Existing contacts of the account are never removed."""
    import random
    client = await connected_client(creds)
    found = 0
    try:
        total = len(phones)
        progress(0, total)
        try:
            mine = await client(functions.contacts.GetContactsRequest(hash=0))
            own_users = list(getattr(mine, "users", []) or [])
            own = {getattr(u, "id", None) for u in own_users}
            own_phones = {"+" + u.phone.lstrip("+"): u for u in own_users if getattr(u, "phone", None)}
        except FloodWaitError as e:
            raise TgError("tg.flood", e.seconds)
        except Exception:
            # Without your own contact list the tool cannot tell which contacts to remove afterwards. Then it does
            # not start at all, instead of leaving the checked numbers behind in your contacts.
            raise TgError("tg.contacts_unknown")
        for i, phone in enumerate(phones):
            if cancelled():
                break
            if i:
                await asyncio.sleep(PHONE_PAUSE)
            log("log.phone_checking", phone)
            if phone in own_phones:
                # Already one of your own contacts: never import it again (that would overwrite the name you gave it).
                users = [own_phones[phone]]
            else:
                if not budget_take(store, uid, "import"):
                    log("log.budget_day", DAY_BUDGET["import"])
                    break
                try:
                    res = await client(functions.contacts.ImportContactsRequest([types.InputPhoneContact(
                        client_id=random.randrange(1, 2**62), phone=phone, first_name="", last_name="")]))
                except FloodWaitError as e:
                    raise TgError("tg.flood", e.seconds)
                if getattr(res, "retry_contacts", None):
                    # Telegram refuses to check more numbers for now. Stop, and don't record this one as "not found".
                    log("log.phone_limited")
                    break
                users = list(getattr(res, "users", None) or [])
            if not users:
                _save_phone(store, uid, phone, None, "")
                log("log.phone_none", phone)
                progress(i + 1, total)
                continue
            user = users[0]
            tid = user.id
            if tid not in own:
                try:
                    upd = await client(functions.contacts.DeleteContactsRequest(id=[user]))
                    user = next((x for x in getattr(upd, "users", []) or [] if getattr(x, "id", None) == tid), user)
                except FloodWaitError as e:
                    raise TgError("tg.flood", e.seconds)
                except Exception:
                    log("log.phone_not_removed", phone)
            u, data, photo = await _profile_data(client, user, tid)
            data["phone"] = data["phone"] or phone.lstrip("+")
            _store_profile(store, uid, tid, u, data, photo)
            _save_phone(store, uid, phone, tid, "")
            found += 1
            log("log.phone_found", phone, data["name"] or ("@" + data["username"] if data["username"] else str(tid)))
            progress(i + 1, total)
        log("log.phones_done", found, total)
    finally:
        await client.disconnect()


def _save_members(store, uid, batch, hashes=()):
    if not batch:
        return
    with store.user(uid) as c:
        c.executemany("INSERT OR REPLACE INTO hashes VALUES(?,?)", list(hashes))
        c.executemany("""INSERT INTO members(group_id,telegram_user_id,username,first_name,last_name,scraped_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(group_id,telegram_user_id) DO UPDATE SET
            username=excluded.username, first_name=excluded.first_name,
            last_name=excluded.last_name, scraped_at=excluded.scraped_at""", batch)


def _save_group(store, uid, gid, title, uname, total, visible, seen, status):
    with store.user(uid) as c:
        c.execute("""UPDATE groups SET title=COALESCE(?,title), username=COALESCE(?,username), members_count=?,
            members_visible=?, visible_members_count=?, last_updated=?, status_message=? WHERE id=?""",
                  (title, uname, total, visible, seen, now_iso(), status, gid))


def normalize_keep_spaces(text):
    text = (text or "").lower().strip()
    return re.sub(r"\s+", " ", text)


def normalize_no_spaces(text):
    return normalize_keep_spaces(text).replace(" ", "")


def split_alpha_num_chunks(text):
    parts = re.split(r"[^a-zA-Z0-9]+", (text or "").lower())
    return [p.strip() for p in parts if p.strip()]


def normalize_target(target):
    target = target.strip()
    for pre in ("https://t.me/", "http://t.me/"):
        if target.startswith(pre):
            return target.replace(pre, "").strip("/")
    return target[1:] if target.startswith("@") else target


def build_search_queries(keywords):
    cleaned, seen = [], set()
    for kw in keywords:
        kw = normalize_keep_spaces(kw)
        if kw and kw not in seen:
            cleaned.append(kw)
            seen.add(kw)
    queries = set()
    for kw in cleaned:
        queries.add(kw)
        queries.add(normalize_no_spaces(kw))
    for r in range(2, len(cleaned) + 1):
        for perm in itertools.permutations(cleaned, r):
            queries.add(" ".join(perm))
            queries.add("".join(perm))
    for kw in cleaned:
        for p in split_alpha_num_chunks(kw):
            queries.add(p)
    return sorted({q.strip() for q in queries if q.strip()}, key=lambda x: (len(x), x))


def build_match_tokens(keywords):
    tokens = set(build_search_queries(keywords))
    for kw in keywords:
        tokens.add(normalize_keep_spaces(kw))
        tokens.add(normalize_no_spaces(kw))
        for p in split_alpha_num_chunks(kw):
            tokens.add(p)
    return sorted({t for t in tokens if t}, key=lambda x: (len(x), x))


def find_match_details(title, username, match_tokens):
    title_soft, user_soft = normalize_keep_spaces(title), normalize_keep_spaces(username)
    title_hard, user_hard = normalize_no_spaces(title), normalize_no_spaces(username)
    title_hits, user_hits = [], []
    for token in match_tokens:
        token_soft, token_hard = normalize_keep_spaces(token), normalize_no_spaces(token)
        if token_soft in title_soft or token_hard in title_hard:
            title_hits.append(token)
        if token_soft in user_soft or token_hard in user_hard:
            user_hits.append(token)
    return bool(title_hits or user_hits), list(dict.fromkeys(title_hits)), list(dict.fromkeys(user_hits))


def is_group_like(entity):
    return isinstance(entity, (types.Chat, types.Channel))


async def get_oldest_visible_message(client, entity):
    empty = (None, "")
    for attempt in (1, 2):
        try:
            async for msg in client.iter_messages(entity, limit=1, reverse=True):
                return msg.date, (msg.raw_text or getattr(msg, "text", "") or "").replace("\n", " ").strip()[:2000]
            return empty
        except FloodWaitError as e:
            if attempt == 2:
                return empty
            await asyncio.sleep(e.seconds)
        except Exception:
            return empty
    return empty


async def search_contacts(client, keyword, log=None):
    for attempt in (1, 2):
        try:
            resp = await client(functions.contacts.SearchRequest(q=keyword, limit=LIMIT_PER_QUERY))
            return list(getattr(resp, "chats", []))
        except FloodWaitError as e:
            if attempt == 2:
                return []
            await asyncio.sleep(e.seconds)
        except Exception as e:
            if log:
                short = "TOO_SHORT" in str(e).upper() or "TooShort" in type(e).__name__
                log("log.query_too_short" if short else "log.query_failed", keyword)
            return []
    return []


async def search_global_groups(client, keyword, log=None):
    """Search message texts in public groups; finds groups with short pieces of words too."""
    try:
        functions.messages.SearchGlobalRequest(q="", filter=types.InputMessagesFilterEmpty(), min_date=None, max_date=None,
                                               offset_rate=0, offset_peer=types.InputPeerEmpty(), offset_id=0, limit=1, groups_only=True)
    except TypeError:
        if log:
            log("log.telethon_old")
        return []
    for attempt in (1, 2):
        try:
            resp = await client(functions.messages.SearchGlobalRequest(
                q=keyword, filter=types.InputMessagesFilterEmpty(), min_date=None, max_date=None, offset_rate=0,
                offset_peer=types.InputPeerEmpty(), offset_id=0, limit=LIMIT_PER_QUERY, groups_only=True))
            return list(getattr(resp, "chats", []))
        except FloodWaitError as e:
            if attempt == 2:
                return []
            await asyncio.sleep(e.seconds)
        except Exception as e:
            if log:
                log("log.query_failed", f"{keyword} ({type(e).__name__})")
            return []
    return []


async def collect_dialog_entities(client):
    out = []
    try:
        async for dialog in client.iter_dialogs():
            if is_group_like(dialog.entity):
                out.append(dialog.entity)
    except Exception:
        pass
    return out


def dedup_entities(entities):
    out = {}
    for e in entities:
        eid = str(getattr(e, "id", ""))
        if eid and eid not in out:
            out[eid] = e
    return list(out.values())


EXTEND_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"
EXTEND_BELOW = 6
EXTEND_PAUSE = 0.3


def extra_queries(keywords, have=()):
    """Telegram finds little with a short piece of a word. So a short word ("ho") is also tried with one
    extra letter or digit ("hoa" ... "hoz", "ho0" ... "ho9")."""
    out = []
    for kw in dict.fromkeys(normalize_no_spaces(k) for k in keywords):
        if kw and len(kw) < EXTEND_BELOW:
            out.extend(kw + ch for ch in EXTEND_CHARS if kw + ch not in have)
    return out


# Guessing links: a new small group is often named <word> + a common ending (jodenwe, hondennl, honden_chat).
# Each guess is looked up directly. Telegram allows only a limited number of these per day, so the list is short,
# the pace is slow and guessing stops as soon as Telegram asks to wait longer than a minute.
GUESS_ENDS = ["we", "wij", "nl", "nederland", "chat", "groep", "group", "official", "officieel", "nieuws", "news", "info",
              "kanaal", "channel", "club", "community", "forum", "praat", "talk", "2026", "2025", "1", "2", "123", "tg",
              "live", "online", "wereld", "world", "team", "army", "family", "vrienden", "friends", "real", "echt",
              "netwerk", "network", "alert", "updates", "vip", "hub", "plek", "land", "x", "xx", "zone", "ons", "onze"]
GUESS_STARTS = ["de", "het", "wij", "we", "ons", "onze", "the", "real", "echte", "nl", "official", "team", "club"]
GUESS_CAP = 120
GUESS_PAUSE = 1.0
USERNAME_RE = re.compile(r"^[a-z][a-z0-9_]{3,30}[a-z0-9]$")


def guess_links(keywords, cap=GUESS_CAP):
    lists = []
    for kw in dict.fromkeys(re.sub(r"[^a-z0-9_]", "", normalize_no_spaces(k)) for k in keywords):
        if kw:
            cands = [kw] + [kw + e for e in GUESS_ENDS] + [p + kw for p in GUESS_STARTS] + [kw + "_" + e for e in GUESS_ENDS if not e.isdigit()]
            lists.append([c for c in cands if USERNAME_RE.match(c)])
    out = [c for group in itertools.zip_longest(*lists) for c in group if c]  # take turns, so every word gets its share
    return list(dict.fromkeys(out))[:cap]


async def resolve_guess(client, name):
    """Returns (chats, wait): the group behind this exact link, or how long Telegram wants us to wait."""
    try:
        r = await client(functions.contacts.ResolveUsernameRequest(username=name))
        return [c for c in getattr(r, "chats", []) if is_group_like(c)], 0
    except FloodWaitError as e:
        return [], e.seconds
    except Exception:
        return [], 0


async def discover(creds, keywords, log, progress, cancelled, include_dialogs=False, extra_targets=(), max_days=DAYS_FILTER,
                   keep_old=False, pause=None, guess=False):
    keywords = [k.strip() for k in keywords if k.strip()]
    if not keywords:
        raise TgError("tg.no_keywords")
    queries, tokens = build_search_queries(keywords), build_match_tokens(keywords)
    extra = extra_queries(keywords, set(queries))
    client = await connected_client(creds)
    try:
        found = []
        total = len(queries) + len(extra)
        for i, q in enumerate(queries, 1):
            if cancelled():
                break
            progress(i, total)
            log("log.searching", q)
            by_name = await search_contacts(client, q, log)
            by_msgs = await search_global_groups(client, q, log)
            log("log.query_hits", q, len(by_name), len(by_msgs))
            found.extend(by_name + by_msgs)
        if extra and not cancelled():
            log("log.extra_queries", len(extra), ", ".join(extra[:3]) + " … " + extra[-1])
            for i, q in enumerate(extra, len(queries) + 1):
                if cancelled():
                    break
                progress(i, total)
                by_name = await search_contacts(client, q)
                by_msgs = await search_global_groups(client, q)
                if by_name or by_msgs:
                    log("log.query_hits", q, len(by_name), len(by_msgs))
                found.extend(by_name + by_msgs)
                await asyncio.sleep(EXTEND_PAUSE if pause is None else pause)
        guesses = guess_links(keywords) if guess else []
        if guesses and not cancelled():
            log("log.guess_start", len(guesses))
            hits, tried = [], 0
            for k, n in enumerate(guesses, 1):
                if cancelled():
                    break
                progress(total + k, total + len(guesses))
                chats, wait = await resolve_guess(client, n)
                if wait and wait <= 60:
                    await asyncio.sleep(wait)
                    chats, wait = await resolve_guess(client, n)
                if wait:
                    log("log.guess_flood", tried, wait // 60 + 1)
                    break
                tried += 1
                if chats:
                    hits.append("@" + n)
                    found.extend(chats)
                await asyncio.sleep(GUESS_PAUSE)
            log("log.guess_done", tried, len(hits), ", ".join(hits) or "-")
        if include_dialogs:
            found.extend(await collect_dialog_entities(client))
        for raw in extra_targets:
            try:
                found.append(await client.get_entity(normalize_target(raw)))
            except Exception:
                log("log.target_failed", raw)
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_days) if max_days else None
        rows, groups, too_old = [], 0, 0
        for e in dedup_entities(found):
            if not is_group_like(e):
                continue
            title, uname = getattr(e, "title", "") or "", getattr(e, "username", "") or ""
            ok, th, uh = find_match_details(title, uname, tokens)
            if not ok:
                continue
            groups += 1
            if cancelled():
                break
            dt, text = await get_oldest_visible_message(client, e)
            if dt is None:
                # No message readable (empty group, or history hidden for non-members): use the group's own date instead.
                dt = getattr(e, "date", None)
                text = text or "-"
            if dt is not None and dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            old = bool(cutoff and dt < cutoff)
            if old:
                too_old += 1
                if not keep_old:
                    continue
            rows.append({"old": int(old), "entity_id": str(e.id), "group_name": title or "-", "username": uname or "-",
                         "telegram_link": f"https://t.me/{uname}" if uname else "-",
                         "entity_type": type(e).__name__, "matched_title": " | ".join(th) or "-",
                         "matched_username": " | ".join(uh) or "-", "oldest_date": dt.astimezone(AMS).isoformat() if dt else "",
                         "oldest_text": text or "-", "found_at": now_iso()})
        log("log.discover_summary_old" if keep_old and too_old else "log.discover_summary", len([e for e in dedup_entities(found) if is_group_like(e)]), groups, too_old, max_days)
        rows.sort(key=lambda r: r["oldest_date"], reverse=True)
        return rows
    finally:
        await client.disconnect()


def save_discoveries(store, uid, rows):
    with store.user(uid) as c:
        c.execute("DELETE FROM discoveries")
        c.executemany("""INSERT OR REPLACE INTO discoveries(entity_id,group_name,username,telegram_link,entity_type,
            matched_title,matched_username,oldest_date,oldest_text,found_at,old) VALUES
            (:entity_id,:group_name,:username,:telegram_link,:entity_type,:matched_title,
             :matched_username,:oldest_date,:oldest_text,:found_at,:old)""", [dict({"old": 0}, **r) for r in rows])


# ---- private groups (the account must already be a member; reading only) ----

def _invite_info(inv):
    name = type(inv).__name__
    if name == "ChatInviteAlready":
        chat = inv.chat
        return {"member": True, "title": getattr(chat, "title", "") or "", "members": getattr(chat, "participants_count", None),
                "about": "", "request_needed": False, "kind": "channel" if getattr(chat, "broadcast", False) else "group",
                "private_key": private_link(chat) if is_group_like(chat) else ""}
    return {"member": False, "title": getattr(inv, "title", "") or "", "members": getattr(inv, "participants_count", None),
            "about": (getattr(inv, "about", "") or "")[:500], "request_needed": bool(getattr(inv, "request_needed", False)),
            "kind": "channel" if getattr(inv, "broadcast", False) else "group", "private_key": ""}


def _invite_error(e):
    n = type(e).__name__
    if n in ("InviteHashExpiredError", "InviteHashInvalidError", "InviteHashEmptyError"):
        return TgError("tg.invite_invalid")
    if n == "FloodWaitError":
        return TgError("tg.flood_wait", getattr(e, "seconds", 0))
    return TgError("tg.invite_failed", n)


async def invite_preview(creds, raw):
    """Look at an invite link WITHOUT joining: title, member count, whether we are already a member."""
    h = parse_invite_hash(raw)
    if not h:
        raise TgError("tg.invite_invalid")
    client = await connected_client(creds)
    try:
        try:
            return _invite_info(await client(functions.messages.CheckChatInviteRequest(h)))
        except TgError:
            raise
        except Exception as e:
            raise _invite_error(e)
    finally:
        await client.disconnect()


async def join_invite(creds, raw):
    """Join (or send a join request) after the person explicitly confirmed it in the interface."""
    h = parse_invite_hash(raw)
    if not h:
        raise TgError("tg.invite_invalid")
    client = await connected_client(creds)
    try:
        try:
            await client(functions.messages.ImportChatInviteRequest(h))
            return "joined"
        except Exception as e:
            n = type(e).__name__
            if n == "UserAlreadyParticipantError":
                return "already"
            if n == "InviteRequestSentError":
                return "requested"
            raise _invite_error(e)
    finally:
        await client.disconnect()


async def list_private_dialogs(creds):
    """Groups the account is a member of that have no public username (= private groups)."""
    client = await connected_client(creds)
    out = []
    try:
        async for d in client.iter_dialogs():
            e = d.entity
            if not is_group_like(e) or getattr(e, "username", None):
                continue
            if isinstance(e, types.Channel) and getattr(e, "broadcast", False) and not getattr(e, "megagroup", False):
                kind = "channel"
            else:
                kind = "group"
            out.append({"key": private_link(e), "title": getattr(e, "title", "") or "", "kind": kind,
                        "members": getattr(e, "participants_count", None)})
    finally:
        await client.disconnect()
    return out


# ---- names behind links that were shared in your groups (see app/shared.py) ----
LOOKUP_CAP = 20
LOOKUP_PAUSE = 1.5


async def lookup_links(creds, keys, log, cancelled, cap=LOOKUP_CAP, store=None, uid=None):
    """Look up the group behind a few shared links: name, kind, members. Telegram limits how many links one
    account may look up per day, so only a handful per run, slowly, and stop as soon as Telegram asks to wait."""
    keys = list(keys)[:cap]
    if not keys:
        return []
    client = await connected_client(creds)
    out = []
    try:
        for key in keys:
            if cancelled():
                break
            res = {"key": key, "title": "", "kind": "", "members": None, "checked_at": now_iso()}
            kind = "invite" if key.startswith("+") else "resolve"
            if store is not None:
                if not budget_take(store, uid, kind):
                    log("log.budget_day", DAY_BUDGET[kind])
                    break
            try:
                if key.startswith("+"):
                    inv = await client(functions.messages.CheckChatInviteRequest(hash=key[1:]))
                    chat = getattr(inv, "chat", None)
                    src = chat or inv
                    res.update(title=getattr(src, "title", "") or "", members=getattr(src, "participants_count", None),
                               kind="channel" if getattr(src, "broadcast", False) else "group")
                else:
                    r = await client(functions.contacts.ResolveUsernameRequest(username=key))
                    chats = [ch for ch in getattr(r, "chats", []) if is_group_like(ch)]
                    if chats:
                        ch = chats[0]
                        res.update(title=getattr(ch, "title", "") or "", members=getattr(ch, "participants_count", None),
                                   kind="channel" if getattr(ch, "broadcast", False) else "group")
                    else:
                        users = getattr(r, "users", [])
                        res["kind"] = "bot" if users and getattr(users[0], "bot", False) else "user"
            except FloodWaitError as e:
                log("log.shared_flood", len(out), e.seconds // 60 + 1)
                break
            except Exception as e:
                name = type(e).__name__
                if any(x in name for x in ("NotOccupied", "Invalid", "Expired")):
                    res["kind"] = "gone"
                else:
                    continue
            out.append(res)
            await asyncio.sleep(LOOKUP_PAUSE)
    finally:
        await client.disconnect()
    return out


# ---- People who wrote in a group count as members too, when Telegram does not show the full member list ----
def merge_senders(store, uid, gid):
    """Add people who posted messages in the group to its member list, only for groups whose list is incomplete
    (for complete lists the joined/left comparison must stay exact). Returns how many were added."""
    with store.user(uid) as c:
        g = c.execute("SELECT members_count, title, telegram_link FROM groups WHERE id=?", (gid,)).fetchone()
        if not g:
            return 0
        total = g["members_count"] or 0
        stored = c.execute("SELECT COUNT(*) FROM members WHERE group_id=?", (gid,)).fetchone()[0]
        if total and stored >= total:
            return 0
        added = c.execute(
            "INSERT OR IGNORE INTO members(group_id,telegram_user_id,username,first_name,last_name,scraped_at) "
            "SELECT ?, sender_id, MAX(sender_username), MAX(sender_name), '', ? FROM messages "
            "WHERE group_id=? AND sender_id>0 GROUP BY sender_id", (gid, now_iso(), gid)).rowcount
        if added > 0:
            n = stored + added
            c.execute("UPDATE groups SET visible_members_count=?, status_message=? WHERE id=?",
                      (n, i18n.encode("st.partial", n, total) if total and n < total else i18n.encode("st.all", n, total or n), gid))
        return max(added, 0)


def _merge_log(store, uid, gids, log):
    for gid in gids:
        try:
            n = merge_senders(store, uid, gid)
        except Exception:
            continue
        if n:
            log("log.merged_senders", n)


_fetch_messages_raw, _update_groups_raw, _deep_members_raw = fetch_messages, update_groups, deep_members


async def fetch_messages(creds, store, uid, gid, limit, log, *a, **k):
    try:
        return await _fetch_messages_raw(creds, store, uid, gid, limit, log, *a, **k)
    finally:
        _merge_log(store, uid, [gid], log)


async def update_groups(creds, store, uid, ids, log, *a, **k):
    try:
        return await _update_groups_raw(creds, store, uid, ids, log, *a, **k)
    finally:
        if not ids:
            with store.user(uid) as c:
                ids = [r[0] for r in c.execute("SELECT id FROM groups")]
        _merge_log(store, uid, ids, log)


async def deep_members(creds, store, uid, gid, log, *a, **k):
    try:
        return await _deep_members_raw(creds, store, uid, gid, log, *a, **k)
    finally:
        _merge_log(store, uid, [gid], log)


# ---- Check one stored message again at Telegram: unchanged, edited or deleted ----
async def recheck_message(creds, store, uid, gid, mid):
    from .storage import unpack
    with store.user(uid) as c:
        g = c.execute("SELECT telegram_link FROM groups WHERE id=?", (gid,)).fetchone()
        m = c.execute("SELECT text, date FROM messages WHERE group_id=? AND msg_id=?", (gid, mid)).fetchone()
    if not g or not m:
        raise TgError("tg.group_not_found")
    old = unpack(m["text"]) if m["text"] is not None else ""
    client = await connected_client(creds)
    try:
        entity = await resolve_entity(client, g["telegram_link"], store, uid)
        try:
            msg = await client.get_messages(entity, ids=mid)
        except FloodWaitError as e:
            raise TgError("tg.flood", e.seconds)
    finally:
        await client.disconnect()
    res = {"old": old, "new": None, "edit_date": None, "checked_at": now_iso(), "stored_date": m["date"]}
    if msg is None or type(msg).__name__ == "MessageEmpty":
        res["status"] = "deleted"
        return res
    new = (msg.raw_text or "").strip()[:4000]
    ed = getattr(msg, "edit_date", None)
    res.update(new=new, edit_date=ed.astimezone(AMS).strftime("%Y-%m-%d %H:%M") if ed else None,
               status="same" if new == old.strip() else "changed")
    if getattr(msg, "restriction_reason", None) and new != old.strip():
        res["status"] = "blocked"
    return res
