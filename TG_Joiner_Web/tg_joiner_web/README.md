# TG Joiner Web

Web version of TG Joiner. Runs on **Windows, macOS and Linux**. No Excel, no macros.

The interface is available in English (default), Dutch, Spanish, German, French, Chinese (Mandarin) and Japanese. Use the language selector in the header; the choice is remembered in a cookie and also applies to server messages, logs, emails and CSV headers.

## Getting started (recommended: locally on your own PC)

* **Windows:** double-click `start_windows.bat` (the first run installs the packages).
* **Mac:** double-click `start_mac.command` (first run: right-click, then Open).
* Or manually: `python -m pip install -r requirements.txt`, then `python run.py`.

The browser opens automatically. The startup window also shows the **startup link** (`http://localhost:5000/go/...`), which contains a key that changes on every start. No account or password is needed: the app only runs on your computer (`127.0.0.1`) and only someone with the startup link can open it. `run.py` refuses to listen on the network in this mode.

Packages blocked by policy (`pip.exe` / "DLL load failed")? Use `python -m pip ...`. The app only uses pure-Python packages, so no DLLs are loaded.

## Two modes

| | `local` (default) | `accounts` |
|---|---|---|
| Use | one person, own PC | shared server / link for several people |
| Login | none, startup link | username + password (scrypt, min. 12 characters, lockout after 5 attempts) |
| Separation | the PC itself | own folder + database per user |
| Key for secrets | `data/local.key` (0600) | derived from the password |
| Start | `python run.py` | `TGJ_MODE=accounts python run.py` + `python manage.py add-user <name>` |

For a link shared with several people `accounts` is required, with HTTPS in front (`TGJ_HTTPS=1`, `TGJ_ALLOWED_HOSTS=...`). Docker: `docker compose up -d --build` (starts in `accounts` mode).

## Features

* **Groups:** add links, fetch members, search your groups by **part of the name or link** (`piz`, `pek`, `co` find "Pizza" with link `t.me/cocpekka`; `@name` and `t.me/name` work too).
* **Search:** members by name or username across all groups or one group; CSV export.
* **Messages:** fetch messages of a group and see who sent how much and what.
* **Users:** open the Telegram profile of a person from your stored groups.
* **Discover:** searches Telegram plus your own groups and the extra targets from the mail settings for groups whose oldest visible message is at most 7 days old. Groups already in My groups are not shown.
* **Mail:** scheduled email with new groups. Send method: **Outlook on this PC** (Windows, classic Outlook) or **SMTP** (everywhere, including Mac).
* **Standby:** while a task runs or the mail schedule is on, the tool keeps the computer out of sleep (Windows and Mac); the screen can still turn off. Closing the laptop lid or choosing Sleep yourself still stops everything. Turn this off with `TGJ_KEEP_AWAKE=0`.

## Factory Reset

Settings → Factory Reset (type `RESET`; in `accounts` mode also your password). What happens:

1. running tasks and the mail scheduler are stopped;
2. the Telegram session is ended **at Telegram itself**;
3. all files are **overwritten (random + zeros), renamed and deleted**: database, members, results, config, temporary files;
4. in `local` mode the **entire database folder** including `local.key` and the cookie key is wiped and recreated empty;
5. **verification:** before wiping, your API credentials, groups and member names are remembered (in memory only). Afterwards all files are searched for any trace. The report shows "no trace found" without revealing the values;
6. in `local` mode **the program restarts completely** (new process) so keys and sessions also disappear from working memory (RAM);
7. browser: cookies/cache cleared; input fields use `autocomplete=off`.

Whole installation at once (all users): stop the server, then `python manage.py reset-all --yes`.

**Docker image:** user data lives only in the `/data` volume. `.dockerignore` excludes `data/`, `*.db`, `*.session`, `*.csv`, `local.key` and `secret_key`. `docker compose down -v` also removes the volume.

**What the app cannot do for you:**

| Place | What to do |
|---|---|
| CSV exports in Downloads | delete them yourself |
| Browser tab/history | close the tab; clear history if needed |
| Free disk space (Windows) | `wipe_free_space.bat` (overwrites free space with `cipher /w`; takes a long time) |
| SSD, pagefile, hibernation | enable disk encryption: BitLocker (Windows) / FileVault (Mac) |
| Backups / Time Machine / snapshots | delete them yourself |

## Security in brief

HttpOnly + SameSite=Strict cookie, CSRF token, strict CSP, no `innerHTML`, Host header check (DNS rebinding), CSV formula injection prevention, secrets encrypted with AES-256-CTR + HMAC-SHA256 (pure Python), no session files on disk.

## Tests

`python -m pip install pytest && python -m pytest tests -q`

*Use this tool only for lawful research and within Telegram's terms and applicable privacy law.*
