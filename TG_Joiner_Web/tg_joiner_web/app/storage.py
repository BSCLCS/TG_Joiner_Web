import os
import re
import sqlite3
import secrets
import uuid
import zlib
from contextlib import contextmanager
from pathlib import Path

UID_RE = re.compile(r"^[0-9a-f]{32}$")

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  uid TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
  auth_salt BLOB NOT NULL, auth_hash BLOB NOT NULL, kdf_salt BLOB NOT NULL,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS login_failures(username TEXT, ip TEXT, ts REAL);
"""

USER_SCHEMA = """
CREATE TABLE IF NOT EXISTS groups(
  id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_link TEXT UNIQUE, title TEXT, username TEXT,
  members_count INTEGER DEFAULT 0, members_visible INTEGER DEFAULT 0,
  visible_members_count INTEGER DEFAULT 0, last_updated TEXT, status_message TEXT);
CREATE TABLE IF NOT EXISTS members(
  id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
  telegram_user_id INTEGER, username TEXT, first_name TEXT, last_name TEXT, scraped_at TEXT,
  UNIQUE(group_id, telegram_user_id));
CREATE INDEX IF NOT EXISTS idx_members_group ON members(group_id);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v BLOB);
CREATE TABLE IF NOT EXISTS discoveries(
  entity_id TEXT PRIMARY KEY, group_name TEXT, username TEXT, telegram_link TEXT, entity_type TEXT,
  matched_title TEXT, matched_username TEXT, oldest_date TEXT, oldest_text TEXT, found_at TEXT);
CREATE TABLE IF NOT EXISTS mail_seen(entity_id TEXT PRIMARY KEY);
""" + """
CREATE TABLE IF NOT EXISTS messages(
  group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, msg_id INTEGER NOT NULL,
  sender_id INTEGER, sender_name TEXT, sender_username TEXT, date TEXT, text TEXT,
  PRIMARY KEY(group_id, msg_id));
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(group_id, sender_id);
CREATE TABLE IF NOT EXISTS profiles(telegram_user_id INTEGER PRIMARY KEY, data TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS profile_photos(telegram_user_id INTEGER PRIMARY KEY, photo BLOB);
CREATE TABLE IF NOT EXISTS reactions(
  group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, msg_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL, emoji TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(group_id, msg_id, user_id, emoji)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_reactions_user ON reactions(group_id, user_id);
CREATE TABLE IF NOT EXISTS people(telegram_user_id INTEGER PRIMARY KEY, username TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS media(
  group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, msg_id INTEGER NOT NULL,
  kind TEXT, path TEXT, bytes INTEGER DEFAULT 0, PRIMARY KEY(group_id, msg_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS hashes(telegram_user_id INTEGER PRIMARY KEY, access_hash INTEGER) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS changes(
  group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, at TEXT NOT NULL, kind TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '', who_id INTEGER, who TEXT, msg_id INTEGER,
  UNIQUE(group_id, kind, at, detail, who_id));
CREATE INDEX IF NOT EXISTS idx_changes_group ON changes(group_id, at);
CREATE TABLE IF NOT EXISTS peers(key TEXT PRIMARY KEY, kind TEXT, id INTEGER, hash INTEGER, at TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS budget(day TEXT, kind TEXT, n INTEGER, PRIMARY KEY(day, kind)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS evidence_log(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, name TEXT, sha256 TEXT, ref TEXT);
CREATE TABLE IF NOT EXISTS phone_checks(phone TEXT PRIMARY KEY, telegram_user_id INTEGER, found INTEGER, note TEXT, checked_at TEXT);
CREATE TABLE IF NOT EXISTS shared_links(
  key TEXT PRIMARY KEY, title TEXT, kind TEXT, members INTEGER, checked_at TEXT) WITHOUT ROWID;
"""

# Columns added after the first release. Existing databases get them via ALTER TABLE on open.
MIGRATIONS = {
    "messages": [("reply_to", "INTEGER"), ("fwd_id", "INTEGER"), ("fwd_name", "TEXT"), ("fwd_link", "TEXT"),
                 ("media", "TEXT"), ("reacts", "INTEGER DEFAULT 0")],
    "groups": [("tg_id", "INTEGER"), ("is_channel", "INTEGER DEFAULT 0"), ("about", "TEXT"), ("deep_state", "TEXT")],
    "discoveries": [("old", "INTEGER DEFAULT 0")],
    "evidence_log": [("chain", "TEXT")],
}
MSG_COLS = ("group_id", "msg_id", "sender_id", "sender_name", "sender_username", "date", "text",
            "reply_to", "fwd_id", "fwd_name", "fwd_link", "media", "reacts")
INSERT_MSG = f"INSERT OR REPLACE INTO messages({','.join(MSG_COLS)}) VALUES({','.join('?' * len(MSG_COLS))})"

# Message text is stored compressed (zlib) when that saves space. Read it back with tx(text) in SQL.
PACK_MIN = 120


def pack(text):
    text = text or ""
    raw = text.encode("utf-8")
    if len(raw) < PACK_MIN:
        return text
    z = zlib.compress(raw, 9)
    return z if len(z) < len(raw) * 0.9 else text


def unpack(v):
    if isinstance(v, (bytes, bytearray)):
        try:
            return zlib.decompress(v).decode("utf-8", "replace")
        except zlib.error:
            return ""
    return v or ""


def migrate(c):
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        for name, typ in cols:
            if name not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
    c.execute("CREATE INDEX IF NOT EXISTS idx_messages_reply ON messages(group_id, reply_to)")


class Store:
    def __init__(self, data_dir):
        self.root = Path(data_dir).resolve()
        self.users_dir = self.root / "users"
        self._ready = set()
        self.setup()

    def setup(self):
        for d in (self.root, self.users_dir):
            d.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        with self.auth() as c:
            c.executescript(AUTH_SCHEMA)
        try:
            os.chmod(self.root / "auth.db", 0o600)
        except OSError:
            pass

    def secret_key(self) -> bytes:
        p = self.root / "secret_key"
        if not p.exists():
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        return p.read_bytes()

    @contextmanager
    def auth(self):
        c = sqlite3.connect(self.root / "auth.db", timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA secure_delete=ON")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    def user_dir(self, uid: str) -> Path:
        if not UID_RE.match(uid or ""):
            raise ValueError("Invalid user id")
        return self.users_dir / uid

    def media_dir(self, uid: str, gid: int) -> Path:
        return self.user_dir(uid) / "media" / str(int(gid))

    def new_uid(self) -> str:
        return uuid.uuid4().hex

    def init_user(self, uid: str):
        d = self.user_dir(uid)
        d.mkdir(parents=True, exist_ok=False)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        self._ready.discard(str(d))
        with self.user(uid) as c:
            pass
        try:
            os.chmod(d / "user.db", 0o600)
        except OSError:
            pass

    @contextmanager
    def user(self, uid: str):
        d = self.user_dir(uid)
        if not d.is_dir():
            raise FileNotFoundError("User environment no longer exists.")
        fresh = not (d / "user.db").exists()
        c = sqlite3.connect(d / "user.db", timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA secure_delete=ON")
        c.execute("PRAGMA foreign_keys=ON")
        c.create_function("tx", 1, unpack, deterministic=True)
        key = str(d)
        if fresh or key not in self._ready:
            c.executescript(USER_SCHEMA)
            migrate(c)
            c.commit()
            self._ready.add(key)
        try:
            yield c
            c.commit()
        finally:
            c.close()


def kv_set(c, vault, key, value):
    c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
              (key, vault.enc(value)))


def kv_get(c, vault, key, default=None):
    r = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
    return vault.dec(r["v"]) if r else default


def kv_del(c, *keys):
    for k in keys:
        c.execute("DELETE FROM kv WHERE k=?", (k,))
