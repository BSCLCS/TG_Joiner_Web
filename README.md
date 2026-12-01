# TG Joiner Web

**Language:** **English** | [Nederlands](docs/README.nl.md) | [Español](docs/README.es.md) | [Deutsch](docs/README.de.md) | [Français](docs/README.fr.md) | [中文](docs/README.zh.md) | [日本語](docs/README.ja.md)

A small web tool that runs **on your own computer** (Windows, macOS, Linux) and helps you research public Telegram groups: collect group info and visible members, search them, read messages, look up profiles and discover new groups. No Excel, no macros, no cloud: everything stays on your PC.

---

## Read this first

**1. Legitimate use only.** Use this tool only for lawful purposes (for example research, journalism, security work, moderation of your own communities). Respect Telegram's Terms of Service and the privacy laws that apply to you (GDPR/AVG in the EU). You are responsible for what you do with it. Do not use it for harassment, stalking, spam or scraping people's data for abuse.

**2. Privacy.**
* Data (groups, member names, messages, settings) is stored **only on your PC**, in the `data/` folder. Secrets are encrypted. Nothing is sent to anyone except Telegram itself.
* Member lists, messages and CSV exports contain **personal data** of other people. Keep them secure, do not share them, and delete them when you no longer need them.
* **Never share** your `api_id`, `api_hash`, the `data/` folder or `local.key`. Do not upload them to GitHub (`data/` is already in `.gitignore`).
* Use **Settings → Factory Reset** to securely wipe everything when you are done.

**3. Telegram can limit or ban your account.** Fetching a lot of information in a short time triggers Telegram's flood protection (you will see "FloodWait" messages) and can lead to restrictions or a permanent ban, especially if it looks like scraping or spam.
* **Use a burner Telegram account** (own phone number/SIM, not linked to your real identity or your main account). **Never use your main account.**
* Work in small batches, do not run many jobs back to back, and stop and wait when you see flood warnings.
* There is no guarantee that an account stays safe. You use the tool at your own risk.

---

## Quick start

### Windows (do this in this exact order)

1. **Install Python** from <https://www.python.org/downloads/> (version 3.10 or newer). During setup tick **"Add python.exe to PATH"**.
2. **Download** this project: green **Code** button → **Download ZIP**.
3. **Do NOT extract the ZIP yet. Unblock it first:**
   * Right-click the downloaded `.zip` file → **Properties**.
   * At the bottom of the *General* tab, tick **Unblock** (Dutch Windows: *Blokkering opheffen*).
   * Click **Apply**, then **OK**.
   * (If you do not see this checkbox, the file is not blocked and you can continue.)
4. **Extract** the ZIP (right-click → *Extract All…*).
5. Open the extracted folder, then the `tg_joiner_web` folder, and **double-click `start_windows.bat`**.
   * The first run installs the required packages (needs internet, takes a minute).
   * If Windows shows a blue "Windows protected your PC" window: click **More info → Run anyway**.
6. Your browser opens automatically. If not, copy the **startup link** (`http://localhost:5000/go/...`) from the black window into your browser. The key in the link changes on every start.
7. To stop: press `Ctrl+C` in the black window or close it.

### macOS

1. Install Python 3 (<https://www.python.org/downloads/>).
2. Download and unzip the project.
3. Double-click `start_mac.command` (first time: right-click → **Open**).

### Linux / manual start (any system)

```bash
cd tg_joiner_web
python -m pip install -r requirements.txt
python run.py
```

### Docker (for a shared server)

```bash
cd tg_joiner_web
docker compose up -d --build
```
Starts in `accounts` mode (login with username + password). Create a user with `python manage.py add-user <name>`. Use HTTPS in front of it (`TGJ_HTTPS=1`, `TGJ_ALLOWED_HOSTS=...`).

---

## First use: connect your (burner) Telegram account

1. Log in to <https://my.telegram.org> with the phone number of your **burner** account.
2. Open **API development tools** and create an application (any name).
3. Copy your **API ID** and **API Hash**.
4. In TG Joiner, go to the Telegram section, paste the API ID and API Hash, enter the phone number (international format, e.g. `+31612345678`) and the login code that Telegram sends you (plus your 2-step password if you have one).
5. Add some group links (`https://t.me/...`) and start.

---

## What can it do?

| Feature | Description |
|---|---|
| **Groups** | Add group links, fetch title, member count and visible members. Search your groups by part of the name or link (`@name` and `t.me/name` also work). |
| **Search** | Find members by name or username across all groups or one group. Export to CSV. |
| **Messages** | Fetch messages of a group and see who sent how many and what. |
| **Users** | Open the Telegram profile of a person from your stored groups. |
| **Discover** | Search Telegram (and your own groups / extra targets) for groups whose oldest visible message is at most 7 days old, so you find new groups. |
| **Mail** | Scheduled email with newly discovered groups, via Outlook on this PC (Windows, classic Outlook) or SMTP. |
| **7 languages** | English, Dutch, Spanish, German, French, Chinese and Japanese. Switch in the header. |
| **Factory Reset** | Ends the Telegram session, overwrites and deletes all data, verifies nothing is left, restarts the program. |

The tool **reads** information. It does not send messages and does not join groups.

---

## Two modes

| | `local` (default) | `accounts` |
|---|---|---|
| For | one person on their own PC | a shared server for several people |
| Login | none, only the startup link | username + password (min. 12 characters, lockout after 5 attempts) |
| Network | only `127.0.0.1` (this PC) | needs HTTPS in front |
| Start | `python run.py` | `TGJ_MODE=accounts python run.py` + `python manage.py add-user <name>` |

---

## Factory Reset and cleaning up

Settings → Factory Reset (type `RESET`). Everything inside the app is overwritten and deleted and the program restarts. Whole installation at once: stop the server, then `python manage.py reset-all --yes`.

What the app **cannot** do for you:

| Where | What to do |
|---|---|
| CSV exports in Downloads | delete them yourself |
| Browser tab / history | close the tab, clear history if needed |
| Free disk space (Windows) | run `wipe_free_space.bat` (slow) |
| SSD, pagefile, hibernation | enable BitLocker (Windows) / FileVault (Mac) |
| Backups / Time Machine | delete them yourself |

---

## Troubleshooting

* **"python is not recognized"**: reinstall Python and tick *Add python.exe to PATH*, or use the `py` launcher.
* **`pip.exe` blocked / "DLL load failed"**: use `python -m pip install -r requirements.txt`. The app only uses pure-Python packages.
* **Port 5000 already in use**: TG Joiner is probably already running. Close the other window or start with `TGJ_PORT=5001`.
* **Windows still blocks `start_windows.bat`**: right-click the file → **Properties** → **Unblock**, or use **More info → Run anyway**.
* **FloodWait / account limited**: stop, wait, and use smaller batches. See the warnings above.

## Tests

```bash
cd tg_joiner_web
python -m pip install pytest
python -m pytest tests -q
```

## Disclaimer

This software is provided "as is", without warranty. The authors are not responsible for misuse, for banned or limited Telegram accounts, or for any damage. Use it only lawfully and in line with Telegram's Terms of Service and applicable privacy law.


---

## Creators & Developers

TG Joiner Web is jointly created and developed by:

- [BSCLCS](https://github.com/BSCLCS) — Co-creator & Developer
- [Z3cur1ty-M4N](https://github.com/Z3cur1ty-M4N) — Co-creator & Developer
