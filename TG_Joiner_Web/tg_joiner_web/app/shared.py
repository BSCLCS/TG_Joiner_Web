"""New groups found through links that people share in your groups (t.me/name and invite links).

Telegram search only returns a few well-known groups. A new group gets its members by having its link
shared in other groups, so the messages you already fetched are the best place to spot it."""
import re

LINK_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/"
                     r"(\+[A-Za-z0-9_-]{10,64}|joinchat/[A-Za-z0-9_-]{10,64}|[A-Za-z][A-Za-z0-9_]{3,31})(?![A-Za-z0-9_-])", re.I)
NOT_GROUPS = {"c", "s", "share", "addstickers", "addemoji", "proxy", "socks", "iv", "setlanguage", "addtheme", "boost",
              "login", "bg", "confirmphone", "contact", "addlist", "giftcode", "invoice", "m", "nft", "stars"}

def norm(text):
    return re.sub(r"\s+", "", (text or "").casefold())


def link_key(m):
    raw = m.group(1)
    if raw.startswith("+"):
        return "+" + raw[1:]
    if raw.lower().startswith("joinchat/"):
        return "+" + raw.split("/", 1)[1]
    return raw.casefold()


def link_url(key):
    return "https://t.me/" + key


def known_keys(c):
    out = set()
    for link, uname in c.execute("SELECT telegram_link, username FROM groups"):
        for v in (link or "", uname or ""):
            v = v.split("t.me/")[-1].strip("/").casefold()
            if v:
                out.add(v)
                out.add("+" + v.lstrip("+"))
    return out


def collect(c, link_base, group_title, keywords=(), limit=300, in_group=None):
    """All links shared in your stored messages that point to groups not yet in My groups.
    keywords: only keep links whose link or (looked up) name contains one of them; empty = all."""
    known = known_keys(c)
    groups = {g["id"]: g for g in c.execute("SELECT * FROM groups")}
    cache = {r["key"]: r for r in c.execute("SELECT * FROM shared_links")}
    found = {}
    q = ("SELECT group_id, msg_id, date, sender_id, sender_name, sender_username, tx(text) FROM messages "
         "WHERE (text LIKE '%t.me/%' OR text LIKE '%telegram.me/%' OR text LIKE '%telegram.dog/%' OR typeof(text)='blob') "
         + ("AND group_id=? " if in_group else "") + "ORDER BY date DESC")
    for gid, mid, date, sid, sname, suser, text in c.execute(q, (in_group,) if in_group else ()):
        if not text or "/" not in text:
            continue
        for m in LINK_RE.finditer(text):
            key = link_key(m)
            if key in known or key.split("/")[0] in NOT_GROUPS:
                continue
            f = found.get(key)
            if not f:
                g = groups.get(gid)
                base = link_base(g) if g else None
                f = found[key] = {"key": key, "link": link_url(key), "invite": key.startswith("+"), "count": 0, "groups": set(),
                                  "first": date, "last": date,
                                  "example": {"group_id": gid, "group": group_title(g) if g else "", "msg_id": mid,
                                              "sender": sname or (("@" + suser) if suser else str(sid or "")),
                                              "date": (date or "")[:16].replace("T", " "),
                                              "msg_link": base + str(mid) if base else None}}
            f["count"] += 1
            f["groups"].add(gid)
            f["first"] = min(f["first"] or date or "", date or "")
    kws = [norm(k) for k in keywords if norm(k)]
    rows = []
    for f in found.values():
        info = cache.get(f["key"])
        f["title"] = info["title"] if info else ""
        f["kind"] = info["kind"] if info else ""
        f["members"] = info["members"] if info else None
        if f["kind"] in ("user", "bot", "gone"):
            continue
        hay = norm(f["key"]) + " " + norm(f["title"])
        f["match"] = [k for k in kws if k in hay]
        if kws and not f["match"]:
            continue
        f["groups"] = len(f["groups"])
        f["first"] = (f["first"] or "")[:16].replace("T", " ")
        f["last"] = (f["last"] or "")[:16].replace("T", " ")
        rows.append(f)
    rows.sort(key=lambda r: r["last"], reverse=True)
    return rows[:limit]


def save_lookups(c, results):
    c.executemany("INSERT OR REPLACE INTO shared_links(key,title,kind,members,checked_at) VALUES(:key,:title,:kind,:members,:checked_at)",
                  results)


def link_base(g):
    """Prefix for links to single messages (same rule as the web app)."""
    uname, link = g["username"], g["telegram_link"] or ""
    if uname:
        return f"https://t.me/{uname}/"
    m = re.fullmatch(r"https://t\.me/([A-Za-z0-9_]{3,64})", link)
    if m:
        return f"https://t.me/{m.group(1)}/"
    if g["is_channel"] and g["tg_id"]:
        return f"https://t.me/c/{g['tg_id']}/"
    if link.startswith("private:c:"):
        return f"https://t.me/c/{link.split(':')[2]}/"
    return None


def group_title(g):
    return g["title"] or g["telegram_link"]


async def refresh_names(store, uid, creds, rows, log, cancelled):
    """Look up the names of links in rows that were never looked up; store them."""
    from . import tg
    todo = [r["key"] for r in rows if not r["kind"]]
    if not todo:
        return 0
    res = await tg.lookup_links(creds, todo, log, cancelled, store=store, uid=uid)
    with store.user(uid) as c:
        save_lookups(c, res)
    return len(res)
