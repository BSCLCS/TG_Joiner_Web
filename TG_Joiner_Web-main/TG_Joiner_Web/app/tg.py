import asyncio
import itertools
import re
from datetime import datetime, timedelta, timezone

from telethon import TelegramClient, functions, types
from telethon.errors import (FloodWaitError, SessionPasswordNeededError, PhoneCodeInvalidError,
                             PhoneCodeExpiredError, PasswordHashInvalidError)
from telethon.sessions import StringSession

from . import i18n
from .storage import kv_get

try:
    from zoneinfo import ZoneInfo
    AMS = ZoneInfo("Europe/Amsterdam")
except Exception:
    AMS = timezone(timedelta(hours=2))

LIMIT_PER_QUERY = 100
DAYS_FILTER = 7
LINK_RE = re.compile(r"^https://t\.me/(\+?[A-Za-z0-9_\-]{3,64}|joinchat/[A-Za-z0-9_\-]+)$")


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


def make_client(creds, session=None):
    return TelegramClient(StringSession(creds["session"] if session is None else session),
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
        q = "SELECT id, telegram_link FROM groups"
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
                entity = await client.get_entity(link)
                title, uname = getattr(entity, "title", None), getattr(entity, "username", None)
                total = 0
                try:
                    full = await client(GetFullChannelRequest(entity))
                    total = getattr(full.full_chat, "participants_count", 0) or 0
                except Exception:
                    pass
                seen = 0
                try:
                    batch = []
                    async for u in client.iter_participants(entity):
                        if cancelled():
                            break
                        batch.append((gid, u.id, u.username, u.first_name, u.last_name, now_iso()))
                        seen += 1
                        if len(batch) >= 500:
                            _save_members(store, uid, batch)
                            batch = []
                    _save_members(store, uid, batch)
                    if total and seen < total:
                        status = ("st.partial", seen, total)
                    else:
                        status = ("st.all", seen, total or seen)
                    visible = 1 if seen else 0
                except FloodWaitError:
                    raise
                except Exception:
                    status, visible, seen = ("st.hidden", total), 0, 0
                _save_group(store, uid, gid, title, uname, total, visible, seen, i18n.encode(*status))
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


async def fetch_messages(creds, store, uid, gid, limit, log, progress, cancelled):
    with store.user(uid) as c:
        row = c.execute("SELECT telegram_link, title FROM groups WHERE id=?", (gid,)).fetchone()
    if not row:
        raise TgError("tg.group_not_found")
    client = await connected_client(creds)
    try:
        try:
            entity = await client.get_entity(row["telegram_link"])
        except Exception as e:
            raise TgError("tg.group_open_failed", type(e).__name__)
        total = 0
        try:
            total = (await client.get_messages(entity, limit=0)).total or 0
        except Exception:
            pass
        want = min(limit, total) if (limit and total) else (limit or total)
        name = row["title"] or row["telegram_link"]
        if want:
            log("log.fetching", name, want)
        else:
            log("log.fetching_all", name)
        progress(0, want or 0)
        batch, n = [], 0

        def flush():
            nonlocal batch
            if batch:
                with store.user(uid) as c:
                    c.executemany("INSERT OR REPLACE INTO messages VALUES(?,?,?,?,?,?,?)", batch)
                batch = []
        try:
            async for m in client.iter_messages(entity, limit=limit or None):
                if cancelled():
                    log("log.cancelled")
                    break
                n += 1
                if getattr(m, "action", None) is None:
                    snd = getattr(m, "sender", None)
                    name = " ".join(x for x in (getattr(snd, "first_name", None), getattr(snd, "last_name", None)) if x) \
                        or getattr(snd, "title", None) or ""
                    d = m.date.astimezone(AMS).isoformat() if getattr(m, "date", None) else ""
                    batch.append((gid, m.id, m.sender_id, name, getattr(snd, "username", None) or "", d,
                                  (m.raw_text or "").strip()[:2000]))
                if len(batch) >= 500:
                    flush()
                if n % 200 == 0:
                    progress(n, max(want, n))
                    log("log.processed", n)
        except FloodWaitError as e:
            log("log.flood_stopped", e.seconds)
        flush()
        progress(n, max(want, n))
        log("log.done_messages", n)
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
    with store.user(uid) as c:
        r = c.execute("SELECT username, first_name FROM members WHERE telegram_user_id=? AND (username<>'' OR first_name<>'') LIMIT 1", (tid,)).fetchone()
        if not r:
            r = c.execute("SELECT sender_username, sender_name FROM messages WHERE sender_id=? AND (sender_username<>'' OR sender_name<>'') LIMIT 1", (tid,)).fetchone()
        uname, first = (r[0] or "", r[1] or "") if r else ("", "")
        links = [x[0] for x in c.execute(
            "SELECT DISTINCT g.telegram_link FROM groups g WHERE g.id IN (SELECT group_id FROM members WHERE telegram_user_id=? "
            "UNION SELECT group_id FROM messages WHERE sender_id=?) LIMIT 5", (tid, tid))]
    if uname:
        try:
            e = await client.get_entity(uname)
            if getattr(e, "id", None) == tid:
                return e
        except Exception:
            pass
    for link in links:
        if cancelled():
            return None
        try:
            ent = await client.get_entity(link)
        except Exception:
            continue
        log("log.lookup_via", getattr(ent, "title", link))
        for term in [t for t in dict.fromkeys((uname, first.split(" ")[0] if first else "")) if t]:
            async for u in client.iter_participants(ent, search=term, limit=200):
                if u.id == tid:
                    return u
        async for u in client.iter_participants(ent, limit=20000):
            if cancelled():
                return None
            if u.id == tid:
                return u
    return None


async def fetch_profile(creds, store, uid, tid, log, progress, cancelled):
    import json
    from telethon.tl.functions.users import GetFullUserRequest
    client = await connected_client(creds)
    try:
        progress(0, 2)
        user = await _resolve_user(client, store, uid, tid, log, cancelled)
        if user is None:
            raise TgError("tg.person_not_found")
        progress(1, 2)
        log("log.profile_fetching")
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
                photo = await client.download_profile_photo(user, file=bytes, download_big=True)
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
        with store.user(uid) as c:
            c.execute("INSERT OR REPLACE INTO profiles VALUES(?,?,?)", (tid, json.dumps(data), now_iso()))
            c.execute("DELETE FROM profile_photos WHERE telegram_user_id=?", (tid,))
            if photo:
                c.execute("INSERT INTO profile_photos VALUES(?,?)", (tid, photo))
        progress(2, 2)
        log("log.profile_saved")
    finally:
        await client.disconnect()


def _save_members(store, uid, batch):
    if not batch:
        return
    with store.user(uid) as c:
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


async def search_contacts(client, keyword):
    for attempt in (1, 2):
        try:
            resp = await client(functions.contacts.SearchRequest(q=keyword, limit=LIMIT_PER_QUERY))
            return list(getattr(resp, "chats", []))
        except FloodWaitError as e:
            if attempt == 2:
                return []
            await asyncio.sleep(e.seconds)
        except Exception:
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


async def discover(creds, keywords, log, progress, cancelled, include_dialogs=False, extra_targets=()):
    keywords = [k.strip() for k in keywords if k.strip()]
    if not keywords:
        raise TgError("tg.no_keywords")
    queries, tokens = build_search_queries(keywords), build_match_tokens(keywords)
    client = await connected_client(creds)
    try:
        found = []
        for i, q in enumerate(queries, 1):
            if cancelled():
                break
            progress(i, len(queries))
            log("log.searching", q)
            found.extend(await search_contacts(client, q))
        if include_dialogs:
            found.extend(await collect_dialog_entities(client))
        for raw in extra_targets:
            try:
                found.append(await client.get_entity(normalize_target(raw)))
            except Exception:
                log("log.target_failed", raw)
        cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS_FILTER)
        rows = []
        for e in dedup_entities(found):
            if not is_group_like(e):
                continue
            title, uname = getattr(e, "title", "") or "", getattr(e, "username", "") or ""
            ok, th, uh = find_match_details(title, uname, tokens)
            if not ok:
                continue
            dt, text = await get_oldest_visible_message(client, e)
            if dt is None:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                continue
            rows.append({"entity_id": str(e.id), "group_name": title or "-", "username": uname or "-",
                         "telegram_link": f"https://t.me/{uname}" if uname else "-",
                         "entity_type": type(e).__name__, "matched_title": " | ".join(th) or "-",
                         "matched_username": " | ".join(uh) or "-", "oldest_date": dt.astimezone(AMS).isoformat(),
                         "oldest_text": text or "-", "found_at": now_iso()})
        rows.sort(key=lambda r: r["oldest_date"], reverse=True)
        return rows
    finally:
        await client.disconnect()


def save_discoveries(store, uid, rows):
    with store.user(uid) as c:
        c.execute("DELETE FROM discoveries")
        c.executemany("""INSERT OR REPLACE INTO discoveries VALUES
            (:entity_id,:group_name,:username,:telegram_link,:entity_type,:matched_title,
             :matched_username,:oldest_date,:oldest_text,:found_at)""", rows)
