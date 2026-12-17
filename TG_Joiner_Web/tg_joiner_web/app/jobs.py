import asyncio
import os
import smtplib
import ssl
import subprocess
import sys
import threading
import time
from email.message import EmailMessage

from . import i18n, shared, tg
from .awake import KeepAwake


class JobManager:
    """Background tasks per user. Several tasks can run at the same time (at most MAX_PARALLEL),
    but never two with the same key (for example two fetches of the same group)."""
    MAX_PARALLEL = 8
    KEEP = 15

    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self.jobs = {}
        self.planners = {}
        self._seq = 0
        self.awake = KeepAwake(self.busy)

    def busy(self):
        """True while any task runs or any mail planner is on: then the computer should stay awake."""
        return any(j["running"] for jl in list(self.jobs.values()) for j in list(jl.values())) or \
            any(not p["stop"].is_set() for p in list(self.planners.values()))

    def _list(self, uid):
        return self.jobs.setdefault(uid, {})

    def running(self, uid):
        return [j for j in self.jobs.get(uid, {}).values() if j["running"]]

    def reserve(self, uid, kind, label=None, key=None):
        with self._lock:
            jl = self._list(uid)
            key = key or kind
            run = [j for j in jl.values() if j["running"]]
            # The mail round never has to wait for a free slot: it would otherwise be skipped.
            if any(j["key"] == key for j in run) or (kind != "mail" and len([x for x in run if x["kind"] != "mail"]) >= self.MAX_PARALLEL):
                return None
            self._seq += 1
            j = {"id": self._seq, "kind": kind, "key": key, "label": label or ("job.l_" + kind,),
                 "running": True, "done": 0, "total": 0, "log": [], "error": None,
                 "started": time.time(), "ended": None, "cancel": threading.Event(), "thread": None}
            jl[j["id"]] = j
            done = [x for x in jl.values() if not x["running"]]
            for old in sorted(done, key=lambda x: x["id"])[:max(0, len(done) - self.KEEP)]:
                jl.pop(old["id"], None)
            return j

    def run(self, uid, kind, fn, label=None, key=None):
        j = self.reserve(uid, kind, label, key)
        if not j:
            return None

        def runner():
            try:
                asyncio.run(fn(j))
            except tg.TgError as e:
                j["error"] = e.spec
            except Exception as e:
                j["error"] = ("job.unexpected", type(e).__name__)
            finally:
                j["running"] = False
                j["ended"] = time.time()
        j["thread"] = threading.Thread(target=runner, daemon=True)
        j["thread"].start()
        return j["id"]

    def _view(self, j, lang):
        return {"id": j["id"], "kind": j["kind"], "key": j["key"], "label": i18n.render(lang, j["label"]),
                "running": j["running"], "done": j["done"], "total": j["total"],
                "log": [i18n.render(lang, m)[:300] for m in j["log"][-200:]],
                "error": i18n.render(lang, j["error"]) if j["error"] else None,
                "cancelled": j["cancel"].is_set(), "started": j["started"], "ended": j["ended"]}

    def status(self, uid, lang=i18n.DEFAULT, job_id=None, kinds=None, key=None):
        jl = self.jobs.get(uid, {})
        if job_id is not None:
            j = jl.get(job_id)
        else:
            c = [x for x in jl.values() if (not kinds or x["kind"] in kinds) and (not key or x["key"] == key)]
            c.sort(key=lambda x: (x["running"], x["id"]))
            j = c[-1] if c else None
        if not j:
            return {"kind": None, "running": False}
        return self._view(j, lang)

    def list(self, uid, lang=i18n.DEFAULT):
        jl = sorted(self.jobs.get(uid, {}).values(), key=lambda x: (not x["running"], -x["id"]))
        return [dict(self._view(j, lang), log=[i18n.render(lang, m)[:300] for m in j["log"][-1:]]) for j in jl]

    def forget(self, uid):
        with self._lock:
            jl = self.jobs.get(uid, {})
            for k in [k for k, j in jl.items() if not j["running"]]:
                jl.pop(k)

    def reset(self, uid, kind, key=None, timeout=15):
        """Stop and forget tasks of this kind (and key). False if one did not stop in time."""
        jl = self.jobs.get(uid, {})
        hit = [j for j in list(jl.values()) if j["kind"] == kind and (key is None or j["key"] == key)]
        for j in hit:
            j["cancel"].set()
        for j in hit:
            t = j.get("thread")
            if t and t.is_alive():
                t.join(timeout)
            if j["running"]:
                return False
            jl.pop(j["id"], None)
        return True

    def cancel(self, uid, job_id=None):
        for j in self.jobs.get(uid, {}).values():
            if job_id is None or j["id"] == job_id:
                j["cancel"].set()

    @staticmethod
    def log(j, msg):
        j["log"].append(msg if isinstance(msg, (tuple, str)) else str(msg))

    @staticmethod
    def progress(j, done, total):
        j["done"], j["total"] = done, total

    def stop_everything(self, uid, timeout=20):
        self.stop_planner(uid)
        jl = self.jobs.get(uid, {})
        for j in jl.values():
            j["cancel"].set()
        for j in list(jl.values()):
            t = j.get("thread")
            if t and t.is_alive():
                t.join(timeout)
        self.jobs.pop(uid, None)
        p = self.planners.pop(uid, None)
        if p and p["thread"].is_alive():
            p["thread"].join(timeout)

    def _update_groups_for_mail(self, uid, creds, cfg, stop):
        """Group details and member lists (who joined or left): once per mail round, but at most every 15 minutes
        (member lists of big groups take many requests; more often would risk Telegram limiting the account)."""
        if time.time() - cfg.get("_groups_at", 0) < max(cfg.get("interval_minutes", 5), 15) * 60 - 30:
            return
        cfg["_groups_at"] = time.time()
        with self.store.user(uid) as c:
            gids = [r[0] for r in c.execute("SELECT id FROM groups")]
        if cfg.get("mail_group"):
            gids = [g for g in gids if g == cfg["mail_group"]]
        if gids:
            try:
                asyncio.run(tg.update_groups(creds, self.store, uid, gids, lambda *m: None, lambda a, b: None, stop.is_set))
            except Exception:
                pass

    def _shared_for_mail(self, uid, creds, cfg, stop, per_group=300):
        """Fetch the newest messages of every group in My groups, then return links to groups shared in them."""
        with self.store.user(uid) as c:
            gids = [r[0] for r in c.execute("SELECT id FROM groups")]
        if cfg.get("mail_group"):
            gids = [g for g in gids if g == cfg["mail_group"]]
        for gid in gids:
            if stop.is_set():
                break
            try:
                asyncio.run(tg.fetch_messages(creds, self.store, uid, gid, per_group, lambda *m: None, lambda a, b: None,
                                              stop.is_set, only_new=True))
            except Exception:
                pass
        with self.store.user(uid) as c:
            rows = shared.collect(c, shared.link_base, shared.group_title, in_group=cfg.get("mail_group"))
        if rows and not stop.is_set():
            try:
                asyncio.run(shared.refresh_names(self.store, uid, creds, rows, lambda *m: None, stop.is_set))
                with self.store.user(uid) as c:
                    rows = shared.collect(c, shared.link_base, shared.group_title, in_group=cfg.get("mail_group"))
            except Exception:
                pass
        return rows

    def mail_baseline(self, uid, cfg):
        """Only changes that happen from now on are mailed, not the whole history."""
        with self.store.user(uid) as c:
            cfg["_chg_from"] = c.execute("SELECT COALESCE(MAX(rowid),0) FROM changes").fetchone()[0]

    def start_planner(self, uid, vault, cfg):
        self.stop_planner(uid)
        self.mail_baseline(uid, cfg)
        p = {"stop": threading.Event(), "vault": vault, "last": None, "next": None, "cfg": cfg,
             "result": ("plan.never",)}

        def loop():
            while not p["stop"].is_set():
                p["next"] = None
                try:
                    p["result"] = self._mail_cycle(uid, vault, cfg, p["stop"])
                except Exception as e:
                    p["result"] = ("plan.error", type(e).__name__, str(e)[:150])
                p["last"] = time.time()
                p["next"] = p["last"] + cfg["interval_minutes"] * 60
                p["stop"].wait(cfg["interval_minutes"] * 60)
        p["thread"] = threading.Thread(target=loop, daemon=True)
        self.planners[uid] = p
        p["thread"].start()

    def stop_planner(self, uid):
        p = self.planners.get(uid)
        if p:
            p["stop"].set()

    def planner_status(self, uid, lang=i18n.DEFAULT):
        p = self.planners.get(uid)
        if not p or p["stop"].is_set():
            return {"active": False}
        return {"active": True, "last": p["last"], "next": p["next"], "result": i18n.render(lang, p["result"])}

    def _mail_cycle(self, uid, vault, cfg, stop):
        j = self.reserve(uid, "mail", ("job.l_mail",))
        if not j:
            return ("plan.skipped",)
        lang = cfg.get("lang", i18n.DEFAULT)
        try:
            with self.store.user(uid) as c:
                creds = tg.get_creds(c, vault)
            want_shared, want_changes = cfg.get("send_shared", True), cfg.get("send_changes", True)
            if want_changes:
                self._update_groups_for_mail(uid, creds, cfg, stop)
            new_shared = self._shared_for_mail(uid, creds, cfg, stop) if want_shared else []
            with self.store.user(uid) as c:
                seen = {r[0] for r in c.execute("SELECT entity_id FROM mail_seen")}
                new_shared = [r for r in new_shared if "link:" + r["key"] not in seen]
                changes, last = new_changes(c, cfg.get("_chg_from", 0))
            if not want_changes:
                changes = []
            elif cfg.get("mail_group"):
                changes = [ch for ch in changes if ch["group_id"] == cfg["mail_group"]]
            if not new_shared and not changes:
                cfg["_chg_from"] = last
                return ("plan.nothing",)
            send_mail(cfg, i18n.tr(lang, "mail.subject2", len(new_shared), len(changes)),
                      make_body(lang, new_shared, changes, want_shared, want_changes))
            cfg["_chg_from"] = last
            with self.store.user(uid) as c:
                c.executemany("INSERT OR IGNORE INTO mail_seen VALUES(?)", [("link:" + r["key"],) for r in new_shared])
            return ("plan.sent2", len(new_shared), len(changes))
        finally:
            j["running"] = False
            j["ended"] = time.time()


def new_changes(c, after, cap=500):
    """Changes recorded after rowid `after`, with the group name. Returns (rows, highest rowid)."""
    rows = c.execute("SELECT ch.rowid AS rid, ch.*, COALESCE(g.title, g.telegram_link) AS gname FROM changes ch "
                     "LEFT JOIN groups g ON g.id=ch.group_id WHERE ch.rowid>? ORDER BY ch.rowid", (after,)).fetchall()
    return [dict(r) for r in rows[:cap]], (rows[-1]["rid"] if rows else after)


def make_body(lang, new_shared=(), changes=(), with_shared=True, with_changes=True):
    t = lambda key, *a: i18n.tr(lang, key, *a)
    L = [t("mail.head"), ""]
    if with_shared:
        L += [t("mail.shared_head"), ""]
        if not new_shared:
            L += [t("mail.shared_none"), ""]
        for i, r in enumerate(new_shared, 1):
            ex = r["example"]
            L += [f"{i}. {r['title'] or r['link']}", "   " + t("mail.link", r["link"]),
                  "   " + t("mail.shared_in", ex["group"], ex["sender"], ex["date"])]
            if ex.get("msg_link"):
                L.append("   " + t("mail.proof", ex["msg_link"]))
            L.append("")
    if with_changes:
        L += [t("mail.changes_head"), ""]
        if not changes:
            L += [t("mail.changes_none"), ""]
        for ch in changes:
            who = f" ({ch['who']})" if ch.get("who") else ""
            L.append(f"- {(ch['at'] or '')[:16].replace('T', ' ')} | {ch['gname']} | {t('chg.' + ch['kind'])}: {ch['detail']}{who}")
        L.append("")
    return "\n".join(L)


def send_outlook(to, subject, body):
    if sys.platform != "win32":
        raise RuntimeError("Outlook integration only works on Windows; choose SMTP.")
    try:
        import pythoncom
        import win32com.client as win32
    except ImportError:
        return _outlook_powershell(to, subject, body)
    pythoncom.CoInitialize()
    try:
        mail = win32.Dispatch("Outlook.Application").CreateItem(0)
        mail.To, mail.Subject, mail.Body = to, subject, body
        mail.Send()
    finally:
        pythoncom.CoUninitialize()


def _outlook_powershell(to, subject, body):
    ps = ("[Console]::InputEncoding=[Text.Encoding]::UTF8; $b=[Console]::In.ReadToEnd();"
          "$o=New-Object -ComObject Outlook.Application; $m=$o.CreateItem(0);"
          "$m.To=$env:TGJ_TO; $m.Subject=$env:TGJ_SUBJECT; $m.Body=$b; $m.Send()")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], input=body.encode("utf-8"),
                       env={**os.environ, "TGJ_TO": to, "TGJ_SUBJECT": subject}, capture_output=True, timeout=90)
    if r.returncode != 0:
        raise RuntimeError("Outlook via PowerShell failed: " + r.stderr.decode("utf-8", "replace")[:200])


def send_mail(cfg, subject, body):
    if cfg.get("method") == "outlook":
        return send_outlook(cfg["receiver_email"], subject, body)
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg["smtp_from"], cfg["receiver_email"], subject
    msg.set_content(body)
    ctx = ssl.create_default_context()
    port = int(cfg["smtp_port"])
    if port == 465:
        with smtplib.SMTP_SSL(cfg["smtp_host"], port, context=ctx, timeout=30) as s:
            s.login(cfg["smtp_user"], cfg["smtp_password"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(cfg["smtp_host"], port, timeout=30) as s:
            s.starttls(context=ctx)
            s.login(cfg["smtp_user"], cfg["smtp_password"])
            s.send_message(msg)
