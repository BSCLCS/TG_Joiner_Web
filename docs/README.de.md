# TG Joiner Web

🌍 **Sprache:** [English](../README.md) | [Nederlands](README.nl.md) | [Español](README.es.md) | **Deutsch** | [Français](README.fr.md) | [中文](README.zh.md) | [日本語](README.ja.md)

Ein kleines Web-Tool, das **auf deinem eigenen Computer** läuft (Windows, macOS, Linux) und bei der Recherche in öffentlichen Telegram-Gruppen hilft: Gruppeninfos und sichtbare Mitglieder abrufen, durchsuchen, Nachrichten lesen, Profile ansehen und neue Gruppen entdecken. Kein Excel, keine Makros, keine Cloud: Alles bleibt auf deinem PC.

---

## ⚠️ Bitte zuerst lesen

**1. Nur für legitime Zwecke.** Nutze das Tool ausschließlich für rechtmäßige Zwecke (zum Beispiel Recherche, Journalismus, Sicherheitsarbeit, Moderation deiner eigenen Communitys). Halte dich an die Nutzungsbedingungen von Telegram und an die für dich geltenden Datenschutzgesetze (DSGVO in der EU). Du bist selbst dafür verantwortlich, was du damit tust. Nutze es nicht für Belästigung, Stalking, Spam oder das Sammeln von Personendaten zum Missbrauch.

**2. Datenschutz.**
* Daten (Gruppen, Mitgliedsnamen, Nachrichten, Einstellungen) werden **nur auf deinem PC** im Ordner `data/` gespeichert. Geheimnisse sind verschlüsselt. Es wird nichts an Dritte gesendet, außer an Telegram selbst.
* Mitgliederlisten, Nachrichten und CSV-Exporte enthalten **personenbezogene Daten** anderer Menschen. Bewahre sie sicher auf, gib sie nicht weiter und lösche sie, sobald du sie nicht mehr brauchst.
* **Gib niemals** deine `api_id`, deinen `api_hash`, den Ordner `data/` oder `local.key` weiter. Lade sie nicht auf GitHub hoch (`data/` steht bereits in `.gitignore`).
* Nutze **Einstellungen → Factory Reset**, um am Ende alles sicher zu löschen.

**3. Telegram kann dein Konto einschränken oder sperren.** Wenn du in kurzer Zeit viele Informationen abrufst, greift der Flood-Schutz von Telegram (du siehst „FloodWait“-Meldungen). Das kann zu Einschränkungen oder einer dauerhaften Sperre führen, besonders wenn es nach Scraping oder Spam aussieht.
* **Verwende ein Burner-Telegram-Konto** (eigene Telefonnummer/SIM, nicht mit deiner echten Identität oder deinem Hauptkonto verknüpft). **Nutze niemals dein Hauptkonto.**
* Arbeite in kleinen Portionen, starte nicht viele Aufgaben direkt hintereinander und warte, wenn Flood-Warnungen erscheinen.
* Es gibt keine Garantie, dass ein Konto sicher bleibt. Die Nutzung erfolgt auf eigenes Risiko.

---

## 🚀 Schnellstart

### 🪟 Windows (genau in dieser Reihenfolge)

1. **Python installieren** von <https://www.python.org/downloads/> (Version 3.10 oder neuer). Hake bei der Installation **„Add python.exe to PATH“** an.
2. **Projekt herunterladen:** grüner Button **Code** → **Download ZIP**.
3. ⚠️ **Die ZIP-Datei noch NICHT entpacken. Zuerst die Blockierung aufheben:**
   * Rechtsklick auf die heruntergeladene `.zip`-Datei → **Eigenschaften**.
   * Unten auf dem Reiter *Allgemein* das Häkchen bei **Zulassen** setzen.
   * Auf **Übernehmen** und dann **OK** klicken.
   * (Siehst du das Häkchen nicht, ist die Datei nicht blockiert und du kannst weitermachen.)
4. **ZIP entpacken** (Rechtsklick → *Alle extrahieren…*).
5. Den entpackten Ordner öffnen, dann den Ordner `tg_joiner_web`, und **`start_windows.bat` doppelklicken**.
   * Beim ersten Start werden die nötigen Pakete installiert (Internet nötig, dauert kurz).
   * Erscheint ein blaues Fenster „Der Computer wurde durch Windows geschützt“: **Weitere Informationen → Trotzdem ausführen**.
6. Der Browser öffnet sich automatisch. Falls nicht, kopiere den **Startlink** (`http://localhost:5000/go/...`) aus dem schwarzen Fenster in den Browser. Der Schlüssel im Link ändert sich bei jedem Start.
7. Beenden: `Strg+C` im schwarzen Fenster drücken oder es schließen.

### 🍎 macOS

1. Python 3 installieren (<https://www.python.org/downloads/>).
2. Projekt herunterladen und entpacken.
3. `start_mac.command` doppelklicken (beim ersten Mal: Rechtsklick → **Öffnen**).

### 🐧 Linux / manueller Start (jedes System)

```bash
cd tg_joiner_web
python -m pip install -r requirements.txt
python run.py
```

### 🐳 Docker (für einen gemeinsamen Server)

```bash
cd tg_joiner_web
docker compose up -d --build
```
Startet im Modus `accounts` (Anmeldung mit Benutzername + Passwort). Benutzer anlegen mit `python manage.py add-user <name>`. HTTPS davorschalten (`TGJ_HTTPS=1`, `TGJ_ALLOWED_HOSTS=...`).

---

## 🔑 Erste Nutzung: (Burner-)Telegram-Konto verbinden

1. Melde dich auf <https://my.telegram.org> mit der Telefonnummer deines **Burner**-Kontos an.
2. Öffne **API development tools** und erstelle eine Anwendung (der Name ist egal).
3. Kopiere deine **API ID** und deinen **API Hash**.
4. Gehe in TG Joiner zum Telegram-Bereich, füge API ID und API Hash ein, gib die Telefonnummer (internationales Format, z. B. `+491512345678`) und den Login-Code ein, den Telegram dir schickt (plus dein Zwei-Faktor-Passwort, falls vorhanden).
5. Gruppenlinks (`https://t.me/...`) hinzufügen und loslegen.

---

## ✨ Was kann das Tool?

| Funktion | Beschreibung |
|---|---|
| **Gruppen** | Gruppenlinks hinzufügen, Titel, Mitgliederzahl und sichtbare Mitglieder abrufen. Eigene Gruppen nach Teil des Namens oder Links durchsuchen (`@name` und `t.me/name` funktionieren auch). |
| **Suche** | Mitglieder nach Name oder Benutzername in allen Gruppen oder einer Gruppe finden. Export als CSV. |
| **Nachrichten** | Nachrichten einer Gruppe abrufen und sehen, wer wie viel und was geschrieben hat. |
| **Benutzer** | Das Telegram-Profil einer Person aus deinen gespeicherten Gruppen öffnen. |
| **Entdecken** | Telegram (sowie deine eigenen Gruppen / zusätzliche Ziele) nach Gruppen durchsuchen, deren älteste sichtbare Nachricht höchstens 7 Tage alt ist, um neue Gruppen zu finden. |
| **E-Mail** | Geplante E-Mail mit neu entdeckten Gruppen, über Outlook auf diesem PC (Windows, klassisches Outlook) oder SMTP. |
| **7 Sprachen** | Englisch, Niederländisch, Spanisch, Deutsch, Französisch, Chinesisch und Japanisch. Umschalten in der Kopfzeile. |
| **Factory Reset** | Beendet die Telegram-Sitzung, überschreibt und löscht alle Daten, prüft, dass nichts übrig ist, und startet das Programm neu. |

Das Tool **liest** Informationen. Es sendet keine Nachrichten und tritt keinen Gruppen bei.

---

## 🔒 Zwei Modi

| | `local` (Standard) | `accounts` |
|---|---|---|
| Für | eine Person am eigenen PC | gemeinsamer Server für mehrere Personen |
| Anmeldung | keine, nur der Startlink | Benutzername + Passwort (mind. 12 Zeichen, Sperre nach 5 Versuchen) |
| Netzwerk | nur `127.0.0.1` (dieser PC) | HTTPS davor erforderlich |
| Start | `python run.py` | `TGJ_MODE=accounts python run.py` + `python manage.py add-user <name>` |

---

## 🧹 Factory Reset und Aufräumen

Einstellungen → Factory Reset (`RESET` eingeben). Alles innerhalb der App wird überschrieben und gelöscht, das Programm startet neu. Gesamte Installation auf einmal: Server stoppen, dann `python manage.py reset-all --yes`.

Was die App **nicht** für dich tun kann:

| Wo | Was zu tun ist |
|---|---|
| CSV-Exporte im Download-Ordner | selbst löschen |
| Browser-Tab / Verlauf | Tab schließen, Verlauf bei Bedarf löschen |
| Freier Speicherplatz (Windows) | `wipe_free_space.bat` ausführen (langsam) |
| SSD, Auslagerungsdatei, Ruhezustand | BitLocker (Windows) / FileVault (Mac) aktivieren |
| Backups / Time Machine | selbst löschen |

---

## 🛠️ Fehlerbehebung

* **„python is not recognized“**: Python neu installieren und *Add python.exe to PATH* anhaken, oder den `py`-Launcher nutzen.
* **`pip.exe` blockiert / „DLL load failed“**: `python -m pip install -r requirements.txt` verwenden. Die App nutzt nur reine Python-Pakete.
* **Port 5000 belegt**: TG Joiner läuft wahrscheinlich schon. Anderes Fenster schließen oder mit `TGJ_PORT=5001` starten.
* **Windows blockiert `start_windows.bat` weiterhin**: Rechtsklick auf die Datei → **Eigenschaften** → **Zulassen**, oder **Weitere Informationen → Trotzdem ausführen**.
* **FloodWait / Konto eingeschränkt**: Anhalten, warten und kleinere Portionen nutzen. Siehe die Warnungen oben.

## 🧪 Tests

```bash
cd tg_joiner_web
python -m pip install pytest
python -m pytest tests -q
```

## 📄 Haftungsausschluss

Diese Software wird „wie besehen“ ohne Gewährleistung bereitgestellt. Die Autoren haften nicht für Missbrauch, gesperrte oder eingeschränkte Telegram-Konten oder sonstige Schäden. Nutze sie nur rechtmäßig und im Einklang mit den Telegram-Nutzungsbedingungen und dem geltenden Datenschutzrecht.
