import asyncio
import csv
import hmac
import io
import json
import os
import re
import secrets
import sys
import threading
import time
from functools import wraps
from pathlib import Path

import mimetypes
from collections import defaultdict
from hashlib import sha256
from html import escape as html_escape
from xml.sax.saxutils import escape as xml_escape

from flask import Flask, Response, jsonify, redirect, request, send_file, send_from_directory, session

from . import i18n
from . import shared
from . import security as sec
from . import tg
from .jobs import JobManager, send_mail
from .storage import AUTH_SCHEMA, Store, kv_del, kv_get, kv_set, pack
from .wipe import find_stray_files, scan_for_values, shred_file, shred_tree

IDLE_TIMEOUT = 30 * 60
ABSOLUTE_TIMEOUT = 12 * 3600
IS_WINDOWS = sys.platform == "win32"
MAX_FAIL_USER, MAX_FAIL_IP, FAIL_WINDOW = 5, 30, 15 * 60


class ApiError(Exception):
    def __init__(self, code, key, *params):
        super().__init__(key)
        self.code, self.key, self.params = code, key, params


def create_app(data_dir=None, registration=None, mode=None):
    data_dir = data_dir or os.environ.get("TGJ_DATA_DIR") or Path(__file__).resolve().parent.parent / "data"
    https = os.environ.get("TGJ_HTTPS") == "1"
    registration = registration or os.environ.get("TGJ_REGISTRATION", "closed")
    mode = mode or os.environ.get("TGJ_MODE", "local")
    if mode not in ("local", "accounts"):
        raise ValueError("TGJ_MODE must be 'local' or 'accounts'")
    allowed_hosts = {h.strip().lower() for h in os.environ.get("TGJ_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",")}

    app = Flask(__name__, static_folder=str(Path(__file__).resolve().parent.parent / "static"), static_url_path="/static")
    store = Store(data_dir)
    jobs = JobManager(store)
    app.store, app.jobs, app.mode = store, jobs, mode
    app.launch_token = secrets.token_urlsafe(24)
    app.config.update(SECRET_KEY=store.secret_key(), SESSION_COOKIE_NAME="tgj_session",
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_SECURE=https, MAX_CONTENT_LENGTH=256 * 1024,
                      PERMANENT_SESSION_LIFETIME=30 * 24 * 3600)

    SESSIONS, PENDING, slock = {}, {}, threading.Lock()
    LOCAL = {}

    def lang():
        c = request.cookies.get("tgj_lang", "")
        return c if c in i18n.LANGS else i18n.DEFAULT

    def local_ctx():
        with slock:
            if LOCAL and store.user_dir(LOCAL["uid"]).is_dir():
                return LOCAL
            LOCAL.clear()
            key_path = store.root / "local.key"
            with store.auth() as c:
                row = c.execute("SELECT uid FROM users WHERE username='local'").fetchone()
            if row and not key_path.exists():
                shred_tree(store.user_dir(row["uid"]))
                with store.auth() as c:
                    c.execute("DELETE FROM users WHERE uid=?", (row["uid"],))
                row = None
            if not key_path.exists():
                fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(secrets.token_bytes(32))
            if row:
                uid = row["uid"]
                if not store.user_dir(uid).is_dir():
                    store.init_user(uid)
            else:
                uid = store.new_uid()
                with store.auth() as c:
                    c.execute("INSERT INTO users(uid,username,auth_salt,auth_hash,kdf_salt) VALUES(?,?,?,?,?)",
                              (uid, "local", b"", b"", b""))
                store.init_user(uid)
            LOCAL.update(uid=uid, vault=sec.Vault(key_path.read_bytes()))
            return LOCAL

    def current():
        if mode == "local":
            if not session.get("local_ok"):
                return None
            return dict(local_ctx(), sid="local")
        sid = session.get("sid")
        with slock:
            s = SESSIONS.get(sid)
            if not s:
                return None
            now = time.time()
            if now - s["last"] > IDLE_TIMEOUT or now - s["created"] > ABSOLUTE_TIMEOUT:
                SESSIONS.pop(sid, None)
                return None
            s["last"] = now
            s["sid"] = sid
            return s

    def drop_sessions(uid, keep=None):
        with slock:
            for k in [k for k, v in SESSIONS.items() if v["uid"] == uid and k != keep]:
                SESSIONS.pop(k, None)

    def api(auth=True):
        def deco(fn):
            @wraps(fn)
            def wrapper(*a, **kw):
                try:
                    if request.method not in ("GET", "HEAD"):
                        tok = request.headers.get("X-CSRF-Token", "")
                        if not session.get("csrf") or not hmac.compare_digest(tok, session["csrf"]):
                            raise ApiError(403, "err.csrf")
                        if request.content_length and not request.is_json:
                            raise ApiError(415, "err.json_only")
                    s = current() if auth else None
                    if auth and not s:
                        raise ApiError(401, "err.auth")
                    return fn(s, *a, **kw)
                except ApiError as e:
                    return jsonify(error=i18n.tr(lang(), e.key, *e.params)), e.code
                except tg.TgError as e:
                    return jsonify(error=i18n.render(lang(), e.spec)), 400
                except FileNotFoundError:
                    return jsonify(error=i18n.tr(lang(), "err.no_env")), 410
            return wrapper
        return deco

    def body():
        d = request.get_json(silent=True)
        return d if isinstance(d, dict) else {}

    def s_str(d, k, maxlen=500):
        v = d.get(k, "")
        return v.strip()[:maxlen] if isinstance(v, str) else ""

    def csv_response(header, rows, filename):
        def safe(v):
            v = "" if v is None else str(v)
            return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(header)
        for r in rows:
            w.writerow([safe(x) for x in r])
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    def rate_limited(username, ip):
        cut = time.time() - FAIL_WINDOW
        with store.auth() as c:
            c.execute("DELETE FROM login_failures WHERE ts<?", (cut,))
            u = c.execute("SELECT COUNT(*) FROM login_failures WHERE username=?", (username,)).fetchone()[0]
            i = c.execute("SELECT COUNT(*) FROM login_failures WHERE ip=?", (ip,)).fetchone()[0]
        return u >= MAX_FAIL_USER or i >= MAX_FAIL_IP

    def start_session(uid, password, kdf_salt):
        vault = sec.Vault(sec.derive_key(password, kdf_salt))
        sid = secrets.token_urlsafe(32)
        with slock:
            SESSIONS[sid] = {"uid": uid, "vault": vault, "created": time.time(), "last": time.time()}
        session.clear()
        session["sid"], session["csrf"] = sid, secrets.token_urlsafe(32)

    @app.before_request
    def guard():
        host = re.sub(r":\d+$", "", (request.host or "").lower())
        if host not in allowed_hosts:
            return Response(i18n.tr(lang(), "err.host"), 400)
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)

    @app.after_request
    def headers(r):
        r.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                                "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        r.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                          "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
                          "Permissions-Policy": "camera=(), microphone=(), geolocation=()"})
        if request.path.startswith("/api/"):
            r.headers["Cache-Control"] = "no-store"
        if https:
            r.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return r

    @app.get("/go/<token>")
    def go(token):
        if mode != "local" or not hmac.compare_digest(token, app.launch_token):
            return Response(i18n.tr(lang(), "err.bad_link"), 403)
        session["local_ok"] = True
        session.permanent = True
        return redirect("/")

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/session")
    @api(auth=False)
    def get_session(_):
        s = current()
        with store.auth() as c:
            n = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        out = {"csrf": session["csrf"], "authenticated": bool(s), "mode": mode,
               "registration_open": n == 0 or registration == "open", "first_user": n == 0}
        if s and mode == "accounts":
            with store.auth() as c:
                out["username"] = c.execute("SELECT username FROM users WHERE uid=?", (s["uid"],)).fetchone()["username"]
        return jsonify(out)

    @app.post("/api/register")
    @api(auth=False)
    def register(_):
        if mode == "local":
            raise ApiError(404, "err.local_na")
        d = body()
        username, pw = s_str(d, "username", 64).lower(), d.get("password") if isinstance(d.get("password"), str) else ""
        with store.auth() as c:
            n = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if n > 0 and registration != "open":
            raise ApiError(403, "err.reg_closed")
        if not sec.USERNAME_RE.match(username):
            raise ApiError(400, "err.username_fmt")
        if (err := sec.validate_password(pw)):
            raise ApiError(400, *err)
        a_salt, a_hash, k_salt = sec.new_credentials(pw)
        uid = store.new_uid()
        try:
            with store.auth() as c:
                c.execute("INSERT INTO users(uid,username,auth_salt,auth_hash,kdf_salt) VALUES(?,?,?,?,?)",
                          (uid, username, a_salt, a_hash, k_salt))
        except Exception:
            raise ApiError(409, "err.username_taken")
        store.init_user(uid)
        start_session(uid, pw, k_salt)
        return jsonify(ok=True, csrf=session["csrf"])

    @app.post("/api/login")
    @api(auth=False)
    def login(_):
        if mode == "local":
            raise ApiError(404, "err.local_na")
        d = body()
        username, pw = s_str(d, "username", 64).lower(), d.get("password") if isinstance(d.get("password"), str) else ""
        ip = request.remote_addr or "?"
        if rate_limited(username, ip):
            raise ApiError(429, "err.too_many")
        with store.auth() as c:
            u = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        ok = False
        if u:
            ok = sec.check_password(pw, u["auth_salt"], u["auth_hash"])
        else:
            sec.check_password(pw, b"\0" * 16, b"\0" * 32)
        if not ok:
            with store.auth() as c:
                c.execute("INSERT INTO login_failures VALUES(?,?,?)", (username, ip, time.time()))
            raise ApiError(401, "err.bad_login")
        with store.auth() as c:
            c.execute("DELETE FROM login_failures WHERE username=?", (username,))
        start_session(u["uid"], pw, u["kdf_salt"])
        return jsonify(ok=True, csrf=session["csrf"])

    @app.post("/api/logout")
    @api()
    def logout(s):
        if mode == "local":
            raise ApiError(404, "err.local_na")
        with slock:
            SESSIONS.pop(s["sid"], None)
        session.clear()
        return jsonify(ok=True)

    @app.post("/api/change-password")
    @api()
    def change_password(s):
        if mode == "local":
            raise ApiError(404, "err.local_na")
        d = body()
        cur, new = d.get("current", ""), d.get("new", "")
        if not isinstance(cur, str) or not isinstance(new, str):
            raise ApiError(400, "err.invalid_input")
        if (err := sec.validate_password(new)):
            raise ApiError(400, *err)
        with store.auth() as c:
            u = c.execute("SELECT * FROM users WHERE uid=?", (s["uid"],)).fetchone()
        if not sec.check_password(cur, u["auth_salt"], u["auth_hash"]):
            raise ApiError(403, "err.cur_pw_wrong")
        jobs.stop_everything(s["uid"])
        a_salt, a_hash, k_salt = sec.new_credentials(new)
        new_vault = sec.Vault(sec.derive_key(new, k_salt))
        with store.user(s["uid"]) as c:
            for r in c.execute("SELECT k,v FROM kv").fetchall():
                c.execute("UPDATE kv SET v=? WHERE k=?", (new_vault.enc(s["vault"].dec(r["v"])), r["k"]))
        with store.auth() as c:
            c.execute("UPDATE users SET auth_salt=?,auth_hash=?,kdf_salt=? WHERE uid=?", (a_salt, a_hash, k_salt, s["uid"]))
        drop_sessions(s["uid"])
        s["vault"] = new_vault
        with slock:
            SESSIONS[s["sid"]] = {"uid": s["uid"], "vault": new_vault, "created": time.time(), "last": time.time()}
        return jsonify(ok=True, note=i18n.tr(lang(), "note.pw_changed"))

    def collect_markers(uid, vault, full):
        vals = set()
        try:
            with store.user(uid) as c:
                for k in ("api_id", "api_hash", "phone", "tg_session"):
                    v = kv_get(c, vault, k)
                    if v:
                        vals.add(v)
                if full:
                    for r in c.execute("SELECT telegram_link,title,username FROM groups LIMIT 500"):
                        vals.update(x for x in r if x)
                    for r in c.execute("SELECT username,first_name,last_name FROM members LIMIT 3000"):
                        vals.update(x for x in r if x)
        except Exception:
            pass
        schema = AUTH_SCHEMA.lower()
        return {v for v in vals if len(v) >= 6 and v.lower() not in schema}

    @app.post("/api/factory-reset")
    @api()
    def factory_reset(s):
        L = lang()
        d = body()
        if d.get("confirm") != "RESET":
            raise ApiError(400, "err.reset_confirm")
        with store.auth() as c:
            u = c.execute("SELECT * FROM users WHERE uid=?", (s["uid"],)).fetchone()
        if mode == "accounts":
            pw = d.get("password", "")
            if not isinstance(pw, str) or not sec.check_password(pw, u["auth_salt"], u["auth_hash"]):
                raise ApiError(403, "err.pw_wrong")
        uid, steps = s["uid"], []
        markers = collect_markers(uid, s["vault"], full=(mode == "local"))

        jobs.stop_everything(uid)
        steps.append(i18n.tr(L, "reset.stopped"))

        try:
            with store.user(uid) as c:
                creds = tg.get_creds(c, s["vault"])
        except tg.TgError:
            creds = None
        if not creds or not creds["session"]:
            steps.append(i18n.tr(L, "reset.no_session"))
        else:
            try:
                done = asyncio.run(asyncio.wait_for(tg.log_out(creds), 20))
                steps.append(i18n.tr(L, "reset.tg_ended" if done else "reset.tg_invalid"))
            except Exception:
                steps.append(i18n.tr(L, "reset.tg_failed"))

        PENDING.pop(uid, None)
        drop_sessions(uid)
        LOCAL.clear()
        steps.append(i18n.tr(L, "reset.mem"))

        rep = shred_tree(store.user_dir(uid))
        steps.append(i18n.tr(L, "reset.files", rep["files"], rep["bytes"]))

        with store.auth() as c:
            c.execute("DELETE FROM users WHERE uid=?", (uid,))
            c.execute("DELETE FROM login_failures WHERE username=?", (u["username"],))
        with store.auth() as c:
            c.execute("VACUUM")
        steps.append(i18n.tr(L, "reset.account"))

        if mode == "local":
            rep = shred_tree(store.root)
            store.setup()
            app.config["SECRET_KEY"] = store.secret_key()
            steps.append(i18n.tr(L, "reset.dbdir", rep["files"]))

        with store.auth() as c:
            left = c.execute("SELECT COUNT(*) FROM users").fetchone()[0] if mode == "local" else \
                c.execute("SELECT COUNT(*) FROM users WHERE uid=?", (uid,)).fetchone()[0]
        leftovers = [p for p in store.root.rglob("*") if p.is_file() and p.name not in ("auth.db", "secret_key")] if mode == "local" else []
        verified = rep["verified_gone"] and left == 0 and not store.user_dir(uid).exists() and not leftovers

        n_files, n_hits = scan_for_values([store.root], markers)
        steps.append(i18n.tr(L, "reset.scan_clean", n_files, len(markers)) if n_hits == 0
                     else i18n.tr(L, "reset.scan_hits", n_files, len(markers), n_hits))
        verified = verified and n_hits == 0
        if mode == "local":
            stray = find_stray_files(Path(__file__).resolve().parent.parent, store.root)
            if stray:
                steps.append(i18n.tr(L, "reset.stray", ", ".join(stray[:10])))

        restart = mode == "local" and verified and os.environ.get("TGJ_RESTART_AFTER_RESET") == "1"
        if restart:
            steps.append(i18n.tr(L, "reset.restart"))
            threading.Timer(2.5, lambda: os._exit(75)).start()
        session.clear()
        resp = jsonify(ok=verified, verified=verified, steps=steps, restart=restart,
                        next=(f"/go/{app.launch_token}" if mode == "local" else "/"))
        resp.headers["Clear-Site-Data"] = '"cache", "cookies", "storage"'
        return resp, (200 if verified else 500)

    @app.get("/api/telegram/status")
    @api()
    def tg_status(s):
        with store.user(s["uid"]) as c:
            v = s["vault"]
            return jsonify(has_api=bool(kv_get(c, v, "api_id") and kv_get(c, v, "api_hash")),
                           phone=kv_get(c, v, "phone", ""), logged_in=bool(kv_get(c, v, "tg_session")),
                           code_pending=s["uid"] in PENDING)

    @app.post("/api/telegram/credentials")
    @api()
    def tg_credentials(s):
        d = body()
        api_id, api_hash, phone = s_str(d, "api_id", 12), s_str(d, "api_hash", 64), s_str(d, "phone", 20)
        if not api_id.isdigit() or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash) or not re.fullmatch(r"\+\d{7,15}", phone):
            raise ApiError(400, "err.tg_creds")
        with store.user(s["uid"]) as c:
            for k, v in (("api_id", api_id), ("api_hash", api_hash), ("phone", phone)):
                kv_set(c, s["vault"], k, v)
            kv_del(c, "tg_session")
        PENDING.pop(s["uid"], None)
        return jsonify(ok=True)

    @app.post("/api/telegram/send-code")
    @api()
    def tg_send_code(s):
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        if not creds["phone"]:
            raise ApiError(400, "err.phone_first")
        last = None
        for _ in range(3):
            try:
                sess, h = asyncio.run(asyncio.wait_for(tg.send_code(creds), 12))
                break
            except (asyncio.TimeoutError, OSError, EOFError) as e:
                last = e
            except Exception as e:
                raise ApiError(400, "err.code_failed", type(e).__name__)
        else:
            raise ApiError(400, "err.tg_unreachable")
        PENDING[s["uid"]] = {"session": sess, "hash": h}
        return jsonify(ok=True)

    @app.post("/api/telegram/verify")
    @api()
    def tg_verify(s):
        d = body()
        pend = PENDING.get(s["uid"])
        if not pend:
            raise ApiError(400, "err.code_first")
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        try:
            status, sess = asyncio.run(asyncio.wait_for(tg.sign_in(creds, pend, s_str(d, "code", 10), d.get("password", "") if isinstance(d.get("password"), str) else ""), 30))
        except asyncio.TimeoutError:
            raise ApiError(400, "err.tg_timeout")
        if status == "password_needed":
            return jsonify(ok=False, password_needed=True)
        with store.user(s["uid"]) as c:
            kv_set(c, s["vault"], "tg_session", sess)
        PENDING.pop(s["uid"], None)
        return jsonify(ok=True)

    @app.post("/api/telegram/logout")
    @api()
    def tg_logout(s):
        jobs.stop_everything(s["uid"])
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
            kv_del(c, "tg_session")
        if creds["session"]:
            try:
                asyncio.run(asyncio.wait_for(tg.log_out(creds), 20))
            except Exception:
                pass
        return jsonify(ok=True)

    @app.get("/api/groups")
    @api()
    def groups_list(s):
        q = request.args.get("q", "")
        if q.strip():
            rows = find_groups(s["uid"], q)
        else:
            with store.user(s["uid"]) as c:
                rows = [dict(r) for r in c.execute("SELECT * FROM groups ORDER BY COALESCE(title, telegram_link)")]
        for r in rows:
            r["status_message"] = i18n.decode(lang(), r["status_message"])
            r["deep_started"] = bool(r.pop("deep_state", None))
        return jsonify(groups=rows)

    @app.post("/api/groups")
    @api()
    def groups_add(s):
        raw = s_str(body(), "links", 20000)
        links, bad = [], []
        for line in re.split(r"[\s,;]+", raw):
            if line:
                (links if tg.normalize_link(line) else bad).append(tg.normalize_link(line) or line[:60])
        added = 0
        with store.user(s["uid"]) as c:
            for l in dict.fromkeys(links):
                added += c.execute("INSERT OR IGNORE INTO groups(telegram_link,status_message) VALUES(?,?)",
                                   (l, "st.pending")).rowcount
        return jsonify(added=added, invalid=bad)

    def purge_orphans(c):
        """After deleting groups or results: remove people, profiles, photos and lookup data that no longer belong to
        anything that is still stored. With secure_delete on, SQLite overwrites the freed space as well."""
        keep = ("SELECT telegram_user_id FROM members UNION SELECT sender_id FROM messages WHERE sender_id IS NOT NULL "
                "UNION SELECT user_id FROM reactions UNION SELECT telegram_user_id FROM phone_checks WHERE telegram_user_id IS NOT NULL "
                "UNION SELECT who_id FROM changes WHERE who_id IS NOT NULL")
        for table in ("people", "hashes", "profiles", "profile_photos"):
            c.execute(f"DELETE FROM {table} WHERE telegram_user_id NOT IN ({keep})")
        c.execute("DELETE FROM peers WHERE key LIKE 'private:%' AND key NOT IN (SELECT telegram_link FROM groups)")

    @app.post("/api/groups/delete")
    @api()
    def groups_delete(s):
        ids = [i for i in body().get("ids", []) if isinstance(i, int)][:5000]
        with store.user(s["uid"]) as c:
            links = [r[0] for i in ids for r in c.execute("SELECT telegram_link FROM groups WHERE id=?", (i,))]
            n = sum(c.execute("DELETE FROM groups WHERE id=?", (i,)).rowcount for i in ids)
            c.executemany("DELETE FROM peers WHERE key=?", [(tg._peer_key(x),) for x in links])
            purge_orphans(c)
        for i in ids:
            drop_media(s["uid"], i)
        return jsonify(deleted=n)

    def drop_media(uid, gid):
        d = store.media_dir(uid, gid)
        if d.is_dir():
            shred_tree(d)

    @app.get("/api/groups/export.csv")
    @api()
    def groups_export(s):
        with store.user(s["uid"]) as c:
            rows = c.execute("SELECT title,telegram_link,username,members_count,visible_members_count,status_message,last_updated FROM groups ORDER BY title").fetchall()
        rows = [[*r[:5], i18n.decode(lang(), r[5]), r[6]] for r in rows]
        return csv_response(i18n.tr(lang(), "csv.groups").split("|"), rows, "groups.csv")

    def norm_q(q):
        q = (q or "").strip().casefold()
        q = re.sub(r"^(https?://)?(www\.)?(t\.me/|telegram\.me/)", "", q)
        return q.lstrip("@/").strip()

    def find_groups(uid, q):
        q = norm_q(q)
        if not q:
            return []
        with store.user(uid) as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM groups ORDER BY COALESCE(title, telegram_link)")]
        out = []
        for g in rows:
            slug = (g["telegram_link"] or "").split("t.me/")[-1]
            hay = " ".join(x for x in (g["title"], slug, g["username"]) if x).casefold()
            if q in hay or q.replace(" ", "") in hay.replace(" ", ""):
                out.append(g)
        return out

    # Everyone we know is in a group: the member list, plus people who wrote or reacted there
    # (useful when the member list is hidden).
    PEOPLE_SQL = (
        "SELECT group_id, telegram_user_id, username, first_name, last_name, 'list' AS src FROM members "
        "UNION ALL SELECT x.group_id, x.sender_id, MAX(x.sender_username), MAX(x.sender_name), '', 'active' FROM messages x "
        "WHERE x.sender_id > 0 AND NOT EXISTS(SELECT 1 FROM members y WHERE y.group_id=x.group_id AND y.telegram_user_id=x.sender_id) "
        "GROUP BY x.group_id, x.sender_id "
        "UNION ALL SELECT r.group_id, r.user_id, MAX(p.username), MAX(p.name), '', 'active' FROM reactions r "
        "LEFT JOIN people p ON p.telegram_user_id=r.user_id WHERE r.user_id > 0 "
        "AND NOT EXISTS(SELECT 1 FROM members y WHERE y.group_id=r.group_id AND y.telegram_user_id=r.user_id) "
        "AND NOT EXISTS(SELECT 1 FROM messages z WHERE z.group_id=r.group_id AND z.sender_id=r.user_id) "
        "GROUP BY r.group_id, r.user_id")

    def run_search(uid, q, group, limit, group_id=None):
        esc = lambda t: "%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where, args = [], []
        if q:
            where.append("(m.username LIKE ? ESCAPE '\\' OR m.first_name LIKE ? ESCAPE '\\' OR m.last_name LIKE ? ESCAPE '\\')")
            args += [esc(q)] * 3
        if group_id:
            where.append("g.id = ?")
            args.append(group_id)
        elif group:
            where.append("(g.title LIKE ? ESCAPE '\\' OR g.telegram_link LIKE ? ESCAPE '\\' OR g.username LIKE ? ESCAPE '\\')")
            args += [esc(group)] * 3
        sql = ("FROM (" + PEOPLE_SQL + ") m JOIN groups g ON m.group_id=g.id" + (" WHERE " + " AND ".join(where) if where else ""))
        with store.user(uid) as c:
            total = c.execute("SELECT COUNT(*) " + sql, args).fetchone()[0]
            rows = c.execute("SELECT g.title,g.telegram_link,m.telegram_user_id,m.username,m.first_name,m.last_name,m.src " + sql +
                             " ORDER BY g.title,m.username LIMIT ?", args + [limit]).fetchall()
            summ = c.execute("SELECT COUNT(*), COALESCE(SUM(members_count),0), COALESCE(SUM(visible_members_count),0) FROM groups").fetchone()
        rows = [[*r[:6], i18n.tr(lang(), "src." + r[6])] for r in rows]
        return total, rows, summ

    def arg_gid():
        try:
            return int(request.args.get("group_id", "")) or None
        except ValueError:
            return None

    @app.get("/api/search")
    @api()
    def search(s):
        gid = arg_gid()
        total, rows, summ = run_search(s["uid"], request.args.get("q", "").strip()[:100], request.args.get("group", "").strip()[:100], 500, gid)
        return jsonify(total=total, rows=[list(r) for r in rows], groups=summ[0], members_count=summ[1], visible=summ[2],
                       groups_found=[dict(g, status_message=i18n.decode(lang(), g["status_message"])) for g in find_groups(s["uid"], request.args.get("q", ""))])

    @app.get("/api/search/export.csv")
    @api()
    def search_export(s):
        _, rows, _ = run_search(s["uid"], request.args.get("q", "").strip()[:100], request.args.get("group", "").strip()[:100], 1_000_000, arg_gid())
        return csv_response(i18n.tr(lang(), "csv.search").split("|"), rows, "search_results.csv")

    def msg_args():
        try:
            gid = int(request.args.get("group_id", ""))
        except ValueError:
            raise ApiError(400, "err.pick_group")
        sid = request.args.get("sender_id", "")
        if sid == "none":
            return gid, None, True
        return gid, (int(sid) if sid.lstrip("-").isdigit() else None), sid.lstrip("-").isdigit()

    def sender_stats(uid, gid, q=""):
        with store.user(uid) as c:
            names = {r[0]: (r[1], r[2]) for r in c.execute(
                "SELECT telegram_user_id, TRIM(COALESCE(first_name,'')||' '||COALESCE(last_name,'')), username FROM members WHERE group_id=?", (gid,))}
            rows = c.execute("SELECT sender_id, MAX(sender_name), MAX(sender_username), COUNT(*), MIN(date), MAX(date) "
                             "FROM messages WHERE group_id=? GROUP BY sender_id ORDER BY COUNT(*) DESC", (gid,)).fetchall()
        out, qn = [], (q or "").strip().casefold()
        for sid, nm, un, n, first, last in rows:
            fb = names.get(sid, ("", ""))
            nm, un = nm or fb[0] or "", un or fb[1] or ""
            if qn and qn not in f"{nm} {un} {sid}".casefold():
                continue
            out.append({"sender_id": sid, "name": nm, "username": un, "count": n, "first": (first or "")[:16].replace("T", " "), "last": (last or "")[:16].replace("T", " ")})
        return out

    @app.get("/api/messages/groups")
    @api()
    def messages_groups(s):
        with store.user(s["uid"]) as c:
            rows = [dict(r) for r in c.execute(
                "SELECT g.id, g.title, g.telegram_link, COUNT(m.msg_id) AS stored FROM groups g LEFT JOIN messages m ON m.group_id=g.id "
                "GROUP BY g.id ORDER BY COALESCE(g.title, g.telegram_link)")]
        return jsonify(groups=rows)

    @app.get("/api/messages/stats")
    @api()
    def messages_stats(s):
        gid, _, _ = msg_args()
        rows = sender_stats(s["uid"], gid, request.args.get("q", ""))
        return jsonify(rows=rows[:2000], persons=len(rows), total=sum(r["count"] for r in rows))

    def link_base(g):
        """Prefix for links to single messages, or None when Telegram has no such link (small private groups)."""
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

    def get_group(c, gid):
        g = c.execute("SELECT * FROM groups WHERE id=?", (gid,)).fetchone()
        if not g:
            raise ApiError(404, "err.pick_group")
        return g

    MSG_SELECT = ("SELECT m.msg_id, m.date, m.sender_id, m.sender_name, m.sender_username, tx(m.text) AS text, m.reply_to, "
                  "m.fwd_id, m.fwd_name, m.fwd_link, m.media, m.reacts, "
                  "(SELECT p.sender_name FROM messages p WHERE p.group_id=m.group_id AND p.msg_id=m.reply_to) AS reply_name, "
                  "(SELECT md.path FROM media md WHERE md.group_id=m.group_id AND md.msg_id=m.msg_id) AS file_path, m.group_id AS gid "
                  "FROM messages m ")

    def msg_filter(gid, sid, has_sid, q):
        where, args = ["m.group_id=?"], [gid]
        if has_sid:
            where.append("m.sender_id IS NULL" if sid is None else "m.sender_id=?")
            args += [] if sid is None else [sid]
        q = (q or "").strip()[:200]
        if q:
            where.append("tx(m.text) LIKE ? ESCAPE '\\'")
            args.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        kind = request.args.get("kind", "")
        if kind == "media":
            where.append("COALESCE(m.media,'')<>''")
        elif kind == "saved":
            where.append("EXISTS(SELECT 1 FROM media md WHERE md.group_id=m.group_id AND md.msg_id=m.msg_id)")
        elif kind.startswith("media:"):
            where.append("m.media=?")
            args.append(kind[6:30])
        elif kind == "forward":
            where.append("(m.fwd_id IS NOT NULL OR COALESCE(m.fwd_name,'')<>'')")
        elif kind == "reply":
            where.append("m.reply_to IS NOT NULL")
        return " WHERE " + " AND ".join(where), args

    def msg_obj(r, base):
        return {"id": r["msg_id"], "date": (r["date"] or "")[:16].replace("T", " "), "sender_id": r["sender_id"],
                "name": r["sender_name"] or "", "username": r["sender_username"] or "", "text": r["text"] or "",
                "link": base + str(r["msg_id"]) if base else None, "reply_to": r["reply_to"],
                "reply_link": base + str(r["reply_to"]) if base and r["reply_to"] else None, "reply_name": r["reply_name"] or "",
                "fwd_name": r["fwd_name"] or ("?" if r["fwd_id"] else ""), "fwd_link": r["fwd_link"] or "",
                "media": r["media"] or "", "has_file": bool(r["file_path"]), "reacts": r["reacts"] or 0, "group_id": r["gid"],
                "file_type": "image" if (r["file_path"] or "").lower().endswith((".jpg", ".jpeg", ".png", ".webp")) else ""}

    @app.get("/api/messages/list")
    @api()
    def messages_list(s):
        gid, sid, has = msg_args()
        try:
            offset = max(0, int(request.args.get("offset", 0)))
        except ValueError:
            offset = 0
        where, args = msg_filter(gid, sid, has, request.args.get("q", ""))
        with store.user(s["uid"]) as c:
            base = link_base(get_group(c, gid))
            total = c.execute("SELECT COUNT(*) FROM messages m" + where, args).fetchone()[0]
            order = {"reacts": "COALESCE(m.reacts,0) DESC, m.date DESC", "oldest": "m.date ASC, m.msg_id ASC"}.get(
                request.args.get("order", ""), "m.date DESC, m.msg_id DESC")
            rows = c.execute(MSG_SELECT + where + f" ORDER BY {order} LIMIT 200 OFFSET ?", args + [offset]).fetchall()
        return jsonify(total=total, offset=offset, has_links=bool(base), rows=[msg_obj(r, base) for r in rows])

    @app.get("/api/messages/export.csv")
    @api()
    def messages_export(s):
        gid, sid, has = msg_args()
        if has or request.args.get("all") == "1" or request.args.get("text", "").strip():
            where, args = msg_filter(gid, sid, has, request.args.get("text", ""))
            with store.user(s["uid"]) as c:
                base = link_base(get_group(c, gid))
                rows = c.execute(MSG_SELECT + where + " ORDER BY m.date", args).fetchall()
            out = []
            for r in rows:
                o = msg_obj(r, base)
                out.append([r["date"], o["link"] or "", o["sender_id"], o["name"], o["username"], o["text"],
                            o["reply_link"] or (o["reply_to"] or ""), o["fwd_name"], o["fwd_link"], o["media"], o["reacts"]])
            return csv_response(i18n.tr(lang(), "csv.msgs_full").split("|"), out, "messages.csv")
        rows = [[r["sender_id"], r["name"], r["username"], r["count"], r["first"], r["last"]] for r in sender_stats(s["uid"], gid, request.args.get("q", ""))]
        return csv_response(i18n.tr(lang(), "csv.msgs_person").split("|"), rows, "messages_per_person.csv")

    @app.get("/api/media")
    @api()
    def media_file(s):
        try:
            gid, mid = int(request.args.get("group_id", "")), int(request.args.get("msg_id", ""))
        except ValueError:
            raise ApiError(400, "err.invalid_input")
        with store.user(s["uid"]) as c:
            r = c.execute("SELECT path FROM media WHERE group_id=? AND msg_id=?", (gid, mid)).fetchone()
        if not r or not r[0]:
            raise ApiError(404, "err.no_media")
        f = store.media_dir(s["uid"], gid) / Path(r[0]).name
        if not f.is_file():
            raise ApiError(404, "err.no_media")
        mt = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if f.suffix == ".ogg":
            mt = "audio/ogg"
        # Files come from strangers in Telegram groups. Only plain photos, video and audio are shown in the browser;
        # everything else (html, svg, js, pdf, ...) is only offered as a download, so it can never run inside the tool.
        inline = mt.split("/")[0] in ("image", "video", "audio") and mt != "image/svg+xml"
        if not inline:
            mt = "application/octet-stream"
        r = send_file(f, mimetype=mt, as_attachment=not inline or request.args.get("download") == "1", download_name=f"{gid}_{f.name}")
        r.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; media-src 'self'; sandbox"
        return r

    @app.get("/api/media/summary")
    @api()
    def media_summary(s):
        gid, _, _ = msg_args()
        with store.user(s["uid"]) as c:
            rows = c.execute("SELECT m.media, COUNT(*), COUNT(md.path), COALESCE(SUM(md.bytes),0) FROM messages m "
                             "LEFT JOIN media md ON md.group_id=m.group_id AND md.msg_id=m.msg_id "
                             "WHERE m.group_id=? AND COALESCE(m.media,'')<>'' GROUP BY m.media ORDER BY COUNT(*) DESC", (gid,)).fetchall()
        return jsonify(kinds=[{"kind": r[0], "count": r[1], "saved": r[2], "bytes": r[3]} for r in rows])

    # ---- people in a group: member list + everyone seen through activity ----
    def group_people(uid, gid):
        P = {}

        def get(tid):
            return P.setdefault(tid, {"telegram_id": tid, "name": "", "username": "", "in_list": False, "messages": 0,
                                      "replies": 0, "forwards": 0, "reactions": 0, "got_reactions": 0, "first": "", "last": ""})
        with store.user(uid) as c:
            get_group(c, gid)
            for tid, un, fn, ln in c.execute("SELECT telegram_user_id, username, first_name, last_name FROM members WHERE group_id=?", (gid,)):
                d = get(tid)
                d.update(in_list=True, username=un or "", name=" ".join(x for x in (fn, ln) if x))
            for tid, nm, un, n, rp, fw, rc, first, last in c.execute(
                    "SELECT sender_id, MAX(sender_name), MAX(sender_username), COUNT(*), SUM(reply_to IS NOT NULL), "
                    "SUM(fwd_id IS NOT NULL OR COALESCE(fwd_name,'')<>''), SUM(COALESCE(reacts,0)), MIN(date), MAX(date) "
                    "FROM messages WHERE group_id=? AND sender_id IS NOT NULL GROUP BY sender_id", (gid,)):
                d = get(tid)
                d.update(messages=n, replies=rp or 0, forwards=fw or 0, got_reactions=rc or 0,
                         first=(first or "")[:16].replace("T", " "), last=(last or "")[:16].replace("T", " "))
                d["name"], d["username"] = d["name"] or nm or "", d["username"] or un or ""
            for tid, n, un, nm in c.execute(
                    "SELECT r.user_id, COUNT(*), MAX(p.username), MAX(p.name) FROM reactions r LEFT JOIN people p "
                    "ON p.telegram_user_id=r.user_id WHERE r.group_id=? GROUP BY r.user_id", (gid,)):
                d = get(tid)
                d["reactions"] = n
                d["name"], d["username"] = d["name"] or nm or "", d["username"] or un or ""
        rows = list(P.values())
        for d in rows:
            d["channel"] = isinstance(d["telegram_id"], int) and d["telegram_id"] < 0
            d["active"] = bool(d["messages"] or d["reactions"])
            d["source"] = "both" if d["in_list"] and d["active"] else "list" if d["in_list"] else "active"
        rows.sort(key=lambda d: (-(d["messages"] + d["reactions"]), not d["in_list"], d["name"].casefold()))
        return rows

    @app.get("/api/people")
    @api()
    def people_list(s):
        gid, _, _ = msg_args()
        rows = group_people(s["uid"], gid)
        q = request.args.get("q", "").strip().casefold()[:100]
        if q:
            rows = [d for d in rows if q in f"{d['name']} {d['username']} {d['telegram_id']}".casefold()]
        only = request.args.get("only", "")
        if only in ("list", "active", "both"):
            rows = [d for d in rows if d["source"] == only]
        summary = {"total": len(rows), "in_list": sum(d["in_list"] for d in rows),
                   "active_only": sum(d["source"] == "active" for d in rows), "both": sum(d["source"] == "both" for d in rows)}
        return jsonify(rows=rows[:3000], **summary)

    @app.get("/api/people/export.csv")
    @api()
    def people_export(s):
        gid, _, _ = msg_args()
        rows = [[d["telegram_id"], d["name"], d["username"], i18n.tr(lang(), "src." + d["source"]), d["messages"], d["replies"],
                 d["forwards"], d["reactions"], d["got_reactions"], d["first"], d["last"]] for d in group_people(s["uid"], gid)]
        return csv_response(i18n.tr(lang(), "csv.people").split("|"), rows, "people.csv")

    # ---- interaction network: who replies to, forwards from and reacts to whom ----
    def build_network(uid, gid, kinds):
        gw, ga = ("group_id=?", [gid]) if gid else ("group_id IS NOT NULL", [])
        E, names, msgs = defaultdict(int), {}, defaultdict(int)
        with store.user(uid) as c:
            for tid, un, fn, ln in c.execute(f"SELECT telegram_user_id, username, first_name, last_name FROM members WHERE {gw}", ga):
                names.setdefault(tid, (" ".join(x for x in (fn, ln) if x), un or ""))
            for tid, un, nm in c.execute("SELECT telegram_user_id, username, name FROM people"):
                names.setdefault(tid, (nm or "", un or ""))
            for tid, nm, un, n in c.execute(f"SELECT sender_id, MAX(sender_name), MAX(sender_username), COUNT(*) FROM messages "
                                            f"WHERE {gw} AND sender_id IS NOT NULL GROUP BY sender_id", ga):
                msgs[tid] = n
                if nm or un or tid not in names:
                    names[tid] = (nm or "", un or "")
            if "reply" in kinds:
                for a, b, n in c.execute(f"SELECT a.sender_id, b.sender_id, COUNT(*) FROM messages a JOIN messages b "
                                         f"ON b.group_id=a.group_id AND b.msg_id=a.reply_to WHERE a.{gw} AND a.sender_id IS NOT NULL "
                                         f"AND b.sender_id IS NOT NULL AND a.sender_id<>b.sender_id GROUP BY 1,2", ga):
                    E[(a, b, "reply")] += n
            if "forward" in kinds:
                for a, fid, fname, n in c.execute(f"SELECT sender_id, fwd_id, fwd_name, COUNT(*) FROM messages WHERE {gw} "
                                                  f"AND sender_id IS NOT NULL AND (fwd_id IS NOT NULL OR COALESCE(fwd_name,'')<>'') "
                                                  f"GROUP BY 1,2,3", ga):
                    b = fid if fid is not None else "name:" + fname
                    if fid is None or fid not in names or not names[fid][0]:
                        names[b] = (fname or "", names.get(b, ("", ""))[1])
                    if a != b:
                        E[(a, b, "forward")] += n
            if "reaction" in kinds:
                for a, b, n in c.execute(f"SELECT r.user_id, m.sender_id, COUNT(*) FROM reactions r JOIN messages m "
                                         f"ON m.group_id=r.group_id AND m.msg_id=r.msg_id WHERE r.{gw} AND m.sender_id IS NOT NULL "
                                         f"AND r.user_id<>m.sender_id GROUP BY 1,2", ga):
                    E[(a, b, "reaction")] += n
        edges = sorted(({"source": a, "target": b, "type": k, "weight": n} for (a, b, k), n in E.items()),
                       key=lambda e: -e["weight"])
        deg = defaultdict(int)
        for e in edges:
            deg[e["source"]] += e["weight"]
            deg[e["target"]] += e["weight"]
        nodes = [{"id": i, "name": names.get(i, ("", ""))[0], "username": names.get(i, ("", ""))[1],
                  "kind": "hidden" if isinstance(i, str) else "channel" if i < 0 else "person",
                  "messages": msgs.get(i, 0), "weight": w} for i, w in deg.items()]
        nodes.sort(key=lambda n: -n["weight"])
        return nodes, edges

    def net_args():
        try:
            gid = int(request.args.get("group_id", "0") or 0) or None
        except ValueError:
            gid = None
        kinds = {k for k in request.args.get("kinds", "reply,forward,reaction").split(",") if k in ("reply", "forward", "reaction")}
        return gid, kinds

    @app.get("/api/network")
    @api()
    def network(s):
        gid, kinds = net_args()
        nodes, edges = build_network(s["uid"], gid, kinds)
        counts = {k: sum(e["weight"] for e in edges if e["type"] == k) for k in ("reply", "forward", "reaction")}
        return jsonify(nodes=nodes[:1500], edges=edges[:3000], total_nodes=len(nodes), total_edges=len(edges), counts=counts)

    def peer_arg(name):
        v = request.args.get(name, "")
        if re.fullmatch(r"-?\d{1,20}", v):
            return int(v)
        return v[:200] if v.startswith("name:") else None

    @app.get("/api/interactions")
    @api()
    def interactions(s):
        """The messages behind a connection: which messages A replied to / forwarded / reacted to (optionally from B)."""
        gid, typ = opt_gid(), request.args.get("type", "")
        src, tgt = peer_arg("source"), peer_arg("target")
        if typ not in ("reply", "forward", "reaction") or src is None:
            raise ApiError(400, "err.invalid_input")
        where, args, join = [], [], ""
        if gid:
            where.append("m.group_id=?")
            args.append(gid)
        if typ == "reaction":
            where.append("EXISTS(SELECT 1 FROM reactions r WHERE r.group_id=m.group_id AND r.msg_id=m.msg_id AND r.user_id=?)")
            args.append(src)
            if tgt is not None:
                where.append("m.sender_id=?")
                args.append(tgt)
        elif typ == "reply":
            where += ["m.sender_id=?", "m.reply_to IS NOT NULL"]
            args.append(src)
            if tgt is not None:
                where.append("EXISTS(SELECT 1 FROM messages b WHERE b.group_id=m.group_id AND b.msg_id=m.reply_to AND b.sender_id=?)")
                args.append(tgt)
        else:
            where += ["m.sender_id=?", "(m.fwd_id IS NOT NULL OR COALESCE(m.fwd_name,'')<>'')"]
            args.append(src)
            if isinstance(tgt, int):
                where.append("m.fwd_id=?")
                args.append(tgt)
            elif tgt:
                where.append("m.fwd_id IS NULL AND m.fwd_name=?")
                args.append(tgt[5:])
        sql = MSG_SELECT + join + "WHERE " + " AND ".join(where)
        with store.user(s["uid"]) as c:
            groups = {g["id"]: g for g in c.execute("SELECT * FROM groups")}
            total = c.execute("SELECT COUNT(*) FROM (" + sql + ")", args).fetchone()[0]
            rows = c.execute(sql + " ORDER BY m.date DESC LIMIT 300", args).fetchall()
            emo = {}
            if typ == "reaction" and rows:
                for g_, mid, e in c.execute("SELECT group_id, msg_id, emoji FROM reactions WHERE user_id=?", (src,)):
                    emo.setdefault((g_, mid), []).append(e)
        out = []
        for r in rows:
            g = groups.get(r["gid"])
            o = msg_obj(r, link_base(g) if g else None)
            o["group"] = group_title(g) if g else ""
            if typ == "reaction":
                o["emoji"] = " ".join(emo.get((r["gid"], r["msg_id"]), []))
            out.append(o)
        return jsonify(rows=out, total=total)

    @app.get("/api/network/export")
    @api()
    def network_export(s):
        gid, kinds = net_args()
        nodes, edges = build_network(s["uid"], gid, kinds)
        fmt = request.args.get("format", "edges")
        label = lambda n: n["name"] or ("@" + n["username"] if n["username"] else str(n["id"]))
        if fmt == "nodes":
            return csv_response(i18n.tr(lang(), "csv.net_nodes").split("|"),
                                [[n["id"], label(n), n["username"], n["kind"], n["messages"], n["weight"]] for n in nodes], "network_nodes.csv")
        if fmt == "graphml":
            x = ['<?xml version="1.0" encoding="UTF-8"?>',
                 '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
                 '<key id="label" for="node" attr.name="label" attr.type="string"/>',
                 '<key id="username" for="node" attr.name="username" attr.type="string"/>',
                 '<key id="kind" for="node" attr.name="kind" attr.type="string"/>',
                 '<key id="messages" for="node" attr.name="messages" attr.type="int"/>',
                 '<key id="type" for="edge" attr.name="type" attr.type="string"/>',
                 '<key id="weight" for="edge" attr.name="weight" attr.type="double"/>',
                 '<graph id="G" edgedefault="directed">']
            for n in nodes:
                x.append(f'<node id="{xml_escape(str(n["id"]), {chr(34): "&quot;"})}"><data key="label">{xml_escape(label(n))}</data>'
                         f'<data key="username">{xml_escape(n["username"])}</data><data key="kind">{n["kind"]}</data>'
                         f'<data key="messages">{n["messages"]}</data></node>')
            for i, e in enumerate(edges):
                q = {chr(34): "&quot;"}
                x.append(f'<edge id="e{i}" source="{xml_escape(str(e["source"]), q)}" target="{xml_escape(str(e["target"]), q)}">'
                         f'<data key="type">{e["type"]}</data><data key="weight">{e["weight"]}</data></edge>')
            x += ["</graph>", "</graphml>"]
            return Response("\n".join(x), mimetype="application/xml",
                            headers={"Content-Disposition": 'attachment; filename="network.graphml"'})
        lab = {n["id"]: label(n) for n in nodes}
        return csv_response(i18n.tr(lang(), "csv.net_edges").split("|"),
                            [[e["source"], lab.get(e["source"], ""), e["target"], lab.get(e["target"], ""),
                              i18n.tr(lang(), "net." + e["type"]), e["weight"]] for e in edges], "network_edges.csv")

    @app.post("/api/messages/delete")
    @api()
    def messages_delete(s):
        gid = body().get("group_id")
        if not isinstance(gid, int):
            raise ApiError(400, "err.pick_group")
        if not jobs.reset(s["uid"], "messages", f"messages:{gid}"):
            raise ApiError(409, "err.fetch_stopping")
        with store.user(s["uid"]) as c:
            n = c.execute("DELETE FROM messages WHERE group_id=?", (gid,)).rowcount
            c.execute("DELETE FROM changes WHERE group_id=? AND msg_id IS NOT NULL", (gid,))
            c.execute("DELETE FROM reactions WHERE group_id=?", (gid,))
            c.execute("DELETE FROM media WHERE group_id=?", (gid,))
        drop_media(s["uid"], gid)
        return jsonify(deleted=n)

    @app.post("/api/jobs/messages")
    @api()
    def job_messages(s):
        d = body()
        gid, limit = d.get("group_id"), d.get("limit", 5000)
        if not isinstance(gid, int):
            raise ApiError(400, "err.pick_group")
        limit = limit if isinstance(limit, int) and 0 <= limit <= 5_000_000 else 5000
        days = d.get("days", 0)
        days = days if isinstance(days, int) and 0 <= days <= 3650 else 0
        media = media_opts(d)
        reactions = d.get("reactions") is True
        only_new = d.get("only_new") is True
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
            title = group_title(get_group(c, gid))
        uid = s["uid"]

        async def fn(j):
            await tg.fetch_messages(creds, store, uid, gid, limit, lambda *m: jobs.log(j, m),
                                    lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set, days=days,
                                    media=media, reactions=reactions, only_new=only_new)
        jid = jobs.run(uid, "messages", fn, ("job.l_refresh" if only_new else "job.l_messages", title), f"messages:{gid}")
        if not jid:
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True, job_id=jid)

    def media_opts(d):
        m = d.get("media") if isinstance(d.get("media"), dict) else {}
        max_mb = m.get("max_mb", 20)
        return {"kinds": [k for k in m.get("kinds", []) if k in tg.MEDIA_KINDS] if isinstance(m.get("kinds"), list) else [],
                "max_mb": max_mb if isinstance(max_mb, int) and 1 <= max_mb <= 2000 else 20,
                "small_photos": m.get("small_photos", True) is not False, "video_thumbs": m.get("video_thumbs") is True}

    def start_deep(uid, creds, gid, pause=2.0, title=None):
        """Start the slow member search for one group as its own task. Returns the task id, or None if it is
        already running for this group or no task slot is free."""
        if title is None:
            with store.user(uid) as c:
                title = group_title(get_group(c, gid))

        async def fn(j):
            await tg.deep_members(creds, store, uid, gid, lambda *m: jobs.log(j, m), lambda a, b: jobs.progress(j, a, b),
                                  j["cancel"].is_set, pause=pause)
        return jobs.run(uid, "deep", fn, ("job.l_deep", title), f"deep:{gid}")

    @app.post("/api/jobs/deep_members")
    @api()
    def job_deep_members(s):
        """Keep searching for members in the background (slowly), for groups that show only part of their members."""
        d = body()
        gid = d.get("group_id")
        if not isinstance(gid, int):
            raise ApiError(400, "err.pick_group")
        pause = d.get("pause", 2)
        pause = pause if isinstance(pause, (int, float)) and 0.5 <= pause <= 30 else 2
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
            g = get_group(c, gid)
            title = group_title(g)
            if d.get("restart") is True:
                c.execute("UPDATE groups SET deep_state=NULL WHERE id=?", (gid,))
        uid = s["uid"]

        jid = start_deep(uid, creds, gid, float(pause), title)
        if not jid:
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True, job_id=jid)

    @app.post("/api/jobs/private_read")
    @api()
    def job_private_read(s):
        """Read several private groups in one go: members and/or messages, as ticked."""
        d = body()
        ids = [i for i in d.get("ids", []) if isinstance(i, int)][:50]
        want_msgs, want_members = d.get("messages") is not False, d.get("members") is True
        if not ids:
            raise ApiError(400, "err.pick_group")
        if not (want_msgs or want_members):
            raise ApiError(400, "err.pick_what")
        limit = d.get("limit", 5000)
        limit = limit if isinstance(limit, int) and 0 <= limit <= 5_000_000 else 5000
        days = d.get("days", 0)
        days = days if isinstance(days, int) and 0 <= days <= 3650 else 0
        media, reactions = media_opts(d), d.get("reactions") is True
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
            names = {i: group_title(get_group(c, i)) for i in ids}
        uid = s["uid"]

        async def fn(j):
            for n, gid in enumerate(ids, 1):
                if j["cancel"].is_set():
                    break
                jobs.log(j, ("log.private_group", n, len(ids), names[gid]))
                if want_members:
                    await tg.update_groups(creds, store, uid, [gid], lambda *m: jobs.log(j, m), lambda a, b: None, j["cancel"].is_set)
                if want_msgs and not j["cancel"].is_set():
                    await tg.fetch_messages(creds, store, uid, gid, limit, lambda *m: jobs.log(j, m),
                                            lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set, days=days,
                                            media=media, reactions=reactions)
        label = ("job.l_private", names[ids[0]]) if len(ids) == 1 else ("job.l_private_n", len(ids))
        jid = jobs.run(uid, "private_read", fn, label, "private_read:" + ",".join(map(str, sorted(ids))))
        if not jid:
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True, job_id=jid)

    # ---- private groups: the account must already be a member; the tool only reads ----
    STORAGE_WARN, STORAGE_HIGH = 500 * 1024 ** 2, 2 * 1024 ** 3

    def tg_once(s, fn, timeout=90):
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        try:
            return asyncio.run(asyncio.wait_for(fn(creds), timeout))
        except asyncio.TimeoutError:
            raise ApiError(400, "err.tg_timeout")

    @app.post("/api/private/preview")
    @api()
    def private_preview(s):
        link = s_str(body(), "link", 300)
        return jsonify(tg_once(s, lambda creds: tg.invite_preview(creds, link)))

    @app.post("/api/messages/recheck")
    @api()
    def message_recheck(s):
        d = body()
        gid, mid = d.get("group_id"), d.get("msg_id")
        if not isinstance(gid, int) or not isinstance(mid, int):
            raise ApiError(400, "err.invalid_input")
        r = tg_once(s, lambda creds: tg.recheck_message(creds, store, s["uid"], gid, mid), timeout=60)
        r["checked_at"] = time.strftime("%Y-%m-%d %H:%M:%S %z")
        return jsonify(r)

    @app.post("/api/private/join")
    @api()
    def private_join(s):
        d = body()
        if d.get("confirm") is not True:
            raise ApiError(400, "err.confirm_required")
        link = s_str(d, "link", 300)
        return jsonify(result=tg_once(s, lambda creds: tg.join_invite(creds, link)))

    @app.get("/api/private/dialogs")
    @api()
    def private_dialogs(s):
        rows = tg_once(s, tg.list_private_dialogs, 120)
        with store.user(s["uid"]) as c:
            have = {r[0] for r in c.execute("SELECT telegram_link FROM groups")}
        for r in rows:
            r["added"] = r["key"] in have
        return jsonify(groups=rows)

    @app.post("/api/private/add")
    @api()
    def private_add(s):
        added = 0
        with store.user(s["uid"]) as c:
            for it in body().get("groups", [])[:500]:
                key = it.get("key") if isinstance(it, dict) else None
                if not isinstance(key, str) or not re.fullmatch(r"private:[cg]:\d{1,20}", key):
                    continue
                title = it.get("title") if isinstance(it.get("title"), str) else ""
                added += c.execute("INSERT OR IGNORE INTO groups(telegram_link,title,status_message) VALUES(?,?,?)",
                                   (key, title.strip()[:200], "st.pending")).rowcount
        return jsonify(added=added)

    @app.get("/api/private/groups")
    @api()
    def private_groups(s):
        with store.user(s["uid"]) as c:
            rows = [dict(r) for r in c.execute(
                "SELECT g.id, g.title, g.members_count, g.visible_members_count, g.last_updated, g.status_message, g.deep_state IS NOT NULL AS deep_started, "
                "(SELECT COUNT(*) FROM messages m WHERE m.group_id=g.id) AS stored, "
                "(SELECT COALESCE(SUM(LENGTH(text)+80),0) FROM messages m WHERE m.group_id=g.id) AS bytes, "
                "(SELECT MIN(date) FROM messages m WHERE m.group_id=g.id) AS first_msg, "
                "(SELECT MAX(date) FROM messages m WHERE m.group_id=g.id) AS last_msg "
                "FROM groups g WHERE g.telegram_link LIKE 'private:%' ORDER BY COALESCE(g.title, g.telegram_link)")]
        for r in rows:
            r["status_message"] = i18n.decode(lang(), r["status_message"])
        return jsonify(groups=rows)

    def storage_info(uid):
        db = store.user_dir(uid) / "user.db"
        db_size = db.stat().st_size if db.exists() else 0
        with store.user(uid) as c:
            msgs = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            mem = c.execute("SELECT COUNT(*) FROM members").fetchone()[0]
            files, media = c.execute("SELECT COUNT(*), COALESCE(SUM(bytes),0) FROM media").fetchone()
        size = db_size + media
        level = "high" if size >= STORAGE_HIGH else "warn" if size >= STORAGE_WARN else "ok"
        return {"bytes": size, "db_bytes": db_size, "media_bytes": media, "media_files": files, "messages": msgs,
                "members": mem, "level": level, "warn_at": STORAGE_WARN, "high_at": STORAGE_HIGH}

    @app.get("/api/private/storage")
    @api()
    def private_storage(s):
        return jsonify(storage_info(s["uid"]))

    @app.post("/api/private/compact")
    @api()
    def private_compact(s):
        if jobs.running(s["uid"]):
            raise ApiError(409, "err.job_running")
        before = storage_info(s["uid"])["bytes"]
        with store.user(s["uid"]) as c:
            old = c.execute("SELECT group_id, msg_id, text FROM messages WHERE typeof(text)='text' AND length(text)>=120").fetchall()
            c.executemany("UPDATE messages SET text=? WHERE group_id=? AND msg_id=?", [(pack(r[2]), r[0], r[1]) for r in old])
            c.commit()
            c.execute("VACUUM")
        info = storage_info(s["uid"])
        return jsonify(dict(info, freed=max(0, before - info["bytes"])))

    @app.get("/api/users")
    @api()
    def users_list(s):
        q = request.args.get("q", "").strip().casefold()[:100]
        found = {}
        with store.user(s["uid"]) as c:
            for tid, un, fn, ln, ng in c.execute("SELECT telegram_user_id, MAX(username), MAX(first_name), MAX(last_name), COUNT(DISTINCT group_id) FROM members GROUP BY telegram_user_id"):
                found[tid] = {"telegram_id": tid, "username": un or "", "name": " ".join(x for x in (fn, ln) if x), "groups": ng, "messages": 0}
            for tid, nm, un, n in c.execute("SELECT sender_id, MAX(sender_name), MAX(sender_username), COUNT(*) FROM messages WHERE sender_id IS NOT NULL GROUP BY sender_id"):
                d = found.setdefault(tid, {"telegram_id": tid, "username": un or "", "name": nm or "", "groups": 0, "messages": 0})
                d["messages"] = n
                d["username"] = d["username"] or un or ""
                d["name"] = d["name"] or nm or ""
            for tid, un, nm, n in c.execute("SELECT r.user_id, MAX(p.username), MAX(p.name), COUNT(*) FROM reactions r "
                                            "LEFT JOIN people p ON p.telegram_user_id=r.user_id WHERE r.user_id > 0 GROUP BY r.user_id"):
                d = found.setdefault(tid, {"telegram_id": tid, "username": un or "", "name": nm or "", "groups": 0, "messages": 0})
                d["reactions"] = n
            for tid, data in c.execute("SELECT p.telegram_user_id, f.data FROM phone_checks p JOIN profiles f "
                                       "ON f.telegram_user_id=p.telegram_user_id WHERE p.found=1"):
                if tid in found:
                    continue
                try:
                    pr = json.loads(data)
                except ValueError:
                    pr = {}
                found[tid] = {"telegram_id": tid, "username": pr.get("username", ""), "name": pr.get("name", ""), "groups": 0, "messages": 0}
            have = {r[0] for r in c.execute("SELECT telegram_user_id FROM profiles")}
        rows = [d for d in found.values() if not q or q in f"{d['name']} {d['username']} {d['telegram_id']}".casefold()]
        rows.sort(key=lambda d: (-d["messages"], -d["groups"], d["name"].casefold()))
        for d in rows:
            d["has_profile"] = d["telegram_id"] in have
        return jsonify(rows=rows[:200], total=len(rows))

    @app.get("/api/users/detail")
    @api()
    def users_detail(s):
        try:
            tid = int(request.args.get("telegram_id", ""))
        except ValueError:
            raise ApiError(400, "err.pick_person")
        with store.user(s["uid"]) as c:
            groups = [dict(r) for r in c.execute(
                "SELECT g.id, COALESCE(g.title, g.telegram_link) AS title, "
                "(SELECT COUNT(*) FROM messages m WHERE m.group_id=g.id AND m.sender_id=?) AS messages, "
                "EXISTS(SELECT 1 FROM members x WHERE x.group_id=g.id AND x.telegram_user_id=?) AS is_member "
                "FROM groups g WHERE g.id IN (SELECT group_id FROM members WHERE telegram_user_id=? UNION SELECT group_id FROM messages WHERE sender_id=?) "
                "ORDER BY title", (tid, tid, tid, tid))]
            r = c.execute("SELECT data, fetched_at FROM profiles WHERE telegram_user_id=?", (tid,)).fetchone()
            has_photo = c.execute("SELECT 1 FROM profile_photos WHERE telegram_user_id=?", (tid,)).fetchone() is not None
            recent = [[(x[0] or "")[:16].replace("T", " "), x[1], x[2] or ""] for x in c.execute(
                "SELECT m.date, COALESCE(g.title, g.telegram_link), tx(m.text) FROM messages m JOIN groups g ON g.id=m.group_id "
                "WHERE m.sender_id=? ORDER BY m.date DESC LIMIT 30", (tid,))]
            tot = c.execute("SELECT COUNT(*), MIN(date), MAX(date) FROM messages WHERE sender_id=?", (tid,)).fetchone()
        prof = None
        if r:
            try:
                prof = json.loads(r[0])
                prof["status"] = i18n.decode(lang(), prof.get("status"))
                prof["fetched_at"] = (r[1] or "")[:16].replace("T", " ")
            except ValueError:
                prof = None
        return jsonify(groups=groups, profile=prof, has_photo=has_photo, recent=recent,
                       msg_total=tot[0], msg_first=(tot[1] or "")[:16].replace("T", " "), msg_last=(tot[2] or "")[:16].replace("T", " "))

    @app.get("/api/users/photo")
    @api()
    def users_photo(s):
        try:
            tid = int(request.args.get("telegram_id", ""))
        except ValueError:
            raise ApiError(400, "err.invalid_person")
        with store.user(s["uid"]) as c:
            r = c.execute("SELECT photo FROM profile_photos WHERE telegram_user_id=?", (tid,)).fetchone()
        if not r:
            raise ApiError(404, "err.no_photo")
        return Response(bytes(r[0]), mimetype="image/jpeg")

    @app.post("/api/jobs/profile")
    @api()
    def job_profile(s):
        tid = body().get("telegram_id")
        if not isinstance(tid, int):
            raise ApiError(400, "err.pick_person")
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        uid = s["uid"]

        async def fn(j):
            await tg.fetch_profile(creds, store, uid, tid, lambda *m: jobs.log(j, m),
                                   lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set)
        jid = jobs.run(uid, "profile", fn, ("job.l_profile", tid), f"profile:{tid}")
        if not jid:
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True, job_id=jid)

    @app.post("/api/jobs/phones")
    @api()
    def job_phones(s):
        raw = body().get("phones", "")
        phones, bad = tg.parse_phones(raw[:20000] if isinstance(raw, str) else "")
        if not phones:
            raise ApiError(400, "err.phones_none")
        if len(phones) > tg.PHONE_CAP:
            raise ApiError(400, "err.phones_many", tg.PHONE_CAP)
        left = tg.budget_left(store, s["uid"], "import")
        if len(phones) > left:
            raise ApiError(400, "err.phones_budget", max(left, 0), tg.DAY_BUDGET["import"])
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        uid = s["uid"]

        async def fn(j):
            await tg.check_phones(creds, store, uid, phones, lambda *m: jobs.log(j, m),
                                  lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set)
        jid = jobs.run(uid, "phones", fn, ("job.l_phones", len(phones)), "phones:" + sha256(",".join(phones).encode()).hexdigest()[:12])
        if not jid:
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True, job_id=jid, count=len(phones), invalid=bad)

    def phone_rows(uid):
        out = []
        with store.user(uid) as c:
            for r in c.execute("SELECT p.phone, p.telegram_user_id, p.found, p.checked_at, f.data, "
                               "EXISTS(SELECT 1 FROM profile_photos x WHERE x.telegram_user_id=p.telegram_user_id) "
                               "FROM phone_checks p LEFT JOIN profiles f ON f.telegram_user_id=p.telegram_user_id "
                               "ORDER BY p.checked_at DESC, p.phone"):
                d = {"phone": r[0], "telegram_id": r[1], "found": bool(r[2]), "checked_at": (r[3] or "")[:16].replace("T", " "),
                     "has_photo": bool(r[5]), "name": "", "username": "", "status": "", "about": "", "birthday": "", "common_chats": None}
                if r[4]:
                    try:
                        pr = json.loads(r[4])
                        d.update(name=pr.get("name", ""), username=pr.get("username", ""), about=pr.get("about", ""),
                                 status=i18n.decode(lang(), pr.get("status")), birthday=pr.get("birthday", ""),
                                 common_chats=pr.get("common_chats"),
                                 flags=[k for k in ("premium", "verified", "bot", "scam", "fake", "deleted") if pr.get(k)])
                    except ValueError:
                        pass
                out.append(d)
        return out

    @app.get("/api/phones")
    @api()
    def phones_list(s):
        return jsonify(rows=phone_rows(s["uid"]))

    @app.post("/api/phones/delete")
    @api()
    def phones_delete(s):
        phone = s_str(body(), "phone", 40)
        with store.user(s["uid"]) as c:
            n = (c.execute("DELETE FROM phone_checks WHERE phone=?", (phone,)) if phone
                 else c.execute("DELETE FROM phone_checks")).rowcount
            purge_orphans(c)
        return jsonify(ok=True, deleted=n)

    @app.get("/api/phones/export.csv")
    @api()
    def phones_export(s):
        L = lang()
        rows = [[r["phone"], i18n.tr(L, "csv.yes") if r["found"] else i18n.tr(L, "csv.no"), r["name"],
                 "@" + r["username"] if r["username"] else "", r["status"], r["telegram_id"] or "", r["about"],
                 r["birthday"], r["common_chats"] if r["common_chats"] is not None else "", r["checked_at"]] for r in phone_rows(s["uid"])]
        return csv_response(i18n.tr(L, "csv.phones").split("|"), rows, "phone-check.csv")

    @app.post("/api/jobs/update")
    @api()
    def job_update(s):
        d = body()
        ids = [i for i in d.get("ids", []) if isinstance(i, int)]
        deep = d.get("deep") is True
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        uid = s["uid"]

        async def fn(j):
            await tg.update_groups(creds, store, uid, ids, lambda *m: jobs.log(j, m),
                                   lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set)
            if not deep:
                return
            # Then keep looking for the members Telegram does not show, group by group, in the background.
            with store.user(uid) as c:
                todo = [r[0] for r in c.execute("SELECT id FROM groups WHERE members_count>visible_members_count "
                                                "AND COALESCE(is_channel,0)=0" + (f" AND id IN ({','.join('?' * len(ids))})" if ids else ""), ids)]
            # Each group gets its own task (visible and cancellable on its own under Tasks), so they run side by side.
            # Groups for which no task slot is free are searched here, one after the other.
            later = []
            for gid in todo:
                if not start_deep(uid, creds, gid):
                    later.append(gid)
            for gid in later:
                if j["cancel"].is_set():
                    break
                try:
                    await tg.deep_members(creds, store, uid, gid, lambda *m: jobs.log(j, m),
                                          lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set)
                except Exception as e:
                    jobs.log(j, ("log.group_error", str(gid), type(e).__name__))
        key = "update:" + (",".join(map(str, sorted(ids))) if ids else "all")
        jid = jobs.run(uid, "update", fn, ("job.l_update", len(ids)) if ids else ("job.l_update_all",), key[:200])
        if not jid:
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True, job_id=jid)

    @app.post("/api/jobs/discover")
    @api()
    def job_discover(s):
        kws = [k.strip() for k in s_str(body(), "keywords", 500).split(",") if k.strip()]
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        extra = [k.strip() for k in load_mail(s).get("extra_targets", "").split(",") if k.strip()]
        uid = s["uid"]

        async def fn(j):
            log = lambda *m: jobs.log(j, m)
            if kws:
                rows = await tg.discover(creds, kws, log, lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set,
                                         include_dialogs=True, extra_targets=extra, keep_old=True)
                tg.save_discoveries(store, uid, rows)
                with store.user(uid) as c:
                    n = sum(1 for r in new_discoveries(c) if not r["old"])
                fresh = sum(1 for r in rows if not r.get("old"))
                if fresh > n:
                    jobs.log(j, ("log.discover_done_known", n, fresh - n))
                else:
                    jobs.log(j, ("log.discover_done", n))
            # links shared in your own groups: the way new groups of other people show up
            # names are looked up for all new links (newest first), so a word in the group name also matches
            with store.user(uid) as c:
                allrows = shared.collect(c, shared.link_base, shared.group_title)
            if allrows:
                await shared.refresh_names(store, uid, creds, allrows, log, j["cancel"].is_set)
            with store.user(uid) as c:
                srows = shared.collect(c, shared.link_base, shared.group_title, kws)
            jobs.log(j, ("log.shared_found", len(srows)))
        jid = jobs.run(uid, "discover", fn, ("job.l_discover", ", ".join(kws)[:60] or "-"), "discover")
        if not jid:
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True, job_id=jid)

    @app.get("/api/jobs/status")
    @api()
    def job_status(s):
        jid = request.args.get("id", "")
        kinds = [k for k in request.args.get("kind", "").split(",") if k]
        return jsonify(jobs.status(s["uid"], lang(), int(jid) if jid.isdigit() else None, kinds, request.args.get("key") or None))

    @app.get("/api/jobs/list")
    @api()
    def job_list(s):
        return jsonify(jobs=jobs.list(s["uid"], lang()))

    @app.post("/api/jobs/cancel")
    @api()
    def job_cancel(s):
        jid = body().get("id")
        jobs.cancel(s["uid"], jid if isinstance(jid, int) else None)
        return jsonify(ok=True)

    @app.post("/api/jobs/forget")
    @api()
    def job_forget(s):
        jobs.forget(s["uid"])
        return jsonify(ok=True)

    # ---- changes per group: title, description, member count, who joined or left ----
    CHANGE_KINDS = ("title", "username", "about", "count", "joined", "left", "photo", "pinned", "created")

    def change_rows(uid, gid, kind):
        where, args = [], []
        if gid:
            where.append("ch.group_id=?")
            args.append(gid)
        if kind in CHANGE_KINDS:
            where.append("ch.kind=?")
            args.append(kind)
        with store.user(uid) as c:
            groups = {g["id"]: g for g in c.execute("SELECT * FROM groups")}
            rows = c.execute("SELECT ch.* FROM changes ch" + (" WHERE " + " AND ".join(where) if where else "") +
                             " ORDER BY ch.at DESC LIMIT 5000", args).fetchall()
        out = []
        for r in rows:
            g = groups.get(r["group_id"])
            base = link_base(g) if g else None
            out.append({"group_id": r["group_id"], "group": group_title(g) if g else "", "at": (r["at"] or "")[:16].replace("T", " "),
                        "kind": r["kind"], "detail": r["detail"] or "", "who_id": r["who_id"], "who": r["who"] or "",
                        "msg_id": r["msg_id"], "link": base + str(r["msg_id"]) if base and r["msg_id"] else None,
                        "source": "msg" if r["msg_id"] else "scan"})
        return out

    def opt_gid():
        g = request.args.get("group_id", "")
        return int(g) if g.isdigit() else None

    @app.get("/api/changes")
    @api()
    def changes_list(s):
        rows = change_rows(s["uid"], opt_gid(), request.args.get("kind", ""))
        counts = defaultdict(int)
        for r in rows:
            counts[r["kind"]] += 1
        return jsonify(rows=rows[:1000], total=len(rows), counts=counts)

    @app.get("/api/changes/export.csv")
    @api()
    def changes_export(s):
        rows = change_rows(s["uid"], opt_gid(), request.args.get("kind", ""))
        return csv_response(i18n.tr(lang(), "csv.changes").split("|"),
                            [[r["at"], r["group"], i18n.tr(lang(), "chg." + r["kind"]), r["detail"], r["who_id"] or "", r["who"], r["link"] or ""]
                             for r in rows], "changes.csv")

    # ---- storage: what takes space, per group and per kind; delete what you no longer need ----
    STORE_KINDS = {"photo": ("photo",), "video": ("video", "videonote", "gif"), "audio": ("voice", "audio"),
                   "document": ("document", "sticker")}

    def kind_of(media_kind):
        return next((k for k, v in STORE_KINDS.items() if media_kind in v), "document")

    @app.get("/api/storage/overview")
    @api()
    def storage_overview(s):
        uid = s["uid"]
        with store.user(uid) as c:
            groups = {g["id"]: {"id": g["id"], "title": group_title(g), "private": (g["telegram_link"] or "").startswith("private:"),
                                "messages": 0, "text_bytes": 0, "members": 0, "reactions": 0, "changes": 0,
                                "media": {k: {"files": 0, "bytes": 0} for k in STORE_KINDS}} for g in c.execute("SELECT * FROM groups")}
            for gid, n, b in c.execute("SELECT group_id, COUNT(*), COALESCE(SUM(LENGTH(text)),0) + COUNT(*)*80 FROM messages GROUP BY group_id"):
                if gid in groups:
                    groups[gid].update(messages=n, text_bytes=b)
            for col, sql in (("members", "SELECT group_id, COUNT(*) FROM members GROUP BY group_id"),
                             ("reactions", "SELECT group_id, COUNT(*) FROM reactions GROUP BY group_id"),
                             ("changes", "SELECT group_id, COUNT(*) FROM changes GROUP BY group_id")):
                for gid, n in c.execute(sql):
                    if gid in groups:
                        groups[gid][col] = n
            for gid, kind, n, b in c.execute("SELECT group_id, kind, COUNT(*), COALESCE(SUM(bytes),0) FROM media GROUP BY group_id, kind"):
                if gid in groups:
                    m = groups[gid]["media"][kind_of(kind)]
                    m["files"] += n
                    m["bytes"] += b
            profiles = c.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(photo)),0) FROM profile_photos").fetchone()
        rows = list(groups.values())
        for g in rows:
            g["media_bytes"] = sum(m["bytes"] for m in g["media"].values())
            g["total"] = g["text_bytes"] + g["media_bytes"]
        rows.sort(key=lambda g: -g["total"])
        info = storage_info(uid)
        info.update(groups=rows, profile_photos=profiles[0], profile_bytes=profiles[1],
                    kinds={k: {"files": sum(g["media"][k]["files"] for g in rows), "bytes": sum(g["media"][k]["bytes"] for g in rows)} for k in STORE_KINDS})
        return jsonify(info)

    @app.post("/api/storage/delete")
    @api()
    def storage_delete(s):
        d, uid = body(), s["uid"]
        ids = [i for i in d.get("group_ids", []) if isinstance(i, int)]
        what = [w for w in d.get("what", []) if w in (*STORE_KINDS, "messages", "members", "reactions", "changes", "profiles")]
        if not what or (not ids and what != ["profiles"]):
            raise ApiError(400, "err.pick_what")
        busy = {j["key"] for j in jobs.running(uid)}
        if any(f"messages:{i}" in busy for i in ids) or {"private_read", "update"} & busy:
            raise ApiError(409, "err.job_running")
        files = freed = 0
        with store.user(uid) as c:
            for gid in ids:
                kinds = [k for w in what if w in STORE_KINDS for k in STORE_KINDS[w]]
                if "messages" in what:
                    kinds = [k for v in STORE_KINDS.values() for k in v]
                if kinds:
                    q = f"SELECT msg_id, path, bytes FROM media WHERE group_id=? AND kind IN ({','.join('?' * len(kinds))})"
                    rows = c.execute(q, [gid, *kinds]).fetchall()
                    mdir = store.media_dir(uid, gid)
                    for r in rows:
                        f = mdir / Path(r["path"] or "").name
                        if r["path"] and f.is_file():
                            shred_file(f)
                        files += 1
                        freed += r["bytes"] or 0
                    c.executemany("DELETE FROM media WHERE group_id=? AND msg_id=?", [(gid, r["msg_id"]) for r in rows])
                if "messages" in what:
                    c.execute("DELETE FROM messages WHERE group_id=?", (gid,))
                    c.execute("DELETE FROM reactions WHERE group_id=?", (gid,))
                    drop_media(uid, gid)
                if "reactions" in what:
                    c.execute("DELETE FROM reactions WHERE group_id=?", (gid,))
                if "members" in what:
                    c.execute("DELETE FROM members WHERE group_id=?", (gid,))
                    c.execute("UPDATE groups SET visible_members_count=0, members_visible=0 WHERE id=?", (gid,))
                if "changes" in what:
                    c.execute("DELETE FROM changes WHERE group_id=?", (gid,))
            if "profiles" in what:
                c.execute("DELETE FROM profile_photos")
                c.execute("DELETE FROM profiles")
        before = storage_info(uid)["bytes"]
        with store.user(uid) as c:
            c.commit()
            c.execute("VACUUM")
        info = storage_info(uid)
        return jsonify(dict(info, files=files, freed=max(0, before - info["bytes"]) + freed))

    # ---- patterns in message texts: e-mail, phone, crypto wallets, invite links, links ----
    PATTERNS = {
        "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}"),
        "phone": re.compile(r"(?<![\w+])(?:\+\d{1,3}[\s.-]?(?:\(0\))?\s?\d(?:[\s.-]?\d){6,12}|0[1-9](?:[\s.-]?\d){8})(?!\w)"),
        "crypto": re.compile(r"\b(?:bc1[ac-hj-np-z02-9]{25,59}|[13][a-km-zA-HJ-NP-Z1-9]{25,34}|0x[a-fA-F0-9]{40}|"
                             r"T[1-9A-HJ-NP-Za-km-z]{33}|[48][0-9AB][1-9A-HJ-NP-Za-km-z]{93}|ltc1[ac-hj-np-z02-9]{25,59}|"
                             r"[LM][a-km-zA-HJ-NP-Z1-9]{26,33}|D[5-9A-HJ-NP-U][1-9A-HJ-NP-Za-km-z]{32})\b"),
        "invite": re.compile(r"(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(?:\+|joinchat/)[A-Za-z0-9_-]{10,64}"),
        "tglink": re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/(?!\+|joinchat/|c/)[A-Za-z][A-Za-z0-9_]{3,31}\b"),
        "url": re.compile(r"https?://(?!(?:t\.me|telegram\.me)/)[^\s<>\"')\]]{4,300}"),
    }

    def coin(v):
        if v.startswith(("bc1", "1", "3")):
            return "BTC"
        if v.startswith("0x"):
            return "ETH/EVM"
        if v.startswith("T"):
            return "TRON"
        if v.startswith(("ltc1", "L", "M")):
            return "LTC"
        if v.startswith("D"):
            return "DOGE"
        return "XMR"

    def find_patterns(uid, gid, types_):
        found = {}
        with store.user(uid) as c:
            groups = {g["id"]: g for g in c.execute("SELECT * FROM groups")}
            q = "SELECT group_id, msg_id, date, sender_id, sender_name, sender_username, tx(text) FROM messages"
            for g, mid, date, sid, nm, un, text in c.execute(q + (" WHERE group_id=?" if gid else ""), (gid,) if gid else ()):
                if not text:
                    continue
                for t_ in types_:
                    for m in PATTERNS[t_].finditer(text):
                        v = m.group(0).rstrip(".,;:!?")
                        if t_ == "crypto" and v[0] in "13LMD" and not (re.search(r"\d", v) and re.search(r"[A-Za-z]", v)):
                            continue
                        key = (t_, v.lower() if t_ in ("email", "invite", "tglink") else re.sub(r"[\s.()-]", "", v) if t_ == "phone" else v)
                        f = found.get(key)
                        if not f:
                            g_ = groups.get(g)
                            base = link_base(g_) if g_ else None
                            f = found[key] = {"type": t_, "value": v, "coin": coin(v) if t_ == "crypto" else "", "count": 0,
                                              "groups": set(), "senders": set(), "first": date, "last": date,
                                              "example": {"group_id": g, "group": group_title(g_) if g_ else "", "msg_id": mid,
                                                          "link": base + str(mid) if base else None, "sender": nm or (("@" + un) if un else str(sid or "")),
                                                          "text": text[:300]}}
                        f["count"] += 1
                        f["groups"].add(g)
                        if sid:
                            f["senders"].add(sid)
                        f["first"], f["last"] = min(f["first"] or date, date or ""), max(f["last"] or "", date or "")
        rows = sorted(found.values(), key=lambda f: (-f["count"], f["value"]))
        for f in rows:
            f["groups"], f["senders"] = len(f["groups"]), len(f["senders"])
            f["first"], f["last"] = (f["first"] or "")[:16].replace("T", " "), (f["last"] or "")[:16].replace("T", " ")
        return rows

    def pattern_types():
        t_ = [x for x in request.args.get("types", "").split(",") if x in PATTERNS]
        return t_ or list(PATTERNS)

    @app.get("/api/patterns")
    @api()
    def patterns(s):
        rows = find_patterns(s["uid"], opt_gid(), pattern_types())
        counts = defaultdict(int)
        for r in rows:
            counts[r["type"]] += 1
        return jsonify(rows=rows[:2000], total=len(rows), counts=counts)

    @app.get("/api/patterns/export.csv")
    @api()
    def patterns_export(s):
        rows = find_patterns(s["uid"], opt_gid(), pattern_types())
        return csv_response(i18n.tr(lang(), "csv.patterns").split("|"),
                            [[i18n.tr(lang(), "pat." + r["type"]), r["value"], r["coin"], r["count"], r["groups"], r["senders"], r["first"], r["last"],
                              r["example"]["group"], r["example"]["link"] or "", r["example"]["sender"]] for r in rows], "patterns.csv")

    # ---- one message as evidence ----
    def evidence(uid, gid, mid):
        with store.user(uid) as c:
            g = get_group(c, gid)
            r = c.execute(MSG_SELECT + "WHERE m.group_id=? AND m.msg_id=?", (gid, mid)).fetchone()
            if not r:
                raise ApiError(404, "err.no_message")
            md = c.execute("SELECT path, bytes, kind FROM media WHERE group_id=? AND msg_id=?", (gid, mid)).fetchone()
            rid = peer_arg("reactor")
            react = None
            if isinstance(rid, int):
                em = [x[0] for x in c.execute("SELECT emoji FROM reactions WHERE group_id=? AND msg_id=? AND user_id=?", (gid, mid, rid))]
                if em:
                    p_ = c.execute("SELECT name, username FROM people WHERE telegram_user_id=?", (rid,)).fetchone()
                    react = {"user_id": rid, "name": (p_["name"] if p_ else "") or "", "username": (p_["username"] if p_ else "") or "", "emoji": " ".join(em)}
        base = link_base(g)
        o = msg_obj(r, base)
        priv = (g["telegram_link"] or "").startswith("private:")
        chan = g["tg_id"] if g["is_channel"] and g["tg_id"] else None
        o.update(reaction=react)
        o.update(group=group_title(g), group_link=None if priv else g["telegram_link"], group_tg_id=g["tg_id"],
                 private=priv, date_full=r["date"] or "", app_link=f"tg://privatepost?channel={chan}&post={mid}" if chan else None,
                 file_bytes=md["bytes"] if md else 0)
        f = store.media_dir(uid, gid) / Path(md["path"]).name if md and md["path"] else None
        fields = [str(o.get(k) or "") for k in ("group", "group_tg_id", "id", "date_full", "sender_id", "name", "username", "text", "link")]
        if react:
            fields += [str(react["user_id"]), react["emoji"]]
        h = sha256()
        h.update("\n".join(fields).encode("utf-8"))
        if f and f.is_file():
            h.update(f.read_bytes())
        o["sha256"] = h.hexdigest()
        return o, f

    @app.get("/api/messages/one")
    @api()
    def message_one(s):
        try:
            gid, mid = int(request.args.get("group_id", "")), int(request.args.get("msg_id", ""))
        except ValueError:
            raise ApiError(400, "err.invalid_input")
        o, _ = evidence(s["uid"], gid, mid)
        return jsonify(o)

    @app.get("/api/messages/evidence.html")
    @api()
    def message_evidence(s):
        try:
            gid, mid = int(request.args.get("group_id", "")), int(request.args.get("msg_id", ""))
        except ValueError:
            raise ApiError(400, "err.invalid_input")
        o, f = evidence(s["uid"], gid, mid)
        T = lambda k, *a: i18n.tr(lang(), k, *a)
        e = lambda v: html_escape(str(v if v is not None else ""), quote=True)
        rows = [(T("ev.group"), o["group"]), (T("ev.group_id"), o["group_tg_id"] or ""), (T("ev.msg_id"), o["id"]),
                (T("ev.date"), o["date_full"]), (T("ev.sender"), o["name"]), (T("ev.username"), ("@" + o["username"]) if o["username"] else ""),
                (T("ev.sender_id"), o["sender_id"] or ""), (T("ev.reply"), o["reply_to"] or ""), (T("ev.forward"), o["fwd_name"]),
                (T("ev.reactions"), o["reacts"]), (T("ev.media"), o["media"]), (T("ev.link"), o["link"] or T("ev.no_link")),
                (T("ev.fetched"), time.strftime("%Y-%m-%d %H:%M:%S %z")), ("SHA-256", o["sha256"])]
        if o["reaction"]:
            r_ = o["reaction"]
            rows[-2:-2] = [(T("ev.reacted_by"), f"{r_['name']} {('@' + r_['username']) if r_['username'] else ''} (ID {r_['user_id']})".strip()),
                           (T("ev.reaction"), r_["emoji"])]
        media = ""
        if f and f.is_file() and f.stat().st_size <= 15 * 1024 * 1024:
            import base64
            mt = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            data = "data:" + mt + ";base64," + base64.b64encode(f.read_bytes()).decode()
            tag = "img" if mt.startswith("image/") else "video controls" if mt.startswith("video/") else "audio controls" if mt.startswith("audio/") or f.suffix == ".ogg" else None
            media = f'<p><{tag} src="{data}" style="max-width:100%"></{tag.split()[0]}></p>' if tag else f'<p><a download="{e(f.name)}" href="{data}">{e(f.name)}</a></p>'
        doc = (f'<!doctype html><html><head><meta charset="utf-8"><title>{e(T("ev.title"))} {e(o["group"])} #{o["id"]}</title>'
               '<style>body{font:15px/1.5 system-ui,sans-serif;max-width:800px;margin:2rem auto;padding:0 1rem}th{text-align:left;padding:.3rem 1rem .3rem 0;vertical-align:top;color:#555}'
               'td{padding:.3rem 0;word-break:break-all}blockquote{white-space:pre-wrap;border-left:3px solid #2a7de1;margin:1rem 0;padding:.5rem 1rem;background:#f5f6f8}</style></head><body>'
               f'<h1>{e(T("ev.title"))}</h1><blockquote>{e(o["text"])}</blockquote>{media}<table>'
               + "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in rows) +
               f'</table><p style="color:#555">{e(T("ev.note_private") if o["private"] else T("ev.note"))}</p>'
               f'<p style="color:#555">{e(T("ev.verify_note"))}</p></body></html>')
        name = f"bewijs_{gid}_{mid}_{time.strftime('%Y%m%d-%H%M%S')}.html"
        raw = doc.encode("utf-8")
        digest = log_evidence(s["uid"], "message", name, raw, f"{gid}/{mid}")
        return Response(raw, mimetype="text/html", headers={"Content-Disposition": f'attachment; filename="{name}"', "X-SHA256": digest})

    # ---- evidence log: every evidence file that was made, with the SHA-256 of the whole file ----
    # Each entry also carries a chain code: the SHA-256 of the previous entry's chain code plus this entry. Changing,
    # removing or inserting an old entry afterwards breaks the chain, and the check below then says so.
    log_lock = threading.Lock()

    def chain_of(prev, at, kind, name, digest, ref):
        return sha256("\n".join([prev or "", at, kind, name or "", digest, ref or ""]).encode("utf-8")).hexdigest()

    def add_evidence(uid, kind, name, digest, ref=""):
        at = time.strftime("%Y-%m-%d %H:%M:%S %z")
        with log_lock, store.user(uid) as c:
            prev = c.execute("SELECT chain FROM evidence_log ORDER BY id DESC LIMIT 1").fetchone()
            c.execute("INSERT INTO evidence_log(at,kind,name,sha256,ref,chain) VALUES(?,?,?,?,?,?)",
                      (at, kind, name, digest, ref, chain_of(prev[0] if prev else "", at, kind, name, digest, ref)))
        return digest

    def log_intact(c):
        prev = ""
        for r in c.execute("SELECT at, kind, name, sha256, ref, chain FROM evidence_log ORDER BY id"):
            if r["chain"] is None:  # made before chain codes existed
                prev = ""
                continue
            if r["chain"] != chain_of(prev, r["at"], r["kind"], r["name"], r["sha256"], r["ref"]):
                return False
            prev = r["chain"]
        return True

    def log_evidence(uid, kind, name, raw, ref=""):
        return add_evidence(uid, kind, name, sha256(raw).hexdigest(), ref)

    @app.post("/api/evidence/log")
    @api()
    def evidence_log_add(s):
        d = body()
        digest = s_str(d, "sha256", 64).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or d.get("kind") not in ("profile", "message"):
            raise ApiError(400, "err.invalid_input")
        add_evidence(s["uid"], d["kind"], s_str(d, "name", 200), digest, s_str(d, "ref", 100))
        return jsonify(ok=True)

    @app.get("/api/evidence/list")
    @api()
    def evidence_log_list(s):
        with store.user(s["uid"]) as c:
            rows = [dict(r) for r in c.execute("SELECT id, at, kind, name, sha256, ref FROM evidence_log ORDER BY id DESC LIMIT 500")]
            intact = log_intact(c)
        return jsonify(rows=rows, intact=intact)

    @app.post("/api/evidence/check")
    @api()
    def evidence_log_check(s):
        digest = s_str(body(), "sha256", 64).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ApiError(400, "err.invalid_input")
        with store.user(s["uid"]) as c:
            rows = [dict(r) for r in c.execute("SELECT at, kind, name, ref FROM evidence_log WHERE sha256=? ORDER BY id", (digest,))]
            intact = log_intact(c)
        return jsonify(match=bool(rows), rows=rows, intact=intact)

    def new_discoveries(c, cols="*"):
        have = {(r[0] or "").split("t.me/")[-1].strip("/").casefold() for r in c.execute("SELECT telegram_link FROM groups")}
        have |= {(r[0] or "").casefold() for r in c.execute("SELECT username FROM groups WHERE username IS NOT NULL")}
        have.discard("")
        out = []
        for r in c.execute(f"SELECT {cols} FROM discoveries ORDER BY oldest_date DESC"):
            d = dict(r)
            slug = (d.get("telegram_link") or "").split("t.me/")[-1].strip("/").casefold()
            if d.get("telegram_link") not in (None, "-") and (slug in have or (d.get("username") or "").casefold() in have):
                continue
            out.append(r)
        return out

    @app.get("/api/discover/shared")
    @api()
    def discover_shared(s):
        kws = [k.strip() for k in request.args.get("keywords", "").split(",") if k.strip()]
        with store.user(s["uid"]) as c:
            g = request.args.get("group", "")
            rows = shared.collect(c, shared.link_base, shared.group_title, kws, in_group=int(g) if g.isdigit() else None)
        return jsonify(rows=rows)

    @app.post("/api/discover/add_link")
    @api()
    def discover_add_link(s):
        link = tg.normalize_link(s_str(body(), "link", 200))
        if not link:
            raise ApiError(400, "err.invalid_input")
        with store.user(s["uid"]) as c:
            c.execute("INSERT OR IGNORE INTO groups(telegram_link,status_message) VALUES(?,?)", (link, "st.pending"))
            g = c.execute("SELECT id FROM groups WHERE telegram_link=?", (link,)).fetchone()
        return jsonify(group_id=g[0] if g else None)

    @app.get("/api/discover")
    @api()
    def discover_list(s):
        with store.user(s["uid"]) as c:
            rows = [dict(r) for r in new_discoveries(c)]
        return jsonify(rows=rows)

    @app.post("/api/discover/reset")
    @api()
    def discover_reset(s):
        if not jobs.reset(s["uid"], "discover"):
            raise ApiError(409, "err.search_stopping")
        with store.user(s["uid"]) as c:
            c.execute("DELETE FROM discoveries")
        return jsonify(ok=True)

    @app.post("/api/discover/add")
    @api()
    def discover_add(s):
        ids = [i for i in body().get("entity_ids", []) if isinstance(i, str)]
        added, group_ids = 0, []
        with store.user(s["uid"]) as c:
            for i in ids:
                r = c.execute("SELECT telegram_link FROM discoveries WHERE entity_id=?", (i,)).fetchone()
                if r and r[0] != "-" and tg.normalize_link(r[0]):
                    added += c.execute("INSERT OR IGNORE INTO groups(telegram_link,title,status_message) VALUES(?,"
                                       "(SELECT NULLIF(group_name,'-') FROM discoveries WHERE entity_id=?),?)",
                                       (r[0], i, "st.pending")).rowcount
                    g = c.execute("SELECT id FROM groups WHERE telegram_link=?", (r[0],)).fetchone()
                    if g:
                        group_ids.append(g[0])
        return jsonify(added=added, group_ids=group_ids)

    @app.get("/api/discover/export.csv")
    @api()
    def discover_export(s):
        with store.user(s["uid"]) as c:
            rows = [r[:-1] for r in new_discoveries(c, "group_name,username,telegram_link,entity_type,matched_title,matched_username,oldest_date,oldest_text,old") if not r[-1]]
        return csv_response(i18n.tr(lang(), "csv.discover").split("|"), rows, "recent_groups.csv")

    def load_mail(s):
        with store.user(s["uid"]) as c:
            raw = kv_get(c, s["vault"], "mail_cfg")
        return json.loads(raw) if raw else {}

    @app.get("/api/mail/config")
    @api()
    def mail_get(s):
        cfg = load_mail(s)
        has_pw = bool(cfg.pop("smtp_password", ""))
        default = "outlook" if (mode == "local" and IS_WINDOWS) else "smtp"
        cfg.setdefault("method", default)
        with store.user(s["uid"]) as c:
            groups = [dict(id=r[0], title=r[1], telegram_link=r[2]) for r in c.execute("SELECT id, title, telegram_link FROM groups ORDER BY title")]
        return jsonify(config=cfg, has_password=has_pw, status=jobs.planner_status(s["uid"], lang()), groups=groups,
                       outlook_possible=(mode == "local" and IS_WINDOWS))

    @app.post("/api/mail/config")
    @api()
    def mail_set(s):
        d, old = body(), load_mail(s)
        method = d.get("method") if d.get("method") in ("outlook", "smtp") else "smtp"
        if method == "outlook" and not (mode == "local" and IS_WINDOWS):
            raise ApiError(400, "err.outlook_win")
        cfg = {k: s_str(d, k, 300) for k in ("smtp_host", "smtp_user", "smtp_from", "receiver_email")}
        cfg.update({k: s_str(d, k, 300) if k in d else old.get(k, "") for k in ("keywords", "extra_targets")})
        cfg["method"] = method
        cfg["send_changes"] = d.get("send_changes") not in (False, "0", "false")
        cfg["send_shared"] = d.get("send_shared") not in (False, "0", "false")
        mg = d.get("mail_group")
        cfg["mail_group"] = int(mg) if isinstance(mg, (int, str)) and str(mg).isdigit() else None
        if not (cfg["send_changes"] or cfg["send_shared"]):
            raise ApiError(400, "err.mail_nothing")
        pw = d.get("smtp_password")
        cfg["smtp_password"] = pw if isinstance(pw, str) and pw else old.get("smtp_password", "")
        try:
            cfg["smtp_port"] = int(d.get("smtp_port") or 587)
            cfg["interval_minutes"] = max(5, int(d.get("interval_minutes") or 1440))
        except (TypeError, ValueError):
            raise ApiError(400, "err.numbers")
        need = ["receiver_email"] + (["smtp_host", "smtp_user", "smtp_from", "smtp_password"] if method == "smtp" else [])
        if not all(cfg[k] for k in need):
            raise ApiError(400, "err.required")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", cfg["receiver_email"]) or "\n" in cfg["receiver_email"] + cfg["smtp_from"]:
            raise ApiError(400, "err.invalid_email")
        with store.user(s["uid"]) as c:
            kv_set(c, s["vault"], "mail_cfg", json.dumps(cfg))
        return jsonify(ok=True)

    @app.post("/api/mail/test")
    @api()
    def mail_test(s):
        cfg = load_mail(s)
        if not cfg:
            raise ApiError(400, "err.save_mail_first")
        try:
            send_mail(cfg, i18n.tr(lang(), "mail.test_subject"), i18n.tr(lang(), "mail.test_body"))
        except Exception as e:
            raise ApiError(400, "err.send_failed", type(e).__name__)
        return jsonify(ok=True)

    @app.post("/api/mail/start")
    @api()
    def mail_start(s):
        cfg = load_mail(s)
        if not cfg:
            raise ApiError(400, "err.save_mail_first")
        cfg = dict(cfg, lang=lang())
        jobs.start_planner(s["uid"], s["vault"], cfg)
        return jsonify(ok=True)

    @app.post("/api/mail/stop")
    @api()
    def mail_stop(s):
        jobs.stop_planner(s["uid"])
        return jsonify(ok=True)

    return app
