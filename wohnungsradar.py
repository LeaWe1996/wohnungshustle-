#!/usr/bin/env python3
"""
Wohnungsradar – meldet neue Mietwohnungen in deinen Berliner Kiezen per Telegram.

Ablauf bei jedem Lauf:
  1. Alle eingeschalteten Portale abfragen (neueste Anzeigen zuerst)
  2. Nach Kiez, Zimmern, Fläche, Warmmiete und WBS filtern
  3. Nur Anzeigen melden, die noch nicht in seen.json stehen
  4. seen.json aktualisieren

Umgebungsvariablen:
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  – fehlen sie, wird nur in die Konsole geschrieben.

Aufruf:
  python wohnungsradar.py            normaler Lauf
  python wohnungsradar.py --test     schickt eine Testnachricht an Telegram
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml
from bs4 import BeautifulSoup

HIER = Path(__file__).resolve().parent
CONFIG_DATEI = HIER / "config.yaml"
STATE_DATEI = HIER / "seen.json"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
}
TIMEOUT = 30
SEEN_AUFBEWAHREN_TAGE = 90
FEHLER_WARNUNG_AB = 6  # nach so vielen Fehlschlägen in Folge kommt eine Telegram-Warnung


# ─────────────────────────────── Datenmodell ───────────────────────────────

@dataclass
class Wohnung:
    portal: str
    id: str
    titel: str
    link: str
    adresse: str = ""
    zimmer: float | None = None
    flaeche: float | None = None
    warmmiete: float | None = None
    warmmiete_geschaetzt: bool = False
    kaltmiete: float | None = None
    wbs_noetig: bool = False
    extra: str = ""  # z. B. Anbieter oder Bezugsdatum
    kiez: str = ""
    profile: list[str] = field(default_factory=list)

    @property
    def schluessel(self) -> str:
        return f"{self.portal}:{self.id}"


# ─────────────────────────────── Hilfsfunktionen ───────────────────────────────

def zahl(text) -> float | None:
    """Liest deutsche Zahlen: '1.079,17 €' → 1079.17, '2,5 Zi.' → 2.5, '195.000' → 195000."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    m = re.search(r"\d[\d.,]*", str(text))
    if not m:
        return None
    s = m.group(0).rstrip(".,")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif "." in s and len(s.rsplit(".", 1)[1]) == 3:
        s = s.replace(".", "")  # Tausenderpunkt
    try:
        return float(s)
    except ValueError:
        return None


def text_von(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el else ""


WBS_POSITIV = re.compile(r"\bWBS\b|Wohnberechtigungsschein", re.I)
WBS_NEGATIV = re.compile(r"(ohne|kein|keine|nicht)\s+(erforderlich\w*\s+)?(WBS|Wohnberechtigungsschein)|WBS\s*(nicht|kein)", re.I)


def braucht_wbs(text: str) -> bool:
    return bool(WBS_POSITIV.search(text or "")) and not WBS_NEGATIV.search(text or "")


def hole(url: str, **kwargs) -> requests.Response:
    r = requests.get(url, headers=BROWSER_HEADERS, timeout=TIMEOUT, **kwargs)
    r.raise_for_status()
    return r


# ─────────────────────────────── Portale ───────────────────────────────
# Jede Funktion gibt eine Liste von Wohnung-Objekten zurück.
# Gefiltert wird später zentral.

def portal_inberlinwohnen(cfg) -> list[Wohnung]:
    """Landeseigene Wohnungsbaugesellschaften (inberlinwohnen.de/wohnungsfinder).
    Die Seite liefert pro Seite 10 Wohnungen als Livewire-JSON im HTML."""
    basis = "https://inberlinwohnen.de/wohnungsfinder/"
    alle: dict[str, Wohnung] = {}
    seiten = 1
    seite = 1
    while seite <= seiten and seite <= 60:
        r = hole(basis, params={"page": seite})
        wohnungen, gesamt_seiten = parse_inberlinwohnen(r.text)
        if seite == 1 and not wohnungen:
            raise RuntimeError("Seitenaufbau unbekannt – keine Wohnungen gefunden")
        seiten = max(seiten, gesamt_seiten)
        for w in wohnungen:
            alle[w.id] = w
        seite += 1
        time.sleep(1)
    return list(alle.values())


def _ibw_detail(details, label):
    """Sucht in der verschachtelten Detailliste nach einem Eintrag mit passendem label."""
    if isinstance(details, list):
        for x in details:
            v = _ibw_detail(x, label)
            if v is not None:
                return v
    elif isinstance(details, dict):
        if details.get("label") == label:
            return details.get("value")
        for v in details.values():
            r = _ibw_detail(v, label)
            if r is not None:
                return r
    return None


def parse_inberlinwohnen(html_text: str) -> tuple[list[Wohnung], int]:
    soup = BeautifulSoup(html_text, "lxml")
    wohnungen, seiten = [], 1
    for el in soup.find_all(attrs={"wire:snapshot": True}):
        try:
            data = json.loads(el["wire:snapshot"]).get("data")
        except (ValueError, AttributeError):
            continue
        if not isinstance(data, dict):
            continue
        ids, pro_seite = data.get("itemIds"), data.get("itemsPerPage")
        if ids and pro_seite:
            ids = ids[0] if isinstance(ids[0], list) else ids
            seiten = max(seiten, -(-len(ids) // int(pro_seite)))
        item = data.get("item")
        if isinstance(item, list):
            item = item[0] if item else None
        if not isinstance(item, dict) or not item.get("deeplink"):
            continue
        adr = item.get("address")
        adr = adr[0] if isinstance(adr, list) and adr else (adr or {})
        firma = item.get("company")
        firma = firma[0].get("name", "").strip() if isinstance(firma, list) and firma and isinstance(firma[0], dict) else ""
        wbs = str(_ibw_detail(item.get("details"), "WBS") or "")
        warm = zahl(_ibw_detail(item.get("details"), "Gesamtmiete")) or zahl(item.get("rentGross"))
        adresse = ", ".join(x for x in [
            " ".join(x for x in [adr.get("street"), adr.get("number")] if x),
            " ".join(x for x in [adr.get("zipCode"), adr.get("district")] if x),
        ] if x)
        wohnungen.append(Wohnung(
            portal="inberlinwohnen",
            id=str(item.get("objectId") or item.get("id")),
            titel=(item.get("title") or "Wohnung").strip(),
            link=item["deeplink"],
            adresse=adresse,
            zimmer=zahl(item.get("rooms")),
            flaeche=zahl(item.get("area")),
            warmmiete=warm,
            kaltmiete=zahl(item.get("rentNet")),
            wbs_noetig=bool(wbs) and not re.search(r"nein|nicht|kein", wbs, re.I),
            extra=" · ".join(x for x in [firma, f"frei ab {item['occupationDate']}" if item.get("occupationDate") else ""] if x),
        ))
    return wohnungen, seiten


def portal_immoscout24(cfg) -> list[Wohnung]:
    """ImmoScout24 über die (inoffizielle) Schnittstelle der Handy-App.
    Holt die 100 neuesten Mietwohnungen in Berlin bis zur höchsten Warmmiete aller Profile."""
    max_warm = max(p["warmmiete_max"] for p in cfg["suchprofile"])
    params = {
        "searchType": "region",
        "realestatetype": "apartmentrent",
        "geocodes": "/de/berlin/berlin",
        "pricetype": "calculatedtotalrent",  # = Warmmiete
        "price": f"-{float(max_warm)}",
        "exclusioncriteria": "swapflat",     # keine Tauschwohnungen
        "sorting": "-firstactivation",       # neueste zuerst
        "pagesize": "100",
        "pagenumber": "1",
    }
    r = requests.post(
        "https://api.mobile.immobilienscout24.de/search/list",
        params=params,
        headers={"User-Agent": "ImmoScout_28.9_27.2_._", "Content-Type": "application/json",
                 "Accept": "application/json"},
        json={"supportedResultListTypes": [], "userData": {}},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    try:
        daten = r.json()
    except ValueError:
        raise RuntimeError("ImmoScout hat kein JSON geliefert (App-Kennung evtl. veraltet)")
    return parse_immoscout(daten)


def parse_immoscout(daten: dict) -> list[Wohnung]:
    wohnungen = []
    for eintrag in daten.get("resultListItems", []):
        if eintrag.get("type") != "EXPOSE_RESULT":
            continue
        item = eintrag.get("item", {})
        attr = [a.get("value", "") for a in item.get("attributes", [])]
        finde = lambda muster: next((a for a in attr if re.search(muster, a)), None)
        wohnungen.append(Wohnung(
            portal="immoscout24",
            id=str(item["id"]),
            titel=(item.get("title") or "Wohnung").strip(),
            link=f"https://www.immobilienscout24.de/expose/{item['id']}",
            adresse=(item.get("address") or {}).get("line", ""),
            zimmer=zahl(finde(r"\bZi")),
            flaeche=zahl(finde(r"m²")),
            warmmiete=zahl(finde(r"€")),
            extra="privat" if item.get("isPrivate") else "",
        ))
    return wohnungen


def portal_kleinanzeigen(cfg) -> list[Wohnung]:
    """Kleinanzeigen – Mietwohnungen Berlin, nur Angebote, neueste zuerst."""
    url = "https://www.kleinanzeigen.de/s-wohnung-mieten/berlin/anzeige:angebote/c203l3331"
    r = hole(url, params={"sortingField": "SORTING_DATE"})
    wohnungen = parse_kleinanzeigen(r.text, cfg.get("nebenkosten_schaetzung_pro_qm", 3.0))
    if not wohnungen and "srchrslt-adtable" not in r.text:
        raise RuntimeError("Seitenaufbau unbekannt oder Zugriff blockiert")
    return wohnungen


def parse_kleinanzeigen(html_text: str, nk_pro_qm: float) -> list[Wohnung]:
    soup = BeautifulSoup(html_text, "lxml")
    wohnungen = []
    for art in soup.select("#srchrslt-adtable article[data-adid]"):
        tags = text_von(art.select_one("p.font-strong.text-onSurfaceSubdued"))  # "40 m² · 2 Zi."
        flaeche = zahl(m.group(1)) if (m := re.search(r"([\d.,]+)\s*m²", tags)) else None
        zimmer = zahl(m.group(1)) if (m := re.search(r"([\d.,]+)\s*Zi", tags)) else None
        kalt = zahl(text_von(art.select_one("p.text-secondary")))
        warm = kalt + flaeche * nk_pro_qm if (kalt and flaeche) else kalt
        beschreibung = text_von(art.select_one("p.text-bodyRegular"))
        link = art.get("data-href") or ""
        wohnungen.append(Wohnung(
            portal="kleinanzeigen",
            id=art["data-adid"],
            titel=text_von(art.select_one("h3")) or "Wohnung",
            link=link if link.startswith("http") else "https://www.kleinanzeigen.de" + link,
            adresse=text_von(art.select_one("div.text-onSurfaceNonessential > span")),
            zimmer=zimmer,
            flaeche=flaeche,
            kaltmiete=kalt,
            warmmiete=warm,
            warmmiete_geschaetzt=bool(kalt and flaeche),
            wbs_noetig=braucht_wbs(beschreibung),
        ))
    return wohnungen


def portal_wg_gesucht(cfg) -> list[Wohnung]:
    """WG-Gesucht – 1-Zimmer-Wohnungen (Kategorie 1) und Wohnungen (Kategorie 2) in Berlin."""
    wohnungen = []
    for kategorie in ("1", "2"):
        url = f"https://www.wg-gesucht.de/wohnungen-in-Berlin.8.{kategorie}.1.0.html"
        r = hole(url, params={"sort_column": "0", "sort_order": "0"})
        gefunden = parse_wg_gesucht(r.text)
        if not gefunden and "offer_list_item" not in r.text:
            raise RuntimeError("Seitenaufbau unbekannt oder Zugriff blockiert")
        wohnungen += gefunden
        time.sleep(2)
    return wohnungen


def parse_wg_gesucht(html_text: str) -> list[Wohnung]:
    soup = BeautifulSoup(html_text, "lxml")
    wohnungen = []
    for karte in soup.select("#main_column .offer_list_item:not(.premium_sticky_asset)"):
        if not karte.get("data-id"):
            continue  # Werbung
        details_el = karte.select_one(".card-details-text")
        # title z. B. "2-Zimmer-Wohnung Berlin Wedding Müllerstraße 12"; der erste
        # .text-nowrap-Block ist der Wohnungstyp, der Rest ist der Ort.
        details = re.sub(r"\s+", " ", (details_el.get("title") if details_el else "") or "").strip()
        typ_el = details_el.select_one(".text-nowrap") if details_el else None
        typ = re.sub(r"\s+", " ", typ_el.get_text(" ", strip=True)).strip() if typ_el else ""
        for icon in ("bedroom_child", "map", "location_on"):
            typ = typ.replace(icon, "").strip()
        ort = details[len(typ):].strip() if typ and details.startswith(typ) else details
        zimmer = zahl(m.group(1)) if (m := re.search(r"([\d,.]+)\s*-?\s*Zimmer", details)) else None
        titel = text_von(karte.select_one(".card-offer-title-text")) or karte.get("aria-label", "")
        titel = re.sub(r"^Anzeige ansehen:\s*", "", titel)
        link = karte.get("href") or (karte.select_one("a[href]") or {}).get("href", "")
        wohnungen.append(Wohnung(
            portal="wg_gesucht",
            id=karte["data-id"],
            titel=titel or "Wohnung",
            link=link if link.startswith("http") else "https://www.wg-gesucht.de" + link,
            adresse=ort,
            zimmer=zimmer,
            flaeche=zahl(text_von(karte.select_one(".card-offer-property-size .card-subtitle"))),
            warmmiete=zahl(text_von(karte.select_one(".price-row .card-main-text"))),
            wbs_noetig=braucht_wbs(titel),
        ))
    return wohnungen


PORTALE = {
    "inberlinwohnen": ("inberlinwohnen.de", portal_inberlinwohnen),
    "immoscout24": ("ImmoScout24", portal_immoscout24),
    "kleinanzeigen": ("Kleinanzeigen", portal_kleinanzeigen),
    "wg_gesucht": ("WG-Gesucht", portal_wg_gesucht),
}


# ─────────────────────────────── Filter ───────────────────────────────

def finde_kiez(w: Wohnung, kieze: dict) -> str | None:
    adresse = w.adresse or ""
    plz_gefunden = set(re.findall(r"\b(1\d{4})\b", adresse))
    for kiez, regeln in kieze.items():
        if plz_gefunden & set(regeln.get("plz", [])):
            return kiez
    adresse_klein = adresse.lower()
    for kiez, regeln in kieze.items():
        for name in regeln.get("namen", []):
            if re.search(r"(?<![\w-])" + re.escape(name.lower()) + r"(?![\w-])", adresse_klein):
                return kiez
    return None


def passende_profile(w: Wohnung, profile: list[dict]) -> list[str]:
    treffer = []
    for p in profile:
        if w.zimmer is not None and not (p["zimmer_min"] <= w.zimmer <= p["zimmer_max"]):
            continue
        if w.flaeche is not None and w.flaeche < p["flaeche_min"]:
            continue
        if w.warmmiete is not None and w.warmmiete > p["warmmiete_max"]:
            continue
        # Fehlen Zimmer UND Fläche, ist die Anzeige zu dünn, um sie zuzuordnen.
        if w.zimmer is None and w.flaeche is None:
            continue
        treffer.append(p["name"])
    return treffer


def filtern(wohnungen: list[Wohnung], cfg: dict) -> list[Wohnung]:
    sperre = [s.lower() for s in cfg.get("ausschlusswoerter", [])]
    ergebnis = []
    for w in wohnungen:
        if any(s in w.titel.lower() for s in sperre):
            continue
        if cfg.get("wbs_ausschliessen", True) and (w.wbs_noetig or braucht_wbs(w.titel)):
            continue
        kiez = finde_kiez(w, cfg["kieze"])
        if not kiez:
            continue
        profile = passende_profile(w, cfg["suchprofile"])
        if not profile:
            continue
        w.kiez, w.profile = kiez, profile
        ergebnis.append(w)
    return ergebnis


# ─────────────────────────────── Telegram ───────────────────────────────

def euro(x: float | None) -> str:
    return "?" if x is None else f"{x:,.0f} €".replace(",", ".")


def nachricht(w: Wohnung) -> str:
    e = html.escape
    zeilen = [f"🏠 <b>{e(w.kiez)}</b> · {e(PORTALE.get(w.portal, (w.portal,))[0])}", f"<b>{e(w.titel[:150])}</b>"]
    eckdaten = []
    if w.zimmer is not None:
        eckdaten.append(f"{w.zimmer:g}".replace(".", ",") + " Zi.")
    if w.flaeche is not None:
        eckdaten.append(f"{w.flaeche:.0f} m²")
    if w.warmmiete is not None:
        if w.warmmiete_geschaetzt:
            eckdaten.append(f"~{euro(w.warmmiete)} warm (geschätzt, kalt {euro(w.kaltmiete)})")
        else:
            eckdaten.append(f"{euro(w.warmmiete)} warm")
    zeilen.append(" · ".join(eckdaten))
    if w.adresse:
        zeilen.append(f"📍 {e(w.adresse)}")
    if w.extra:
        zeilen.append(e(w.extra))
    zeilen.append(f"🎯 {e(', '.join(w.profile))}")
    zeilen.append(f'<a href="{e(w.link, quote=True)}">Zur Anzeige →</a>')
    return "\n".join(zeilen)


def sende(text: str) -> None:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("── (kein Telegram konfiguriert, nur Ausgabe) ──\n" + text + "\n")
        return
    for versuch in range(3):
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": False},
            timeout=TIMEOUT,
        )
        if r.status_code == 429:  # zu viele Nachrichten – kurz warten
            time.sleep(r.json().get("parameters", {}).get("retry_after", 5) + 1)
            continue
        if not r.ok:
            raise RuntimeError(f"Telegram-Fehler {r.status_code}: {r.text[:200]}")
        time.sleep(1.1)  # Telegram erlaubt ~1 Nachricht/Sekunde pro Chat
        return


# ─────────────────────────────── Zustand ───────────────────────────────

def lade_state() -> dict | None:
    if not STATE_DATEI.exists():
        return None
    return json.loads(STATE_DATEI.read_text(encoding="utf-8"))


def speichere_state(state: dict) -> None:
    grenze = (datetime.now(timezone.utc) - timedelta(days=SEEN_AUFBEWAHREN_TAGE)).isoformat()
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= grenze}
    STATE_DATEI.write_text(json.dumps(state, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")


# ─────────────────────────────── Hauptprogramm ───────────────────────────────

def main() -> int:
    cfg = yaml.safe_load(CONFIG_DATEI.read_text(encoding="utf-8"))

    if "--test" in sys.argv:
        sende("✅ Wohnungsradar: Testnachricht – Telegram ist richtig eingerichtet.")
        return 0

    state = lade_state()
    erster_lauf = state is None
    state = state or {"seen": {}, "fehler": {}}
    state.setdefault("fehler", {})
    jetzt = datetime.now(timezone.utc).isoformat()

    alle: list[Wohnung] = []
    for key, (name, funktion) in PORTALE.items():
        if not cfg.get("portale", {}).get(key, False):
            continue
        try:
            gefunden = funktion(cfg)
            print(f"{name}: {len(gefunden)} Anzeigen geladen")
            alle += gefunden
            if state["fehler"].get(key, 0) >= FEHLER_WARNUNG_AB:
                sende(f"✅ {name} funktioniert wieder.")
            state["fehler"][key] = 0
        except Exception as fehler:  # ein Portal darf die anderen nicht stoppen
            n = state["fehler"].get(key, 0) + 1
            state["fehler"][key] = n
            print(f"{name}: FEHLER ({n}x in Folge): {fehler}")
            if n == FEHLER_WARNUNG_AB:
                sende(f"⚠️ Wohnungsradar: {name} schlägt seit {n} Läufen fehl.\n"
                      f"Letzter Fehler: {html.escape(str(fehler)[:300])}")

    treffer = filtern(alle, cfg)
    neu = [w for w in treffer if w.schluessel not in state["seen"]]
    # Dieselbe Wohnung kann im selben Lauf doppelt auftauchen (z. B. zwei WG-Gesucht-Kategorien)
    neu = list({w.schluessel: w for w in neu}.values())
    print(f"{len(treffer)} passende Anzeigen, davon {len(neu)} neu")

    if erster_lauf:
        # Beim allerersten Lauf nicht mit allen bestehenden Anzeigen fluten.
        sende(f"🚀 Wohnungsradar ist gestartet!\n"
              f"Gerade sind {len(treffer)} passende Wohnungen online. "
              f"Ab jetzt melde ich dir jede neue sofort.\n\n"
              f"Kieze: {html.escape(', '.join(cfg['kieze']))}")
    fehlgeschlagen = set()
    if not erster_lauf:
        for w in neu:
            try:
                sende(nachricht(w))
            except Exception as fehler:
                print(f"Senden fehlgeschlagen: {fehler}")
                fehlgeschlagen.add(w.schluessel)  # nächstes Mal erneut versuchen
    for w in treffer:
        if w.schluessel not in fehlgeschlagen:
            state["seen"].setdefault(w.schluessel, jetzt)

    speichere_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
