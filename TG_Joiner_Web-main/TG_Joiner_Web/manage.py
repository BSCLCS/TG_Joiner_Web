import getpass
import os
import socket
import sys
from pathlib import Path

from app import i18n
from app import security as sec
from app.storage import Store
from app.wipe import shred_tree

DATA = Path(os.environ.get("TGJ_DATA_DIR") or Path(__file__).resolve().parent / "data")

USAGE = """Management commands (Windows/macOS/Linux):
  python manage.py add-user <name>     create a user (prompts for a password)
  python manage.py list-users
  python manage.py reset-all --yes     FULL reset of the entire installation (all users!)
"""


def server_running():
    try:
        with socket.create_connection(("127.0.0.1", int(os.environ.get("TGJ_PORT", "5000"))), timeout=1):
            return True
    except OSError:
        return False


def main(argv):
    if len(argv) < 2:
        print(USAGE)
        return 1
    cmd = argv[1]
    if cmd == "add-user" and len(argv) == 3:
        name = argv[2].lower()
        if not sec.USERNAME_RE.match(name):
            print(i18n.tr("en", "err.username_fmt"))
            return 1
        pw = getpass.getpass("Password: ")
        err = sec.validate_password(pw)
        if err:
            print(i18n.tr("en", *err))
            return 1
        if pw != getpass.getpass("Repeat password: "):
            print("Passwords do not match.")
            return 1
        store = Store(DATA)
        a_salt, a_hash, k_salt = sec.new_credentials(pw)
        uid = store.new_uid()
        with store.auth() as c:
            c.execute("INSERT INTO users(uid,username,auth_salt,auth_hash,kdf_salt) VALUES(?,?,?,?,?)", (uid, name, a_salt, a_hash, k_salt))
        store.init_user(uid)
        print(f"User '{name}' created.")
        return 0
    if cmd == "list-users":
        with Store(DATA).auth() as c:
            for r in c.execute("SELECT username, created FROM users ORDER BY username"):
                print(r["username"], r["created"])
        return 0
    if cmd == "reset-all":
        if "--yes" not in argv:
            print(f"This erases EVERYTHING in {DATA}: all users, databases, sessions and the secret key.\nAdd --yes to continue.")
            return 1
        if server_running():
            print("The server is still running. Stop TG Joiner first (Ctrl+C) and try again.")
            return 1
        rep = shred_tree(DATA)
        print(f"{rep['files']} file(s) erased. Folder removed: {rep['verified_gone']}.")
        print("On the next start the application is like new (the first account is created).")
        return 0 if rep["verified_gone"] else 2
    print(USAGE)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
