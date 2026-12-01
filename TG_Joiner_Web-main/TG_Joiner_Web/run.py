import os
import subprocess
import sys
import threading
import webbrowser

HOST = os.environ.get("TGJ_HOST", "127.0.0.1")
PORT = int(os.environ.get("TGJ_PORT", "5000"))
MODE = os.environ.get("TGJ_MODE", "local")
RESTART_CODE = 75


def check_bind(mode, host):
    if mode == "local" and host not in ("127.0.0.1", "localhost", "::1"):
        sys.exit("Local mode (no login) may only listen on 127.0.0.1.\n"
                 "To share the app via a link, start it with TGJ_MODE=accounts (one login per user).")


def server():
    from waitress import serve
    from app import create_app
    check_bind(MODE, HOST)
    app = create_app()
    url = f"http://localhost:{PORT}" + (f"/go/{app.launch_token}" if MODE == "local" else "")
    print("=" * 60)
    print(" TG Joiner is running. It opens automatically in your browser.")
    print(" If it does not open, paste this into your browser:")
    print("   " + url)
    print(" To stop: press Ctrl+C or close this window.")
    print("=" * 60)
    if HOST in ("127.0.0.1", "localhost") and os.environ.get("TGJ_NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        serve(app, host=HOST, port=PORT, threads=8)
    except OSError:
        sys.exit(f"Port {PORT} is already in use (is TG Joiner already running?). Close the other window or use TGJ_PORT=5001.")


def supervise():
    check_bind(MODE, HOST)
    env = dict(os.environ, TGJ_RESTART_AFTER_RESET="1")
    while True:
        try:
            code = subprocess.call([sys.executable, os.path.abspath(__file__), "--server"], env=env)
        except KeyboardInterrupt:
            return 0
        if code != RESTART_CODE:
            return code
        print("\nFactory Reset complete: program fully restarted (working memory cleared).\n")


if __name__ == "__main__":
    if "--server" in sys.argv:
        server()
    else:
        sys.exit(supervise())
