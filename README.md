# 🏠 Wohnungsradar

Meldet dir per Telegram jede neue Mietwohnung in **Wedding, Moabit, Schöneberg und Prenzlauer Berg**,
die zu einem deiner drei Suchprofile passt. Läuft kostenlos alle 10 Minuten auf GitHub, auch wenn dein Rechner aus ist.

| Profil | Zimmer | Fläche | Warmmiete |
|---|---|---|---|
| Klein | 1–2 | ab 30 m² | bis 850 € |
| Mittel | 3 | ab 75 m² | bis 2.000 € |
| Groß | 4–5 | ab 130 m² | bis 3.000 € |

Alle Profile ohne WBS. Anpassen kannst du alles in **`config.yaml`**.

**Portale:** inberlinwohnen.de (degewo, Gewobag, Howoge, WBM, Gesobau, Stadt und Land, berlinovo) ·
ImmoScout24 · Kleinanzeigen · WG-Gesucht

---

## Einrichtung (ca. 15 Minuten)

### 1. Telegram-Bot anlegen
1. Öffne in Telegram den Chat mit **@BotFather** und schicke `/newbot`.
2. Vergib einen Namen (z. B. „Mein Wohnungsradar“) und einen Benutzernamen, der auf `bot` endet.
3. Du bekommst einen **Token** wie `7123456789:AAH...`. Den brauchst du gleich.
4. Öffne deinen neuen Bot und schicke ihm irgendeine Nachricht (z. B. „Hallo“).
5. Rufe im Browser `https://api.telegram.org/bot<DEIN_TOKEN>/getUpdates` auf.
   Dort steht `"chat":{"id":123456789,...`. Diese Zahl ist deine **Chat-ID**.

### 2. Auf GitHub hochladen
1. Lege ein kostenloses Konto auf github.com an (falls noch nicht vorhanden).
2. Erstelle ein neues Repository, z. B. `wohnungsradar`.
   - **Öffentlich (public):** unbegrenzte Laufzeit, Prüfung alle 10 Minuten möglich.
     Sichtbar sind dann nur Code und `config.yaml` (Kieze, Budget), **nicht** dein Telegram-Token.
   - **Privat:** nur 2.000 Freiminuten im Monat. Stelle in `.github/workflows/wohnungsradar.yml`
     dann auf alle 30 Minuten um (`*/30 * * * *`).
3. Lade alle Dateien aus diesem Ordner hoch (auf der Repo-Seite: „Add file“ → „Upload files“).
   Wichtig: Der Ordner `.github/workflows/` muss mit hoch. Wenn das Hochladen per Browser
   versteckte Ordner auslässt, lege die Datei über „Add file“ → „Create new file“ mit dem
   Namen `.github/workflows/wohnungsradar.yml` an und kopiere den Inhalt hinein.

### 3. Token und Chat-ID hinterlegen
Im Repository: **Settings → Secrets and variables → Actions → New repository secret**
- `TELEGRAM_BOT_TOKEN` = dein Token
- `TELEGRAM_CHAT_ID` = deine Chat-ID

### 4. Starten
**Actions** → links „Wohnungsradar“ → **Run workflow**.
Nach ca. 1 Minute bekommst du „🚀 Wohnungsradar ist gestartet!“. Beim ersten Lauf werden
alle schon vorhandenen Anzeigen nur gemerkt, nicht einzeln geschickt. Danach kommt jede neue Wohnung sofort.

---

## So sieht eine Meldung aus
```
🏠 Moabit · inberlinwohnen.de
Helle 2-Zimmer-Wohnung mit Balkon
2 Zi. · 52 m² · 812 € warm
📍 Turmstraße 9, 10559 Mitte
degewo · frei ab 01.02.2027
🎯 Klein (1–2 Zi.)
Zur Anzeige →
```

## Gut zu wissen
- **Kleinanzeigen** zeigt in der Trefferliste nur die Kaltmiete. Die Warmmiete wird dort mit
  3 €/m² Nebenkosten geschätzt und in der Nachricht als „geschätzt“ markiert.
- **Kiez-Erkennung** läuft über Postleitzahl oder Kiezname in der Adresse. PLZ-Grenzen sind
  nicht genau die Kiezgrenzen. Wenn etwas fehlt oder zu viel kommt, passe die Listen in `config.yaml` an.
- **Aussortiert** werden Titel mit „Tausch“, „ich suche“, „Zwischenmiete“ und „befristet“.
  Ändern kannst du das unter `ausschlusswoerter`.
- Fällt ein Portal etwa eine Stunde lang aus (z. B. weil es die Abfrage blockiert oder
  seine Seite umgebaut hat), bekommst du eine ⚠️-Warnung. Die anderen Portale laufen weiter.
- **ImmoScout24** wird über die inoffizielle Schnittstelle der Handy-App abgefragt. Das kann
  ImmoScout jederzeit ändern. Als Absicherung lohnt sich zusätzlich ein normaler Such-Alert in der ImmoScout-App.
- Die Abfragen sind sparsam (wenige Seitenabrufe pro Portal alle 10 Minuten, mit Pausen dazwischen) und nur für deine private Suche gedacht.

## Lokal testen (optional)
```bash
pip install -r requirements.txt
python wohnungsradar.py          # ohne Telegram-Daten: Ausgabe nur im Terminal
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python wohnungsradar.py --test
```

Die Abfragen für die Portale orientieren sich am Open-Source-Projekt
[Fredy](https://github.com/orangecoding/fredy).
