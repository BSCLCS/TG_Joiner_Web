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


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(tg, "EXTEND_PAUSE", 0)
    monkeypatch.setattr(tg, "GUESS_PAUSE", 0)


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
    assert calls[:2] == ["pizza", "pizza"] and "pizzaz" in calls
    allrows = a.get("/api/discover").json["rows"]
    assert [r["group_name"] for r in allrows if r["old"]] == ["Pizza oud"]
    rows = [r for r in allrows if not r["old"]]
    assert sorted(r["group_name"] for r in rows) == ["Alleen username", "Pizza Amsterdam", "Pizza dialoog"]
    assert "Pizza oud" not in a.get("/api/discover/export.csv").get_data(as_text=True)
    assert {r["telegram_link"] for r in rows} == {"https://t.me/pizzaams", "https://t.me/bestepizza", "https://t.me/pizzadialoog"}
    assert a.post("/api/discover/add", entity_ids=[r["entity_id"] for r in rows]).json["added"] == 3


def test_discover_older_groups_option(app, monkeypatch):
    import asyncio
    _fake_discover_client(monkeypatch, [])
    logs = []
    rows = asyncio.run(tg.discover({}, ["pizza"], lambda *m: logs.append(m), lambda a, b: None, lambda: False))
    assert "Pizza oud" not in [r["group_name"] for r in rows]
    assert ("log.discover_summary", 4, 3, 1, 7) in logs
    rows = asyncio.run(tg.discover({}, ["pizza"], lambda *m: None, lambda a, b: None, lambda: False, max_days=0))
    assert "Pizza oud" in [r["group_name"] for r in rows]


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
    assert lst["total"] == 2 and {r["text"] for r in lst["rows"]} == {"hoi", "=SOM(A1)"}
    assert lst["rows"][0]["link"] == "https://t.me/mijngroep/" + str(lst["rows"][0]["id"])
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
        c.execute("INSERT INTO messages(group_id,msg_id,sender_id,sender_name,sender_username,date,text) VALUES(?,?,?,?,?,?,?)", (gid, 5, 1, "Jan", "jan7", "2026-01-01T10:00:00", "oud"))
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


# ---- private groups ----

def test_private_invite_hash_parsing():
    assert tg.parse_invite_hash("https://t.me/+AbCdEfGhIjKlMn") == "AbCdEfGhIjKlMn"
    assert tg.parse_invite_hash("t.me/joinchat/AbCdEfGhIjKlMn") == "AbCdEfGhIjKlMn"
    assert tg.parse_invite_hash("https://t.me/publicgroup") is None
    assert tg.parse_invite_hash("") is None


def test_private_preview_and_join_need_confirmation(app, monkeypatch):
    c = user(app, "priv_one")
    monkeypatch.setattr(tg, "get_creds", lambda conn, vault: {"phone": "+31600000000"})

    async def fake_preview(creds, link):
        return {"member": False, "title": "Secret", "members": 42, "about": "", "request_needed": False,
                "kind": "group", "private_key": ""}
    joined = []

    async def fake_join(creds, link):
        joined.append(link)
        return "joined"
    monkeypatch.setattr(tg, "invite_preview", fake_preview)
    monkeypatch.setattr(tg, "join_invite", fake_join)
    r = c.post("/api/private/preview", link="https://t.me/+AbCdEfGhIjKlMn")
    assert r.status_code == 200 and r.json["title"] == "Secret" and r.json["member"] is False
    assert c.post("/api/private/join", link="https://t.me/+AbCdEfGhIjKlMn").status_code == 400
    assert not joined
    r = c.post("/api/private/join", link="https://t.me/+AbCdEfGhIjKlMn", confirm=True)
    assert r.status_code == 200 and r.json["result"] == "joined" and joined


def test_private_add_list_storage_and_isolation(app, monkeypatch):
    a, b = user(app, "priv_a"), user(app, "priv_b")
    r = a.post("/api/private/add", groups=[{"key": "private:c:123", "title": "Alpha"}, {"key": "private:g:9", "title": "Beta"},
                                           {"key": "https://t.me/evil", "title": "x"}, {"key": "private:c:abc", "title": "x"}])
    assert r.json["added"] == 2
    assert a.post("/api/private/add", groups=[{"key": "private:c:123", "title": "Alpha"}]).json["added"] == 0
    g = a.get("/api/private/groups").json["groups"]
    assert [x["title"] for x in g] == ["Alpha", "Beta"] and g[0]["stored"] == 0
    assert b.get("/api/private/groups").json["groups"] == []
    st = a.get("/api/private/storage").json
    assert st["level"] == "ok" and st["bytes"] > 0
    comp = a.post("/api/private/compact")
    assert comp.status_code == 200 and "freed" in comp.json
    # private groups are removable with the normal group delete (cascade removes messages and members)
    assert a.post("/api/groups/delete", ids=[g[0]["id"]]).json["deleted"] == 1
    assert len(a.get("/api/private/groups").json["groups"]) == 1


def test_private_resolve_requires_membership():
    import asyncio

    class FakeClient:
        async def iter_dialogs(self):
            return
            yield
    with pytest.raises(tg.TgError):
        asyncio.run(tg.resolve_entity(FakeClient(), "private:c:123"))


# ---- activity, network, evidence links, media, compression ----

def _seed_activity(app, name="alice"):
    from app.storage import INSERT_MSG, pack
    a = user(app, name)
    a.post("/api/groups", links="t.me/onderzoek")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    with app.store.auth() as x:
        uid = x.execute("SELECT uid FROM users WHERE username=?", (name,)).fetchone()[0]
    long_text = "Dit is een lang bericht over een demonstratie in Amsterdam. " * 6
    with app.store.user(uid) as c:
        c.execute("INSERT INTO members(group_id,telegram_user_id,username,first_name) VALUES(?,?,?,?)", (gid, 1, "jan7", "Jan"))
        c.executemany(INSERT_MSG, [
            (gid, 10, 1, "Jan", "jan7", "2026-12-01T10:00:00+01:00", pack(long_text), None, None, "", "", "photo", 2),
            (gid, 11, 2, "Piet", "piet", "2026-12-01T10:05:00+01:00", pack("eens"), 10, None, "", "", "", 0),
            (gid, 12, 2, "Piet", "piet", "2026-12-01T10:06:00+01:00", pack("kijk dit"), None, -1001234, "Nieuwskanaal", "https://t.me/nieuws/5", "", 0),
        ])
        c.executemany("INSERT INTO reactions VALUES(?,?,?,?)", [(gid, 10, 2, "👍"), (gid, 10, 3, "🔥")])
        c.execute("INSERT INTO people VALUES(?,?,?)", (3, "kees", "Kees"))
    return a, gid, uid, long_text


def test_text_is_compressed_and_searchable(app):
    a, gid, uid, long_text = _seed_activity(app)
    with app.store.user(uid) as c:
        assert c.execute("SELECT typeof(text) FROM messages WHERE msg_id=10").fetchone()[0] == "blob"
    r = a.get(f"/api/messages/list?group_id={gid}&q=demonstratie").json
    assert r["total"] == 1 and r["rows"][0]["text"] == long_text.strip() or r["rows"][0]["text"] == long_text
    assert r["rows"][0]["link"] == "https://t.me/onderzoek/10" and r["rows"][0]["reacts"] == 2
    every = a.get(f"/api/messages/list?group_id={gid}").json["rows"]
    reply = next(m for m in every if m["id"] == 11)
    assert reply["reply_name"] == "Jan" and reply["reply_link"] == "https://t.me/onderzoek/10"
    fwd = next(m for m in every if m["id"] == 12)
    assert fwd["fwd_name"] == "Nieuwskanaal" and fwd["fwd_link"] == "https://t.me/nieuws/5"
    csv_all = a.get(f"/api/messages/export.csv?group_id={gid}&all=1").data.decode()
    assert "https://t.me/onderzoek/10" in csv_all and "demonstratie" in csv_all


def test_people_from_activity_when_member_list_hidden(app):
    a, gid, uid, _ = _seed_activity(app)
    r = a.get(f"/api/people?group_id={gid}").json
    by = {d["telegram_id"]: d for d in r["rows"]}
    assert by[1]["source"] == "both" and by[2]["source"] == "active" and by[3]["source"] == "active"
    assert by[3]["name"] == "Kees" and by[3]["reactions"] == 1 and by[1]["got_reactions"] == 2
    assert r["in_list"] == 1 and r["active_only"] == 2
    assert a.get("/api/search?q=kees").json["total"] == 1
    assert "Kees" in a.get(f"/api/people/export.csv?group_id={gid}").data.decode()


def test_interaction_network_and_exports(app):
    a, gid, uid, _ = _seed_activity(app)
    r = a.get(f"/api/network?group_id={gid}").json
    kinds = {(e["source"], e["target"], e["type"]) for e in r["edges"]}
    assert (2, 1, "reply") in kinds and (2, -1001234, "forward") in kinds
    assert (2, 1, "reaction") in kinds and (3, 1, "reaction") in kinds
    assert r["counts"] == {"reply": 1, "forward": 1, "reaction": 2}
    only = a.get(f"/api/network?group_id={gid}&kinds=reply").json
    assert {e["type"] for e in only["edges"]} == {"reply"}
    assert a.get("/api/network").json["total_edges"] == r["total_edges"]
    g = a.get(f"/api/network/export?group_id={gid}&format=graphml").data.decode()
    assert "<graphml" in g and "Nieuwskanaal" in g
    assert "Kees" in a.get(f"/api/network/export?group_id={gid}&format=edges").data.decode()
    assert "Nieuwskanaal" in a.get(f"/api/network/export?group_id={gid}&format=nodes").data.decode()


def test_media_is_served_and_removed_with_group(app):
    a, gid, uid, _ = _seed_activity(app)
    d = app.store.media_dir(uid, gid)
    d.mkdir(parents=True)
    (d / "10.jpg").write_bytes(b"\xff\xd8fakejpeg")
    with app.store.user(uid) as c:
        c.execute("INSERT INTO media VALUES(?,?,?,?,?)", (gid, 10, "photo", "10.jpg", 10))
    assert a.get(f"/api/messages/list?group_id={gid}&kind=media").json["rows"][0]["has_file"]
    r = a.get(f"/api/media?group_id={gid}&msg_id=10")
    assert r.status_code == 200 and r.data.startswith(b"\xff\xd8")
    assert "sandbox" in r.headers["Content-Security-Policy"] and "attachment" not in r.headers.get("Content-Disposition", "")
    # A document from a stranger (html/svg) is never shown inside the tool, only offered as a download.
    (d / "12.html").write_bytes(b"<script>alert(1)</script>")
    (d / "13.svg").write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
    with app.store.user(uid) as c:
        c.execute("INSERT INTO media VALUES(?,?,?,?,?)", (gid, 12, "document", "12.html", 26))
        c.execute("INSERT INTO media VALUES(?,?,?,?,?)", (gid, 13, "document", "13.svg", 60))
    for mid in (12, 13):
        r = a.get(f"/api/media?group_id={gid}&msg_id={mid}")
        assert r.mimetype == "application/octet-stream" and "attachment" in r.headers["Content-Disposition"]
        with app.store.user(uid) as c:
            c.execute("DELETE FROM media WHERE msg_id=?", (mid,))
    (d / "12.html").unlink(); (d / "13.svg").unlink()
    assert a.get(f"/api/media?group_id={gid}&msg_id=11").status_code == 404
    assert a.get(f"/api/media/summary?group_id={gid}").json["kinds"] == [{"kind": "photo", "count": 1, "saved": 1, "bytes": 10}]
    assert [m["id"] for m in a.get(f"/api/messages/list?group_id={gid}&kind=saved").json["rows"]] == [10]
    assert a.get(f"/api/messages/list?group_id={gid}&kind=media:photo").json["total"] == 1
    assert a.get(f"/api/messages/list?group_id={gid}&order=reacts").json["rows"][0]["id"] == 10
    assert a.get("/api/private/storage").json["media_bytes"] == 10
    b = user(app, "bob")
    assert b.get(f"/api/media?group_id={gid}&msg_id=10").status_code == 404
    a.post("/api/groups/delete", ids=[gid])
    assert not d.exists()


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    app = create_app(tmp_path / "d", registration="open", mode="accounts")
    a = user(app, "olduser")
    with app.store.auth() as x:
        uid = x.execute("SELECT uid FROM users").fetchone()[0]
    db = app.store.user_dir(uid) / "user.db"
    con = sqlite3.connect(db)
    con.executescript("DROP TABLE messages; CREATE TABLE messages(group_id INTEGER NOT NULL, msg_id INTEGER NOT NULL, "
                      "sender_id INTEGER, sender_name TEXT, sender_username TEXT, date TEXT, text TEXT, PRIMARY KEY(group_id, msg_id));")
    con.close()
    app2 = create_app(tmp_path / "d", registration="open", mode="accounts")
    with app2.store.user(uid) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
    assert {"reply_to", "fwd_id", "media", "reacts"} <= cols


def test_private_message_links(app):
    from app.storage import INSERT_MSG
    a = user(app, "alice")
    a.post("/api/private/add", groups=[{"key": "private:c:555", "title": "Besloten"}, {"key": "private:g:777", "title": "Klein"}])
    g = {x["telegram_link"]: x["id"] for x in a.get("/api/groups").json["groups"]}
    with app.store.auth() as x:
        uid = x.execute("SELECT uid FROM users").fetchone()[0]
    with app.store.user(uid) as c:
        for gid in g.values():
            c.execute(INSERT_MSG, (gid, 10, 1, "Jan", "", "2026-12-01T10:00", "hoi", None, None, "", "", "", 0))
    assert a.get(f"/api/messages/list?group_id={g['private:c:555']}").json["rows"][0]["link"] == "https://t.me/c/555/10"
    r = a.get(f"/api/messages/list?group_id={g['private:g:777']}").json
    assert r["rows"][0]["link"] is None and r["has_links"] is False


def test_fetch_stores_replies_forwards_reactions_and_media(app, monkeypatch):
    """Runs the real fetch code against a fake Telegram client."""
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS
    from telethon import types as T
    now = datetime.now(timezone.utc)
    jan = NS(first_name="Jan", last_name=None, username="jan7", id=1)
    piet = NS(first_name="Piet", last_name="B", username=None, id=2)
    chan = NS(title="Nieuwskanaal", username="nieuws", id=500)
    long_text = "Lange tekst over de demonstratie op zaterdag. " * 8

    def m(i, snd, text, **kw):
        base = dict(id=i, sender_id=snd.id, sender=snd, date=now, raw_text=text, action=None, reply_to=None, fwd_from=None,
                    forward=None, reactions=None, photo=None, voice=None, video_note=None, gif=None, video=None, audio=None,
                    sticker=None, poll=None, geo=None, contact=None, document=None, file=None)
        base.update(kw)
        return NS(**base)
    rx = T.MessageReactions(results=[T.ReactionCount(reaction=T.ReactionEmoji("👍"), count=2)], can_see_list=True,
                            recent_reactions=[T.MessagePeerReaction(peer_id=T.PeerUser(2), date=now, reaction=T.ReactionEmoji("👍"))])
    msgs = [
        m(3, piet, "eens", reply_to=T.MessageReplyHeader(reply_to_msg_id=1)),
        m(2, piet, "kijk", fwd_from=T.MessageFwdHeader(date=now, from_id=T.PeerChannel(500), channel_post=77), forward=NS(chat=chan, sender=None)),
        m(1, jan, long_text, reactions=rx, voice=True, file=NS(size=1000, ext=".ogg")),
    ]
    calls = []

    class Fake:
        async def get_entity(self, x):
            return NS(id=9, username="mijngroep", title="Mijn groep")

        async def get_messages(self, entity, limit):
            return NS(total=3)

        async def iter_messages(self, entity, limit=None):
            for x in msgs:
                yield x

        async def __call__(self, req):
            calls.append(req)
            return NS(users=[NS(id=3, username="kees", first_name="Kees", last_name=None)],
                      reactions=[T.MessagePeerReaction(peer_id=T.PeerUser(3), date=now, reaction=T.ReactionEmoji("🔥"))], next_offset=None)

        async def download_media(self, msg, file=None, thumb=None):
            with open(file, "wb") as f:
                f.write(b"OggS")
            return file

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    import time
    assert a.post("/api/jobs/messages", group_id=gid, limit=100, reactions=True,
                  media={"kinds": ["voice"], "max_mb": 5}).status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status").json["running"]:
            break
        time.sleep(0.1)
    st = a.get("/api/jobs/status").json
    assert not st["error"], st
    rows = {r["id"]: r for r in a.get(f"/api/messages/list?group_id={gid}").json["rows"]}
    assert rows[1]["text"] == long_text.strip() and rows[1]["reacts"] == 2 and rows[1]["has_file"]
    assert rows[3]["reply_to"] == 1 and rows[3]["reply_name"] == "Jan"
    assert rows[2]["fwd_name"] == "Nieuwskanaal" and rows[2]["fwd_link"] == "https://t.me/nieuws/77"
    assert rows[1]["link"] == "https://t.me/mijngroep/1"
    ppl = {d["telegram_id"]: d for d in a.get(f"/api/people?group_id={gid}").json["rows"]}
    assert ppl[3]["name"] == "Kees" and ppl[3]["reactions"] == 1 and ppl[2]["reactions"] == 1
    assert len(calls) == 1
    assert a.get(f"/api/media?group_id={gid}&msg_id=1").data == b"OggS"
    # Later Telegram blocks the group (copyright): text is replaced by a notice. The saved real text must stay.
    notice = "This message couldn't be displayed on your device due to copyright infringement."
    blocked = [T.RestrictionReason(platform="all", reason="copyright", text=notice)]
    msgs[:] = [m(3, piet, notice, restriction_reason=blocked), m(4, piet, notice, restriction_reason=blocked)]
    assert a.post("/api/jobs/messages", group_id=gid, limit=100).status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status").json["running"]:
            break
        time.sleep(0.1)
    st = a.get("/api/jobs/status").json
    assert any("geblokkeerd" in x or "blocked" in x for x in st["log"]), st["log"]
    rows = {r["id"]: r for r in a.get(f"/api/messages/list?group_id={gid}").json["rows"]}
    assert rows[3]["text"] == "eens" and rows[4]["text"] == notice


def _wait(a, jid=None, n=80):
    import time
    for _ in range(n):
        st = a.get("/api/jobs/status" + (f"?id={jid}" if jid else "")).json
        if not st["running"]:
            return st
        time.sleep(0.1)
    return st


def _uid(app, name):
    with app.store.auth() as a:
        return a.execute("SELECT uid FROM users WHERE username=?", (name,)).fetchone()[0]


def test_parallel_jobs_cancel_one_and_limit(app, monkeypatch):
    import asyncio
    import time

    async def slow_fetch(creds, store, uid, gid, limit, log, progress, cancelled, **kw):
        log("log.processed", gid)
        while not cancelled():
            await asyncio.sleep(0.02)
    monkeypatch.setattr(tg, "fetch_messages", slow_fetch)
    monkeypatch.setattr(tg, "get_creds", lambda c, v: {"api_id": 1, "api_hash": "x", "session": ""})
    a = user(app, "alice")
    a.post("/api/groups", links="t.me/groepaaa\nt.me/groepbbb\nt.me/groepccc\nt.me/groepddd")
    ids = sorted(g["id"] for g in a.get("/api/groups").json["groups"])
    j1 = a.post("/api/jobs/messages", group_id=ids[0]).json["job_id"]
    j2 = a.post("/api/jobs/messages", group_id=ids[1]).json["job_id"]
    assert j1 != j2
    assert a.post("/api/jobs/messages", group_id=ids[0]).status_code == 409  # same group twice
    j3 = a.post("/api/jobs/messages", group_id=ids[2]).json["job_id"]
    j4 = a.post("/api/jobs/messages", group_id=ids[3]).json["job_id"]  # a 4th group runs alongside too
    lst = a.get("/api/jobs/list").json["jobs"]
    assert j4 and sum(j["running"] for j in lst) == 4 and all(j["label"].startswith("Fetch messages: ") for j in lst)
    assert a.get(f"/api/jobs/status?kind=messages&key=messages:{ids[1]}").json["id"] == j2
    a.post("/api/jobs/cancel", id=j1)
    st = _wait(a, j1)
    assert not st["running"] and st["cancelled"]
    assert a.get(f"/api/jobs/status?id={j2}").json["running"]
    assert a.post("/api/jobs/messages", group_id=ids[0]).status_code == 200  # this group can be fetched again
    a.post("/api/jobs/cancel")
    for j in (j2, j3, j4):
        _wait(a, j)
    a.post("/api/jobs/forget")
    assert a.get("/api/jobs/list").json["jobs"] == [] or all(j["running"] for j in a.get("/api/jobs/list").json["jobs"])
    time.sleep(0.2)


def test_service_messages_become_changes_and_only_new(app, monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS
    from telethon import types as T
    now = datetime.now(timezone.utc)
    jan = T.User(id=1, first_name="Jan", access_hash=111)
    piet = T.User(id=2, first_name="Piet", access_hash=222)
    base = dict(reply_to=None, fwd_from=None, forward=None, reactions=None, photo=None, voice=None, video_note=None, gif=None,
                video=None, audio=None, sticker=None, poll=None, geo=None, contact=None, document=None, file=None, raw_text="")
    msgs = [NS(id=12, sender_id=1, sender=jan, date=now, action=T.MessageActionChatEditTitle(title="Nieuwe naam"), **base),
            NS(id=11, sender_id=1, sender=jan, date=now, action=T.MessageActionChatAddUser(users=[2]), action_entities=[piet], **base),
            NS(id=10, sender_id=2, sender=piet, date=now, action=T.MessageActionChatJoinedByLink(inviter_id=1), **base),
            NS(id=9, sender_id=2, sender=piet, date=now, action=None, **dict(base, raw_text="hallo"))]
    seen_kw = []

    class Fake:
        async def get_entity(self, x):
            return NS(id=9, username="mijngroep", title="Mijn groep")

        async def get_messages(self, entity, limit):
            return NS(total=4)

        async def iter_messages(self, entity, limit=None, **kw):
            seen_kw.append(kw)
            for x in msgs:
                if x.id > kw.get("min_id", 0):
                    yield x

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    assert not _wait(a, a.post("/api/jobs/messages", group_id=gid, limit=100).json["job_id"])["error"]
    ch = a.get(f"/api/changes?group_id={gid}").json
    kinds = sorted((r["kind"], r["who"], r["detail"]) for r in ch["rows"])
    assert ("title", "Jan", "Nieuwe naam") in kinds
    assert ("joined", "Piet", "Jan") in kinds   # added by Jan
    assert ("joined", "Piet", "") in kinds      # joined via link
    assert all(r["link"] == f"https://t.me/mijngroep/{r['msg_id']}" for r in ch["rows"])
    assert "Joined" in a.get(f"/api/changes/export.csv?group_id={gid}").data.decode("utf-8")
    # only new: passes min_id = highest stored message id
    msgs.insert(0, NS(id=13, sender_id=2, sender=piet, date=now, action=None, **dict(base, raw_text="nieuw")))
    r = a.post("/api/jobs/messages", group_id=gid, only_new=True)
    assert r.status_code == 200
    st = _wait(a, r.json["job_id"])
    assert seen_kw[-1] == {"min_id": 9} and not st["error"]
    assert a.get(f"/api/messages/list?group_id={gid}").json["total"] == 2
    with app.store.user(_uid(app, "alice")) as c:
        assert dict(c.execute("SELECT telegram_user_id, access_hash FROM hashes").fetchall()) == {2: 222}


def test_update_groups_records_changes(app, monkeypatch):
    from types import SimpleNamespace as NS
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    uid = _uid(app, "alice")
    with app.store.user(uid) as c:
        c.execute("UPDATE groups SET title='Oud', about='oude tekst', members_count=3, status_message='st.all|2|2' WHERE id=?", (gid,))
        c.executemany("INSERT INTO members(group_id,telegram_user_id,username,first_name) VALUES(?,?,?,?)",
                      [(gid, 1, "een", "Een"), (gid, 2, "twee", "Twee")])
    users = [NS(id=2, username="twee", first_name="Twee", last_name=None, access_hash=22, min=False),
             NS(id=3, username="drie", first_name="Drie", last_name=None, access_hash=33, min=False)]

    class Fake:
        async def get_entity(self, x):
            return NS(id=9, username="mijngroep", title="Nieuw", participants_count=2)

        async def __call__(self, req):
            return NS(full_chat=NS(participants_count=2, about="nieuwe tekst"))

        async def iter_participants(self, entity, **kw):
            for u in users:
                yield u

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    assert not _wait(a, a.post("/api/jobs/update", ids=[gid]).json["job_id"])["error"]
    rows = a.get(f"/api/changes?group_id={gid}").json["rows"]
    got = {(r["kind"], r["who_id"]) for r in rows}
    assert {("title", None), ("about", None), ("count", None), ("joined", 3), ("left", 1)} <= got
    assert next(r for r in rows if r["kind"] == "left")["who"] == "Een"
    with app.store.user(uid) as c:
        assert sorted(r[0] for r in c.execute("SELECT telegram_user_id FROM members WHERE group_id=?", (gid,))) == [2, 3]
        assert c.execute("SELECT about FROM groups WHERE id=?", (gid,)).fetchone()[0] == "nieuwe tekst"
        assert dict(c.execute("SELECT * FROM hashes").fetchall()) == {2: 22, 3: 33}


def test_patterns_storage_and_evidence(app):
    from app.storage import INSERT_MSG, pack
    a = user(app, "alice")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    uid = _uid(app, "alice")
    texts = {1: "mail info@voorbeeld.nl of bel +31 6 12345678",
             2: "btc bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq en eth 0x52908400098527886E0F7030069857D2E4169EE7 " * 3,
             3: "kom erbij https://t.me/+AbCdEfGhIjKlMnOp en https://example.org/pagina",
             4: "nog een keer INFO@voorbeeld.nl"}
    with app.store.user(uid) as c:
        c.executemany(INSERT_MSG, [(gid, i, 100 + i, f"P{i}", "", f"2026-12-0{i}T10:00:00+01:00", pack(t), None, None, "", "", "photo" if i == 1 else "", 0)
                                   for i, t in texts.items()])
        md = app.store.media_dir(uid, gid)
        md.mkdir(parents=True)
        (md / "1.jpg").write_bytes(b"\xff\xd8jpegdata")
        c.execute("INSERT INTO media VALUES(?,?,?,?,?)", (gid, 1, "photo", "1.jpg", 10))
    r = a.get(f"/api/patterns?group_id={gid}").json
    vals = {(x["type"], x["value"]): x for x in r["rows"]}
    assert vals[("email", "info@voorbeeld.nl")]["count"] == 2 and vals[("email", "info@voorbeeld.nl")]["senders"] == 2
    assert ("phone", "+31 6 12345678") in vals
    assert vals[("crypto", "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq")]["coin"] == "BTC"
    assert vals[("crypto", "0x52908400098527886E0F7030069857D2E4169EE7")]["coin"] == "ETH/EVM"
    assert ("invite", "https://t.me/+AbCdEfGhIjKlMnOp") in vals and ("url", "https://example.org/pagina") in vals
    assert not any(t == "tglink" for t, _ in vals)
    assert a.get(f"/api/patterns?group_id={gid}&types=email").json["total"] == 1
    assert b"info@voorbeeld.nl" in a.get("/api/patterns/export.csv").data
    # evidence
    o = a.get(f"/api/messages/one?group_id={gid}&msg_id=1").json
    assert o["link"] == "https://t.me/mijngroep/1" and len(o["sha256"]) == 64 and not o["private"]
    html = a.get(f"/api/messages/evidence.html?group_id={gid}&msg_id=1").data.decode()
    assert "info@voorbeeld.nl" in html and o["sha256"] in html and "data:image/jpeg;base64," in html
    assert a.get(f"/api/messages/one?group_id={gid}&msg_id=99").status_code == 404
    # storage overview + delete photos only
    ov = a.get("/api/storage/overview").json
    g = next(x for x in ov["groups"] if x["id"] == gid)
    assert g["messages"] == 4 and g["media"]["photo"] == {"files": 1, "bytes": 10} and ov["kinds"]["photo"]["files"] == 1
    assert a.post("/api/storage/delete", group_ids=[gid], what=[]).status_code == 400
    r = a.post("/api/storage/delete", group_ids=[gid], what=["photo"]).json
    assert r["files"] == 1 and not (app.store.media_dir(uid, gid) / "1.jpg").exists()
    ov = a.get("/api/storage/overview").json
    g = next(x for x in ov["groups"] if x["id"] == gid)
    assert g["media"]["photo"]["files"] == 0 and g["messages"] == 4
    a.post("/api/storage/delete", group_ids=[gid], what=["messages"])
    assert a.get(f"/api/messages/list?group_id={gid}").json["total"] == 0


def test_private_evidence_has_app_link(app):
    from app.storage import INSERT_MSG
    a = user(app, "alice")
    uid = _uid(app, "alice")
    with app.store.user(uid) as c:
        c.execute("INSERT INTO groups(telegram_link,title,is_channel,tg_id) VALUES('private:c:5991326511','Geheim',1,5991326511)")
        gid = c.execute("SELECT id FROM groups").fetchone()[0]
        c.execute(INSERT_MSG, (gid, 9, 1, "Jan", "", "2026-12-08T09:00:00+01:00", "hoi", None, None, "", "", "", 0))
    o = a.get(f"/api/messages/one?group_id={gid}&msg_id=9").json
    assert o["private"] and o["link"] == "https://t.me/c/5991326511/9" and o["app_link"] == "tg://privatepost?channel=5991326511&post=9"
    assert "account that is a member" in a.get(f"/api/messages/evidence.html?group_id={gid}&msg_id=9").data.decode()


def test_resolve_user_uses_stored_hash_first(app):
    import asyncio
    from types import SimpleNamespace as NS
    from telethon import types as T
    user(app, "alice")
    uid = _uid(app, "alice")
    with app.store.user(uid) as c:
        c.execute("INSERT INTO hashes VALUES(42, 4242)")
    calls = []

    class Fake:
        async def get_entity(self, x):
            calls.append(x)
            if isinstance(x, T.InputPeerUser) and x.access_hash == 4242:
                return NS(id=42, first_name="Snel")
            raise ValueError("no")

        async def iter_participants(self, *a, **k):
            raise AssertionError("should not scan member lists")
            yield

    u = asyncio.run(tg._resolve_user(Fake(), app.store, uid, 42, lambda *m: None, lambda: False))
    assert u.first_name == "Snel" and len(calls) == 1


def test_private_read_runs_members_and_messages_per_group(app, monkeypatch):
    calls = []

    async def fake_update(creds, store, uid, ids, log, progress, cancelled):
        calls.append(("members", ids[0]))

    async def fake_fetch(creds, store, uid, gid, limit, log, progress, cancelled, **kw):
        calls.append(("messages", gid, limit, kw["days"], kw["media"]["kinds"]))
    monkeypatch.setattr(tg, "update_groups", fake_update)
    monkeypatch.setattr(tg, "fetch_messages", fake_fetch)
    monkeypatch.setattr(tg, "get_creds", lambda c, v: {})
    a = user(app, "alice")
    uid = _uid(app, "alice")
    with app.store.user(uid) as c:
        c.execute("INSERT INTO groups(telegram_link,title) VALUES('private:c:1','Een'),('private:c:2','Twee')")
    assert a.post("/api/jobs/private_read", ids=[1, 2], messages=False, members=False).status_code == 400
    r = a.post("/api/jobs/private_read", ids=[1, 2], messages=True, members=True, limit=1000, days=7, media={"kinds": ["photo"]})
    st = _wait(a, r.json["job_id"])
    assert not st["error"] and st["label"] == "Private groups: 2 groups"
    assert calls == [("members", 1), ("messages", 1, 1000, 7, ["photo"]), ("members", 2), ("messages", 2, 1000, 7, ["photo"])]


def test_interactions_show_messages_behind_a_connection(app):
    from app.storage import INSERT_MSG
    a = user(app, "alice")
    a.post("/api/groups", links="t.me/mijngroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    uid = _uid(app, "alice")
    with app.store.user(uid) as c:
        rows = [(gid, 1, 10, "Jan", "jan", "2026-12-01T10:00:00+01:00", "hoi", None, None, "", "", "", 2),
                (gid, 2, 20, "Piet", "", "2026-12-01T11:00:00+01:00", "eens", 1, None, "", "", "", 0),
                (gid, 3, 20, "Piet", "", "2026-12-01T12:00:00+01:00", "kijk", None, -100500, "Kanaal", "https://t.me/kanaal/7", "", 0),
                (gid, 4, 30, "Kees", "", "2026-12-01T13:00:00+01:00", "ok", None, None, "", "", "", 0)]
        c.executemany(INSERT_MSG, rows)
        c.executemany("INSERT INTO reactions VALUES(?,?,?,?)", [(gid, 1, 20, "👍"), (gid, 1, 20, "🔥"), (gid, 4, 20, "❤")])
        c.execute("INSERT INTO people VALUES(20,'piet20','Piet')")
    r = a.get(f"/api/interactions?group_id={gid}&type=reaction&source=20").json
    assert r["total"] == 2 and {x["id"]: x["emoji"] for x in r["rows"]} == {1: "👍 🔥", 4: "❤"}
    assert r["rows"][0]["link"].startswith("https://t.me/mijngroep/")
    r = a.get(f"/api/interactions?group_id={gid}&type=reaction&source=20&target=10").json
    assert [x["id"] for x in r["rows"]] == [1]
    r = a.get(f"/api/interactions?group_id={gid}&type=reply&source=20&target=10").json
    assert [x["id"] for x in r["rows"]] == [2]
    r = a.get(f"/api/interactions?type=forward&source=20&target=-100500").json
    assert [x["id"] for x in r["rows"]] == [3] and r["rows"][0]["group_id"] == gid
    assert a.get(f"/api/interactions?type=bogus&source=20").status_code == 400
    o = a.get(f"/api/messages/one?group_id={gid}&msg_id=1&reactor=20").json
    assert o["reaction"] == {"user_id": 20, "name": "Piet", "username": "piet20", "emoji": "👍 🔥"}
    plain = a.get(f"/api/messages/one?group_id={gid}&msg_id=1").json
    assert plain["reaction"] is None and plain["sha256"] != o["sha256"]
    assert "Reaction by" in a.get(f"/api/messages/evidence.html?group_id={gid}&msg_id=1&reactor=20").data.decode()


def test_video_saved_as_preview_image(app, tmp_path):
    import asyncio
    from types import SimpleNamespace as NS
    got = {}

    class Fake:
        async def download_media(self, m, file=None, thumb=None):
            got["thumb"], got["file"] = thumb, file
            open(file, "wb").write(b"jpg")
            return file
    m = NS(id=5, photo=None, file=NS(size=500 * 1024 * 1024, ext=".mp4"))
    r = asyncio.run(tg.download_one(Fake(), m, "video", {"video"}, tmp_path, 20 * 1024 * 1024, True, True, lambda *a: None))
    assert r == ("5.jpg", 3) and got["thumb"] == -1   # big video, but only the preview image is saved
    r = asyncio.run(tg.download_one(Fake(), m, "video", {"video"}, tmp_path, 20 * 1024 * 1024, True, False, lambda *a: None))
    assert r is None                                   # full video is over the size limit


def test_deep_member_search_finds_more_and_can_continue(app, monkeypatch):
    import json
    from types import SimpleNamespace as NS
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="t.me/grotegroep")
    gid = a.get("/api/groups").json["groups"][0]["id"]
    uid = _uid(app, "alice")
    # 400 members; names start with a, b or c. "a" alone gives >180 hits, so it must search "aa", "ab", ... too.
    people = [NS(id=i, username=None, first_name=("a" + "abc"[i % 3] if i < 300 else "bc"[i % 2]) + f"x{i}", last_name=None,
                 access_hash=i, min=False) for i in range(1, 401)]
    with app.store.user(uid) as c:
        c.execute("UPDATE groups SET members_count=400, visible_members_count=10, status_message='st.partial|10|400' WHERE id=?", (gid,))
        c.executemany("INSERT INTO members(group_id,telegram_user_id,first_name) VALUES(?,?,?)", [(gid, i, "x") for i in range(1, 11)])
    searches = []
    stop_after = {"n": 5}

    class Fake:
        async def get_entity(self, x):
            return NS(id=9, username="grotegroep", title="Grote groep")

        async def __call__(self, req):
            return NS(full_chat=NS(participants_count=400))

        async def iter_participants(self, entity, search=""):
            searches.append(search)
            for u in [u for u in people if u.first_name.startswith(search)][:200]:  # Telegram cuts every search off
                yield u

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    import asyncio
    # first run: stop after a few searches (like pressing Cancel), state is remembered
    n = {"i": 0}

    def cancelled():
        return len(searches) >= stop_after["n"]
    asyncio.run(tg.deep_members({}, app.store, uid, gid, lambda *m: None, lambda a_, b: None, cancelled, pause=0))
    with app.store.user(uid) as c:
        st = json.loads(c.execute("SELECT deep_state FROM groups WHERE id=?", (gid,)).fetchone()[0])
    assert st["done"] >= 1 and st["queue"]
    first = len(searches)
    # second run via the API continues where it stopped and finds everyone
    monkeypatch.setattr(tg, "deep_members", tg.deep_members)
    r = a.post("/api/jobs/deep_members", group_id=gid, pause=0.5)
    jid = r.json["job_id"]
    stop_after["n"] = 10 ** 9
    st = _wait(a, jid, n=300)
    assert not st["error"], st
    assert "" not in searches[first:]          # did not start over
    assert "aa" in searches and "ab" in searches   # went one letter deeper where needed
    g = a.get("/api/groups").json["groups"][0]
    assert g["visible_members_count"] == 400 and g["deep_started"]
    with app.store.user(uid) as c:
        assert c.execute("SELECT COUNT(*) FROM hashes").fetchone()[0] == 390


def test_discover_logs_short_query_and_hits(monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS

    class TooShort(Exception):
        pass

    class Fake:
        async def __call__(self, req):
            if len(req.q) < 3:
                raise TooShort("QUERY_TOO_SHORT")
            return NS(chats=[])

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    logs = []
    asyncio.run(tg.discover({}, ["ka"], lambda *m: logs.append(m), lambda a, b: None, lambda: False))
    assert ("log.query_too_short", "ka") in logs
    assert ("log.query_hits", "ka", 0, 0) in logs


def test_discover_also_searches_messages_in_groups(monkeypatch):
    import asyncio
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS
    from telethon import functions, types
    grp = types.Channel(id=77, title="Honden", photo=types.ChatPhotoEmpty(), date=datetime.now(timezone.utc), username="jodenwe", megagroup=True)
    seen = []

    class Fake:
        async def __call__(self, req):
            seen.append((type(req).__name__, req.q, getattr(req, "groups_only", None)))
            return NS(chats=[grp] if isinstance(req, functions.messages.SearchGlobalRequest) else [])

        async def iter_messages(self, entity, limit, reverse):
            yield NS(date=datetime.now(timezone.utc), raw_text="hoi", text="")

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    rows = asyncio.run(tg.discover({}, ["jo"], lambda *m: None, lambda a, b: None, lambda: False))
    assert [r["group_name"] for r in rows] == ["Honden"]
    assert ("SearchGlobalRequest", "jo", True) in seen and ("SearchRequest", "jo", None) in seen


def test_discover_guesses_links(monkeypatch):
    import asyncio
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS
    from telethon import functions, types
    from telethon.errors import FloodWaitError
    grp = types.Channel(id=88, title="Honden", photo=types.ChatPhotoEmpty(), date=datetime.now(timezone.utc), username="jodenwe", megagroup=True)
    resolved = []

    class Fake:
        async def __call__(self, req):
            if isinstance(req, functions.contacts.ResolveUsernameRequest):
                resolved.append(req.username)
                if req.username == "jodenwe":
                    return NS(chats=[grp], users=[])
                raise ValueError("not occupied")
            return NS(chats=[])

        async def iter_messages(self, entity, limit, reverse):
            yield NS(date=datetime.now(timezone.utc), raw_text="hoi", text="")

        async def iter_dialogs(self):
            return
            yield

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    logs = []
    rows = asyncio.run(tg.discover({}, ["joden"], lambda *m: logs.append(m), lambda a, b: None, lambda: False, guess=True))
    assert [r["group_name"] for r in rows] == ["Honden"]
    assert "jodenwe" in resolved and len(resolved) <= tg.GUESS_CAP
    assert any(m[0] == "log.guess_done" and "@jodenwe" in m[3] for m in logs)
    assert asyncio.run(tg.discover({}, ["joden"], lambda *m: None, lambda a, b: None, lambda: False)) == []


def test_discover_keeps_group_without_readable_messages(monkeypatch):
    import asyncio
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace as NS
    from telethon import types
    new = types.Channel(id=91, title="Honden", photo=types.ChatPhotoEmpty(), date=datetime.now(timezone.utc) - timedelta(days=1), username="jodenwe", megagroup=True)
    old = types.Channel(id=92, title="Honden oud", photo=types.ChatPhotoEmpty(), date=datetime.now(timezone.utc) - timedelta(days=90), username="hondenoud", megagroup=True)

    class Fake:
        async def __call__(self, req):
            return NS(chats=[new, old])

        async def iter_messages(self, entity, limit, reverse):
            return
            yield

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    rows = asyncio.run(tg.discover({}, ["honden"], lambda *m: None, lambda a, b: None, lambda: False, keep_old=True))
    assert {r["group_name"]: r["old"] for r in rows} == {"Honden": 0, "Honden oud": 1}


def test_resolve_entity_falls_back_to_dialogs_on_flood():
    import asyncio
    from types import SimpleNamespace as NS
    from telethon.errors import FloodWaitError
    grp = NS(id=5, username="Kerngroep")

    class Fake:
        async def get_entity(self, link):
            raise FloodWaitError(request=None, capture=34000)

        async def iter_dialogs(self):
            yield NS(entity=NS(id=1, username="other"))
            yield NS(entity=grp)

    assert asyncio.run(tg.resolve_entity(Fake(), "https://t.me/kerngroep")) is grp


def test_shared_links_found_in_messages(app, monkeypatch):
    import asyncio, time
    from types import SimpleNamespace as NS
    from app.storage import INSERT_MSG, pack
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31612345678")
    a.post("/api/groups", links="https://t.me/huisjes")
    uid = None
    with app.store.auth() as c:
        uid = c.execute("SELECT uid FROM users").fetchone()[0]
    with app.store.user(uid) as c:
        gid = c.execute("SELECT id FROM groups").fetchone()[0]
        c.execute("UPDATE groups SET title='Huisjes', username='huisjes' WHERE id=?", (gid,))
        rows = [(gid, 1, 7, "Jan", "jan", "2026-12-10T08:12:00+01:00", pack("Kom erbij: https://t.me/jodenwe !"), None, None, None, None, None, 0),
                (gid, 2, 8, "Piet", "", "2026-12-10T09:00:00+01:00", pack("ook t.me/jodenwe en t.me/+AbCdEfGhIjKl en t.me/huisjes/5"), None, None, None, None, None, 0),
                (gid, 3, 8, "Piet", "", "2026-12-10T09:01:00+01:00", pack("x" * 300 + " https://t.me/hondenclub"), None, None, None, None, None, 0)]
        c.executemany(INSERT_MSG, rows)
    r = a.get("/api/discover/shared?keywords=").json["rows"]
    keys = {x["key"]: x for x in r}
    assert set(keys) == {"jodenwe", "+AbCdEfGhIjKl", "hondenclub"}
    assert keys["jodenwe"]["count"] == 2 and keys["jodenwe"]["first"] == "2026-12-10 08:12"
    assert keys["jodenwe"]["example"]["group"] == "Huisjes" and keys["jodenwe"]["example"]["msg_link"].startswith("https://t.me/huisjes/")
    assert [x["key"] for x in a.get("/api/discover/shared?keywords=joden").json["rows"]] == ["jodenwe"]
    assert len(a.get(f"/api/discover/shared?keywords=&group={gid}").json["rows"]) == 3
    assert a.get(f"/api/discover/shared?keywords=&group={gid + 99}").json["rows"] == []

    class Fake:
        async def __call__(self, req):
            if getattr(req, "username", None) == "jodenwe":
                return NS(chats=[NS(id=1, title="Honden", participants_count=12, broadcast=False, __class__=None)], users=[])
            raise ValueError("x")

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    monkeypatch.setattr(tg, "is_group_like", lambda e: True)
    monkeypatch.setattr(tg, "LOOKUP_PAUSE", 0)
    assert a.post("/api/jobs/discover", keywords="honden").status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status?kind=discover").json["running"]:
            break
        time.sleep(0.1)
    r = {x["key"]: x for x in a.get("/api/discover/shared?keywords=honden").json["rows"]}
    assert r["jodenwe"]["title"] == "Honden" and r["jodenwe"]["members"] == 12 and "hondenclub" in r
    assert a.post("/api/discover/add_link", link="https://t.me/jodenwe").json["group_id"]
    assert "jodenwe" not in {x["key"] for x in a.get("/api/discover/shared").json["rows"]}


def test_mail_cycle_includes_shared_links(app, monkeypatch):
    import threading
    from app import jobs as jobs_mod
    from app.storage import INSERT_MSG, pack
    a = user(app, "alice")
    a.post("/api/groups", links="https://t.me/huisjes")
    with app.store.auth() as c:
        uid = c.execute("SELECT uid FROM users").fetchone()[0]
    with app.store.user(uid) as c:
        gid = c.execute("SELECT id FROM groups").fetchone()[0]
        c.execute(INSERT_MSG, (gid, 1, 7, "Jan", "jan", "2026-12-10T08:12:00+01:00", pack("https://t.me/jodenwe"), None, None, None, None, None, 0))
    fetched, sent = [], []

    async def fake_discover(*a_, **k):
        return []

    async def fake_fetch(creds, store, uid_, gid_, limit, *a_, **k):
        fetched.append((gid_, k.get("only_new")))

    async def fake_names(*a_, **k):
        return 0
    monkeypatch.setattr(tg, "discover", fake_discover)
    monkeypatch.setattr(tg, "fetch_messages", fake_fetch)
    monkeypatch.setattr(tg, "get_creds", lambda c, v: {})
    monkeypatch.setattr(jobs_mod.shared, "refresh_names", fake_names)
    monkeypatch.setattr(jobs_mod, "send_mail", lambda cfg, subj, body: sent.append((subj, body)))
    updated = []

    async def fake_update(creds, store, uid_, gids, *a_):
        updated.append(gids)
        with store.user(uid_) as c:
            c.execute("INSERT INTO changes(group_id,at,kind,detail,who) VALUES(?,?,?,?,?)", (gids[0], "2026-12-10T10:00", "title", "Huisjes 2", ""))
    monkeypatch.setattr(tg, "update_groups", fake_update)
    with app.store.user(uid) as c:
        c.execute("INSERT INTO changes(group_id,at,kind,detail,who) VALUES(?,?,?,?,?)", (gid, "2026-12-01T10:00", "about", "oud", ""))
    cfg = {"keywords": [], "lang": "nl"}
    app.jobs.mail_baseline(uid, cfg)
    assert app.jobs._mail_cycle(uid, None, cfg, threading.Event())[0] == "plan.sent2"
    body = sent[-1][1]
    assert fetched[-1] == (gid, True) and "jodenwe" in body and "Huisjes 2" in body and "oud" not in body
    assert "1 nieuwe groepen, 1 wijzigingen" in sent[-1][0] and "Telegram-zoeken" not in body
    n = len(sent)
    assert app.jobs._mail_cycle(uid, None, cfg, threading.Event()) == ("plan.nothing",)
    assert len(sent) == n and len(updated) == 1

    # Only changes ticked: no message fetching, no shared-links section.
    fetched.clear()
    cfg["send_shared"] = False
    with app.store.user(uid) as c:
        c.execute("INSERT INTO changes(group_id,at,kind,detail,who) VALUES(?,?,?,?,?)", (gid, "2026-12-10T11:00", "title", "Huisjes 3", ""))
    app.jobs._mail_cycle(uid, None, cfg, threading.Event())
    assert not fetched and "Huisjes 3" in sent[-1][1] and "gedeeld" not in sent[-1][1].lower()


def test_mail_config_toggles(app):
    a = user(app, "alice")
    base = dict(method="smtp", receiver_email="ik@bedrijf.nl", smtp_host="h", smtp_user="u", smtp_from="f@x.nl", smtp_password="p")
    assert a.post("/api/mail/config", send_changes=False, send_shared=False, **base).status_code == 400
    assert a.post("/api/mail/config", send_changes=True, send_shared=False, **base).status_code == 200
    c = a.get("/api/mail/config").json["config"]
    assert c["send_changes"] is True and c["send_shared"] is False


def test_merge_senders_only_for_incomplete_groups(app):
    from app.storage import INSERT_MSG, pack
    a = user(app, "alice")
    a.post("/api/groups", links="https://t.me/huisjes\nhttps://t.me/vol")
    with app.store.auth() as c:
        uid = c.execute("SELECT uid FROM users").fetchone()[0]
    with app.store.user(uid) as c:
        g1, g2 = [r[0] for r in c.execute("SELECT id FROM groups ORDER BY id")]
        c.execute("UPDATE groups SET members_count=100 WHERE id=?", (g1,))
        c.execute("UPDATE groups SET members_count=1 WHERE id=?", (g2,))
        c.execute("INSERT INTO members(group_id,telegram_user_id,first_name) VALUES(?,?,?)", (g1, 1, "A"))
        c.execute("INSERT INTO members(group_id,telegram_user_id,first_name) VALUES(?,?,?)", (g2, 1, "A"))
        for gid in (g1, g2):
            for mid, sid in ((1, 1), (2, 7), (3, 8), (4, 7), (5, -1001)):
                c.execute(INSERT_MSG, (gid, mid, sid, f"P{sid}", "", "2026-12-10T08:00", pack("hoi"), None, None, None, None, None, 0))
    assert tg.merge_senders(app.store, uid, g1) == 2
    assert tg.merge_senders(app.store, uid, g2) == 0
    assert tg.merge_senders(app.store, uid, g1) == 0
    with app.store.user(uid) as c:
        assert c.execute("SELECT visible_members_count FROM groups WHERE id=?", (g1,)).fetchone()[0] == 3
        assert c.execute("SELECT COUNT(*) FROM members WHERE group_id=?", (g2,)).fetchone()[0] == 1


def test_mail_config_group(app):
    a = user(app, "alice")
    a.post("/api/groups", links="https://t.me/huisjes")
    gid = a.get("/api/mail/config").json["groups"][0]["id"]
    base = dict(method="smtp", receiver_email="ik@bedrijf.nl", smtp_host="h", smtp_user="u", smtp_from="f@x.nl", smtp_password="p")
    assert a.post("/api/mail/config", mail_group=str(gid), **base).status_code == 200
    assert a.get("/api/mail/config").json["config"]["mail_group"] == gid
    assert a.post("/api/mail/config", mail_group="", **base).status_code == 200
    assert a.get("/api/mail/config").json["config"]["mail_group"] is None


def test_phone_check_finds_saves_and_keeps_own_contacts(app, monkeypatch):
    import time
    from types import SimpleNamespace as NS
    from telethon import functions as F, types

    calls = []

    class Fake:
        async def __call__(self, req):
            calls.append(type(req).__name__)
            if isinstance(req, F.contacts.GetContactsRequest):
                return NS(users=[NS(id=99)])
            if isinstance(req, F.contacts.ImportContactsRequest):
                ph = req.contacts[0].phone
                if ph == "+31612345678":
                    return NS(users=[NS(id=1, access_hash=5, first_name="Jan", last_name="Jansen", username="jan7", photo=None,
                                        status=types.UserStatusRecently())])
                if ph == "+31611111111":
                    return NS(users=[NS(id=99, access_hash=6, first_name="Eigen", last_name=None, username=None, photo=None, status=None)])
                return NS(users=[])
            if isinstance(req, F.contacts.DeleteContactsRequest):
                return NS(users=[])
            u = NS(id=req.id.id if hasattr(req.id, "id") else 1, first_name="Jan", last_name="Jansen", username="jan7", photo=None,
                   status=types.UserStatusRecently(), phone="31612345678")
            return NS(full_user=NS(about="Bio hier", common_chats_count=2, birthday=None), users=[])

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    monkeypatch.setattr(tg, "PHONE_PAUSE", 0)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31600000000")
    assert a.post("/api/jobs/phones", phones="geen nummer").status_code == 400
    r = a.post("/api/jobs/phones", phones="+31 6 1234 5678\n0031611111111, +31699999999; onzin")
    assert r.status_code == 200 and r.json["count"] == 3 and r.json["invalid"] == ["onzin"]
    for _ in range(50):
        if not a.get("/api/jobs/status?kind=phones").json["running"]:
            break
        time.sleep(0.1)
    st = a.get("/api/jobs/status?kind=phones").json
    assert not st["error"], st
    rows = {x["phone"]: x for x in a.get("/api/phones").json["rows"]}
    assert rows["+31612345678"]["found"] and rows["+31612345678"]["name"] == "Jan Jansen" and rows["+31612345678"]["about"] == "Bio hier"
    assert not rows["+31699999999"]["found"]
    # only the new contact is removed, never an existing contact of the account (id 99)
    assert calls.count("DeleteContactsRequest") == 1
    # found accounts appear under Users and open with their profile
    assert any(u["telegram_id"] == 1 and u["has_profile"] for u in a.get("/api/users?q=1").json["rows"])
    assert a.get("/api/users/detail?telegram_id=1").json["profile"]["about"] == "Bio hier"
    csv = a.get("/api/phones/export.csv")
    assert csv.status_code == 200 and b"Jan Jansen" in csv.data and b"'+31612345678" in csv.data
    assert a.post("/api/phones/delete", phone="+31699999999").json["deleted"] == 1
    assert a.post("/api/phones/delete").json["deleted"] == 2
    b = user(app, "bob")
    assert b.get("/api/phones").json["rows"] == []


def _first_uid(app):
    with app.store.auth() as c:
        return c.execute("SELECT uid FROM users").fetchone()[0]


def test_phone_check_budget_retry_and_own_contact_by_number(app, monkeypatch):
    import time
    from types import SimpleNamespace as NS
    from telethon import functions as F, types
    imported = []

    class Fake:
        async def __call__(self, req):
            if isinstance(req, F.contacts.GetContactsRequest):
                return NS(users=[NS(id=99, phone="31611111111", first_name="Moeder", last_name=None, username=None, photo=None, status=None)])
            if isinstance(req, F.contacts.ImportContactsRequest):
                imported.append(req.contacts[0].phone)
                return NS(users=[], retry_contacts=[1])  # Telegram: not now
            return NS(full_user=NS(about="", common_chats_count=0, birthday=None), users=[])

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    monkeypatch.setattr(tg, "PHONE_PAUSE", 0)
    a = user(app, "alice")
    a.post("/api/telegram/credentials", api_id="12345", api_hash=API_HASH, phone="+31600000000")
    assert a.post("/api/jobs/phones", phones="+31611111111\n+31622222222\n+31633333333").status_code == 200
    for _ in range(50):
        if not a.get("/api/jobs/status?kind=phones").json["running"]:
            break
        time.sleep(0.1)
    rows = {x["phone"]: x for x in a.get("/api/phones").json["rows"]}
    # own contact: never imported again (would overwrite its name), still reported as found
    assert "+31611111111" not in imported and rows["+31611111111"]["found"]
    # Telegram said "retry later": stop, and do not mark the rest as "not found"
    assert imported == ["+31622222222"] and "+31622222222" not in rows and "+31633333333" not in rows
    # daily budget
    uid = _first_uid(app)
    tg.budget_use(app.store, uid, "import", tg.DAY_BUDGET["import"])
    r = a.post("/api/jobs/phones", phones="+31644444444")
    assert r.status_code == 400 and "50" in r.json["error"]


def test_peer_cache_avoids_name_lookups(app):
    import asyncio
    from telethon import types
    a = user(app, "alice")
    uid = _first_uid(app)
    looked_up = []

    class Fake:
        async def get_entity(self, x):
            if isinstance(x, str):
                looked_up.append(x)
                return types.Channel(id=77, title="Huisjes", photo=types.ChatPhotoEmpty(), date=None, access_hash=1234, username="huisjes")
            assert isinstance(x, types.InputPeerChannel) and x.channel_id == 77 and x.access_hash == 1234
            return types.Channel(id=77, title="Huisjes", photo=types.ChatPhotoEmpty(), date=None, access_hash=1234, username="huisjes")
    f = Fake()
    for _ in range(3):
        e = asyncio.run(tg.resolve_entity(f, "https://t.me/huisjes", app.store, uid))
        assert e.id == 77
    assert looked_up == ["https://t.me/huisjes"]  # only the first time
    assert tg.budget_left(app.store, uid, "resolve") == tg.DAY_BUDGET["resolve"] - 1
    # budget used up and not in the chat list: stop instead of asking Telegram
    tg.budget_use(app.store, uid, "resolve", 100)

    class NoDialogs(Fake):
        async def iter_dialogs(self):
            if False:
                yield None
    try:
        asyncio.run(tg.resolve_entity(NoDialogs(), "https://t.me/andere", app.store, uid))
        assert False
    except tg.TgError as e:
        assert e.spec[0] == "tg.budget_resolve"
    assert looked_up == ["https://t.me/huisjes"]


def test_throttle_spaces_requests_per_kind(monkeypatch):
    import asyncio
    import time
    monkeypatch.setattr(tg, "MIN_GAP", 0.05)
    monkeypatch.setattr(tg, "MIN_GAP_ALL", 0.0)
    t0 = time.monotonic()

    async def go(kind, n):
        for _ in range(n):
            await tg._wait_turn(kind)
    asyncio.run(go("GetHistoryRequest", 5))
    assert time.monotonic() - t0 >= 0.18           # same kind: spaced out
    t1 = time.monotonic()

    async def mixed():
        await asyncio.gather(go("GetParticipantsRequest", 1), go("GetFullChannelRequest", 1), go("SearchRequest", 1))
    asyncio.run(mixed())
    assert time.monotonic() - t1 < 0.04            # different kinds: no waiting for each other


def test_many_tasks_run_side_by_side(app):
    import threading
    from app.jobs import JobManager
    jm = app.jobs
    gate = threading.Event()

    async def slow(j):
        while not gate.is_set() and not j["cancel"].is_set():
            import asyncio
            await asyncio.sleep(0.01)
    ids = [jm.run("u1", "deep", slow, None, f"deep:{g}") for g in range(5)]
    ids += [jm.run("u1", "update", slow, None, "update:7"), jm.run("u1", "messages", slow, None, "messages:7")]
    assert all(ids)                                         # 7 tasks at once
    assert jm.run("u1", "deep", slow, None, "deep:0") is None   # but never the same group twice
    assert jm.reserve("u1", "mail", None, "mail")             # the mail round always gets a slot
    gate.set()


def test_evidence_log_and_file_check(app):
    from hashlib import sha256
    a, gid, uid, _ = _seed_activity(app)
    with app.store.user(uid) as c:
        mid = c.execute("SELECT msg_id FROM messages WHERE group_id=? LIMIT 1", (gid,)).fetchone()[0]
    r = a.get(f"/api/messages/evidence.html?group_id={gid}&msg_id={mid}")
    assert r.status_code == 200
    digest = sha256(r.data).hexdigest()
    assert r.headers["X-SHA256"] == digest and b"certutil" in r.data
    rows = a.get("/api/evidence/list").json["rows"]
    assert rows[0]["sha256"] == digest and rows[0]["kind"] == "message"
    assert a.post("/api/evidence/check", sha256=digest).json["match"] is True
    assert a.post("/api/evidence/check", sha256=sha256(r.data + b" ").hexdigest()).json["match"] is False
    assert a.post("/api/evidence/log", kind="profile", name="p.html", sha256="ab" * 32).status_code == 200
    assert a.post("/api/evidence/log", kind="x", sha256="ab" * 32).status_code == 400
    assert user(app, "bob").post("/api/evidence/check", sha256=digest).json["match"] is False


def test_recheck_message(app, monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS
    a, gid, uid, _ = _seed_activity(app)
    with app.store.user(uid) as c:
        mid, text = c.execute("SELECT msg_id, tx(text) FROM messages WHERE group_id=? AND text IS NOT NULL LIMIT 1", (gid,)).fetchone()
    state = {"msg": NS(raw_text=text, edit_date=None)}

    class Fake:
        async def get_messages(self, ent, ids):
            return state["msg"]

        async def disconnect(self):
            pass

    async def fake_connected(creds):
        return Fake()

    async def fake_resolve(client, link, store=None, uid=None):
        return object()
    monkeypatch.setattr(tg, "connected_client", fake_connected)
    monkeypatch.setattr(tg, "resolve_entity", fake_resolve)
    run = lambda: asyncio.run(tg.recheck_message({}, app.store, uid, gid, mid))
    assert run()["status"] == "same"
    state["msg"] = NS(raw_text=text + " (aangepast)", edit_date=None)
    r = run()
    assert r["status"] == "changed" and r["old"] == text and r["new"].endswith("(aangepast)")
    state["msg"] = None
    assert run()["status"] == "deleted"


def test_delete_removes_orphan_people_and_profiles(app):
    a, gid, uid, _ = _seed_activity(app)
    with app.store.user(uid) as c:
        sid = c.execute("SELECT sender_id FROM messages WHERE group_id=? AND sender_id IS NOT NULL LIMIT 1", (gid,)).fetchone()[0]
        c.execute("INSERT OR REPLACE INTO profiles VALUES(?,?,?)", (sid, "{}", "x"))
        c.execute("INSERT OR REPLACE INTO profile_photos VALUES(?,?)", (sid, b"jpg"))
        c.execute("INSERT OR REPLACE INTO profiles VALUES(?,?,?)", (424242, "{}", "x"))
        c.execute("INSERT OR REPLACE INTO phone_checks VALUES(?,?,?,?,?)", ("+31655555555", 424242, 1, "", "x"))
    a.post("/api/groups/delete", ids=[gid])
    with app.store.user(uid) as c:
        assert c.execute("SELECT COUNT(*) FROM profiles WHERE telegram_user_id=?", (sid,)).fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM profile_photos").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM people").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM profiles WHERE telegram_user_id=424242").fetchone()[0] == 1  # still a phone result
    a.post("/api/phones/delete")
    with app.store.user(uid) as c:
        assert c.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0


def test_evidence_log_chain_detects_tampering(app):
    a = user(app, "alice")
    for i in range(3):
        assert a.post("/api/evidence/log", kind="profile", name=f"p{i}.html", sha256=f"{i:02d}" * 32).status_code == 200
    assert a.get("/api/evidence/list").json["intact"] is True
    uid = _first_uid(app)
    with app.store.user(uid) as c:
        c.execute("UPDATE evidence_log SET sha256=? WHERE name='p1.html'", ("ff" * 32,))
    assert a.get("/api/evidence/list").json["intact"] is False
    assert a.post("/api/evidence/check", sha256="ff" * 32).json["intact"] is False


def test_hostile_media_names_are_cleaned():
    import re
    raw = '."><img src=x onerror=alert(1)>'
    ext = "." + re.sub(r"[^A-Za-z0-9]", "", raw)[:7]
    assert ext == ".imgsrcx"


def test_keep_awake_follows_busy_state(tmp_path, monkeypatch):
    import threading
    from app import awake
    from app.jobs import JobManager
    from app.storage import Store
    calls = []
    monkeypatch.setattr(awake.KeepAwake, "_set", lambda self, want: (calls.append(want), setattr(self, "on", want)))
    jm = JobManager(Store(tmp_path))
    assert jm.busy() is False
    gate = threading.Event()
    async def work(j):
        import asyncio
        await asyncio.to_thread(gate.wait, 5)
    jm.run("u1", "messages", work, key="messages:1")
    assert jm.busy() is True
    ka = awake.KeepAwake.__new__(awake.KeepAwake)
    ka.busy, ka.on, ka._proc = jm.busy, False, None
    ka._set(ka.busy())
    gate.set()
    for _ in range(50):
        if not jm.busy():
            break
        threading.Event().wait(0.05)
    ka._set(ka.busy())
    assert calls == [True, False]
    jm.planners["u1"] = {"stop": threading.Event()}
    assert jm.busy() is True
    jm.planners["u1"]["stop"].set()
    assert jm.busy() is False
