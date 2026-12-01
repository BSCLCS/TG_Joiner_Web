import asyncio
import os
import smtplib
import ssl
import subprocess
import sys
import threading
import time
from email.message import EmailMessage

from . import i18n, tg


class JobManager:
    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self.jobs = {}
        self.planners = {}

    def reserve(self, uid, kind):
        with self._lock:
            j = self.jobs.get(uid)
            if j and j["running"]:
                return None
            j = {"kind": kind, "running": True, "done": 0, "total": 0, "log": [], "error": None,
                 "cancel": threading.Event(), "thread": None}
            self.jobs[uid] = j
            return j

    def run(self, uid, kind, fn):
        j = self.reserve(uid, kind)
        if not j:
            return False

        def runner():
            try:
                asyncio.run(fn(j))
            except tg.TgError as e:
                j["error"] = e.spec
            except Exception as e:
                j["error"] = ("job.unexpected", type(e).__name__)
            finally:
                j["running"] = False
        j["thread"] = threading.Thread(target=runner, daemon=True)
        j["thread"].start()
        return True

    def status(self, uid, lang=i18n.DEFAULT):
        j = self.jobs.get(uid)
        if not j:
            return {"kind": None, "running": False}
        return {"kind": j["kind"], "running": j["running"], "done": j["done"], "total": j["total"],
                "log": [i18n.render(lang, m)[:300] for m in j["log"][-200:]],
                "error": i18n.render(lang, j["error"]) if j["error"] else None,
                "cancelled": j["cancel"].is_set()}

    def reset(self, uid, kind, timeout=15):
        j = self.jobs.get(uid)
        if not j or j["kind"] != kind:
            return True
        j["cancel"].set()
        t = j.get("thread")
        if t and t.is_alive():
            t.join(timeout)
        if j["running"]:
            return False
        self.jobs.pop(uid, None)
        return True

    def cancel(self, uid):
        j = self.jobs.get(uid)
        if j:
            j["cancel"].set()

    @staticmethod
    def log(j, msg):
        j["log"].append(msg if isinstance(msg, (tuple, str)) else str(msg))

    @staticmethod
    def progress(j, done, total):
        j["done"], j["total"] = done, total

    def stop_everything(self, uid, timeout=20):
        self.stop_planner(uid)
        j = self.jobs.get(uid)
        if j:
            j["cancel"].set()
            t = j.get("thread")
            if t and t.is_alive():
                t.join(timeout)
        self.jobs.pop(uid, None)
        p = self.planners.pop(uid, None)
        if p and p["thread"].is_alive():
            p["thread"].join(timeout)

    def start_planner(self, uid, vault, cfg):
        self.stop_planner(uid)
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
        j = self.reserve(uid, "mail")
        if not j:
            return ("plan.skipped",)
        lang = cfg.get("lang", i18n.DEFAULT)
        try:
            with self.store.user(uid) as c:
                creds = tg.get_creds(c, vault)
            rows = asyncio.run(tg.discover(creds, cfg["keywords"], lambda *m: None, lambda a, b: None, stop.is_set,
                                           include_dialogs=True, extra_targets=cfg.get("extra_targets", [])))
            with self.store.user(uid) as c:
                seen = {r[0] for r in c.execute("SELECT entity_id FROM mail_seen")}
                new = [r for r in rows if r["entity_id"] not in seen]
                tg_rows = rows
            send_mail(cfg, i18n.tr(lang, "mail.subject", len(new)), make_body(lang, new, tg_rows))
            with self.store.user(uid) as c:
                c.executemany("INSERT OR IGNORE INTO mail_seen VALUES(?)", [(r["entity_id"],) for r in rows])
            tg.save_discoveries(self.store, uid, rows)
            return ("plan.sent", len(new), len(rows))
        finally:
            j["running"] = False


def make_body(lang, new, all_rows):
    t = lambda key, *a: i18n.tr(lang, key, *a)
    L = [t("mail.head"), ""]
    if not new:
        L.append(t("mail.none_new"))
    for i, r in enumerate(new, 1):
        L += [f"{i}. {r['group_name']}", "   " + t("mail.link", r["telegram_link"]),
              "   " + t("mail.oldest", r["oldest_date"]), ""]
    L += ["", t("mail.full_list"), ""]
    L += [f"{i}. {r['group_name']} | {r['telegram_link']}" for i, r in enumerate(all_rows, 1)] or [t("mail.no_results")]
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
