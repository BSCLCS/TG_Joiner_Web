# TG Joiner Web

**Taal:** [English](../README.md) | **Nederlands** | [Español](README.es.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [中文](README.zh.md) | [日本語](README.ja.md)

Een kleine webtool die **op je eigen computer** draait (Windows, macOS, Linux) en je helpt bij onderzoek naar openbare Telegram-groepen: groepsinfo en zichtbare leden ophalen, doorzoeken, berichten lezen, profielen bekijken en nieuwe groepen ontdekken. Geen Excel, geen macro's, geen cloud: alles blijft op je eigen pc.

---

## Eerst lezen

**1. Alleen voor legitieme doeleinden.** Gebruik deze tool alleen voor wettige doelen (bijvoorbeeld onderzoek, journalistiek, securitywerk, moderatie van je eigen community's). Houd je aan de gebruiksvoorwaarden van Telegram en aan de privacywetgeving die voor jou geldt (AVG/GDPR in de EU). Jij bent zelf verantwoordelijk voor wat je ermee doet. Gebruik het niet voor intimidatie, stalking, spam of het verzamelen van gegevens van mensen om misbruik te maken.

**2. Privacy.**
* Gegevens (groepen, ledennamen, berichten, instellingen) worden **alleen op je eigen pc** opgeslagen, in de map `data/`. Geheimen zijn versleuteld. Er wordt niets naar anderen gestuurd, behalve naar Telegram zelf.
* Ledenlijsten, berichten en CSV-exports bevatten **persoonsgegevens** van anderen. Bewaar ze veilig, deel ze niet en verwijder ze zodra je ze niet meer nodig hebt.
* **Deel nooit** je `api_id`, `api_hash`, de map `data/` of `local.key`. Zet ze niet op GitHub (`data/` staat al in `.gitignore`).
* Gebruik **Instellingen → Factory Reset** om alles veilig te wissen als je klaar bent.

**3. Telegram kan je account beperken of blokkeren.** Als je in korte tijd veel informatie ophaalt, grijpt de flood-beveiliging van Telegram in (je ziet "FloodWait"-meldingen). Dat kan leiden tot beperkingen of een permanente ban, zeker als het op scrapen of spam lijkt.
* **Gebruik een burner Telegram-account** (eigen telefoonnummer/simkaart, niet gekoppeld aan jouw echte identiteit of je hoofdaccount). **Gebruik nooit je hoofdaccount.**
* Werk in kleine porties, start niet veel taken achter elkaar en stop en wacht als je flood-waarschuwingen ziet.
* Er is geen garantie dat een account veilig blijft. Gebruik is op eigen risico.

---

## Snel starten

### Windows (doe dit in precies deze volgorde)

1. **Installeer Python** via <https://www.python.org/downloads/> (versie 3.10 of nieuwer). Vink tijdens de installatie **"Add python.exe to PATH"** aan.
2. **Download** dit project: groene knop **Code** → **Download ZIP**.
3. **Pak de ZIP nog NIET uit. Eerst de blokkering opheffen:**
   * Klik met de rechtermuisknop op het gedownloade `.zip`-bestand → **Eigenschappen**.
   * Onderaan het tabblad *Algemeen* vink je **Blokkering opheffen** aan.
   * Klik op **Toepassen** en daarna op **OK**.
   * (Zie je dit vinkje niet? Dan is het bestand niet geblokkeerd en kun je doorgaan.)
4. **Pak de ZIP uit** (rechtermuisknop → *Alles uitpakken…*).
5. Open de uitgepakte map, daarna de map `tg_joiner_web`, en **dubbelklik op `start_windows.bat`**.
   * De eerste keer worden de benodigde pakketten geïnstalleerd (internet nodig, duurt even).
   * Verschijnt er een blauw scherm "Windows heeft uw pc beschermd": klik op **Meer info → Toch uitvoeren**.
6. Je browser opent automatisch. Zo niet, kopieer dan de **startlink** (`http://localhost:5000/go/...`) uit het zwarte venster naar je browser. De sleutel in de link verandert bij elke start.
7. Stoppen: druk op `Ctrl+C` in het zwarte venster of sluit het.

### macOS

1. Installeer Python 3 (<https://www.python.org/downloads/>).
2. Download en pak het project uit.
3. Dubbelklik op `start_mac.command` (eerste keer: rechtermuisknop → **Open**).

### Linux / handmatig starten (elk systeem)

```bash
cd tg_joiner_web
python -m pip install -r requirements.txt
python run.py
```

### Docker (voor een gedeelde server)

```bash
cd tg_joiner_web
docker compose up -d --build
```
Start in `accounts`-modus (inloggen met gebruikersnaam + wachtwoord). Maak een gebruiker met `python manage.py add-user <naam>`. Zet er HTTPS voor (`TGJ_HTTPS=1`, `TGJ_ALLOWED_HOSTS=...`).

---

## Eerste keer: je (burner) Telegram-account koppelen

1. Log in op <https://my.telegram.org> met het telefoonnummer van je **burner**-account.
2. Open **API development tools** en maak een applicatie aan (naam maakt niet uit).
3. Kopieer je **API ID** en **API Hash**.
4. Ga in TG Joiner naar het Telegram-onderdeel, plak de API ID en API Hash, vul je telefoonnummer in (internationaal formaat, bijv. `+31612345678`) en de inlogcode die Telegram je stuurt (plus je tweestapswachtwoord als je die hebt).
5. Voeg groepslinks toe (`https://t.me/...`) en begin.

---

## Wat kan het?

| Functie | Uitleg |
|---|---|
| **Groepen** | Groepslinks toevoegen, titel, aantal leden en zichtbare leden ophalen. Zoek in je groepen op een deel van de naam of link (`@naam` en `t.me/naam` werken ook). |
| **Zoeken** | Leden vinden op naam of gebruikersnaam in alle groepen of één groep. Export naar CSV. |
| **Berichten** | Berichten van een groep ophalen en zien wie hoeveel en wat heeft gestuurd. |
| **Nummercheck** | Telefoonnummers checken op een Telegram-account. Gevonden accounts krijgen een volledig profiel onder *Gebruikers*. Export naar CSV. |
| **Gebruikers** | Het Telegram-profiel openen van iemand uit je opgeslagen groepen. |
| **Ontdekken** | Telegram (en je eigen groepen / extra doelen) doorzoeken naar groepen waarvan het oudste zichtbare bericht maximaal 7 dagen oud is, zodat je nieuwe groepen vindt. |
| **Mail** | Geplande e-mail met nieuw ontdekte groepen, via Outlook op deze pc (Windows, klassiek Outlook) of SMTP. |
| **7 talen** | Engels, Nederlands, Spaans, Duits, Frans, Chinees en Japans. Wisselen in de kop van de pagina. |
| **Factory Reset** | Beëindigt de Telegram-sessie, overschrijft en verwijdert alle gegevens, controleert of er niets over is en start het programma opnieuw. |

De tool **leest** informatie. Hij stuurt geen berichten. Hij treedt alleen toe tot een groep als jij in het tabblad *Privégroepen* op **Join** drukt en dat bevestigt.

### Privégroepen

Het tabblad *Privégroepen* werkt anders dan openbare groepen, omdat je een privégroep alleen kunt lezen als je account er **al lid van is**:

1. **Controleer een uitnodigingslink** (`t.me/+...`): je ziet naam, grootte en of je account lid is. Dit joint niet.
2. **Voeg de privégroepen toe waar je account lid van is.**
3. **Lees** berichten (alles, of de laatste 7, 14 of 30 dagen) en leden, per groep, alleen als je op de knop drukt.

Een opslagmeter toont hoe groot de lokale database is. Die groeit met elk opgeslagen bericht: verwijder groepen die je niet meer nodig hebt en druk op *Database verkleinen*. Als je groepen joint, zien andere leden je account. Gebruik dus een burner-account en join rustig.

---

### Berichten: bewijs en analyse

- Elk bericht heeft een link **Openen in Telegram** naar het origineel (openbare groepen, kanalen en supergroepen; kleine privégroepen hebben in Telegram geen berichtlinks).
- Bij antwoorden en doorgestuurde berichten zie je waar ze vandaan komen, met een link naar het origineel.
- Bij *Media en reacties* (naast *Berichten ophalen* en bij *Privégroepen*) kun je ook foto's, video's, spraakberichten en documenten downloaden, en ophalen wie er reageerde. Staat standaard uit.
- Met de knoppen bovenaan het tabblad *Berichten*: zoeken in berichtteksten, leden (de ledenlijst plus iedereen die schreef of reageerde, handig als een groep de leden verbergt), wie contact heeft met wie (antwoorden, doorsturen, reacties; export naar CSV of Gephi) en de gedownloade media.
- Lange berichtteksten worden gecomprimeerd opgeslagen.

### Taken, bewijs, wijzigingen en opslag

- **Taken** (rechtsboven): alles wat op de achtergrond loopt, met een knop Afbreken per taak. Er kunnen 3 taken tegelijk lopen (nooit twee voor dezelfde groep).
- Knop **Bewijs** bij elk bericht: alle gegevens (groep, ID's, afzender, datum, tekst, media) in één venster, een bewijsbestand om te downloaden (.html met een SHA-256-code) en bij privégroepen een knop die het bericht opent in de Telegram-app. Een t.me-link naar een privégroep werkt alleen voor een account dat lid is.
- **Nieuwe berichten ophalen** op het tabblad *Berichten* haalt alleen op wat na het laatst opgeslagen bericht binnenkwam.
- **E-mail, crypto en links** op het tabblad *Berichten*: e-mailadressen, telefoonnummers, crypto-adressen, uitnodigingslinks, Telegram-links en websitelinks in de opgeslagen berichten.
- Tabblad **Wijzigingen**: nieuwe naam of beschrijving, aantal leden, wie erbij kwam of vertrok, vastgezette berichten. Wordt opgeslagen als je een groep bijwerkt en als je berichten ophaalt.
- Tabblad **Opslag**: ruimte per groep en per soort (berichten, foto's, video's, audio, documenten). Vink groepen aan en kies wat je wilt verwijderen.

## Twee modi

| | `local` (standaard) | `accounts` |
|---|---|---|
| Voor | één persoon op de eigen pc | gedeelde server voor meerdere mensen |
| Inloggen | geen, alleen de startlink | gebruikersnaam + wachtwoord (min. 12 tekens, blokkade na 5 pogingen) |
| Netwerk | alleen `127.0.0.1` (deze pc) | HTTPS ervoor nodig |
| Starten | `python run.py` | `TGJ_MODE=accounts python run.py` + `python manage.py add-user <naam>` |

---

## Factory Reset en opruimen

Instellingen → Factory Reset (typ `RESET`). Alles binnen de app wordt overschreven en verwijderd en het programma start opnieuw. Hele installatie in één keer: stop de server en voer `python manage.py reset-all --yes` uit.

Wat de app **niet** voor je kan doen:

| Waar | Wat te doen |
|---|---|
| CSV-exports in Downloads | zelf verwijderen |
| Browsertabblad / geschiedenis | tabblad sluiten, geschiedenis wissen indien nodig |
| Vrije schijfruimte (Windows) | `wipe_free_space.bat` draaien (traag) |
| SSD, wisselbestand, slaapstand | BitLocker (Windows) / FileVault (Mac) aanzetten |
| Back-ups / Time Machine | zelf verwijderen |

---

## Problemen oplossen

* **"python is not recognized"**: installeer Python opnieuw en vink *Add python.exe to PATH* aan, of gebruik de `py`-launcher.
* **`pip.exe` geblokkeerd / "DLL load failed"**: gebruik `python -m pip install -r requirements.txt`. De app gebruikt alleen pure-Python-pakketten.
* **Poort 5000 al in gebruik**: TG Joiner draait waarschijnlijk al. Sluit het andere venster of start met `TGJ_PORT=5001`.
* **Windows blokkeert `start_windows.bat` nog steeds**: rechtermuisknop op het bestand → **Eigenschappen** → **Blokkering opheffen**, of gebruik **Meer info → Toch uitvoeren**.
* **FloodWait / account beperkt**: stop, wacht en werk met kleinere porties. Zie de waarschuwingen hierboven.

## Tests

```bash
cd tg_joiner_web
python -m pip install pytest
python -m pytest tests -q
```

## Disclaimer

Deze software wordt geleverd "zoals hij is", zonder garantie. De makers zijn niet verantwoordelijk voor misbruik, voor geblokkeerde of beperkte Telegram-accounts of voor enige schade. Gebruik het alleen wettig en in lijn met de gebruiksvoorwaarden van Telegram en de geldende privacywetgeving.
