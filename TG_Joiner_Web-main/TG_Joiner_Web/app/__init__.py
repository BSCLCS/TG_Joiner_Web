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

from flask import Flask, Response, jsonify, redirect, request, send_from_directory, session

from . import i18n
from . import security as sec
from . import tg
from .jobs import JobManager, send_mail
from .storage import AUTH_SCHEMA, Store, kv_del, kv_get, kv_set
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
        r.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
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

    @app.post("/api/groups/delete")
    @api()
    def groups_delete(s):
        ids = [i for i in body().get("ids", []) if isinstance(i, int)][:5000]
        with store.user(s["uid"]) as c:
            n = sum(c.execute("DELETE FROM groups WHERE id=?", (i,)).rowcount for i in ids)
        return jsonify(deleted=n)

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
        sql = ("FROM members m JOIN groups g ON m.group_id=g.id" + (" WHERE " + " AND ".join(where) if where else ""))
        with store.user(uid) as c:
            total = c.execute("SELECT COUNT(*) " + sql, args).fetchone()[0]
            rows = c.execute("SELECT g.title,g.telegram_link,m.telegram_user_id,m.username,m.first_name,m.last_name " + sql +
                             " ORDER BY g.title,m.username LIMIT ?", args + [limit]).fetchall()
            summ = c.execute("SELECT COUNT(*), COALESCE(SUM(members_count),0), COALESCE(SUM(visible_members_count),0) FROM groups").fetchone()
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

    @app.get("/api/messages/list")
    @api()
    def messages_list(s):
        gid, sid, has = msg_args()
        if not has:
            raise ApiError(400, "err.pick_person")
        with store.user(s["uid"]) as c:
            cond, args = ("sender_id IS NULL", [gid]) if sid is None else ("sender_id=?", [gid, sid])
            total = c.execute(f"SELECT COUNT(*) FROM messages WHERE group_id=? AND {cond}", args).fetchone()[0]
            rows = c.execute(f"SELECT date, text FROM messages WHERE group_id=? AND {cond} ORDER BY date DESC LIMIT 500", args).fetchall()
        return jsonify(total=total, rows=[[(r[0] or "")[:16].replace("T", " "), r[1] or ""] for r in rows])

    @app.get("/api/messages/export.csv")
    @api()
    def messages_export(s):
        gid, sid, has = msg_args()
        if has:
            with store.user(s["uid"]) as c:
                cond, args = ("sender_id IS NULL", [gid]) if sid is None else ("sender_id=?", [gid, sid])
                rows = c.execute(f"SELECT date, sender_id, sender_name, sender_username, text FROM messages WHERE group_id=? AND {cond} ORDER BY date", args).fetchall()
            return csv_response(i18n.tr(lang(), "csv.msgs").split("|"), rows, "messages_person.csv")
        rows = [[r["sender_id"], r["name"], r["username"], r["count"], r["first"], r["last"]] for r in sender_stats(s["uid"], gid, request.args.get("q", ""))]
        return csv_response(i18n.tr(lang(), "csv.msgs_person").split("|"), rows, "messages_per_person.csv")

    @app.post("/api/messages/delete")
    @api()
    def messages_delete(s):
        gid = body().get("group_id")
        if not isinstance(gid, int):
            raise ApiError(400, "err.pick_group")
        if not jobs.reset(s["uid"], "messages"):
            raise ApiError(409, "err.fetch_stopping")
        with store.user(s["uid"]) as c:
            n = c.execute("DELETE FROM messages WHERE group_id=?", (gid,)).rowcount
        return jsonify(deleted=n)

    @app.post("/api/jobs/messages")
    @api()
    def job_messages(s):
        d = body()
        gid, limit = d.get("group_id"), d.get("limit", 5000)
        if not isinstance(gid, int):
            raise ApiError(400, "err.pick_group")
        limit = limit if isinstance(limit, int) and 0 <= limit <= 5_000_000 else 5000
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        uid = s["uid"]

        async def fn(j):
            await tg.fetch_messages(creds, store, uid, gid, limit, lambda *m: jobs.log(j, m),
                                    lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set)
        if not jobs.run(uid, "messages", fn):
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True)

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
                "SELECT m.date, COALESCE(g.title, g.telegram_link), m.text FROM messages m JOIN groups g ON g.id=m.group_id "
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
        if not jobs.run(uid, "profile", fn):
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True)

    @app.post("/api/jobs/update")
    @api()
    def job_update(s):
        ids = [i for i in body().get("ids", []) if isinstance(i, int)]
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        uid = s["uid"]

        async def fn(j):
            await tg.update_groups(creds, store, uid, ids, lambda *m: jobs.log(j, m),
                                   lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set)
        if not jobs.run(uid, "update", fn):
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True)

    @app.post("/api/jobs/discover")
    @api()
    def job_discover(s):
        kws = [k.strip() for k in s_str(body(), "keywords", 500).split(",") if k.strip()]
        if not kws:
            raise ApiError(400, "err.keywords_required")
        with store.user(s["uid"]) as c:
            creds = tg.get_creds(c, s["vault"])
        extra = [k.strip() for k in load_mail(s).get("extra_targets", "").split(",") if k.strip()]
        uid = s["uid"]

        async def fn(j):
            rows = await tg.discover(creds, kws, lambda *m: jobs.log(j, m), lambda a, b: jobs.progress(j, a, b), j["cancel"].is_set,
                                     include_dialogs=True, extra_targets=extra)
            tg.save_discoveries(store, uid, rows)
            with store.user(uid) as c:
                n = len(new_discoveries(c))
            if len(rows) > n:
                jobs.log(j, ("log.discover_done_known", n, len(rows) - n))
            else:
                jobs.log(j, ("log.discover_done", n))
        if not jobs.run(uid, "discover", fn):
            raise ApiError(409, "err.job_running")
        return jsonify(ok=True)

    @app.get("/api/jobs/status")
    @api()
    def job_status(s):
        return jsonify(jobs.status(s["uid"], lang()))

    @app.post("/api/jobs/cancel")
    @api()
    def job_cancel(s):
        jobs.cancel(s["uid"])
        return jsonify(ok=True)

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
        added = 0
        with store.user(s["uid"]) as c:
            for i in ids:
                r = c.execute("SELECT telegram_link FROM discoveries WHERE entity_id=?", (i,)).fetchone()
                if r and r[0] != "-" and tg.normalize_link(r[0]):
                    added += c.execute("INSERT OR IGNORE INTO groups(telegram_link,status_message) VALUES(?,?)",
                                       (r[0], "st.pending")).rowcount
        return jsonify(added=added)

    @app.get("/api/discover/export.csv")
    @api()
    def discover_export(s):
        with store.user(s["uid"]) as c:
            rows = new_discoveries(c, "group_name,username,telegram_link,entity_type,matched_title,matched_username,oldest_date,oldest_text")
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
        return jsonify(config=cfg, has_password=has_pw, status=jobs.planner_status(s["uid"], lang()),
                       outlook_possible=(mode == "local" and IS_WINDOWS))

    @app.post("/api/mail/config")
    @api()
    def mail_set(s):
        d, old = body(), load_mail(s)
        method = d.get("method") if d.get("method") in ("outlook", "smtp") else "smtp"
        if method == "outlook" and not (mode == "local" and IS_WINDOWS):
            raise ApiError(400, "err.outlook_win")
        cfg = {k: s_str(d, k, 300) for k in ("smtp_host", "smtp_user", "smtp_from", "receiver_email", "keywords", "extra_targets")}
        cfg["method"] = method
        pw = d.get("smtp_password")
        cfg["smtp_password"] = pw if isinstance(pw, str) and pw else old.get("smtp_password", "")
        try:
            cfg["smtp_port"] = int(d.get("smtp_port") or 587)
            cfg["interval_minutes"] = max(5, int(d.get("interval_minutes") or 1440))
        except (TypeError, ValueError):
            raise ApiError(400, "err.numbers")
        need = ["receiver_email", "keywords"] + (["smtp_host", "smtp_user", "smtp_from", "smtp_password"] if method == "smtp" else [])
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
        cfg = dict(cfg, lang=lang(), keywords=[k.strip() for k in cfg["keywords"].split(",") if k.strip()],
                   extra_targets=[k.strip() for k in cfg.get("extra_targets", "").split(",") if k.strip()])
        jobs.start_planner(s["uid"], s["vault"], cfg)
        return jsonify(ok=True)

    @app.post("/api/mail/stop")
    @api()
    def mail_stop(s):
        jobs.stop_planner(s["uid"])
        return jsonify(ok=True)

    return app
