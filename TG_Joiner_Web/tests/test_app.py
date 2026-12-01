import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import create_app, tg

PW = "correct-horse-battery"
API_HASH = "a" * 31 + "b"


class C:
    def __init__(self, app):
        self.c = app.test_client()
        self.csrf = self.c.get("/api/session").json["csrf"]

    def post(self, url, **data):
        r = self.c.post(url, json=data, headers={"X-CSRF-Token": self.csrf})
        if r.is_json and r.json and r.json.get("csrf"):
            self.csrf = r.json["csrf"]
        return r

    def get(self, url):
        return self.c.get(url)


@pytest.fixture()
def app(tmp_path):
    return create_app(tmp_path / "data", registration="open", mode="accounts")


def user(app, name):
    c = C(app)
    assert c.post("/api/register", username=name, password=PW).status_code == 200
    return c


def members(app, uid_name, gid, names):
    with app.store.auth() as a:
        uid = a.execute("SELECT uid FROM users WHERE username=?", (uid_name,)).fetchone()[0]
    with app.store.user(uid) as c:
        for i, n in enumerate(names):
            c.execute("INSERT INTO members(group_id,telegram_user_id,username,first_name) VALUES(?,?,?,?)", (gid, i, n, n))
    return uid


def test_registration_closed_after_first_user(tmp_path):
    app = create_app(tmp_path / "d", registration="closed", mode="accounts")
    assert C(app).post("/api/register", username="admin1", password=PW).status_code == 200
    assert C(app).post("/api/register", username="intruder", password=PW).status_code == 403


def test_weak_password_and_csrf(app):
    c = C(app)
    assert c.post("/api/register", username="abc", password="kort").status_code == 400
    r = app.test_client().post("/api/register", json={"username": "abc", "password": PW})
    assert r.status_code == 403


def test_requires_login(app):
    c = C(app)
    for u in ("/api/groups", "/api/search", "/api/telegram/status", "/api/groups/export.csv"):
        assert c.get(u).status_code == 401


def test_users_are_isolated(app):
    a, b = user(app, "alice"), user(app, "bob")
    a.post("/api/groups", links="https://t.me/secretgroupA\nt.me/otherA")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    members(app, "alice", gid, ["alicefriend"])
    assert len(a.get("/api/groups").json["groups"]) == 2
    assert b.get("/api/groups").json["groups"] == []
    assert a.get("/api/search?q=alicefriend").json["total"] == 1
    assert b.get("/api/search?q=alicefriend").json["total"] == 0
    assert b.post("/api/groups/delete", ids=[gid]).json["deleted"] == 0
    assert len(a.get("/api/groups").json["groups"]) == 2
    assert b"alicefriend" not in b.get("/api/search/export.csv").data


def test_secrets_encrypted_at_rest(app):
    a = user(app, "alice")
    assert a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678").status_code == 200
    blob = b"".join(p.read_bytes() for p in app.store.root.rglob("*") if p.is_file())
    assert API_HASH.encode() not in blob and b"+31612345678" not in blob
    assert a.get("/api/telegram/status").json["has_api"] is True


def test_login_lockout(app):
    user(app, "alice")
    c = C(app)
    codes = [c.post("/api/login", username="alice", password="fout-fout-fout").status_code for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429
    assert c.post("/api/login", username="alice", password=PW).status_code == 429


def test_change_password_keeps_secrets(app):
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    assert a.post("/api/change-password", current=PW, new="another-long-passphrase").status_code == 200
    assert a.get("/api/telegram/status").json["has_api"] is True
    fresh = C(app)
    assert fresh.post("/api/login", username="alice", password=PW).status_code == 401
    assert fresh.post("/api/login", username="alice", password="another-long-passphrase").status_code == 200
    assert fresh.get("/api/telegram/status").json["has_api"] is True


def test_csv_formula_injection(app):
    a = user(app, "alice")
    a.post("/api/groups", links="https://t.me/groupone")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    members(app, "alice", gid, ["=HYPERLINK(evil)"])
    assert "'=HYPERLINK(evil)" in a.get("/api/search/export.csv").data.decode()


def test_factory_reset(app, monkeypatch):
    calls = []

    async def fake_logout(creds):
        calls.append(creds["api_id"])
        return True
    monkeypatch.setattr(tg, "log_out", fake_logout)

    a, b = user(app, "alice"), user(app, "bob")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    with app.store.auth() as c:
        uid = c.execute("SELECT uid FROM users WHERE username='alice'").fetchone()[0]
    from app.storage import kv_set
    from app.security import Vault
    a.post("/api/groups", links="https://t.me/uniquemarkergroup")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    members(app, "alice", gid, ["UNIQUEMARKERMEMBER"])
    (app.store.user_dir(uid) / "tmp").mkdir()
    (app.store.user_dir(uid) / "tmp" / "leftover.csv").write_text("UNIQUEMARKERMEMBER")
    b.post("/api/groups", links="https://t.me/bobsgroup")

    assert a.post("/api/factory-reset", password="fout-fout-fout", confirm="RESET").status_code == 403
    assert a.post("/api/factory-reset", password=PW, confirm="nee").status_code == 400
    assert app.store.user_dir(uid).exists()

    r = a.post("/api/factory-reset", password=PW, confirm="RESET")
    assert r.status_code == 200 and r.json["verified"] is True
    assert "cookies" in r.headers["Clear-Site-Data"]

    assert not app.store.user_dir(uid).exists()
    with app.store.auth() as c:
        assert c.execute("SELECT COUNT(*) FROM users WHERE username='alice'").fetchone()[0] == 0
    blob = b"".join(p.read_bytes() for p in app.store.root.rglob("*") if p.is_file())
    for marker in (b"UNIQUEMARKERMEMBER", b"uniquemarkergroup", API_HASH.encode(), b"alice"):
        assert marker not in blob, marker
    assert a.get("/api/groups").status_code == 401
    assert C(app).post("/api/login", username="alice", password=PW).status_code == 401
    new = user(app, "alice")
    assert new.get("/api/groups").json["groups"] == []
    assert new.get("/api/telegram/status").json["has_api"] is False
    assert len(b.get("/api/groups").json["groups"]) == 1


def test_host_header_rejected(app):
    r = app.test_client().get("/api/session", headers={"Host": "evil.example"})
    assert r.status_code == 400


def test_security_headers(app):
    r = app.test_client().get("/api/session")
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Cache-Control"] == "no-store"
    assert "HttpOnly" in r.headers.get("Set-Cookie", "") and "SameSite=Strict" in r.headers.get("Set-Cookie", "")


def test_job_runs_and_is_per_user(app, monkeypatch):
    import time

    async def fake_update(creds, store, uid, ids, log, progress, cancelled):
        log("klaar"); progress(1, 1)
    monkeypatch.setattr(tg, "update_groups", fake_update)
    a, b = user(app, "alice"), user(app, "bob")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    assert a.post("/api/jobs/update", ids=[]).status_code == 200
    time.sleep(0.5)
    st = a.get("/api/jobs/status").json
    assert st["running"] is False and st["log"] == ["klaar"]
    assert b.get("/api/jobs/status").json == {"kind": None, "running": False}
    assert b.post("/api/jobs/update", ids=[]).status_code == 400


def test_normalize_and_queries():
    assert tg.normalize_link("@abc_def") == "https://t.me/abc_def"
    assert tg.normalize_link("t.me/abc_def/") == "https://t.me/abc_def"
    assert tg.normalize_link("https://evil.com/abc_def") is None
    assert tg.normalize_link("<script>") is None
    q = tg.build_search_queries(["a b", "c"])
    assert {"a b", "ab", "c", "a", "b", "a b c", "c a b", "a bc", "ca b"} <= set(q)
    assert len(tg.build_search_queries([f"kw{i}" for i in range(6)])) > 120


def test_reset_all_returns_to_fresh_install(tmp_path, monkeypatch):
    import manage
    data = tmp_path / "data"
    app = create_app(data, registration="open", mode="accounts")
    user(app, "alice"); user(app, "bob")
    monkeypatch.setattr(manage, "DATA", data)
    monkeypatch.setattr(manage, "server_running", lambda: False)
    assert manage.main(["manage.py", "reset-all"]) == 1
    assert data.exists()
    assert manage.main(["manage.py", "reset-all", "--yes"]) == 0
    assert not data.exists()
    fresh = create_app(data, registration="closed", mode="accounts")
    assert C(fresh).get("/api/session").json["first_user"] is True


def test_update_groups_with_fake_client(app, monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS

    class Fake:
        async def get_entity(self, link):
            if "kapot" in link:
                raise ValueError("nope")
            return NS(title="Testgroep", username="testgroep")

        async def __call__(self, req):
            return NS(full_chat=NS(participants_count=3))

        async def iter_participants(self, entity):
            for i in range(2):
                yield NS(id=100 + i, username=f"u{i}", first_name="Jan", last_name=None)

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    a = user(app, "alice")
    a.post("/api/groups", links="t.me/testgroep\nt.me/kapotgroep")
    with app.store.auth() as c:
        uid = c.execute("SELECT uid FROM users").fetchone()[0]
    logs = []
    asyncio.run(tg.update_groups({}, app.store, uid, [], lambda *m: logs.append(m), lambda a, b: None, lambda: False))
    g = {x["telegram_link"]: x for x in a.get("/api/groups").json["groups"]}
    assert g["https://t.me/testgroep"]["visible_members_count"] == 2
    assert "Not all members visible" in g["https://t.me/testgroep"]["status_message"]
    assert g["https://t.me/kapotgroep"]["status_message"].startswith("Error")
    assert a.get("/api/search?q=jan").json["total"] == 2
    a.post("/api/groups/delete", ids=[g["https://t.me/testgroep"]["id"]])
    assert a.get("/api/search?q=jan").json["total"] == 0


def test_vault_roundtrip_and_tamper():
    import pytest as _p
    from app.security import Vault
    v = Vault(b"k" * 32)
    blob = v.enc("secret ✓")
    assert v.dec(blob) == "secret ✓" and blob != v.enc("secret ✓")
    assert Vault(b"x" * 32).dec.__self__ is not v
    with _p.raises(ValueError):
        Vault(b"x" * 32).dec(blob)
    bad = bytearray(blob); bad[20] ^= 1
    with _p.raises(ValueError):
        v.dec(bytes(bad))


def test_partial_group_search(app):
    a = user(app, "alice")
    a.post("/api/groups", links="https://t.me/cocpekka\nt.me/andere_groep")
    with app.store.auth() as c:
        uid = c.execute("SELECT uid FROM users").fetchone()[0]
    with app.store.user(uid) as c:
        c.execute("UPDATE groups SET title='Pizza Lovers' WHERE telegram_link LIKE '%cocpekka'")
    for q in ("piz", "pek", "co", "Pizza", "cocpekka", "t.me/cocpekka", "@cocpekka", "/cocpekka", "PIZZ", "pizza lov"):
        assert [g["title"] for g in a.get(f"/api/groups?q={q}").json["groups"]] == ["Pizza Lovers"], q
        assert len(a.get(f"/api/search?q={q}").json["groups_found"]) == 1, q
    assert a.get("/api/groups?q=xyz").json["groups"] == []
    assert len(a.get("/api/groups").json["groups"]) == 2


def _fake_discover_client(monkeypatch, calls):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace as NS
    from telethon import types

    def ch(i, title, uname):
        return types.Channel(id=i, title=title, photo=types.ChatPhotoEmpty(), date=datetime.now(timezone.utc),
                             username=uname, megagroup=True)

    class Fake:
        async def __call__(self, req):
            calls.append(req.q)
            if req.q == "pizza":
                return NS(chats=[ch(1, "Pizza Amsterdam", "pizzaams"), ch(2, "Alleen username", "bestepizza"),
                                 ch(3, "Pizza oud", "oudpizza"), ch(4, "Iets anders", "anders")])
            return NS(chats=[])

        async def iter_messages(self, entity, limit, reverse):
            age = 30 if entity.id == 3 else 1
            yield NS(date=datetime.now(timezone.utc) - timedelta(days=age), raw_text="hallo\nwereld", text="")

        async def iter_dialogs(self):
            yield NS(entity=ch(9, "Pizza dialoog", "pizzadialoog"))

        async def get_entity(self, x):
            return ch(10, "Pizza extra", "pizzaextra")

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)


def test_discover_job_end_to_end(app, monkeypatch):
    import time
    calls = []
    _fake_discover_client(monkeypatch, calls)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    assert a.post("/api/jobs/discover", keywords="pizza").status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status").json["running"]:
            break
        time.sleep(0.1)
    assert calls == ["pizza"]
    rows = a.get("/api/discover").json["rows"]
    assert sorted(r["group_name"] for r in rows) == ["Alleen username", "Pizza Amsterdam", "Pizza dialoog"]
    assert {r["telegram_link"] for r in rows} == {"https://t.me/pizzaams", "https://t.me/bestepizza", "https://t.me/pizzadialoog"}
    assert a.post("/api/discover/add", entity_ids=[r["entity_id"] for r in rows]).json["added"] == 3


def test_discover_mail_mode_includes_dialogs_and_targets(app, monkeypatch):
    import asyncio
    _fake_discover_client(monkeypatch, [])
    rows = asyncio.run(tg.discover({}, ["pizza"], lambda *m: None, lambda a, b: None, lambda: False,
                                   include_dialogs=True, extra_targets=["@pizzaextra"]))
    assert {"Pizza dialoog", "Pizza extra"} <= {r["group_name"] for r in rows}


def test_mail_outlook_method(app, monkeypatch):
    import app as appmod
    from app import jobs as jobsmod
    sent = []
    monkeypatch.setattr(jobsmod, "send_outlook", lambda to, subj, body: sent.append((to, subj)))
    a = user(app, "alice")
    cfg = dict(method="outlook", receiver_email="ik@bedrijf.nl", keywords="pizza")
    assert a.post("/api/mail/config", **cfg).status_code == 400
    assert a.post("/api/mail/config", method="smtp", receiver_email="ik@bedrijf.nl", keywords="x").status_code == 400


def test_mail_outlook_local_windows(tmp_path, monkeypatch):
    import app as appmod
    from app import jobs as jobsmod
    monkeypatch.setattr(appmod, "IS_WINDOWS", True)
    sent = []
    monkeypatch.setattr(jobsmod, "send_outlook", lambda to, subj, body: sent.append((to, subj)))
    app = create_app(tmp_path / "d", mode="local")
    c = L(app)
    assert c.post("/api/mail/config", method="outlook", receiver_email="ik@bedrijf.nl", keywords="pizza").status_code == 200
    assert c.get("/api/mail/config").json["config"]["method"] == "outlook"
    assert c.post("/api/mail/test").status_code == 200 and sent[0][0] == "ik@bedrijf.nl"
    assert c.post("/api/mail/config", method="outlook", receiver_email="not-an-email", keywords="x").status_code == 400
    monkeypatch.setattr(appmod, "IS_WINDOWS", False)
    assert c.post("/api/mail/config", method="outlook", receiver_email="ik@bedrijf.nl", keywords="x").status_code == 400


def L(app):
    c = C(app)
    assert c.c.get(f"/go/{app.launch_token}").status_code == 302
    return c


@pytest.fixture()
def lapp(tmp_path):
    return create_app(tmp_path / "data", mode="local")


def test_local_requires_launch_token(lapp):
    c = C(lapp)
    assert c.get("/api/groups").status_code == 401
    assert c.get("/api/session").json["authenticated"] is False
    assert lapp.test_client().get("/go/verkeerd").status_code == 403
    ok = L(lapp)
    assert ok.get("/api/groups").status_code == 200 and ok.get("/api/session").json["mode"] == "local"
    assert ok.post("/api/login", username="x", password="y").status_code == 404
    assert ok.post("/api/register", username="x", password="y").status_code == 404


def test_local_secrets_encrypted_and_persist(lapp, tmp_path):
    c = L(lapp)
    c.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    blob = b"".join(p.read_bytes() for p in lapp.store.root.rglob("*") if p.is_file() and p.name != "local.key")
    assert API_HASH.encode() not in blob and b"+31612345678" not in blob
    again = create_app(tmp_path / "data", mode="local")
    assert L(again).get("/api/telegram/status").json["has_api"] is True


def test_local_factory_reset_back_to_fresh(lapp):
    c = L(lapp)
    c.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    c.post("/api/groups", links="https://t.me/uniquemarkergroup")
    root = lapp.store.root
    (root / "users").mkdir(exist_ok=True)
    (root / "stray_tmp.csv").write_text("UNIQUEMARKERGROUP")
    assert c.post("/api/factory-reset", confirm="nee").status_code == 400
    r = c.post("/api/factory-reset", confirm="RESET")
    assert r.status_code == 200 and r.json["verified"] and r.json["next"].startswith("/go/")
    files = {p.name for p in root.rglob("*") if p.is_file()}
    assert files <= {"auth.db", "secret_key"}
    blob = b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())
    assert b"uniquemarker" not in blob.lower() and API_HASH.encode() not in blob
    assert c.get("/api/groups").status_code == 401
    fresh = C(lapp)
    assert fresh.c.get(r.json["next"]).status_code == 302
    assert fresh.get("/api/groups").json["groups"] == []
    assert fresh.get("/api/telegram/status").json["has_api"] is False


def test_run_refuses_network_without_login():
    import run
    with pytest.raises(SystemExit):
        run.check_bind("local", "0.0.0.0")
    run.check_bind("local", "127.0.0.1")
    run.check_bind("accounts", "0.0.0.0")


def test_scan_detects_leftovers(tmp_path):
    from app.wipe import find_stray_files, scan_for_values
    (tmp_path / "x.bin").write_bytes(b"xx SecretName123 yy")
    assert scan_for_values([tmp_path], {"secretname123"}) == (1, 1)
    assert scan_for_values([tmp_path], {"absent-value"}) == (1, 0)
    (tmp_path / "old.session").write_text("x"); (tmp_path / "sub").mkdir(); (tmp_path / "sub" / "a.csv").write_text("x")
    (tmp_path / "data").mkdir(); (tmp_path / "data" / "auth.db").write_text("x")
    assert sorted(find_stray_files(tmp_path, tmp_path / "data")) == ["old.session", "sub/a.csv"]


def test_local_reset_reports_clean_scan_and_restart(lapp, monkeypatch):
    import app as appmod
    started = []

    class FakeTimer:
        def __init__(self, delay, fn): started.append((delay, fn))
        def start(self): pass
    monkeypatch.setattr(appmod.threading, "Timer", FakeTimer)
    monkeypatch.setenv("TGJ_RESTART_AFTER_RESET", "1")
    c = L(lapp)
    c.post("/api/telegram/credentials", api_id="1234567", api_hash=API_HASH, phone="+31612345678")
    c.post("/api/groups", links="https://t.me/cocpekkagroep")
    gid = c.get("/api/groups").json["groups"][0]["id"]
    members(lapp, "local", gid, ["secretmember"])
    r = c.post("/api/factory-reset", confirm="RESET")
    assert r.status_code == 200 and r.json["verified"] and r.json["restart"] is True
    assert any("no trace found" in s for s in r.json["steps"]) and any("restarting" in s for s in r.json["steps"])
    assert started and started[0][0] > 0
    assert not any("secretmember" in s or "cocpekka" in s for s in r.json["steps"])


def test_no_restart_without_supervisor(lapp, monkeypatch):
    monkeypatch.delenv("TGJ_RESTART_AFTER_RESET", raising=False)
    r = L(lapp).post("/api/factory-reset", confirm="RESET")
    assert r.json["restart"] is False


def test_docker_image_never_contains_user_data():
    root = Path(__file__).resolve().parent.parent
    df = (root / "Dockerfile").read_text()
    ign = (root / ".dockerignore").read_text().split()
    assert "COPY . " not in df and "COPY data" not in df and "VOLUME /data" in df
    for pat in ("data/", "*.db", "*.session", "*.csv", "local.key", "secret_key"):
        assert pat in ign, pat


def test_discover_hides_own_groups_and_reset(app, monkeypatch):
    import time
    _fake_discover_client(monkeypatch, [])
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/pizzaams")
    assert a.post("/api/jobs/discover", keywords="pizza").status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status").json["running"]:
            break
        time.sleep(0.1)
    links = {r["telegram_link"] for r in a.get("/api/discover").json["rows"]}
    assert "https://t.me/pizzaams" not in links and "https://t.me/bestepizza" in links
    assert b"pizzaams" not in a.get("/api/discover/export.csv").data
    assert a.post("/api/discover/reset").status_code == 200
    assert a.get("/api/discover").json["rows"] == []
    assert a.get("/api/jobs/status").json["kind"] is None


def test_search_in_one_group_by_id(app):
    a = user(app, "alice")
    a.post("/api/groups", links="t.me/groepeen\nt.me/groeptwee")
    g = a.get("/api/groups").json["groups"]
    members(app, "alice", g[0]["id"], ["jan1"]); members(app, "alice", g[1]["id"], ["jan2"])
    assert a.get("/api/search?q=jan").json["total"] == 2
    assert a.get(f"/api/search?q=jan&group_id={g[0]['id']}").json["total"] == 1


def test_messages_per_person(app, monkeypatch):
    import time
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS

    def msg(i, sid, first, uname, text, action=None):
        snd = NS(first_name=first, last_name=None, username=uname) if sid else None
        return NS(id=i, sender_id=sid, sender=snd, date=datetime.now(timezone.utc), raw_text=text, action=action)

    class Fake:
        async def get_entity(self, x):
            return NS(id=1)

        async def get_messages(self, entity, limit):
            return NS(total=4)

        async def iter_messages(self, entity, limit=None):
            for m in (msg(4, 7, "Jan", "jan7", "hoi"), msg(3, 7, "Jan", "jan7", "=SOM(A1)"), msg(2, 8, "Piet", None, "yo"),
                      msg(1, 9, "X", None, "joined", action=object())):
                yield m

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    assert a.post("/api/jobs/messages", group_id=gid, limit=100).status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status").json["running"]:
            break
        time.sleep(0.1)
    st = a.get(f"/api/messages/stats?group_id={gid}").json
    assert st["total"] == 3 and st["persons"] == 2
    assert (st["rows"][0]["name"], st["rows"][0]["count"]) == ("Jan", 2)
    lst = a.get(f"/api/messages/list?group_id={gid}&sender_id=7").json
    assert lst["total"] == 2 and {r[1] for r in lst["rows"]} == {"hoi", "=SOM(A1)"}
    assert "'=SOM(A1)" in a.get(f"/api/messages/export.csv?group_id={gid}&sender_id=7").data.decode()
    assert len(a.get(f"/api/messages/stats?group_id={gid}&q=pie").json["rows"]) == 1
    assert a.post("/api/messages/delete", group_id=gid).json["deleted"] == 3


def test_user_profile_and_messages_restart(app, monkeypatch):
    import time
    from types import SimpleNamespace as NS
    from telethon import types

    class Fake:
        async def get_entity(self, x):
            return NS(id=1)

        async def __call__(self, req):
            u = NS(id=1, first_name="Jan", last_name=None, username="jan7", usernames=None, phone="31612345678",
                   status=types.UserStatusRecently(), lang_code="nl", premium=True)
            return NS(full_user=NS(about="Hallo", common_chats_count=2, birthday=None), users=[u])

        async def get_messages(self, entity, limit):
            return NS(total=0)

        async def iter_messages(self, entity, limit=None):
            if False:
                yield

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)

    def wait(a):
        for _ in range(50):
            if not a.get("/api/jobs/status").json["running"]:
                return
            time.sleep(0.1)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    members(app, "alice", gid, ["x", "jan7"])
    rows = a.get("/api/users?q=jan").json["rows"]
    assert len(rows) == 1 and rows[0]["telegram_id"] == 1 and not rows[0]["has_profile"]
    assert a.post("/api/jobs/profile", telegram_id=1).status_code == 200
    wait(a)
    d = a.get("/api/users/detail?telegram_id=1").json
    assert d["profile"]["phone"] == "31612345678" and d["profile"]["about"] == "Hallo" and d["profile"]["premium"] is True
    assert "Recent" in d["profile"]["status"] and d["groups"][0]["is_member"]
    assert a.get("/api/users?q=jan").json["rows"][0]["has_profile"]
    with app.store.auth() as ac:
        uid = ac.execute("SELECT uid FROM users WHERE username='alice'").fetchone()[0]
    with app.store.user(uid) as c:
        c.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)", (gid, 5, 1, "Jan", "jan7", "2026-01-01T10:00:00", "oud"))
    assert a.post("/api/messages/delete", group_id=gid).json["deleted"] == 1
    assert a.get(f"/api/messages/stats?group_id={gid}").json["total"] == 0
    assert a.post("/api/jobs/messages", group_id=gid, limit=10).status_code == 200


def test_profile_photo_and_extra_info(app, monkeypatch):
    import time
    from types import SimpleNamespace as NS

    class Fake:
        async def get_entity(self, x):
            return NS(id=1)

        async def __call__(self, req):
            u = NS(id=1, first_name="Jan", last_name="Jansen", username="jan7", photo=object(), status=None)
            return NS(full_user=NS(about="", common_chats_count=1, blocked=False, phone_calls_available=True), users=[u])

        async def get_profile_photos(self, user, limit):
            return NS(total=3)

        async def download_profile_photo(self, user, file, download_big):
            return b"\xff\xd8fakejpeg"

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    members(app, "alice", gid, ["x", "jan7"])
    assert a.get("/api/users/photo?telegram_id=1").status_code == 404
    assert a.post("/api/jobs/profile", telegram_id=1).status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status").json["running"]:
            break
        time.sleep(0.1)
    d = a.get("/api/users/detail?telegram_id=1").json
    assert d["has_photo"] and d["profile"]["photos_total"] == 3 and d["profile"]["calls"] is True
    r = a.get("/api/users/photo?telegram_id=1")
    assert r.status_code == 200 and r.mimetype == "image/jpeg" and r.data.startswith(b"\xff\xd8")


def test_backend_catalog_complete_and_placeholders_match():
    import re
    from app import i18n
    for key, row in i18n.M.items():
        assert len(row) == len(i18n.LANGS) and all(row), key
        holders = [sorted(re.findall(r"\{\d+\}", x)) for x in row]
        assert all(h == holders[0] for h in holders), key


def test_language_cookie_translates_errors_and_csv(lapp):
    c = L(lapp)
    c.c.set_cookie("tgj_lang", "de")
    r = c.post("/api/telegram/send-code")
    assert r.status_code == 400 and "API-ID" in r.json["error"]
    c.c.set_cookie("tgj_lang", "xx")
    r = c.post("/api/telegram/send-code")
    assert r.status_code == 400 and "Enter your API ID" in r.json["error"]


def test_group_status_is_rendered_in_selected_language(lapp):
    c = L(lapp)
    c.post("/api/groups", links="https://t.me/cocpekkagroep")
    c.c.set_cookie("tgj_lang", "nl")
    assert c.get("/api/groups").json["groups"][0]["status_message"] == "Nog niet bijgewerkt"
    c.c.set_cookie("tgj_lang", "ja")
    assert c.get("/api/groups").json["groups"][0]["status_message"] == "未更新"
