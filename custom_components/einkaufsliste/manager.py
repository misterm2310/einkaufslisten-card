"""Das Herzstück: speichert Geschäfte, Kategorien, Artikel und Rezepte."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, time, timedelta
import logging
from pathlib import Path
from typing import Any
import uuid
from time import monotonic as _monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_point_in_utc_time, async_track_time_change, async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .categories import category_hints, guess_category
from .geocode import async_geocode, geo_key
from .netutil import photo_file_complete
from .nutrition import clean_nutrition
from .repairs import sync_issues
from .guest import info as guest_info
from .quantity import UNIT_CHOICES, amount_of, apply_unit, is_bare, norm_qty, split_qty, split_qty_ex, unit_of, with_amount
from .const import (
    CATEGORY_COLORS,
    CONF_CLEANUP_TIME,
    CONF_CLEANUP_WEEKDAY,
    CONF_MIN_AGE_DAYS,
    DEFAULT_CATEGORIES,
    DEFAULT_OPTIONS,
    DEFAULT_STORES,
    EVENT_CLEANUP,
    EVENT_TIMER,
    EVENT_ITEM_ADDED,
    EVENT_ITEM_BOUGHT,
    HISTORY_LIMIT,
    ERROR_LIMIT,
    OFFER_OPEN_DAYS,
    PRICE_LIMIT,
    PURCHASE_LIMIT,
    MAX_PHOTOS,
    RECIPE_GROUPS,
    RECIPE_GROUP_NAMES_EN,
    DEFAULT_CATEGORIES_EN,
    DEFAULT_STORES_EN,
    VERSION,
    PERSON_COLORS,
    LOG_DAY_CHOICES,
    LOG_DEFAULT_DAYS,
    LOG_LIMIT,
    SAVE_DELAY,
    SIGNAL_COOKING,
    SIGNAL_UPDATED,
    STORAGE_KEY,
    STORAGE_VERSION,
)

TYPO_LEARN_AFTER = 2  # so oft „Meintest du …?“ angenommen, dann wird von selbst korrigiert

_ACTOR: ContextVar[dict] = ContextVar("einkaufsliste_actor", default={})
_LOGGER = logging.getLogger(__name__)
PIN_MAX_FAILS = 5  # 🛡️ so viele falsche PIN-Eingaben …
PIN_LOCK_SECONDS = 60  # … dann so lange Sperre


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _now_iso() -> str:
    return dt_util.utcnow().isoformat()


def _local_date(iso: str | None) -> date | None:
    if not iso:
        return None
    parsed = dt_util.parse_datetime(iso)
    if parsed is None:
        return None
    return dt_util.as_local(parsed).date()


def _clean(text: Any) -> str | None:
    if text is None:
        return None
    text = str(text).strip()
    return text or None


def _norm_name(text: Any) -> str:
    """„ALDI SÜD“ -> „aldi süd“, „Netto Marken-Discount“ -> „netto marken discount“"""
    return re.sub(r"\s+", " ", re.sub(r"[^\wäöüß]+", " ", str(text or "").lower())).strip()


_HYPHEN_WORD = re.compile(r"(?<=[A-Za-zÄÖÜäöüß])-([a-zäöüß]+)")
_HYPHEN_SMALL = {"und", "oder", "in", "mit", "aus", "ohne", "für", "von", "zum", "zur", "im", "an", "auf", "bei"}


def _nice(text: Any) -> str | None:
    """Namen aufhübschen: Leerzeichen säubern, erster Buchstabe groß.

    „  milch “ -> „Milch“. Wörter wie „iPhone“ bleiben, wie sie sind.
    """
    text = _clean(text)
    if not text:
        return text
    text = " ".join(text.split())
    if text[0].islower() and (len(text) == 1 or not text[1].isupper()):
        text = text[0].upper() + text[1:]
        # „h-milch“ -> „H-Milch“, „coca-cola“ -> „Coca-Cola“ (nur wenn klein getippt; „und“, „mit“ & Co. bleiben)
        text = _HYPHEN_WORD.sub(
            lambda m: m.group(0) if m.group(1) in _HYPHEN_SMALL else f"-{m.group(1)[0].upper()}{m.group(1)[1:]}",
            text)
    return text


def _minutes(value: Any) -> int | None:
    """⏱️ Wie lange braucht das Rezept ungefähr? (Minuten, 1 bis 24 Stunden; leer = nicht angegeben)"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 1440 else None


def _step_items(value: Any, count: int) -> list[list[str] | None] | None:
    """🥕 Welche Zutaten gehören zu welchem Schritt? Pro Schritt eine Liste mit Zutaten-Namen
    (klein geschrieben) oder None = automatisch aus dem Schritt-Text erkennen. Alles None = weg."""
    if not isinstance(value, list) or count <= 0:
        return None
    out: list[list[str] | None] = []
    for entry in value[:count]:
        if isinstance(entry, list):
            names = []
            for n in entry[:80]:
                n = " ".join(str(n or "").split()).lower()[:100]
                if n and n not in names:
                    names.append(n)
            out.append(names)
        else:
            out.append(None)
    while out and out[-1] is None:
        out.pop()
    return out or None


def _servings(value: Any) -> int | None:
    """👥 Für wie viele Personen ist das Rezept? (leer = nicht angegeben)"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 99 else None


def _servings_unit(value: Any) -> str:
    """👥 Personen, 🍰 Bleche oder 🥧 Formen (z. B. beim Kuchen)."""
    return value if value in ("trays", "forms") else "persons"


def _default_recipe_groups(english: bool = False) -> list[dict[str, Any]]:
    """🏷️ Start-Liste der Rezept-Gruppen (änderbar in ⚙️ → Rezept-Gruppen)."""
    return [
        {"id": key, "name": RECIPE_GROUP_NAMES_EN.get(key, name) if english else name, "icon": icon,
         "color": CATEGORY_COLORS[k % len(CATEGORY_COLORS)]}
        for k, (key, (name, icon)) in enumerate(RECIPE_GROUPS.items())
    ]


def _abc(entry: dict[str, Any]) -> tuple[str, str]:
    """🔤 Sortier-Schlüssel A–Z wie im Telefonbuch: Ä wie A, ß wie ss, groß/klein egal."""
    def fold(text: Any) -> str:
        text = str(text or "").casefold()
        for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss")):
            text = text.replace(a, b)
        return text
    return fold(entry.get("name")), fold(entry.get("note"))


def product_key(name: str | None, note: str | None = None) -> str:
    """Ein Produkt = Name + Notiz („Käse · Gouda“ ≠ „Käse · Leerdammer“) – für Fotos und Barcodes.

    „Für wen“ spielt hier absichtlich keine Rolle: Leerdammer bleibt Leerdammer, egal für wen –
    gleiche Packung, gleicher Barcode, gleiches Foto.
    """
    name = (_clean(name) or "").lower()
    note = (_clean(note) or "").lower()
    return f"{name}|{note}" if note else name


def _note(text: Any) -> str | None:
    """Notiz immer mit Großbuchstaben am Anfang („bio“ -> „Bio“)."""
    text = _clean(text)
    return text[:1].upper() + text[1:] if text else None


def _own(text: Any) -> str | None:
    """✏️ Eigene Notiz: wie die Notiz mit Großbuchstaben am Anfang, aber nicht Teil des Produktnamens (und höchstens 120 Zeichen)."""
    text = _note(text)
    return text[:120] if text else None


def _clean_steps(text: Any) -> str | None:
    """Zubereitung: ein Schritt pro Zeile, leere Zeilen raus."""
    if not text:
        return None
    lines = [" ".join(line.split()) for line in str(text).splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines)[:8000] or None


def _clean_heat(rows: Any) -> list[dict[str, Any]]:
    """🔥 Backofen & Co.: Gerät, Modus, Grad, Minuten, Vorheizen, Hinweis, Schritt-Nummer – höchstens 6 Zeilen."""
    out: list[dict[str, Any]] = []
    for raw in rows or []:
        if not isinstance(raw, dict):
            continue

        def num(v: Any, hi: int) -> int | None:
            try:
                n = int(float(str(v).replace(",", ".")))
            except (TypeError, ValueError):
                return None
            return n if 0 < n <= hi else None

        row = {
            "device": (_clean(raw.get("device")) or "Backofen")[:30],
            "mode": (_clean(raw.get("mode")) or "")[:40] or None,
            "temp": num(raw.get("temp"), 1500),
            "minutes": num(raw.get("minutes"), 1440),
            "minutes_to": num(raw.get("minutes_to"), 1440),  # „15–20 Min“
            "preheat": bool(raw.get("preheat")),
            "note": (_clean(raw.get("note")) or "")[:60] or None,
        }
        if row["minutes_to"] and (not row["minutes"] or row["minutes_to"] <= row["minutes"]):
            row["minutes_to"] = None
        # 🔢 gehört zu diesen Zubereitungs-Schritten (ohne Nummern: für alle Schritte)
        raw_steps = raw.get("steps")
        if not isinstance(raw_steps, (list, tuple)):
            raw_steps = [raw_steps]
        nums = sorted({n for n in (num(x, 99) for x in raw_steps[:30]) if n})
        if nums:
            row["steps"] = nums
        if row["mode"] or row["temp"] or row["minutes"] or row["note"]:
            out.append(row)
    return out[:6]


def purchase_photo_key(purchase_id: str) -> str:
    """🧾📷 Bon-Foto zu einem Protokoll-Eintrag: Schlüssel „bon#<id>“ bei den Produkt-Fotos."""
    return f"bon#{purchase_id}".lower()


def _plan(value: Any) -> str:
    """📅 Wochenplan eines Rezepts: "" = nichts, "wish" = 💭 Essenswunsch, "week" = 📅 diese Woche."""
    return value if value in ("wish", "week") else ""


def recipe_step_photo_key(recipe_id: str, step: int) -> str:
    """📷 Foto zu einem Kochschritt (0 = erster Schritt): liegt bei den Produkt-Fotos, Schlüssel „rezept#<id>#s<n>“."""
    return f"rezept#{recipe_id}#s{int(step)}".lower()


def recipe_step_count(recipe: dict[str, Any]) -> int:
    return len([ln for ln in re.split(r"\n+", str(recipe.get("steps") or "")) if ln.strip()])


def recipe_photo_key(recipe_id: str) -> str:
    """Rezept-Fotos liegen bei den Produkt-Fotos, aber mit eigenem Schlüssel."""
    return f"rezept#{recipe_id}".lower()


def proposal_photo_key(proposal_id: str) -> str:
    """📝 Foto zu einem Rezept-Vorschlag (liegt bei den Produkt-Fotos); wandert bei „Freigeben“ ans Rezept."""
    return f"vorschlag#{proposal_id}".lower()


MAX_PROPOSALS = 50


def _key(
    name: str | None,
    note: str | None,
    for_whom: str | None,
    store_id: str | None,
    recipe_id: str | None = None,
) -> tuple[str, str, str, str, str]:
    """Zwei Artikel sind gleich, wenn Name, Notiz, „für wen“, Geschäft und Rezept gleich sind."""
    return (
        (_clean(name) or "").lower(),
        (_clean(note) or "").lower(),
        (_clean(for_whom) or "").lower(),
        store_id or "",
        recipe_id or "",
    )


def _icon(value: Any, default: str) -> str:
    """„dog“ oder „mdi:dog“ -> „mdi:dog“."""
    value = _clean(value)
    if not value:
        return default
    return value if ":" in value else f"mdi:{value.lower()}"


@callback
def person_name_for_user(hass: HomeAssistant, user_id: str | None) -> str | None:
    """Sucht die Person (person.xyz), die zu einem HA-Benutzer gehört."""
    if not user_id:
        return None
    for state in hass.states.async_all("person"):
        if state.attributes.get("user_id") == user_id:
            return state.attributes.get("friendly_name") or state.name
    return None


AUTO_CATEGORY: Any = object()  # add_item: „Kategorie nicht angegeben“ (≠ ausdrücklich keine)


def _name_list(value: Any, limit: int = 40, size: int = 60) -> list[str]:
    """Text (Zeilen/Komma/Semikolon) oder Liste -> saubere Liste kurzer Namen ohne Doppelte."""
    raw = re.split(r"[\n,;]+", value) if isinstance(value, str) else (value if isinstance(value, list) else [])
    out: list[str] = []
    for x in raw:
        t = " ".join(str(x or "").split())[:size]
        if t and t.lower() not in [o.lower() for o in out]:
            out.append(t)
        if len(out) >= limit:
            break
    return out


# 👁️ Listenansicht: was beim Artikel zu sehen ist (an/aus) – für alle ("_all") und pro Benutzer (Benutzer-ID)
VIEW_KEYS = (
    "qty", "note", "own_note", "for_whom", "added_by", "added_at", "checked_by", "cleanup", "store",
    "recipe", "barcode", "photo", "fav", "offer", "offer_price", "out", "gone", "zone_here", "move", "new", "cat_color",
    "tabs", "in_name", "in_store", "in_cat", "in_icons",  # 🧩 Leiste/Eingabe-Felder oben (an/aus)
    "done", "done_open",  # ✔️ Bereich „Erledigt“ zeigen / aufgeklappt starten (Standard beides an)
    "anim",  # ✔️ Abhak-Animation – pro Benutzer (Standard an)
    "greet",  # 👋 Gruß in der Leiste oben – pro Benutzer (Standard an)
    "plan",  # 📅 Essensplan bei den Rezepten – pro Benutzer (Standard an)
    "labels",  # 🏷️ Beschriftungen unter den Icons – pro Benutzer (ohne Eintrag gilt der Schalter aus ⚙️ → Extras)
    "calm",  # 🧘 ruhiger Modus: weniger Farbe, keine Animationen – pro Benutzer (Standard aus)
)
VIEW_CATS = ("open", "closed", "last")  # 📂 Kategorien beim Start: alle offen / alle zu / wie zuletzt
VIEW_FONTS = ("s", "m", "l")  # 🔠 Schriftgröße: kleiner / Standard / größer


def _clean_view(prefs: Any) -> dict[str, Any]:
    out: dict[str, Any] = {k: bool(v) for k, v in prefs.items() if k in VIEW_KEYS}
    if prefs.get("font") in VIEW_FONTS:
        out["font"] = prefs["font"]  # 🔠 auch „Standard“ (m) merken: „Meine Ansicht“ darf „Für alle: größer/kleiner“ überstimmen (#53)
    if prefs.get("cats") in VIEW_CATS:
        out["cats"] = prefs["cats"]  # 📂 Kategorien beim Start (auch „open“ merken: „Meine Ansicht“ darf „Für alle: zu“ überstimmen)
    return out
TODO_SYNC_MAX = 50  # 🔁 so viele To-do-Listen dürfen herübergeholt werden (früher 10)


_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


CAT_LEARN_AFTER = 2  # 🧠 ab so vielen Verschiebungen gilt ein Wortteil als gelernt


def _cat_tokens(name: str | None) -> list[str]:
    """Wörter ab 4 Buchstaben (klein) – „Tofu natur“ -> tofu, natur."""
    return [w for w in re.split(r"[^a-zäöüß]+", (name or "").lower()) if len(w) >= 4]


HOLIDAY_STATES = ("BW", "BY", "BE", "BB", "HB", "HH", "HE", "MV", "NI", "NW", "RP", "SL", "SN", "ST", "SH", "TH")


def _clean_branches(value: Any) -> list[dict[str, Any]] | None:
    """Filialen eines Geschäfts: Liste aus {id, name, hours, address, phone, tips}. Leer/None = keine Filialen."""
    if not value:
        return None
    if not isinstance(value, (list, tuple)):
        raise ValueError("Filialen bitte als Liste.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for b in list(value)[:12]:
        if not isinstance(b, dict):
            raise ValueError("Filiale ungültig.")
        name = _clean(b.get("name"))[:40] if isinstance(b.get("name"), str) else ""
        if not name:
            raise ValueError("Jede Filiale braucht einen Namen.")
        bid = b.get("id") if isinstance(b.get("id"), str) and b.get("id") and b.get("id") not in seen else _new_id()
        seen.add(bid)
        entry = {"id": bid, "name": name, "hours": _clean_hours(b.get("hours"))}
        addr = _clean_address(b.get("address"))  # ℹ️ Adresse und Telefon der Filiale (z. B. von OpenStreetMap)
        if addr:
            entry["address"] = addr
        phone = _clean_phone(b.get("phone"))
        if phone:
            entry["phone"] = phone
        tips = _clean_tips(b.get("tips"))  # 💡 eigene Tipps der Filiale (Steckbrief pro Filiale)
        if tips:
            entry["tips"] = tips
        country = _clean_country(b.get("country"))  # 🌍 Land der Filiale (leer = Land aus HA)
        if country:
            entry["country"] = country
        out.append(entry)
    return out or None


# 🌍 Währungen, die eindeutig ein Land verraten (EUR gilt in vielen Ländern → kein Hinweis)
CURRENCY_COUNTRY = {"CHF": "CH", "GBP": "GB", "DKK": "DK", "PLN": "PL", "CZK": "CZ", "SEK": "SE", "NOK": "NO", "HUF": "HU"}


def _offer_country(value: Any) -> str | None:
    """🌍 Land eines gemeldeten Angebots als ISO-Kürzel – Unfug wird still ignoriert (dann gilt es überall)."""
    try:
        return _clean_country(value)
    except ValueError:
        return None


def _clean_currency(value: Any) -> str | None:
    """💱 Währung: höchstens 5 Zeichen, nichts, was in einer Webseite Unfug anstellen kann."""
    text = re.sub(r"[<>\"'&`\s]", "", str(value or ""))[:5].upper() if isinstance(value, str) else ""
    return text or None


def _clean_geo_radius(value: Any) -> int:
    """📍 Umkreis in Metern: 20 bis 500, sonst 50."""
    try:
        return max(20, min(500, int(value)))
    except (TypeError, ValueError):
        return 50


def _clean_country(value: Any) -> str | None:
    """🌍 Land als ISO-Kürzel (DE, CH, IT …). Leer = Land aus Home Assistant."""
    code = str(value or "").strip().upper() if isinstance(value, str) else ""
    if not code:
        return None
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise ValueError("Das Land bitte als Kürzel, z. B. DE, CH oder IT.")
    return code


def split_address(address: str | None) -> tuple[str | None, str | None]:
    """📍 PLZ und Ort aus einer Adresszeile lesen („Bahnhofstr. 1, 8001 Zürich“ → 8001, Zürich). Nichts gefunden = None."""
    m = None
    for m in re.finditer(r"(?<![\d-])(\d{4,5})\s+([^\d,;]{2,}?)\s*(?=,|;|$)", address or ""):
        pass
    return (m.group(1), m.group(2).strip()) if m else (None, None)


def _clean_address(value: Any) -> str | None:
    """ℹ️ Adresse: eine Zeile, höchstens 120 Zeichen."""
    text = " ".join(str(value or "").split())[:120] if isinstance(value, str) else ""
    return text or None


def _clean_phone(value: Any) -> str | None:
    """ℹ️ Telefon: nur Ziffern, Leerzeichen und + - / ( ), höchstens 40 Zeichen."""
    text = " ".join(str(value or "").split()) if isinstance(value, str) else ""
    if not text:
        return None
    if len(text) > 40 or not re.fullmatch(r"[0-9+\-/() ]+", text) or not re.search(r"\d", text):
        raise ValueError("Die Telefonnummer bitte nur mit Ziffern (und + - / ( )).")
    return text


def _clean_tips(value: Any) -> str | None:
    """ℹ️ Eigene Tipps zum Geschäft („Parkplatz hinten ist frei“): höchstens 300 Zeichen, Zeilen bleiben."""
    if not isinstance(value, str):
        return None
    lines = [" ".join(x.split()) for x in value.replace("\r", "").split("\n")]
    text = "\n".join(x for x in lines if x)[:300].strip()
    return text or None


def _clean_flyer(value: Any) -> str | None:
    """Prospekt-Link: leer = keiner, sonst nur http(s)-Adresse ohne Leerzeichen, höchstens 500 Zeichen."""
    url = (value or "").strip() if isinstance(value, str) else ""
    if not url:
        return None
    if len(url) > 500 or re.search(r"\s", url) or not re.match(r"^https?://[^/\s]+", url, re.I):
        raise ValueError("Bitte eine Adresse, die mit https:// beginnt.")
    return url


def _clean_hours(value: Any) -> list[Any] | None:
    """Öffnungszeiten prüfen: None (keine Angabe) oder 7 Einträge (Mo..So).
    Je Tag: None = zu, sonst Liste von Zeitfenstern [[von, bis], ...] (alt: ein einzelnes [von, bis])."""
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 7:
        raise ValueError("Öffnungszeiten brauchen 7 Tage (Mo bis So).")
    out: list[Any] = []
    for day in value:
        if not day:
            out.append(None)
            continue
        if not isinstance(day, (list, tuple)):
            raise ValueError("Uhrzeit bitte als HH:MM.")
        ranges = [day] if len(day) == 2 and all(isinstance(x, str) for x in day) else list(day)
        clean: list[list[str]] = []
        for rng in ranges:
            if not isinstance(rng, (list, tuple)) or len(rng) != 2 or not all(
                isinstance(x, str) and _HHMM.match(x) for x in rng
            ):
                raise ValueError("Uhrzeit bitte als HH:MM.")
            if rng[1] <= rng[0]:
                raise ValueError("Ende muss nach dem Beginn liegen.")
            clean.append([rng[0], rng[1]])
        clean.sort()
        for a, b in zip(clean, clean[1:]):
            if b[0] < a[1]:
                raise ValueError("Zeitfenster dürfen sich nicht überschneiden.")
        out.append(clean or None)
    return None if all(d is None for d in out) else out


def _clean_source(value: Any) -> str | None:
    """🔗 Nur echte http(s)-Links (höchstens 500 Zeichen) als Rezept-Quelle zulassen."""
    text = str(value or "").strip()
    if len(text) > 500 or not re.match(r"^https?://[^\s<>\"']+$", text, re.IGNORECASE):
        return None
    return text


def _clean_year_stats(raw: Any) -> dict[str, dict[str, Any]]:
    """🎁 Zähler aus dem Speicher prüfen: nur Zahlen und Namen, nichts anderes."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out

    def counts(d: Any, limit: int) -> dict[str, int]:
        if not isinstance(d, dict):
            return {}
        return {str(k)[:80]: int(v) for k, v in list(d.items())[:limit] if isinstance(v, (int, float)) and v >= 0}

    for y, s in raw.items():
        if not (isinstance(y, str) and y.isdigit() and isinstance(s, dict)):
            continue
        months = s.get("months")
        if not (isinstance(months, list) and len(months) == 12 and all(isinstance(v, (int, float)) for v in months)):
            months = [0] * 12
        out[y] = {
            "added": int(s.get("added") or 0),
            "bought": int(s.get("bought") or 0),
            "who": counts(s.get("who"), 30),
            "buyers": counts(s.get("buyers"), 30),
            "items": counts(s.get("items"), 400),
            "stores": counts(s.get("stores"), 60),
            "months": [int(v) for v in months],
        }
    return out



def _money_value(amount: Any) -> float:
    """💱 „23,40“, „23.40“, „1.234,50“, „1'234.50“, „CHF 12.50“, „£12.50“ → Zahl (Währung egal, kommt aus HA)."""
    t = re.sub(r"[^\d,.\-]", "", str(amount).replace("'", "").replace("’", ""))
    if "," in t and "." in t:  # das letzte Zeichen von beiden ist das Komma der Nachkommastellen
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    else:
        t = t.replace(",", ".")
    return float(t)


def _ratings_of(recipe: dict[str, Any]) -> dict[str, Any]:
    """⭐ Bewertungen eines Rezepts (pro Person); alte Rezepte mit nur „stars“ werden zu einer Stimme „_alt“."""
    raw = recipe.get("ratings")
    out: dict[str, Any] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                s = int((v or {}).get("s") or 0) if isinstance(v, dict) else 0
            except (TypeError, ValueError):
                s = 0
            if 1 <= s <= 5:
                out[str(k)[:64]] = {"s": s, **({"n": str(v["n"])[:40]} if v.get("n") else {})}
    elif recipe.get("stars"):
        try:
            s = int(round(float(recipe["stars"])))
        except (TypeError, ValueError):
            s = 0
        if 1 <= s <= 5:
            out["_alt"] = {"s": s}
    return out


def _recipe_stars(recipe: dict[str, Any]) -> None:
    """⭐ Durchschnitt (eine Nachkommastelle) + Anzahl neu ausrechnen; keine Bewertung = Felder weg."""
    ratings = _ratings_of(recipe)
    if ratings:
        recipe["ratings"] = ratings
        recipe["stars"] = round(sum(v["s"] for v in ratings.values()) / len(ratings), 1)
        recipe["stars_n"] = len(ratings)
    else:
        for k in ("ratings", "stars", "stars_n"):
            recipe.pop(k, None)

class EinkaufslisteManager:
    """Verwaltet alle Daten der Einkaufsliste."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.stores: list[dict[str, Any]] = []
        self.categories: list[dict[str, Any]] = []
        self.items: list[dict[str, Any]] = []
        self.recipes: list[dict[str, Any]] = []
        self.proposals: list[dict[str, Any]] = []  # 📝 Rezept-Vorschläge, die auf ein OK warten
        self.persons: list[dict[str, Any]] = []
        self.recipe_groups: list[dict[str, Any]] = []  # 🏷️ Fisch, Fleisch, Gebäck … (mit Icon)
        self.photos: dict[str, dict[str, Any]] = {}  # Produktname (klein) -> Foto
        self.seen: dict[str, dict[str, str]] = {}  # Benutzer -> Geschäft -> zuletzt angeschaut
        self.barcodes: dict[str, dict[str, Any]] = {}  # Barcode -> gelernter Artikel
        self.own_notes: dict[str, str] = {}  # ✏️ Produkt-Schlüssel -> Eigene Notiz
        self.catalog_extra: dict[str, dict[str, Any]] = {}  # 📦 im Katalog angelegte Varianten ohne Artikel/Barcode
        self.aliases: dict[str, dict[str, Any]] = {}  # 🏷️ Spitzname (klein) -> {"name", "note"} des Produkts
        self.favorites: dict[str, dict[str, Any]] = {}  # ⭐ Produkt-Schlüssel -> {"name", "note"} (Favoriten für „alle auf die Liste“)
        self.cards: list[dict[str, Any]] = []  # 💳 Kundenkarten {"id","name","code","fmt","owner","owner_name","color"} (owner = Benutzer-ID, None = für alle)
        self.cards_on: bool = False  # 💳 Kundenkarten-Funktion an/aus (standardmäßig aus) – gilt für alle
        self.prices_on: bool = False  # 💶 Preis-Verlauf an/aus (standardmäßig aus) – gilt für alle
        self.qty_memory: bool = True  # 🔢 Menge merken (#56): an = wie zuletzt, aus = neu auf die Liste immer mit 1 – gilt für alle
        self.prices: dict[str, list[dict[str, Any]]] = {}  # 💶 Produkt-Schlüssel -> [{"id","t","s","a","w"}] bezahlte Preise (älteste zuerst)
        self.cat_words: dict[str, dict[str, int]] = {}  # 🧠 Kategorie lernt mit: Wortteil (klein) -> {Kategorie-ID: wie oft dorthin verschoben}
        self.typos: dict[str, dict[str, Any]] = {}  # 🧠 Tippfehler (klein) -> {"right": Name, "n": wie oft korrigiert}
        self._repair_cache: dict[str, Any] = {}  # 🩺 zuletzt gesetzte Reparatur-Hinweise (nur im Speicher)
        self.guest: dict[str, Any] | None = None  # 🎫 Gast-Link {"th","ph","salt","until","store_id","by"} – Link und PIN nur als Prüfsumme
        self._pin_fails = 0  # 🛡️ falsche PIN-Eingaben in Folge (nur im Speicher)
        self._pin_locked_until = 0.0
        self.pin_hash: str | None = None  # 🔒 PIN für die Einstellungen (nur als Prüfsumme gespeichert)
        self.note_templates: list[str] | None = None  # 📝 Vorlagen für die Eigene Notiz (None = Standard-Vorschläge)
        self.ai_agent: str | None = None  # 🤖 KI-Kochen: gewählter Home-Assistant-Assistent (bleibt gemerkt, auch wenn aus)
        self.ai_on: bool = False  # 🤖 KI-Kochen an/aus (Standard aus)
        self.ai_pantry: list[str] = []  # 🧂 „Immer im Haus“ – geht bei jeder KI-Kochen-Anfrage mit
        self.basics: list[str] = []  # 🧂 Zentrale Grundvorrat-Liste: gilt in ALLEN Rezepten als „haben wir immer“
        self.basics_on = False
        self.basics_one = True  # 🧂 neue Installation: nichts umzuziehen
        self.ai_avoid: list[str] = []  # 🚫 „Das nie vorschlagen“ (Allergien, Abneigungen)
        self.mascot: bool = False  # 🛒😊 Maskottchen an/aus – gilt für alle Karten und Handys
        self.plan_reset_on: bool = True  # 📅 Wochenplan: eingeplante Rezepte am Wochentag automatisch zurücksetzen
        self.plan_reset_day: int = 0  # 0 = Montag … 6 = Sonntag (Uhrzeit fest 03:30)
        self.plan_last_reset: str | None = None
        self.labels: bool = False  # 🏷️ Text unter den Icons an/aus – gilt für alle Karten und Handys
        self.privacy: bool = False  # 🔒 Datenschutz an = keine Kamera, keine Fotos, kein Barcode-Scanner (für alle Geräte)
        self.spend: bool = False  # 🧾 Einkaufs-Protokoll an/aus (standardmäßig aus) – gilt für alle
        self.auto_shop: bool = False  # 📍 Laden-Modus geht in der Zone von selbst an – ein Schalter für alle Geräte
        self.geo: dict[str, list[float] | None] = {}  # 📍 Merkzettel Adresse -> GPS-Punkt (None = nicht gefunden)
        self.geo_radius: int = 50  # 📍 so nah (Meter) muss man an einem Geschäft sein, damit es ohne Zone erkannt wird
        self._geo_task: Any = None
        self._geo_again = False
        self.view_prefs: dict[str, dict[str, bool]] = {}  # 👁️ Listenansicht: "_all" = für alle, sonst Benutzer-ID -> {Schlüssel: an/aus}
        self.spend_auto: bool = False  # 🧾 Protokoll von selbst anbieten, wenn alles abgehakt ist (Option, standardmäßig aus)
        self.year_on: bool = True  # 🎁 Jahresrückblick zählt mit (nur Zähler, keine Einzelheiten) – für alle an/aus
        self.year_stats: dict[str, dict[str, Any]] = {}  # 🎁 Zähler pro Jahr: eingetragen, gekauft, Produkte, Personen, Geschäfte, Monate
        self.year_since: str | None = None  # 🎁 seit wann gezählt wird (Datum)
        self.stat_start = _monotonic()  # 📊 Zähler für die Diagnose (Änderungen / gesendete Pakete seit dem Start)
        self.stat_changes = 0
        self.stat_pushes = 0
        self.health_cache: dict[str, Any] = {}  # 🩺 letztes Ergebnis für den Gesundheits-Sensor
        self.purchases: list[dict[str, Any]] = []  # 🧾 {"id","t","s","sn","w","wi","a"} – wer, wann, wo, wie viel
        self.todo_syncs: list[dict[str, Any]] = []  # 🔁 je To-do-Liste {"entity_id", "store_id", "count", "mode", "links"} – herüberholen
        self.grocy: dict[str, Any] = {}  # 🛒 Grocy-Dauerabgleich {"url","api_key","a_on",…} – der Schlüssel verlässt den Server nie
        self.offers_cfg: dict[str, Any] | None = None  # 🏷️ {"enabled", "zip", "stores", "hours", "key", "last", "ok", "error", "count"}
        self.offers_data: dict[str, list[dict[str, Any]]] = {}  # 🏷️ Artikelname klein -> Angebote
        self.offers_ext: dict[str, list[dict[str, Any]]] = {}  # 📬 Quelle -> Angebote aus eigenen Automationen (Dienst angebote_melden)
        self.timer_notify: dict[str, Any] | None = None  # ⏰ Kochtimer fertig → Handy {"services": [notify-Dienste], "starter": nur an den Starter}
        self.recalls_cfg: dict[str, Any] | None = None  # ⚠️ Rückruf-Warnung {"enabled", "last", "ok", "error", "checked"}
        self.recalls_hits: list[dict[str, Any]] = []  # ⚠️ Treffer {"id","title","link","date","products","found"} – das Neueste vorn
        self.recalls_seen: list[str] = []  # ⚠️ schon gemeldete Warnungen (gegen doppelte Meldungen)
        self.mail_seen: list[str] = []  # 📧 zuletzt eingetragene Mails (Nummer|Datum) – gegen doppeltes Eintragen
        self.mail_import: dict[str, Any] | None = None  # 📧 {"entry_id", "store_id", "senders", "count"} – per E-Mail
        self.photo_dir = Path(hass.config.path("einkaufsliste_fotos"))
        self.history: dict[str, dict[str, Any]] = {}
        self.last_cleanup: str | None = None
        self.log: list[dict[str, Any]] = []  # 📋 Verlauf, das Neueste hinten
        self.log_days: int = LOG_DEFAULT_DAYS
        self.errors: list[dict[str, Any]] = []  # 🐞 Fehler-Protokoll: {"t","w","m","n"} – das Neueste hinten
        self.holidays: dict[str, str] = {}  # 🎌 "JJJJ-MM-TT" -> Name (aus dem HA-Feiertagskalender, nicht gespeichert)
        self.holiday_cals: list[str] = []
        self.holidays_by_cal: dict[str, dict[str, str]] = {}  # 🎌 je Kalender, für „bestimmter Kalender“ pro Geschäft
        self.missed_hidden: dict[str, str] = {}  # 📈 „Oft nicht bekommen“ weggeklickt: "name|geschäft" -> seit wann
        self._actor = {}
        self._unsub_time: Callable[[], None] | None = None
        self._unsub_plan: Callable[[], None] | None = None
        self.timers: list[dict[str, Any]] = []  # ⏲️ Kochtimer (laufen hier in HA, nicht im Browser)
        self._unsub_timers: dict[str, Callable[[], None]] = {}
        self.cooking: dict[str, Any] | None = None  # 👨‍🍳 was gerade gekocht wird (nur im Speicher, für sensor.einkaufsliste_kochmodus)
        self._unsub_cooking: Callable[[], None] | None = None
        # 🧹 Aufräumen: in der Karte einstellbar (⚙️ → Aufräumen). None = noch nie gespeichert → alte Werte aus den Integrations-Optionen
        self.cleanup_cfg: dict[str, Any] | None = None

    # ------------------------------------------------------------------ Optionen
    def _opt(self, key: str) -> Any:
        if self.cleanup_cfg is not None and key in self.cleanup_cfg:
            return self.cleanup_cfg[key]
        return self.entry.options.get(key, DEFAULT_OPTIONS[key])

    @property
    def cleanup_on(self) -> bool:
        """🧹 Automatisches Aufräumen an/aus (Standard: an)."""
        return bool((self.cleanup_cfg or {}).get("on", True))

    @property
    def cleanup_skip_stores(self) -> list[str]:
        """🏬 Geschäfte, die beim automatischen Aufräumen ausgenommen sind (nur noch vorhandene)."""
        ids = (self.cleanup_cfg or {}).get("skip_stores") or []
        return [s for s in ids if self.store_by_id(s)]

    @property
    def pin_on(self) -> bool:
        """📌 Anpinnen erlaubt (Standard: aus). Aus = Pins bleiben gespeichert, zählen aber nicht."""
        return bool((self.cleanup_cfg or {}).get("pin_on", False))

    def set_cleanup(
        self, on: bool | None = None, weekday: int | None = None, time: str | None = None, min_age_days: int | None = None,
        skip_stores: list[str] | None = None, pin_on: bool | None = None,
    ) -> dict[str, Any]:
        """🧹 Aufräumen in der Karte einstellen: an/aus, Wochentag, Uhrzeit, Mindestalter, ausgenommene Geschäfte, 📌 Anpinnen (gilt für alle)."""
        cfg = {
            "skip_stores": self.cleanup_skip_stores,
            "pin_on": self.pin_on,
            "on": self.cleanup_on,
            CONF_CLEANUP_WEEKDAY: self.cleanup_weekday,
            CONF_CLEANUP_TIME: "%02d:%02d:00" % self.cleanup_time,
            CONF_MIN_AGE_DAYS: self.min_age_days,
        }
        if weekday is not None:
            if not 0 <= int(weekday) <= 6:
                raise ValueError("Diesen Wochentag gibt es nicht.")
            cfg[CONF_CLEANUP_WEEKDAY] = int(weekday)
        if time is not None:
            parts = str(time).strip().split(":")
            try:
                hour, minute = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
            except ValueError:
                raise ValueError("Die Uhrzeit verstehe ich nicht – bitte wie 03:00 schreiben.") from None
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError("Die Uhrzeit verstehe ich nicht – bitte wie 03:00 schreiben.")
            cfg[CONF_CLEANUP_TIME] = "%02d:%02d:00" % (hour, minute)
        if min_age_days is not None:
            if not 0 <= int(min_age_days) <= 60:
                raise ValueError("Bitte 0 bis 60 Tage.")
            cfg[CONF_MIN_AGE_DAYS] = int(min_age_days)
        if skip_stores is not None:
            cfg["skip_stores"] = [s for s in dict.fromkeys(skip_stores) if self.store_by_id(s)]
        if pin_on is not None:
            cfg["pin_on"] = bool(pin_on)
        if on is not None:
            if on and not cfg["on"]:
                self.last_cleanup = _now_iso()  # frisch eingeschaltet: nicht sofort Verpasstes nachholen
            cfg["on"] = bool(on)
        self.cleanup_cfg = cfg
        self._schedule_cleanup()
        self._changed()
        return {"on": cfg["on"], "next_cleanup": self.next_cleanup().isoformat() if cfg["on"] else None}

    @property
    def cleanup_weekday(self) -> int:
        return int(self._opt(CONF_CLEANUP_WEEKDAY))

    @property
    def cleanup_time(self) -> tuple[int, int]:
        parts = str(self._opt(CONF_CLEANUP_TIME)).split(":")
        try:
            return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
        except ValueError:
            return 3, 0

    @property
    def min_age_days(self) -> int:
        return int(self._opt(CONF_MIN_AGE_DAYS))

    # ------------------------------------------------------------ Laden/Speichern
    def _apply_defaults(self) -> None:
        """🌍 Startwerte (Erstes Einrichten / Werkseinstellungen): Geschäfte, Kategorien, Rezept-Gruppen in der Sprache von Home Assistant."""
        english = not str(getattr(self.hass.config, "language", "de") or "de").lower().startswith("de")
        self.stores = [
            {"id": _new_id(), "name": n, "color": c, "icon": i}
            for n, c, i in (DEFAULT_STORES_EN if english else DEFAULT_STORES)
        ]
        self.categories = [
            {"id": _new_id(), "name": n, "icon": i, "color": CATEGORY_COLORS[k % len(CATEGORY_COLORS)]}
            for k, (n, i) in enumerate(DEFAULT_CATEGORIES_EN if english else DEFAULT_CATEGORIES)
        ]
        self.recipe_groups = _default_recipe_groups(english)
        self.last_cleanup = _now_iso()

    async def async_factory_reset(self) -> dict[str, Any]:
        """💣 Werkseinstellungen: ALLES zurück auf Anfang wie bei einer frischen Installation – Liste, Katalog, Fotos
        (auch Reste im Foto-Ordner), Geschäfte, Kategorien, Personen, Rezepte, Karten, Grocy/To-do-Verbindungen und
        alle Schalter. Nur die PIN bleibt (damit sich niemand damit aus den Einstellungen aussperrt)."""
        counts = {"items": len(self.items), "products": len(self.products()), "recipes": len(self.recipes)}
        for key in list(self.photos):
            await self.async_remove_photo(key)

        def _sweep() -> int:
            n = 0
            if self.photo_dir.is_dir():
                for f in self.photo_dir.iterdir():
                    if f.is_file():
                        try:
                            f.unlink()
                            n += 1
                        except OSError:
                            pass
            return n

        counts["files"] = await self.hass.async_add_executor_job(_sweep)
        keep = {"hass", "entry", "_store", "_unsub_time", "_actor", "pin_hash", "_pin_fails", "_pin_locked_until"}
        fresh = EinkaufslisteManager(self.hass, self.entry)
        for k, v in fresh.__dict__.items():
            if k not in keep:
                setattr(self, k, v)
        self.cleanup_cfg = {"on": True, **{k: DEFAULT_OPTIONS[k] for k in (CONF_CLEANUP_WEEKDAY, CONF_CLEANUP_TIME, CONF_MIN_AGE_DAYS)}}
        self._schedule_cleanup()  # Aufräumen ist danach wieder an – Wecker neu stellen
        self._apply_defaults()
        self._changed()
        return counts

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data is None:
            self._apply_defaults()
            self._schedule_save()
            return
        self.stores = data.get("stores", [])
        self.categories = data.get("categories", [])
        self.items = data.get("items", [])
        self.recipes = data.get("recipes", [])
        self.proposals = [p for p in data.get("proposals", []) if isinstance(p, dict) and p.get("id")]
        self.history = data.get("history", {})
        self.last_cleanup = data.get("last_cleanup")
        cc = data.get("cleanup")
        self.cleanup_cfg = dict(cc) if isinstance(cc, dict) else None
        tidied = False  # 🔢 alte Mengen einheitlich schreiben („1“ -> „1x“, „1/2 tl“ -> „0,5 TL“)
        for item in self.items:  # ältere Daten auffüllen
            item.setdefault("for_whom", None)
            item.setdefault("recipe_id", None)
            item["note"] = _note(item.get("note"))
            new_qty = norm_qty(item.get("quantity"))
            tidied |= new_qty != item.get("quantity")
            item["quantity"] = new_qty
        for recipe in self.recipes:
            recipe.setdefault("steps", None)
            recipe.setdefault("heat", [])
            recipe.setdefault("servings", None)
            recipe.setdefault("servings_unit", "persons")
            recipe.setdefault("group", None)
            recipe["plan"] = _plan(recipe.get("plan"))
            for entry in recipe.get("items", []):
                entry["note"] = _note(entry.get("note"))
                new_qty = norm_qty(entry.get("quantity"))
                tidied |= new_qty != entry.get("quantity")
                entry["quantity"] = new_qty
                entry.setdefault("basic", False)
            # 🔀 Reihenfolge der Zutaten bleibt so, wie sie gespeichert wurde (kein A–Z mehr beim Start)
        self.photos = data.get("photos", {})
        self.seen = data.get("seen", {})
        for mine in self.seen.values():  # älter als v2.2.0: Blasen-Zeiten („b:…“) nachrüsten
            if not any(k.startswith("b:") for k in mine):
                for key, value in list(mine.items()):
                    mine["b:" + key] = value
        for k, cat in enumerate(self.categories):  # ältere Daten: Farben nachrüsten
            cat.setdefault("color", CATEGORY_COLORS[k % len(CATEGORY_COLORS)])
        self.barcodes = data.get("barcodes", {})
        self.aliases = data.get("aliases", {})
        self.favorites = data.get("favorites", {})
        self.cards = data.get("cards", [])
        self.cards_on = bool(data.get("cards_on", False))
        self.prices_on = bool(data.get("prices_on", False))
        self.qty_memory = bool(data.get("qty_memory", True))
        raw_prices = data.get("prices")
        self.prices = {
            str(k): [e for e in v if isinstance(e, dict) and isinstance(e.get("a"), (int, float))][-PRICE_LIMIT:]
            for k, v in raw_prices.items() if isinstance(v, list)
        } if isinstance(raw_prices, dict) else {}
        self.own_notes = data.get("own_notes", {})  # ✏️ Eigene Notiz pro Produkt (Name + Notiz)
        self.catalog_extra = data.get("catalog_extra", {})
        self._migrate_own_notes()
        self.typos = data.get("typos", {})
        cw = data.get("cat_words")
        self.cat_words = {k: {c: int(n) for c, n in v.items() if isinstance(n, int)} for k, v in cw.items() if isinstance(v, dict)} if isinstance(cw, dict) else {}
        self.pin_hash = data.get("pin")
        self.mascot = bool(data.get("mascot", False))
        self.plan_reset_on = bool(data.get("plan_reset_on", True))
        pd = data.get("plan_reset_day", 0)
        self.plan_reset_day = pd if isinstance(pd, int) and not isinstance(pd, bool) and 0 <= pd <= 6 else 0
        self.plan_last_reset = data.get("plan_last_reset")
        self.timers = [t for t in (data.get("timers") or []) if isinstance(t, dict) and t.get("id") and t.get("end")]
        self.labels = bool(data.get("labels", False))
        nt = data.get("note_templates")
        self.note_templates = [str(x) for x in nt][:30] if isinstance(nt, list) else None
        ag = data.get("ai_agent")
        self.ai_agent = str(ag) if isinstance(ag, str) and ag.startswith("conversation.") else None
        self.ai_on = bool(data.get("ai_on", False)) and self.ai_agent is not None
        self.ai_pantry = _name_list(data.get("ai_pantry"))
        self.ai_avoid = _name_list(data.get("ai_avoid"))
        self.basics = _name_list(data.get("basics"), limit=80)
        self.basics_on = bool(data.get("basics_on", False))
        # 🧂 Einmalig (2.76.28-beta.3): Es gibt nur noch EINEN Grundvorrat. Alte 🧂-Haken in einzelnen Rezepten wandern auf die
        # zentrale Liste (gelten dann überall), das „hier abgewählt“ aus beta.1/beta.2 fällt weg.
        self.basics_one = bool(data.get("basics_one", False))
        if not self.basics_one:
            moved = False
            for rec in self.recipes:
                for ri in rec.get("items") or []:
                    ri.pop("no_basic", None)
                    if ri.get("basic"):
                        self._add_basic(ri.get("name"))
                        ri["basic"] = False
                        moved = True
            if moved:
                self.basics_on = True
            self.basics_one = True
            tidied = True  # gleich dauerhaft speichern
        self.privacy = bool(data.get("privacy", False))
        self.spend = bool(data.get("spend", False))
        self.spend_auto = bool(data.get("spend_auto", False))
        self.year_on = bool(data.get("year_on", True))
        self.year_stats = _clean_year_stats(data.get("year_stats"))
        ys = data.get("year_since")
        self.year_since = ys if isinstance(ys, str) and len(ys) <= 10 else None
        self.auto_shop = bool(data.get("auto_shop", False))
        geo = data.get("geo")
        self.geo = {str(k): (v if isinstance(v, list) and len(v) == 2 else None) for k, v in geo.items()} if isinstance(geo, dict) else {}
        self.geo_radius = _clean_geo_radius(data.get("geo_radius", 50))
        self.view_prefs = {
            str(u): _clean_view(p)
            for u, p in (data.get("view_prefs") or {}).items() if isinstance(p, dict)
        }
        self.purchases = list(data.get("purchases") or [])
        raw_sync = data.get("todo_syncs")
        if raw_sync is None and data.get("todo_sync"):  # ♻️ früher gab es nur eine Liste
            raw_sync = [data["todo_sync"]]
        self.todo_syncs = [c for c in (raw_sync or []) if isinstance(c, dict) and c.get("entity_id")]
        self.mail_import = data.get("mail_import") or None
        self.mail_seen = [str(k) for k in (data.get("mail_seen") or [])][-50:]
        self.offers_cfg = data.get("offers_cfg") or None
        g = data.get("grocy")
        self.grocy = dict(g) if isinstance(g, dict) else {}
        self.offers_data = dict(data.get("offers_data") or {})
        raw_ext = data.get("offers_ext")
        self.offers_ext = {str(k): [o for o in v if isinstance(o, dict)] for k, v in raw_ext.items()
                           if isinstance(v, list)} if isinstance(raw_ext, dict) else {}
        self.recalls_cfg = data.get("recalls_cfg") or None
        tn = data.get("timer_notify")
        self.timer_notify = tn if isinstance(tn, dict) and (tn.get("services") or tn.get("starter")) else None
        self.recalls_hits = [h for h in (data.get("recalls_hits") or []) if isinstance(h, dict)]
        g = data.get("guest")
        self.guest = g if isinstance(g, dict) and isinstance(g.get("th"), str) and isinstance(g.get("ph"), str) else None
        self.recalls_seen = [str(k) for k in (data.get("recalls_seen") or [])]
        for store in self.stores:  # 📍 früher eine Zone pro Geschäft, jetzt beliebig viele
            if "zones" not in store:
                store["zones"] = [store["zone"]] if store.get("zone") else []
            store["zone"] = store["zones"][0] if store["zones"] else None
        self.log = data.get("log", [])
        self.log_days = int(data.get("log_days", LOG_DEFAULT_DAYS))
        self.missed_hidden = dict(data.get("missed_hidden") or {})
        self.errors = [e for e in (data.get("errors") or []) if isinstance(e, dict)][-ERROR_LIMIT:]
        if "persons" in data:
            self.persons = data["persons"]
        else:
            # Erstes Update: schon benutzte „für wen“-Namen als Personen übernehmen
            names: list[str] = []
            for entry in self.items + [ri for r in self.recipes for ri in r["items"]]:
                name = _clean(entry.get("for_whom"))
                if name and name.lower() not in (n.lower() for n in names):
                    names.append(name)
            self.persons = [{"id": _new_id(), "name": n} for n in names]
            if names:
                self._schedule_save()
        for k, person in enumerate(self.persons):  # ältere Daten: Farben nachrüsten
            person.setdefault("color", PERSON_COLORS[k % len(PERSON_COLORS)])
        if "recipe_groups" in data:
            self.recipe_groups = data["recipe_groups"]
            for k, grp in enumerate(self.recipe_groups):  # 🎨 Farben nachrüsten
                grp.setdefault("color", CATEGORY_COLORS[k % len(CATEGORY_COLORS)])
        else:  # erstes Update mit Rezept-Gruppen: fertige Liste zum Start
            self.recipe_groups = _default_recipe_groups()
            self._schedule_save()
        if tidied:  # aufgeräumte Mengen gleich dauerhaft speichern
            self._schedule_save()

    def _to_storage(self) -> dict[str, Any]:
        return {
            "stores": self.stores,
            "categories": self.categories,
            "items": self.items,
            "recipes": self.recipes,
            "proposals": self.proposals,
            "persons": self.persons,
            "recipe_groups": self.recipe_groups,
            "photos": self.photos,
            "barcodes": self.barcodes,
            "seen": self.seen,
            "history": self.history,
            "aliases": self.aliases,
            "favorites": self.favorites,
            "cards": self.cards,
            "cards_on": self.cards_on,
            "prices_on": self.prices_on,
            "qty_memory": self.qty_memory,
            "prices": self.prices,
            "own_notes": self.own_notes,
            "catalog_extra": self.catalog_extra,
            "typos": self.typos,
            "cat_words": self.cat_words,
            "pin": self.pin_hash,
            "mascot": self.mascot,
            "plan_reset_on": self.plan_reset_on,
            "plan_reset_day": self.plan_reset_day,
            "plan_last_reset": self.plan_last_reset,
            "timers": self.timers,
            "labels": self.labels,
            "note_templates": self.note_templates,
            "ai_agent": self.ai_agent,
            "ai_on": self.ai_on,
            "ai_pantry": self.ai_pantry,
            "ai_avoid": self.ai_avoid,
            "basics": self.basics,
            "basics_on": self.basics_on,
            "basics_one": self.basics_one,
            "privacy": self.privacy,
            "spend": self.spend,
            "spend_auto": self.spend_auto,
            "year_on": self.year_on,
            "year_stats": self.year_stats,
            "year_since": self.year_since,
            "auto_shop": self.auto_shop,
            "geo": self.geo,
            "geo_radius": self.geo_radius,
            "cleanup": self.cleanup_cfg,
            "view_prefs": self.view_prefs,
            "purchases": self.purchases,
            "todo_syncs": self.todo_syncs,
            "mail_import": self.mail_import,
            "mail_seen": self.mail_seen[-50:],
            "offers_cfg": self.offers_cfg,
            "grocy": self.grocy,
            "offers_data": self.offers_data,
            "offers_ext": self.offers_ext,
            "recalls_cfg": self.recalls_cfg,
            "timer_notify": self.timer_notify,
            "recalls_hits": self.recalls_hits,
            "guest": self.guest,
            "recalls_seen": self.recalls_seen,
            "last_cleanup": self.last_cleanup,
            "log": self.log,
            "log_days": self.log_days,
            "missed_hidden": self.missed_hidden,
            "errors": self.errors,
        }

    def _schedule_save(self) -> None:
        self._store.async_delay_save(self._to_storage, SAVE_DELAY)

    async def async_save_now(self) -> None:
        await self._store.async_save(self._to_storage())

    @callback
    def _changed(self) -> None:
        self.stat_changes += 1
        self._schedule_save()
        try:  # 🩺 Reparatur-Hinweise in HA aktuell halten (schreibt nur bei einer Änderung)
            sync_issues(self.hass, self, self._repair_cache)
        except Exception:  # noqa: BLE001 – ein Hinweis darf nie die Liste aufhalten
            _LOGGER.debug("Reparatur-Hinweise ließen sich nicht setzen", exc_info=True)
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    # ------------------------------------------------------------------ Ausgabe
    def next_cleanup(self, now: datetime | None = None) -> datetime:
        now = dt_util.as_local(now or dt_util.now())
        hour, minute = self.cleanup_time
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        candidate += timedelta(days=(self.cleanup_weekday - now.weekday()) % 7)
        if candidate <= now:
            candidate += timedelta(days=7)
        return candidate

    def last_scheduled_cleanup(self, now: datetime | None = None) -> datetime:
        now = dt_util.as_local(now or dt_util.now())
        hour, minute = self.cleanup_time
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        candidate -= timedelta(days=(now.weekday() - self.cleanup_weekday) % 7)
        if candidate > now:
            candidate -= timedelta(days=7)
        return candidate

    @callback
    def as_dict(self) -> dict[str, Any]:
        history = sorted(
            self.history.values(), key=lambda h: (-h.get("count", 0), h["name"].lower())
        )
        return {
            "stores": self.stores,
            "categories": self.categories,
            "items": self.items,
            "recipes": self.recipes,
            "proposals": self._visible_proposals(),
            "timers": self.timers,  # ⏲️ laufende/fertige Kochtimer
            "server_now": int(dt_util.utcnow().timestamp() * 1000),  # für die Uhr-Abweichung der Karte
            "persons": self.persons,
            "photos": {k: v.get("updated") for k, v in self.photos.items()},
            "photo_counts": {k: 1 + len(v["more"]) for k, v in self.photos.items() if v.get("more")},
            "version": VERSION,
            "holidays": self.holidays,  # 🎌 Feiertage der nächsten Wochen aus dem HA-Kalender („Feiertage“-Integration)
            "holiday_cals": self.holiday_cals,
            "holidays_by_cal": self.holidays_by_cal,
            "recipe_groups": self.recipe_groups,
            "category_hints": category_hints(self.categories),
            "category_learned": self._learned_words(),  # 🧠 Wortteil -> Kategorie (ab 2× verschoben)
            "seen": self.seen,
            "own_notes": self.own_notes,
            "favorites": sorted(self.favorites),  # ⭐ Produkt-Schlüssel (Name|Notiz, klein)
            "prices": self.prices if self.prices_on else {},  # 💶 Preis-Verlauf (nur wenn eingeschaltet)
            # 📦 ganzer Katalog (kompakt) – damit die Vorschläge beim Eintippen JEDES Produkt kennen, auch Varianten ohne Verlauf
            "catalog": [{"name": p["name"], "note": p["note"], "own_note": p["own_note"],
                         "store_id": p["store_id"], "category_id": p["category_id"]} for p in self.products()],
            "history": [{**h, "own_note": self.own_notes.get(h["name"].lower())} for h in history[:300]],
            "barcodes_by_name": self._barcodes_by_name(),
            "aliases": [{"alias": a, "name": t["name"], "note": t.get("note")} for a, e in sorted(self.aliases.items()) for t in self._al_targets(e)],
            "typos": {k: v["right"] for k, v in self.typos.items() if v.get("n", 0) >= TYPO_LEARN_AFTER},
            "scanned_new": len({product_key(b.get("name"), b.get("note")) for b in self.barcodes.values() if b.get("new") and b.get("name")}),
            "settings": {
                "cleanup_weekday": self.cleanup_weekday,
                "cleanup_time": "%02d:%02d" % self.cleanup_time,
                "min_age_days": self.min_age_days,
                "cleanup_on": self.cleanup_on,
                "cleanup_skip_stores": self.cleanup_skip_stores,
                "pin_on": self.pin_on,
                "view_prefs": self.view_prefs,
                "next_cleanup": self.next_cleanup().isoformat(),
                "pin": bool(self.pin_hash),
                "app_url": self._app_url(),
                "mascot": self.mascot,
                "plan_reset_on": self.plan_reset_on,
                "plan_reset_day": self.plan_reset_day,
                "labels": self.labels,
                "note_templates": self.effective_note_templates(),
                "note_templates_custom": self.note_templates is not None,
                "ai_agent": self.ai_agent,
                "ai_on": self.ai_on,
                "ai_pantry": self.ai_pantry,
                "ai_avoid": self.ai_avoid,
                "basics": self.basics,
                "basics_on": self.basics_on,
                "privacy": self.privacy,
                "cards_on": self.cards_on,
                "prices_on": self.prices_on,
                "qty_memory": self.qty_memory,
                "spend": self.spend,
                "spend_auto": self.spend_auto,
                "year_on": self.year_on,
                "auto_shop": self.auto_shop,
                "geo_radius": self.geo_radius,
                "todo_syncs": [self._todo_sync_info(c) for c in self.todo_syncs],
                "mail_import": self._mail_import_info(),
                "offers": self._offers_info(),
                "recalls": self.recalls_info(),
                "timer_notify": self.timer_notify,
                "grocy": self.grocy_info(),
                "guest": guest_info(self),  # 🎫 läuft ein Gast-Link? (nie Schlüssel oder PIN)
                "errors": len(self.errors),
                "errors_24h": self._errors_since(timedelta(hours=24)),
            },
            "missed": self.missed_counts(),
            "geo": self.geo_info(),
            "offers": self._offers_merged(),
            "missed_hidden": self.missed_hidden,
        }

    def _todo_sync_info(self, cfg: dict[str, Any]) -> dict[str, Any]:
        st = self.hass.states.get(cfg["entity_id"])
        info = {k: v for k, v in cfg.items() if k != "links"}
        return {**info, "mode": info.get("mode", "move"), "name": st.name if st else cfg["entity_id"],
                "ok": st is not None and st.state != "unavailable"}

    def store_for_retailer(self, retailer: str | None) -> str | None:
        """🏷️ „ALDI SÜD“ -> dein Geschäft „Aldi“ (am Namen erkannt)."""
        r = _norm_name(retailer)
        if not r:
            return None
        best_len = 0
        best_id: str | None = None
        for st in self.stores:
            n = _norm_name(st["name"])
            if not n:
                continue
            if n == r:
                return st["id"]
            if (n in r.split() or r.startswith(n + " ") or n.startswith(r + " ")) and len(n) > best_len:
                best_len, best_id = len(n), st["id"]
        return best_id

    @staticmethod
    def _parse_offer_dt(value: Any, end_of_day: bool = False) -> datetime | None:
        """Datum/Zeit robust lesen: ohne Zeitzone gilt lokale Zeit, nur Datum = Tagesanfang (bzw. -ende)."""
        text = str(value or "").strip()
        if not text:
            return None
        try:
            dt = None if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else dt_util.parse_datetime(text)
            if dt is None:
                d = dt_util.parse_date(text)
                if d is None:
                    return None
                dt = datetime.combine(d, time(23, 59, 59) if end_of_day else time(0, 0))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
            return dt
        except (ValueError, TypeError):
            return None

    @staticmethod
    def offer_note(offer: dict[str, Any]) -> str:
        """„🏷️ 1,19 € bis Sa.“ – liegt der Start in der Zukunft: „🏷️ 1,19 € ab Mo.“"""
        price = f"{float(offer.get('p') or 0):.2f}".replace(".", ",") + " " + EinkaufslisteManager.currency_sign(offer.get("cur"))
        names = ["Mo.", "Di.", "Mi.", "Do.", "Fr.", "Sa.", "So."]
        start = EinkaufslisteManager._parse_offer_dt(offer.get("from"))
        end = EinkaufslisteManager._parse_offer_dt(offer.get("to"), end_of_day=True)
        if start is not None and start > dt_util.utcnow():
            return f"🏷️ {price} ab {names[dt_util.as_local(start).weekday()]}"
        if end is not None:
            return f"🏷️ {price} bis {names[dt_util.as_local(end).weekday()]}"
        return f"🏷️ {price}"

    @staticmethod
    def currency_sign(cur: Any) -> str:
        """💱 „EUR“/leer -> „€“, sonst das Kürzel (z. B. „CHF“)."""
        c = str(cur or "").strip()
        return "€" if c.upper() in ("", "EUR", "€") else c

    # ------------------------------------------------------------------ 📬 Angebote aus eigenen Automationen
    EXT_MAX = 300  # je Quelle höchstens so viele Angebote merken

    def report_offers(self, offers: list[dict[str, Any]], source: str | None = None,
                      replace: bool = True, now: datetime | None = None,
                      country: str | None = None) -> dict[str, Any]:
        """📬 Dienst „angebote_melden“: eine eigene Automation (z. B. AppDaemon, REST, Scraper) meldet Angebote.
        Die Karte zeigt sie wie die Marktguru-Angebote (🏷️ am Artikel, „🛒 Hier kaufen“).
        Es geht dabei nichts ins Internet – die Liste nimmt nur an, was ihr geschickt wird."""
        now = now or dt_util.utcnow()
        src = re.sub(r"\s+", " ", str(source or "").strip())[:40] or "extern"
        call_country = _offer_country(country)
        new: list[dict[str, Any]] = []
        skipped = 0
        for raw in offers or []:
            name = re.sub(r"\s+", " ", str(raw.get("name") or "").strip())[:200]
            price = raw.get("price")
            if not name or price is None:
                skipped += 1
                continue
            to = str(raw.get("valid_until") or "").strip()[:40] or None
            end = self._parse_offer_dt(to, end_of_day=True) if to else None
            if end is not None and end <= now:
                skipped += 1  # schon vorbei
                continue
            frm = str(raw.get("valid_from") or "").strip()[:40] or None
            reg = raw.get("regular_price")
            store = str(raw.get("store") or "").strip()[:60] or src
            title = str(raw.get("title") or "").strip()[:200] or name
            off = {"n": name, "r": store, "p": round(float(price), 2), "from": frm, "to": to,
                   "d": title, "q": (str(raw.get("description") or "").strip()[:200] or None), "img": None,
                   "cur": _clean_currency(raw.get("currency")), "src": src}
            # 🌍 Land: am Angebot → am Aufruf → aus der Währung (CHF = Schweiz). Sonst gilt es überall.
            ctry = _offer_country(raw.get("country")) or call_country or CURRENCY_COUNTRY.get(off["cur"] or "")
            if ctry:
                off["ctry"] = ctry
            if reg is not None and float(reg) > off["p"]:
                off["op"] = round(float(reg), 2)
            url = self._offer_url(raw.get("url"))
            if url:
                off["url"] = url  # 🔗 Produktseite des Geschäfts (nur https)
            key = f"{src}|{name.lower()}|{store.lower()}|{title.lower()}"
            off["id"] = "ext-" + hashlib.sha1(key.encode()).hexdigest()[:12]
            new.append(off)
        if replace:
            merged = {o["id"]: o for o in new}
        else:
            merged = {o["id"]: o for o in self.offers_ext.get(src, [])}
            merged.update({o["id"]: o for o in new})
        lst = list(merged.values())[-self.EXT_MAX:]
        if lst:
            self.offers_ext[src] = lst
        else:
            self.offers_ext.pop(src, None)
        found = self._offers_ext_matched()
        names = sorted({n for n, offs in found.items() if any(o.get("src") == src for o in offs)})
        self._changed()
        return {"source": src, "count": len(lst), "skipped": skipped, "matched": names}

    @staticmethod
    def _offer_url(value: Any) -> str | None:
        """🔗 Nur echte https-Links (keine Leerzeichen, höchstens 500 Zeichen) – alles andere fällt weg."""
        u = str(value or "").strip()
        return u if re.fullmatch(r"https://[^\s<>\"']{3,500}", u) else None

    def _ext_match(self, text: str, open_names: list[str]) -> str | None:
        """Welcher offene Artikel passt zum gemeldeten Namen? Gleicher Name – sonst der längste Artikelname,
        der als ganzes Wort darin steckt („1 Sack Äpfel · Aber nur Pink Lady“ -> „Äpfel“)."""
        low = text.strip().lower()
        if low in open_names:
            return low
        best = None
        for n in open_names:
            if len(n) < 3 or (best and len(n) <= len(best)):
                continue
            if re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", low):
                best = n
        return best

    def _offers_ext_matched(self, now: datetime | None = None) -> dict[str, list[dict[str, Any]]]:
        """📬 Gemeldete Angebote -> {offener Artikelname klein: [Angebote]} (abgelaufene fallen weg)."""
        if not self.offers_ext:
            return {}
        now = now or dt_util.utcnow()
        open_names = sorted({i["name"].strip().lower() for i in self.items
                             if not i["checked"] and not i.get("from_offer")})
        out: dict[str, list[dict[str, Any]]] = {}
        for lst in self.offers_ext.values():
            for o in lst:
                end = self._parse_offer_dt(o.get("to"), end_of_day=True) if o.get("to") else None
                if end is not None and end <= now:
                    continue
                k = self._ext_match(o.get("n") or "", open_names)
                if k:
                    out.setdefault(k, []).append({x: v for x, v in o.items() if x != "n"})
        return out

    def _offers_merged(self) -> dict[str, list[dict[str, Any]]]:
        """🏷️ Marktguru (nur wenn eingeschaltet) + 📬 gemeldete Angebote (immer – kommen aus dem eigenen Haus)."""
        out = {k: list(v) for k, v in self.offers_data.items()} if (self.offers_cfg or {}).get("enabled") else {}
        try:
            for k, v in self._offers_ext_matched().items():
                out.setdefault(k, []).extend(v)
        except Exception:  # noqa: BLE001 – kaputte Meldung darf die Liste nie blockieren
            _LOGGER.exception("Gemeldete Angebote konnten nicht zugeordnet werden")
        return out

    def prune_offers_ext(self, now: datetime | None = None) -> int:
        """⌛ Abgelaufene gemeldete Angebote wegwerfen."""
        now = now or dt_util.utcnow()
        n = 0
        for src in list(self.offers_ext):
            keep = []
            for o in self.offers_ext[src]:
                end = self._parse_offer_dt(o.get("to"), end_of_day=True) if o.get("to") else None
                if end is not None and end <= now:
                    n += 1
                else:
                    keep.append(o)
            if keep:
                self.offers_ext[src] = keep
            else:
                del self.offers_ext[src]
        if n:
            self._changed()
        return n

    def take_offer(self, offer: dict[str, Any], item_id: str | None = None, name: str | None = None,
                   store_id: str | None = None, by: str | None = None, by_id: str | None = None,
                   extra: bool = False) -> dict[str, Any]:
        """🛒 Angebot übernehmen (extra=True: „zusätzlich“ – dein Produkt bleibt offen, wird nicht abgehakt): neuer Artikel mit dem Namen des Angebots (im Geschäft des Angebots),
        das Angebot steht in einem eigenen Feld (nicht in der Notiz), das ursprüngliche Produkt wird abgehakt.
        Artikel aus Angeboten verschwinden beim Abhaken ganz."""
        store_id = self._check_store(store_id)
        original = self.get_item(item_id) if item_id else None
        if original is None and name:  # „Angebote suchen“: offenes Produkt mit diesem Namen auf der Liste?
            low = name.strip().lower()
            original = next((i for i in self.items if not i["checked"] and not i.get("from_offer")
                             and not i.get("recipe_id") and i["name"].strip().lower() == low), None)
        offer_name = (offer.get("d") or name or (original or {}).get("name") or "").strip()
        if extra:  # 🔀 ähnliches Angebot „zusätzlich“: dein Produkt bleibt, wie es ist (nicht abhaken, nicht merken)
            original = None
        created = False
        if original is not None and (not offer_name or offer_name.lower() == original["name"].strip().lower()):
            item = original  # gleicher Name = dein Produkt: das Angebot hängt nur daran, es wird nie gelöscht
            if store_id is not None and item["store_id"] != store_id and not item["checked"]:
                item = self.move_item(item["id"], store_id or "~none", by, by_id)
            original = None
        else:
            before = len(self.items)
            item = self.add_item(offer_name, store_id=store_id, added_by=by, added_by_id=by_id, from_offer=True)
            created = len(self.items) > before  # gab es den Artikel schon, ist er dein Produkt
        if created:
            item["from_offer"] = True  # erst durch das Angebot entstanden: verschwindet mit dem Angebot
            if original is not None:  # dein ursprüngliches Produkt merken, damit es danach zurückkommt
                item["orig"] = {"id": original["id"], "name": original["name"], "added_at": original.get("added_at"),
                                "added_by": original.get("added_by"), "added_by_id": original.get("added_by_id")}
        item["offer"] = {"to": offer.get("to"), "from": offer.get("from"), "r": offer.get("r"), "p": offer.get("p"),
                         "taken": _now_iso()}  # „taken“: ohne Enddatum zählen die 14 Tage ab hier
        cur = _clean_currency(offer.get("cur"))
        if cur:
            item["offer"]["cur"] = cur  # 💱 z. B. CHF (höchstens 5 Zeichen, nur Buchstaben/Zeichen ohne < > " ')
        url = self._offer_url(offer.get("url"))
        if url:
            item["offer"]["url"] = url  # 🔗 Link zum Angebot bleibt am Artikel
        self._log("update", item, f"Angebot {offer.get('r') or ''} {self.offer_note(offer)}".strip(), who=by)
        if original is not None and not original["checked"]:
            self.set_checked(original["id"], True, by, by_id)  # das eigentliche Produkt ist „erledigt“
        self._changed()
        return item

    @callback
    def expire_offers(self, now: datetime | None = None) -> int:
        """⌛ Abgelaufene Angebote: „⌛ Angebot vorbei“ steht noch 1 Tag. Danach fällt das Angebot weg –
        bei deinem Produkt bleibt der Artikel, ein durch das Angebot entstandener Artikel wird gelöscht
        und dein ursprüngliches Produkt kommt wieder auf die Liste (Datum der ersten Eingabe bleibt)."""
        now = now or dt_util.utcnow()
        n = 0
        gone_items: list[dict[str, Any]] = []
        for item in list(self.items):
            try:
                off = item.get("offer")
                if not off:
                    continue
                if off.get("expired"):
                    gone = self._parse_offer_dt(off["expired"])
                    if gone is not None and now - gone >= timedelta(days=1):
                        if item.get("from_offer"):
                            gone_items.append(item)  # 1 Tag „Angebot vorbei“ ist um – Angebots-Artikel raus
                        else:
                            item.pop("offer", None)
                        n += 1
                    continue
                if off.get("to"):
                    to = self._parse_offer_dt(off["to"], end_of_day=True)
                else:  # 📅 ohne Enddatum: nach 14 Tagen (ab Übernahme) wie abgelaufen
                    taken = self._parse_offer_dt(off.get("taken"))
                    if taken is None:
                        off["taken"] = now.isoformat()  # alte Angebote ohne Datum: ab jetzt zählen
                        continue
                    to = taken + timedelta(days=OFFER_OPEN_DAYS)
                if to is None or to > now:
                    continue
                part = off.get("part") or ""
                note = item.get("note") or ""
                if part and part in note:  # alte Artikel (vor 2.39): Angebot steckte in der Notiz
                    note = note.replace(" · " + part, "").replace(part, "").strip(" ·")
                    item["note"] = note or None
                item["offer"] = {"expired": now.isoformat()}
                n += 1
            except Exception:  # noqa: BLE001 – ein kaputtes Angebot darf nie alle anderen blockieren
                _LOGGER.exception("Angebot konnte nicht geprüft werden: %s", item.get("name"))
        for item in gone_items:
            try:
                self.items.remove(item)
                self._log("remove", item, "Angebot vorbei", who="automatisch")
                orig = item.get("orig") or {}
                old = next((i for i in self.items if i["id"] == orig.get("id")), None)
                if old is not None and old["checked"] and not any(
                        i is not old and not i["checked"] and i["name"].lower() == old["name"].lower()
                        and i["store_id"] == old["store_id"] for i in self.items):
                    self.set_checked(old["id"], False, None, None)  # dein Produkt zurück auf die Liste …
                    old.update(added_at=orig.get("added_at") or old.get("added_at"),  # … mit dem alten Datum
                               added_by=orig.get("added_by"), added_by_id=orig.get("added_by_id"))
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Abgelaufenes Angebot konnte nicht entfernt werden")
        if n:
            self._changed()
        return n

    def _offers_info(self) -> dict[str, Any] | None:
        """🏷️ Angebote-Einstellungen für die Karte (ohne Schlüssel)."""
        cfg = self.offers_cfg
        if not cfg:
            return None
        return {k: cfg.get(k) for k in ("enabled", "zip", "stores", "hours", "last", "ok", "error", "count", "foreign")}

    def set_offers(self, enabled: bool, zip_code: str | None = None, stores: list[str] | None = None,
                   hours: int | None = None) -> dict[str, Any] | None:
        """🏷️ Angebote ein-/ausschalten (inoffiziell über Marktguru)."""
        from .offers import INTERVALS  # noqa: PLC0415

        cfg = dict(self.offers_cfg or {})
        if enabled:
            zip_code = re.sub(r"\D", "", str(zip_code or cfg.get("zip") or ""))
            if not 4 <= len(zip_code) <= 5:
                raise ValueError("Bitte deine Postleitzahl eintragen.")
            cfg.update(enabled=True, zip=zip_code,
                       stores=[s for s in (stores if stores is not None else cfg.get("stores", [])) if self.store_by_id(s)],
                       hours=hours if hours in INTERVALS else cfg.get("hours", 6), last=None)
            self.offers_cfg = cfg
        else:
            if cfg:
                cfg["enabled"] = False
            self.offers_cfg = cfg or None
            self.offers_data = {}
        if getattr(self, "offers", None) is not None:
            self.offers.start()
        self._changed()
        return self._offers_info()

    def set_timer_notify(self, services: list[str] | None, starter: bool = False) -> dict[str, Any] | None:
        """⏰ Kochtimer fertig: an diese Handys melden (notify-Dienste, z. B. mobile_app_marcos_handy).
        starter = nur an die Handys des Starters (braucht keine Liste). Leer und ohne starter = aus."""
        clean: list[str] = []
        for svc in services or []:
            name = str(svc or "").strip().lower().removeprefix("notify.")
            if re.fullmatch(r"[a-z0-9_]{1,80}", name) and name not in clean:
                clean.append(name)
        self.timer_notify = {"services": clean[:10], "starter": bool(starter)} if clean or starter else None
        self._changed()
        return self.timer_notify

    def _starter_services(self, user_id: str | None) -> list[str]:
        """📱 Handys der Person, die den Timer gestartet hat (Person → Geräte-Tracker der HA-App → notify.mobile_app_…)."""
        if not user_id:
            return []
        out: list[str] = []
        for st in self.hass.states.async_all("person"):
            if st.attributes.get("user_id") != user_id:
                continue
            for tracker in st.attributes.get("device_trackers") or []:
                obj = str(tracker).split(".", 1)[-1]
                if obj and f"mobile_app_{obj}" not in out:
                    out.append(f"mobile_app_{obj}")
        return out

    def timer_notify_targets(self, timer: dict[str, Any]) -> list[str]:
        """⏰ Wohin die Meldung geht: alle ausgewählten – oder (Schalter an) die Handys des Starters.
        Hat der Starter kein Handy (z. B. Start am Fire TV), gibt es keine Meldung (Marcos Wunsch 26.11.2026)."""
        cfg = self.timer_notify or {}
        if cfg.get("starter"):
            return [s for s in self._starter_services(timer.get("by_id")) if self.hass.services.has_service("notify", s)]
        return [s for s in cfg.get("services") or [] if self.hass.services.has_service("notify", s)]

    async def _send_timer_notify(self, timer: dict[str, Any], recipe: dict[str, Any] | None) -> None:
        """⏰ Handy-Meldung „Timer fertig“ – klappt auch, wenn keine Karte offen ist. Fehler stören den Timer nie."""
        parts = [timer["label"]]
        if recipe and recipe["name"] != timer["label"]:
            parts.append(recipe["name"])
        if timer.get("step"):
            parts.append(f"Schritt {timer['step']}")
        payload = {
            "title": "⏲️ Timer fertig",
            "message": " · ".join(parts),
            "data": {"tag": f"einkaufsliste_timer_{timer['id']}", "ttl": 0, "priority": "high",
                     "push": {"interruption-level": "time-sensitive"}},
        }
        for svc in self.timer_notify_targets(timer):
            try:
                await self.hass.services.async_call("notify", svc, payload, blocking=True)
            except Exception as err:  # noqa: BLE001 – ein kaputtes Handy darf die anderen nicht aufhalten
                _LOGGER.warning("Timer-Meldung an notify.%s ging nicht: %s", svc, err)

    def recalls_info(self) -> dict[str, Any] | None:
        """⚠️ Rückruf-Warnung für die Karte: Schalter, letzter Stand und Treffer."""
        cfg = self.recalls_cfg
        if not cfg:
            return None
        return {**{k: cfg.get(k) for k in ("enabled", "last", "ok", "error", "checked")}, "hits": self.recalls_hits}

    def set_recalls(self, enabled: bool) -> dict[str, Any] | None:
        """⚠️ Rückruf-Warnung ein-/ausschalten (lebensmittelwarnung.de, offiziell)."""
        cfg = dict(self.recalls_cfg or {})
        cfg.update(enabled=bool(enabled), last=None)
        self.recalls_cfg = cfg
        if getattr(self, "recalls", None) is not None:
            self.recalls.start()
        self._changed()
        return self.recalls_info()

    def recalls_result(self, ok: bool, error: str | None = None, hits: list[dict[str, Any]] | None = None,
                       checked: int | None = None) -> None:
        """⚠️ Ergebnis einer Prüfung merken (neue Treffer vorn, gemeldete Warnungen nicht noch einmal)."""
        from .recalls import MAX_HITS, MAX_SEEN  # noqa: PLC0415

        cfg = dict(self.recalls_cfg or {})
        cfg.update(last=_now_iso(), ok=ok, error=None if ok else error)
        if checked is not None:
            cfg["checked"] = checked
        self.recalls_cfg = cfg
        for hit in hits or []:
            self.recalls_hits.insert(0, hit)
            self.recalls_seen.append(hit["id"])
        self.recalls_hits = self.recalls_hits[:MAX_HITS]
        self.recalls_seen = self.recalls_seen[-MAX_SEEN:]
        self._changed()

    def dismiss_recall(self, recall_id: str) -> dict[str, Any] | None:
        """⚠️ Treffer wegklicken (er kommt nicht wieder – die Warnung gilt als gemeldet)."""
        self.recalls_hits = [h for h in self.recalls_hits if h.get("id") != recall_id]
        self._changed()
        return self.recalls_info()

    def grocy_info(self) -> dict[str, Any] | None:
        """🛒 Grocy-Abgleich für die Karte – NIE mit Schlüssel und Verknüpfungen."""
        cfg = self.grocy
        if not cfg or not cfg.get("url"):
            return None
        keys = ("url", "list_id", "a_on", "a_mode", "a_store_id", "b_on", "b_hours", "b_cats",
                "status", "checked_at", "count_a", "count_b")
        out = {k: cfg.get(k) for k in keys}
        out["has_key"] = bool(cfg.get("api_key"))
        return out

    def set_grocy(self, url: str | None = None, api_key: str | None = None, list_id: Any = None,
                  a_on: bool = False, a_mode: str = "move", a_store_id: str | None = None,
                  b_on: bool = False, b_hours: int = 6, b_cats: bool = True) -> dict[str, Any] | None:
        """🛒 Dauerabgleich mit Grocy einstellen (A = Einkaufsliste, B = neue Produkte). Leerer Schlüssel = alten behalten."""
        from .grocy_import import clean_base  # noqa: PLC0415
        from .grocy_sync import MODES  # noqa: PLC0415

        old = dict(self.grocy or {})
        base = clean_base(url or old.get("url") or "")
        key = (api_key or "").strip() or (old.get("api_key") if old.get("url") == base else "")
        if (a_on or b_on) and not key:
            raise ValueError("Bitte den Grocy-API-Schlüssel eintragen.")
        if a_mode not in MODES:
            raise ValueError("Unbekannte Art des Abgleichs.")
        try:
            list_id = int(list_id or old.get("list_id") or 1)
        except (TypeError, ValueError) as err:
            raise ValueError("Die Listen-Nummer muss eine Zahl sein.") from err
        cfg = {
            "url": base, "api_key": key, "list_id": list_id, "a_on": bool(a_on), "a_mode": a_mode,
            "a_store_id": self._check_store(a_store_id) if a_store_id else None,
            "b_on": bool(b_on), "b_hours": b_hours if b_hours in (1, 3, 6, 12, 24) else 6, "b_cats": bool(b_cats),
        }
        same = old.get("url") == base
        for k in ("last_b", "count_a", "count_b"):
            if same and k in old:
                cfg[k] = old[k]
        # 🔗 Verknüpfungen nur behalten, wenn Server, Liste UND Abgleich-Art gleich blieben – sonst würden
        # bestehende Zeilen als „in Grocy gelöscht“ gelten und bei uns abgehakt.
        if same and "links" in old and str(old.get("list_id") or 1) == str(list_id) and old.get("a_mode") == a_mode:
            cfg["links"] = old["links"]
        cfg["links_for"] = f"{list_id}|{a_mode}"
        self.grocy = cfg
        self._changed()
        gs = getattr(self, "grocy_sync", None)
        if gs is not None:
            gs.start()
        return self.grocy_info()

    def clear_grocy(self) -> None:
        """🛒 Verbindung zu Grocy entfernen (Schlüssel wird gelöscht)."""
        self.grocy = {}
        gs = getattr(self, "grocy_sync", None)
        if gs is not None:
            gs.stop()
        self._changed()

    def _mail_import_info(self) -> dict[str, Any] | None:
        if not self.mail_import:
            return None
        entry = self.hass.config_entries.async_get_entry(self.mail_import["entry_id"])
        return {**self.mail_import, "name": (entry.title if entry else None) or "IMAP", "ok": entry is not None}

    def set_mail_import(self, entry_id: str | None, store_id: str | None = None, senders: list[str] | None = None,
                        after: str | None = None) -> None:
        """📧 Postfach (IMAP) für „per E-Mail auf die Liste“ wählen (None = aus)."""
        if entry_id:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != "imap":
                raise ValueError("Dieses Postfach gibt es nicht. Erst in Home Assistant die Integration „IMAP“ einrichten.")
            clean: list[str] = []
            for raw in senders or []:
                for part in re.split(r"[,;\s]+", str(raw)):
                    part = part.strip().lower()
                    if not part:
                        continue
                    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", part):
                        raise ValueError(f"„{part}“ ist keine E-Mail-Adresse.")
                    if part not in clean:
                        clean.append(part)
            if not clean:
                raise ValueError("Bitte mindestens einen erlaubten Absender eintragen – sonst dürfte jeder etwas auf die Liste schicken.")
            store_id = self._check_store(store_id)
            count = self.mail_import.get("count", 0) if self.mail_import and self.mail_import.get("entry_id") == entry_id else 0
            if after not in (None, "keep", "seen", "delete"):
                raise ValueError("Unbekannte Auswahl, was mit der Mail passieren soll.")
            self.mail_import = {"entry_id": entry_id, "store_id": store_id, "senders": clean[:20], "count": count,
                                "after": after or "keep"}
        else:
            self.mail_import = None
        self._changed()
        mail = getattr(self, "mail", None)
        if mail is not None:
            mail.start()

    def set_privacy(self, on: bool) -> None:
        """🔒 Datenschutz für alle an- oder ausschalten (an = keine Kamera, keine Fotos, kein Barcode-Scanner)."""
        self.privacy = bool(on)
        self._changed()

    def set_mascot(self, on: bool) -> None:
        """🛒😊 Maskottchen für alle an- oder ausschalten."""
        self.mascot = bool(on)
        self._changed()

    @callback
    def set_plan_reset(self, on: bool | None = None, day: int | None = None) -> None:
        """📅 Wochenplan: Zurücksetzen der eingeplanten Rezepte an/aus und Wochentag (gilt für alle)."""
        if day is not None:
            if isinstance(day, bool) or not 0 <= int(day) <= 6:
                raise ValueError("Diesen Wochentag gibt es nicht.")
            self.plan_reset_day = int(day)
        if on is not None:
            self.plan_reset_on = bool(on)
        self._schedule_plan_reset()
        self._changed()

    def _last_planned_plan_reset(self, now: datetime | None = None) -> datetime:
        """Letzter Zeitpunkt (03:30 am eingestellten Wochentag), an dem zurückgesetzt werden sollte."""
        now = dt_util.as_local(now or dt_util.now())
        back = (now.weekday() - self.plan_reset_day) % 7
        planned = (now - timedelta(days=back)).replace(hour=3, minute=30, second=0, microsecond=0)
        if planned > now:
            planned -= timedelta(days=7)
        return planned

    @callback
    def reset_plan(self, reference: datetime | None = None) -> int:
        """📅 Alle „📅 Diese Woche“-Rezepte zurück auf „nichts“ (Wünsche 💭 bleiben)."""
        n = 0
        for recipe in self.recipes:
            if recipe.get("plan") == "week":
                recipe["plan"] = ""
                n += 1
        self.plan_last_reset = (reference or dt_util.now()).isoformat()
        self._changed()
        return n

    @callback
    def _schedule_plan_reset(self) -> None:
        if self._unsub_plan:
            self._unsub_plan()
            self._unsub_plan = None
        if not self.plan_reset_on:
            return
        self._unsub_plan = async_track_time_change(self.hass, self._handle_plan_time, hour=3, minute=30, second=0)

    @callback
    def _handle_plan_time(self, now: datetime) -> None:
        now = dt_util.as_local(now)
        if self.plan_reset_on and now.weekday() == self.plan_reset_day:
            self.reset_plan(reference=now)

    def set_labels(self, on: bool) -> None:
        """🏷️ Text unter den Icons für alle an- oder ausschalten."""
        self.labels = bool(on)
        self._changed()

    DEFAULT_NOTE_TEMPLATES = ("Bio", "ohne Laktose", "ohne Gluten", "große Packung", "kleine Packung", "Sonderangebot")

    def effective_note_templates(self) -> list[str]:
        return list(self.note_templates) if self.note_templates is not None else list(self.DEFAULT_NOTE_TEMPLATES)

    def set_note_templates(self, items: list[str] | None) -> list[str]:
        """📝 Vorlagen für die Eigene Notiz setzen (None = zurück zu den Standard-Vorschlägen)."""
        if items is None:
            self.note_templates = None
        else:
            clean: list[str] = []
            for raw in items:
                t = _note(raw)
                if t and t.lower() not in [c.lower() for c in clean]:
                    clean.append(t)
            self.note_templates = clean[:30]
        self._changed()
        return self.effective_note_templates()

    def set_ai_agent(self, entity_id: str | None, on: bool | None = None) -> None:
        """🤖 KI-Kochen: Assistenten wählen und an-/ausschalten (der gewählte Assistent bleibt beim Ausschalten gemerkt)."""
        if entity_id:
            if not str(entity_id).startswith("conversation."):
                raise ValueError("Bitte einen Assistenten aus Home Assistant wählen (conversation.…).")
            if self.hass.states.get(entity_id) is None:
                raise ValueError("Diesen Assistenten gibt es in Home Assistant nicht (mehr).")
            self.ai_agent = entity_id
        want = bool(entity_id) if on is None else bool(on)
        if want and not self.ai_agent:
            raise ValueError("Bitte erst einen Assistenten wählen.")
        self.ai_on = want
        self._changed()

    def set_ai_prefs(self, pantry: Any = None, avoid: Any = None) -> None:
        """🤖 KI-Kochen: „Immer im Haus“ und „Das nie vorschlagen“ (je eine Liste von Namen; None = nicht ändern)."""
        if pantry is not None:
            self.ai_pantry = _name_list(pantry)
        if avoid is not None:
            self.ai_avoid = _name_list(avoid)
        self._changed()

    def _add_basic(self, name: Any) -> None:
        """🧂 Einen Namen auf die zentrale Grundvorrat-Liste setzen (ohne Doppelte)."""
        n = " ".join(str(name or "").split())[:60]
        if n and n.lower() not in [b.lower() for b in self.basics] and len(self.basics) < 80:
            self.basics.append(n)

    def set_basics(self, on: Any = None, names: Any = None) -> None:
        """🧂 Zentrale Grundvorrat-Liste (Salz, Pfeffer, Olivenöl …) und ihr Schalter; None = nicht ändern."""
        if on is not None:
            self.basics_on = bool(on)
        if names is not None:
            self.basics = _name_list(names, limit=80)
        self._changed()

    def set_cards_on(self, on: bool) -> None:
        """💳 Kundenkarten für alle an- oder ausschalten (die gespeicherten Karten bleiben erhalten)."""
        self.cards_on = bool(on)
        self._changed()

    # ------------------------------------------------------------------ ⭐ Favoriten
    def set_favorite(self, name: str, note: str | None, value: bool) -> bool:
        """⭐ Produkt als Favorit merken oder wieder loslassen."""
        name = _nice(name)
        if not name:
            raise ValueError("Welches Produkt?")
        key = product_key(name, _note(note))
        prod = next((p for p in self.products() if p["key"] == key), None)
        if value:
            if prod is None:
                raise ValueError("Dieses Produkt gibt es nicht (mehr).")
            self.favorites[key] = {"name": prod["name"], "note": prod["note"]}
        else:
            self.favorites.pop(key, None)
        self._changed()
        return bool(value)

    def _fav_move(self, from_key: str, name: str, note: str | None) -> None:
        """⭐ Produkt umbenannt/zusammengeführt: der Favorit zieht mit um."""
        if from_key in self.favorites:
            self.favorites.pop(from_key, None)
            self.favorites[product_key(name, note)] = {"name": name, "note": note}

    def add_favorites(self, added_by: str | None = None, added_by_id: str | None = None) -> dict[str, Any]:
        """⭐ Alle Favoriten auf die Einkaufsliste. Was schon offen darauf steht, kommt nicht doppelt."""
        prods = {p["key"]: p for p in self.products()}
        added: list[str] = []
        skipped = 0
        for key in list(self.favorites):
            prod = prods.get(key)
            if prod is None:  # Produkt gibt es nicht mehr
                self.favorites.pop(key, None)
                continue
            if any(
                not i["checked"] and not i.get("recipe_id") and product_key(i["name"], i.get("note")) == key
                for i in self.items
            ):
                skipped += 1
                continue
            hist = self.history_for(prod["name"]) or {}
            item = self.add_item(
                prod["name"],
                store_id=prod.get("store_id") if self.store_by_id(prod.get("store_id")) else None,
                category_id=prod["category_id"] if self.category_by_id(prod.get("category_id")) else AUTO_CATEGORY,
                quantity=hist.get("qty") if self.qty_memory else None,  # 🔢 Menge merken aus: immer 1
                note=prod["note"],
                added_by=added_by,
                added_by_id=added_by_id,
            )
            added.append(item["name"])
        self._changed()
        return {"added": added, "skipped": skipped}

    # ------------------------------------------------------------------ 💳 Kundenkarten
    CARD_FORMATS = ("auto", "qr", "ean13", "ean8", "code128", "aztec")
    CARD_PHOTO_MAX = 400_000  # Bytes je Kartenfoto (die Karte verkleinert vorher auf ca. 150 KB)
    CARD_PHOTO_LIMIT = 20  # so viele Kartenfotos insgesamt

    def cards_for(self, user_id: str | None) -> list[dict[str, Any]]:
        """💳 Die Karten, die dieser Benutzer sehen darf: seine eigenen und die „für alle“."""
        out = []
        for c in self.cards:
            if c.get("owner") is None or (user_id and c.get("owner") == user_id):
                out.append({
                    "id": c["id"], "name": c["name"], "code": c["code"], "fmt": c.get("fmt", "auto"),
                    "color": c.get("color"), "shared": c.get("owner") is None,
                    "owner_name": c.get("owner_name"), "has_photo": bool(c.get("photo")),
                    "store_id": c["store_id"] if c.get("store_id") and self.store_by_id(c.get("store_id")) else None,  # 🏪 Nr. „Kundenkarte am Geschäft“
                })
        return sorted(out, key=lambda c: (c["shared"], c["name"].lower()))  # erst die eigenen, dann die für alle

    def _card_checked(self, name: Any, code: Any, fmt: Any, color: Any, has_photo: bool = False) -> dict[str, Any]:
        name = (_clean(name) or "")[:30]
        code = (str(code or "").strip())[:300]
        if not name:
            raise ValueError("Die Karte braucht einen Namen, z. B. Payback.")
        if not code and not has_photo:
            raise ValueError("Ohne Nummer, Code oder Foto geht's nicht – bitte einscannen, eintippen oder fotografieren.")
        fmt = fmt if fmt in self.CARD_FORMATS else "auto"
        color = str(color or "").strip()
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = ""
        return {"name": name, "code": code, "fmt": fmt, "color": color or None}

    def _card_photo_checked(self, photo: Any, skip: dict[str, Any] | None = None) -> str:
        """💳 Kartenfoto prüfen: nur ein echtes JPEG, nicht zu groß, nicht zu viele. Gibt den Base64-Text zurück."""
        text = str(photo or "").strip()
        if "," in text[:80]:  # „data:image/jpeg;base64,…“ → nur den Teil hinter dem Komma
            text = text.split(",", 1)[1]
        try:
            raw = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError) as err:
            raise ValueError("Das Foto konnte nicht gelesen werden.") from err
        if not raw.startswith(b"\xff\xd8"):
            raise ValueError("Das Foto muss ein JPEG sein.")
        if len(raw) > self.CARD_PHOTO_MAX:
            raise ValueError("Das Foto ist zu groß.")
        if sum(1 for c in self.cards if c.get("photo") and c is not skip) >= self.CARD_PHOTO_LIMIT:
            raise ValueError("Das sind schon sehr viele Kartenfotos – bitte erst bei einer Karte eins löschen.")
        return text

    def _card_store(self, store_id: Any) -> str | None:
        """🏪 Geschäft einer Karte prüfen (leer = keins)."""
        sid = str(store_id or "").strip()
        if not sid:
            return None
        if self.store_by_id(sid) is None:
            raise ValueError("Dieses Geschäft gibt es nicht (mehr).")
        return sid

    def add_card(self, name: Any, code: Any, fmt: Any, color: Any, shared: bool, user_id: str | None, user_name: str | None,
                 photo: Any = None, store_id: Any = None) -> dict[str, Any]:
        """💳 Neue Karte: „für alle“ oder nur für den, der sie anlegt. Mit Foto geht sie auch ohne lesbaren Code."""
        fields = self._card_checked(name, code, fmt, color, bool(photo))
        if len(self.cards) >= 80:
            raise ValueError("Das sind schon sehr viele Karten – bitte erst eine löschen.")
        if not shared and not user_id:
            raise ValueError("Eine persönliche Karte geht nur mit Benutzerkonto – wähle „für alle“.")
        if any(c["name"].lower() == fields["name"].lower() and (c.get("owner") is None or c.get("owner") == user_id) for c in self.cards):
            raise ValueError(f"Die Karte „{fields['name']}“ gibt es schon.")
        card = {"id": _new_id(), **fields, "owner": None if shared else user_id, "owner_name": None if shared else user_name}
        sid = self._card_store(store_id)
        if sid:
            card["store_id"] = sid
        if photo:
            card["photo"] = self._card_photo_checked(photo)
        self.cards.append(card)
        self._changed()
        return next(c for c in self.cards_for(user_id) if c["id"] == card["id"])

    def _card_mine(self, card_id: str, user_id: str | None) -> dict[str, Any]:
        card = next((c for c in self.cards if c["id"] == card_id), None)
        if card is None or not (card.get("owner") is None or (user_id and card.get("owner") == user_id)):
            raise ValueError("Diese Karte gibt es nicht (mehr).")
        return card

    def update_card(self, card_id: str, user_id: str | None, **fields: Any) -> dict[str, Any]:
        card = self._card_mine(card_id, user_id)
        photo = card.get("photo")
        if "photo" in fields:  # "" = Foto löschen, sonst neues Foto
            photo = self._card_photo_checked(fields["photo"], skip=card) if fields["photo"] else None
        new = self._card_checked(fields.get("name", card["name"]), fields.get("code", card["code"]),
                                 fields.get("fmt", card.get("fmt")), fields.get("color", card.get("color")), bool(photo))
        if any(c is not card and c["name"].lower() == new["name"].lower() and (c.get("owner") is None or c.get("owner") == user_id)
               for c in self.cards):
            raise ValueError(f"Die Karte „{new['name']}“ gibt es schon.")
        card.update(new)
        if "store_id" in fields:
            sid = self._card_store(fields["store_id"])
            if sid:
                card["store_id"] = sid
            else:
                card.pop("store_id", None)
        if photo:
            card["photo"] = photo
        else:
            card.pop("photo", None)
        self._changed()
        return next(c for c in self.cards_for(user_id) if c["id"] == card_id)

    def card_photo(self, card_id: str, user_id: str | None) -> dict[str, Any]:
        """💳 Das Kartenfoto – nur für den, der die Karte sehen darf."""
        card = self._card_mine(card_id, user_id)
        return {"photo": card.get("photo") or ""}

    def remove_card(self, card_id: str, user_id: str | None) -> None:
        card = self._card_mine(card_id, user_id)
        self.cards.remove(card)
        self._changed()

    # ------------------------------------------------------------------ 🔢 Menge merken (#56)
    def set_qty_memory(self, on: bool) -> None:
        """🔢 Menge merken für alle an/aus. Aus = was neu (oder wieder) auf die Liste kommt, startet mit 1 statt mit der Menge vom letzten Mal."""
        self.qty_memory = bool(on)
        self._changed()

    # ------------------------------------------------------------------ 💶 Preis-Verlauf
    def set_prices_on(self, on: bool) -> None:
        """💶 Preis-Verlauf für alle an- oder ausschalten (gemerkte Preise bleiben erhalten)."""
        self.prices_on = bool(on)
        self._changed()

    def add_price(self, name: str, note: str | None, store_id: str | None, amount: Any, at: str | None = None) -> dict[str, Any]:
        """💶 Bezahlten Preis merken – hängt an Produkt (Name + Notiz) und Geschäft, nicht am Listeneintrag.

        at = wann (z. B. aus der Offline-App nachgeschickt); sonst jetzt. Höchstens PRICE_LIMIT Preise pro Produkt."""
        if not self.prices_on:
            raise ValueError("Der Preis-Verlauf ist ausgeschaltet (⚙️ → Extras).")
        key = product_key(name, note)
        if not key.strip("|"):
            raise ValueError("Zu welchem Artikel gehört der Preis?")
        try:
            value = round(_money_value(amount), 2)
        except (TypeError, ValueError) as err:
            raise ValueError("Der Preis ist keine Zahl – z. B. 1,29.") from err
        if not 0 < value <= 10000:
            raise ValueError("Der Preis muss größer als 0 sein.")
        store = self.store_by_id(store_id) if store_id else None
        now = dt_util.now()
        when = now
        if at:
            parsed = dt_util.parse_datetime(str(at))
            if parsed is not None:
                parsed = dt_util.as_local(parsed if parsed.tzinfo else parsed.replace(tzinfo=now.tzinfo))
                if now - timedelta(days=60) <= parsed <= now + timedelta(minutes=5):
                    when = min(parsed, now)
        entry = {"id": _new_id(), "t": when.isoformat(), "s": store["id"] if store else None, "a": value, "w": self._actor.get("who")}
        lst = self.prices.setdefault(key, [])
        lst.append(entry)
        lst.sort(key=lambda e: e.get("t", ""))
        if len(lst) > PRICE_LIMIT:
            del lst[:-PRICE_LIMIT]
        self._changed()
        return {"key": key, **entry}

    def remove_price(self, key: str, price_id: str) -> None:
        """💶 Einen gemerkten Preis löschen (z. B. vertippt)."""
        lst = self.prices.get(key) or []
        keep = [e for e in lst if e.get("id") != price_id]
        if len(keep) == len(lst):
            raise ValueError("Diesen Preis gibt es nicht (mehr).")
        if keep:
            self.prices[key] = keep
        else:
            self.prices.pop(key, None)
        self._changed()

    # ------------------------------------------------------------------ 🧾 Einkaufs-Protokoll
    def set_spend(self, on: bool) -> None:
        """🧾 Einkaufs-Protokoll für alle an- oder ausschalten (die Einträge bleiben erhalten)."""
        self.spend = bool(on)
        self._changed()

    def set_auto_shop(self, on: bool) -> None:
        """📍 Laden-Modus automatisch für alle an- oder ausschalten."""
        self.auto_shop = bool(on)
        self._changed()

    def set_geo_radius(self, radius: Any) -> None:
        """📍 Umkreis (Meter), in dem ein Geschäft auch ohne Zone erkannt wird – gilt für alle."""
        self.geo_radius = _clean_geo_radius(radius)
        self._changed()

    # ---------------------------------------------------- 📍 Geschäfte ohne Zone
    def _geo_country(self, store: dict[str, Any], branch: dict[str, Any] | None = None) -> str:
        return ((branch or {}).get("country") or store.get("country") or getattr(self.hass.config, "country", None) or "").upper()

    def _geo_places(self) -> list[tuple[str, str | None, str, str, str]]:
        """Alle Adressen (Geschäft ohne Filialen bzw. jede Filiale): (Geschäft, Filiale, Schlüssel, Adresse, Land)."""
        out: list[tuple[str, str | None, str, str, str]] = []
        for st in self.stores:
            br = st.get("branches") or []
            spots = [(b.get("id"), b) for b in br] if br else [(None, None)]
            for bid, b in spots:
                addr = (b or st).get("address")
                country = self._geo_country(st, b)
                key = geo_key(addr, country)
                if key:
                    out.append((st["id"], bid, key, addr, country))
        return out

    def geo_info(self) -> dict[str, Any]:
        """Für die Karte: pro Geschäft die gefundenen Punkte und welche Adresse (noch) keinen hat."""
        info: dict[str, Any] = {}
        for sid, bid, key, _addr, _c in self._geo_places():
            slot = info.setdefault(sid, {"points": [], "missing": [], "waiting": []})
            if key not in self.geo:
                slot["waiting"].append(bid)
            elif self.geo[key]:
                slot["points"].append({"b": bid, "lat": self.geo[key][0], "lon": self.geo[key][1]})
            else:
                slot["missing"].append(bid)
        return info

    def geo_point(self, store_id: str | None) -> list[float] | None:
        """📍 Erster gefundener Punkt eines Geschäfts (aus seiner Adresse oder einer Filiale) oder None."""
        for sid, _bid, key, _addr, _c in self._geo_places():
            if sid == store_id and self.geo.get(key):
                return list(self.geo[key])
        return None

    def geo_remember(self, address: str | None, lat: Any, lon: Any) -> None:
        """OpenStreetMap-Suche kennt den Punkt schon: gleich merken, dann muss später niemand fragen."""
        key = geo_key(address, getattr(self.hass.config, "country", None))
        try:
            if key and key not in self.geo:
                self.geo[key] = [round(float(lat), 6), round(float(lon), 6)]
        except (TypeError, ValueError):
            pass

    @callback
    def schedule_geo(self, *_: Any) -> None:
        """Fehlende Punkte im Hintergrund nachschlagen (eine Adresse pro Sekunde, wie OpenStreetMap es möchte)."""
        if self._geo_task and not self._geo_task.done():
            self._geo_again = True
            return
        self._geo_task = self.hass.async_create_background_task(self._async_geo_fill(), "einkaufsliste_geo")

    async def _async_geo_fill(self) -> None:
        while True:
            self._geo_again = False
            changed = False
            wanted = self._geo_places()
            keys = {w[2] for w in wanted}
            for k in [k for k in self.geo if k not in keys]:  # 🧹 Adressen, die es nicht mehr gibt
                del self.geo[k]
                changed = True
            done: set[str] = set()
            for _sid, _bid, key, addr, country in wanted:
                if key in self.geo or key in done or self.privacy:  # 🔒 Datenschutz an = nichts fragen
                    continue
                done.add(key)
                try:
                    self.geo[key] = await async_geocode(self.hass, addr, country)
                except Exception as err:  # noqa: BLE001 – Netz weg o. Ä.: nichts merken, später nochmal (nächster Anlass oder in 6 Stunden)
                    _LOGGER.debug("📍 Adresse „%s“ gerade nicht nachschlagbar: %s", addr, err)
                    break
                changed = True
                await asyncio.sleep(1.1)
            if changed:
                self._changed()
            if not self._geo_again:
                return

    def set_view(self, scope: str, prefs: dict[str, Any] | None) -> dict[str, Any]:
        """👁️ Listenansicht einstellen: scope "all" = Standard für alle, "me" = nur für den, der gerade tippt.
        prefs None = zurücksetzen (für mich: wieder wie für alle)."""
        if scope == "all":
            key = "_all"
        elif scope == "me":
            key = str(self._actor.get("who_id") or "")
            if not key:
                raise ValueError("Ohne Benutzer kann ich mir die Ansicht nicht merken.")
        else:
            raise ValueError("Unbekannte Auswahl.")
        if prefs is None:
            self.view_prefs.pop(key, None)
        else:
            self.view_prefs[key] = _clean_view(prefs)
        self._changed()
        return self.view_prefs.get(key, {})

    def set_spend_auto(self, on: bool) -> None:
        """🧾 Option: Protokoll von selbst anbieten, sobald alles abgehakt ist (gilt für alle)."""
        self.spend_auto = bool(on)
        self._changed()

    def get_purchases(self) -> dict[str, Any]:
        if not self.spend:
            raise ValueError("Das Einkaufs-Protokoll ist ausgeschaltet (⚙️ → Extras).")
        return {"entries": sorted(self.purchases, key=lambda e: e.get("t", ""), reverse=True)}

    def add_purchase(self, store_id: str | None, amount: Any, day: str | None = None) -> dict[str, Any]:
        """🧾 Nach dem Einkauf: Geschäft + Betrag. Wer und wann setzen wir selbst (Datum nur, wenn es ein anderer Tag war)."""
        if not self.spend:
            raise ValueError("Das Einkaufs-Protokoll ist ausgeschaltet (⚙️ → Extras).")
        store = self.store_by_id(store_id) if store_id else None
        if store is None:
            raise ValueError("Bei welchem Geschäft war das?")
        try:
            value = round(_money_value(amount), 2)
        except (TypeError, ValueError) as err:
            raise ValueError("Der Betrag ist keine Zahl – z. B. 23,40.") from err
        if not 0 < value <= 100000:
            raise ValueError("Der Betrag muss größer als 0 sein.")
        now = dt_util.now()
        when = now
        if day:
            try:
                d = datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
            except ValueError as err:
                raise ValueError("Das Datum ist ungültig.") from err
            if d > now.date():
                raise ValueError("Das Datum liegt in der Zukunft.")
            if d != now.date():
                when = datetime.combine(d, time(12, 0), tzinfo=now.tzinfo)
        actor = self._actor
        entry = {
            "id": _new_id(), "t": when.isoformat(), "s": store["id"], "sn": store["name"],
            "w": actor.get("who"), "wi": actor.get("who_id"), "a": value,
        }
        self.purchases.append(entry)
        if len(self.purchases) > PURCHASE_LIMIT:
            self.purchases = self.purchases[-PURCHASE_LIMIT:]
        self._log("buy", {"name": f"Einkauf bei {store['name']}", "store_id": store["id"]}, f"{value:.2f} €".replace(".", ","))
        self._changed()
        return entry

    def remove_purchase(self, purchase_id: str) -> None:
        if not self.spend:
            raise ValueError("Das Einkaufs-Protokoll ist ausgeschaltet (⚙️ → Extras).")
        before = len(self.purchases)
        self.purchases = [e for e in self.purchases if e["id"] != purchase_id]
        if len(self.purchases) == before:
            raise ValueError("Diesen Eintrag gibt es nicht (mehr).")
        bon = purchase_photo_key(purchase_id)  # 🧾📷 Bon-Foto geht mit dem Eintrag
        if bon in self.photos:
            self.hass.async_create_task(self.async_remove_photo(bon))
        self._changed()

    def set_todo_sync(self, entity_id: str | None, store_id: str | None = None, mode: str | None = None) -> None:
        """🔁 To-do-Liste zum automatischen Herüberholen hinzufügen oder ändern (jede Liste: eigenes Geschäft + eigene Art).

        entity_id=None: alle Listen aus (so ging es früher mit nur einer Liste).
        """
        if not entity_id:
            self.todo_syncs = []
        else:
            if not entity_id.startswith("todo.") or self.hass.states.get(entity_id) is None:
                raise ValueError("Diese To-do-Liste gibt es nicht.")
            store_id = self._check_store(store_id)
            same = next((c for c in self.todo_syncs if c["entity_id"] == entity_id), None)
            if same is None and len(self.todo_syncs) >= TODO_SYNC_MAX:
                raise ValueError(f"Mehr als {TODO_SYNC_MAX} To-do-Listen sind zu viel des Guten 😉")
            mode = mode or (same or {}).get("mode") or "move"
            if mode not in ("move", "keep", "sync"):
                raise ValueError("Unbekannte Art des Abgleichs.")
            cfg = {"entity_id": entity_id, "store_id": store_id, "count": (same or {}).get("count", 0), "mode": mode,
                   "links": (same or {}).get("links", {}) if mode != "move" else {}}
            if same is None:
                self.todo_syncs.append(cfg)
            else:
                self.todo_syncs[self.todo_syncs.index(same)] = cfg
        self._changed()
        sync = getattr(self, "sync", None)
        if sync is not None:
            sync.start()

    def remove_todo_sync(self, entity_id: str) -> None:
        """🔁 Eine To-do-Liste nicht mehr herüberholen."""
        before = len(self.todo_syncs)
        self.todo_syncs = [c for c in self.todo_syncs if c["entity_id"] != entity_id]
        if len(self.todo_syncs) == before:
            raise ValueError("Diese To-do-Liste war gar nicht verknüpft.")
        self._changed()
        sync = getattr(self, "sync", None)
        if sync is not None:
            sync.start()

    def _app_url(self) -> str | None:
        """📱 Adresse der Offline-App von unterwegs (Nabu Casa bzw. externe https-Adresse)."""
        try:
            from homeassistant.helpers.network import NoURLAvailableError, get_url  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            return None
        try:
            base = get_url(self.hass, allow_internal=False, allow_ip=False, require_ssl=True, prefer_cloud=True)
        except NoURLAvailableError:
            return None
        except Exception:  # noqa: BLE001 – lieber keine Adresse als ein Fehler
            return None
        return base.rstrip("/") + "/einkaufsliste/app/"

    def missed_counts(self) -> dict[str, int]:
        """📈 Wie oft gab es etwas bei einem Geschäft nicht? Schlüssel „name klein|geschäft-id“."""
        by_name = {st["name"].lower(): st["id"] for st in self.stores}
        out: dict[str, int] = {}
        for e in self.log:
            if not e.get("n") or e.get("a") not in ("out", "gone", "move"):
                continue
            if e["a"] in ("out", "gone"):
                sid = e.get("s")
            else:  # ⇄ verschoben – aus „Egal wo“ ist nur ein Umzug, kein „nicht bekommen“
                sid = by_name.get(str(e.get("d") or "").split(" → ")[0].strip().lower())
            if sid:
                key = f"{e['n'].lower()}|{sid}"
                if e.get("t", "") <= self.missed_hidden.get(key, ""):
                    continue  # ✖ weggeklickt: zählt erst ab da neu
                out[key] = out.get(key, 0) + 1
        return {k: v for k, v in out.items() if v >= 2}

    def hide_missed(self, name: str, store_id: str) -> None:
        """✖ „Oft nicht bekommen“ ausblenden („hab ich geregelt“) – der Verlauf bleibt, es zählt ab jetzt neu."""
        key = f"{(name or '').strip().lower()}|{store_id}"
        if not name or not self.store_by_id(store_id):
            raise ValueError("Diesen Eintrag gibt es nicht.")
        self.missed_hidden[key] = _now_iso()
        stores = {st["id"] for st in self.stores}
        if len(self.missed_hidden) > 300:  # nicht endlos wachsen
            self.missed_hidden = dict(sorted(self.missed_hidden.items(), key=lambda kv: kv[1])[-300:])
        self.missed_hidden = {k: v for k, v in self.missed_hidden.items() if k.rsplit("|", 1)[-1] in stores}
        self._changed()

    @staticmethod
    def _bc_norm(code: str) -> str:
        """Barcode ohne führende Nullen: EAN-13 „0012345678905“ und UPC-A „12345678905“ sind dieselbe Packung."""
        return str(code).lstrip("0") or "0"

    def _barcode_twin(self, code: str) -> tuple[str, dict[str, Any]] | None:
        """Gibt es schon einen ANDEREN Barcode, der nur mit Nullen davor/dahinter anders geschrieben ist?"""
        norm = self._bc_norm(code)
        for other, bc in self.barcodes.items():
            if other != code and bc.get("name") and self._bc_norm(other) == norm:
                return other, bc
        return None

    def _barcodes_by_name(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for code, entry in self.barcodes.items():
            if entry.get("name"):
                out.setdefault(product_key(entry["name"], entry.get("note")), []).append(code)
        return out

    # ------------------------------------------------------------------ Produkt-Katalog
    def add_product(
        self, name: str, category_id: str | None = None, store_id: str | None = None, barcode: str | None = None,
        note: str | None = None, log: bool = True,
    ) -> dict[str, Any]:
        """📦 Neues Produkt direkt im Katalog – ohne es auf die Liste zu setzen (optional gleich mit Barcode)."""
        name = _nice(name or "")
        if not name or len(name) > 80:
            raise ValueError("Wie heißt das Produkt?")
        note = _note(note)
        key = name.lower()
        pkey = product_key(name, note)
        if not note and key in self.history:
            raise ValueError(f"„{self.history[key]['name']}“ gibt es schon – gib eine Eigene Notiz zum Unterscheiden an.")
        if note and any(p["key"] == pkey for p in self.products()):
            raise ValueError(f"„{name} – {note}“ gibt es schon.")
        code = "".join(ch for ch in str(barcode or "") if ch.isdigit())
        if barcode and not code:
            raise ValueError("Das ist kein gültiger Barcode.")
        if code and code in self.barcodes and self.barcodes[code].get("name"):
            raise ValueError(f"Der Barcode gehört schon zu „{self.barcodes[code]['name']}“.")
        twin = self._barcode_twin(code) if code else None
        if twin:
            raise ValueError(f"Den Barcode gibt es schon, nur mit anderen Nullen geschrieben ({twin[0]}): er gehört zu „{twin[1]['name']}“.")
        if key not in self.history:
            self.history[key] = {
                "name": name,
                "count": 0,
                "store_id": store_id if self.store_by_id(store_id) else None,
                "category_id": category_id if self.category_by_id(category_id) else self.guess_category(name),
                "last_used": _now_iso(),
            }
        h = self.history[key]
        if note:
            self.catalog_extra[pkey] = {"name": name, "note": note}
        if code:
            self.learn_barcode(code, name, store_id if self.store_by_id(store_id) else h["store_id"],
                               category_id if self.category_by_id(category_id) else h["category_id"], note)
        # 📜 Verlauf: neues Produkt im Katalog (steht noch nicht auf der Liste)
        if log:
            self._log("catalog", {"name": name, "store_id": h.get("store_id")}, " · ".join(x for x in (note, f"Barcode {code}" if code else "") if x) or None)
        self._changed()
        return next((p for p in self.products() if p["key"] == pkey), {"key": pkey, "name": name})

    def products(self) -> list[dict[str, Any]]:
        """Alle bekannten Produkte (Name + Notiz) mit Foto-, Barcode- und Verlaufs-Infos."""
        out: dict[str, dict[str, Any]] = {}

        def entry(name: str, note: str | None) -> dict[str, Any]:
            key = product_key(name, note)
            if key not in out:
                hist = self.history.get(name.lower()) or {}
                out[key] = {
                    "key": key,
                    "name": name,
                    "note": note,
                    "category_id": hist.get("category_id"),
                    "store_id": hist.get("store_id"),
                    "count": hist.get("count", 0),
                    "last_used": hist.get("last_used"),
                    "aliases": sorted(a for a, e in self.aliases.items() if any(product_key(t["name"], t.get("note")) == key for t in self._al_targets(e))),
                    "own_note": self.own_notes.get(key),  # ✏️ Eigene Notiz (pro Produkt)
                    "unit": hist.get("unit"),  # 📏 gemerkte Einheit beim direkten Eintragen
                    "unit_fixed": bool(hist.get("unit_fixed")),
                    "stores": [sid for sid in hist.get("stores", []) if self.store_by_id(sid)],  # 🏪 gibt's bei …
                    "scanned": False,  # 📷 neu gescannt – noch nicht geprüft
                    "barcodes": [],
                    "photos": 0,
                    "open": 0,
                    "items": 0,
                    "last_bought": None,  # 🗓️ zuletzt abgehakt
                    "last_added": None,  # 🗓️ zuletzt eingetragen
                    "in_recipes": 0,  # 🍳 in so vielen Rezepten
                    "favorite": key in self.favorites,  # ⭐
                }
            return out[key]

        for hist in self.history.values():
            entry(hist["name"], None)
        for extra in self.catalog_extra.values():  # 📦 im Katalog angelegte Varianten („Batterien“ + „AAA“)
            entry(extra["name"], extra.get("note"))
        for item in self.items:
            e = entry(item["name"], item.get("note"))
            e["items"] += 1
            if not item["checked"]:
                e["open"] += 1
            elif item.get("checked_at") and str(item["checked_at"]) > (e["last_bought"] or ""):
                e["last_bought"] = str(item["checked_at"])
            if item.get("added_at") and str(item["added_at"]) > (e["last_added"] or ""):
                e["last_added"] = str(item["added_at"])
            if item.get("category_id") and not e["category_id"]:
                e["category_id"] = item["category_id"]
            if item.get("store_id") and not e["store_id"]:
                e["store_id"] = item["store_id"]
        for recipe in self.recipes:
            for ri in recipe["items"]:
                e = entry(ri["name"], ri.get("note"))
                e["in_recipes"] += 1
                if ri.get("category_id") and not e["category_id"]:
                    e["category_id"] = ri["category_id"]
                if ri.get("store_id") and not e["store_id"]:
                    e["store_id"] = ri["store_id"]
        for code, bc in self.barcodes.items():
            if bc.get("name"):
                e = entry(bc["name"], bc.get("note"))
                e["barcodes"].append(code)
                if bc.get("new"):
                    e["scanned"] = True
                    e["scanned_at"] = max(e.get("scanned_at") or "", bc.get("updated") or "")
        for key, ph in self.photos.items():
            if key.startswith(("rezept#", "bon#")):
                continue
            name, _, note = (ph.get("name") or key).partition("|")
            e = out.get(key) or entry(name, note or None)
            e["photos"] = len(self._photo_ids(ph))
        # Einträge nur aus dem Verlauf, die es auch mit Notiz gibt, nicht doppelt zeigen
        names_with_note = {e["name"].lower() for e in out.values() if e["note"]}
        result = [
            e for e in out.values()
            if e["note"] or e["name"].lower() not in names_with_note
            or e["items"] or e["barcodes"] or e["photos"]
        ]
        return sorted(result, key=lambda e: (e["name"].lower(), (e["note"] or "").lower()))

    @callback
    def update_product(
        self,
        key: str,
        name: str | None = None,
        note: str | None = None,
        category_id: str | None = None,
        store_id: str | None = None,
        unit: str | None = None,
        stores: list[str] | None = None,
        own_note: str | None = None,
    ) -> dict[str, Any]:
        """Produkt im Katalog ändern – zieht Artikel, Rezepte, Fotos, Barcodes und Verlauf mit.

        unit: „Pck.“ usw. = fest eingestellte Einheit beim direkten Eintragen, "" = wieder selbst lernen.
        """
        key = (key or "").lower()
        prod = next((p for p in self.products() if p["key"] == key), None)
        if prod is None:
            raise ValueError("Dieses Produkt gibt es nicht (mehr).")
        new_name = _nice(name) if name is not None else prod["name"]
        if not new_name:
            raise ValueError("Der Name darf nicht leer sein.")
        new_note = _note(note) if note is not None else prod["note"]
        # ✏️ Bei Produkten OHNE Barcode ist die Eigene Notiz das Erkennungsmerkmal (wie beim Eintragen auf der Liste):
        # neu eingetragen (und gibt es den Namen schon als anderes Produkt), wird sie zur Variante – so werden „Batterien“ + „AA“ und „Batterien“ + „AAA“ nicht zu EINEM Produkt
        if own_note is not None and not new_note and not prod["barcodes"]:
            own_txt = _own(own_note)
            same_name = any(p["key"] != key and p["name"].lower() == new_name.lower() for p in self.products())  # gibt es den Namen noch einmal?
            if (own_txt and same_name and own_txt != prod.get("own_note")
                    and own_txt != self.own_notes.get(product_key(new_name, None))):
                new_note, own_note = _note(own_txt), ""
        new_key = product_key(new_name, new_note)
        if new_key != key and any(p["key"] == new_key for p in self.products()):
            raise ValueError(
                f"„{new_name}{' – ' + new_note if new_note else ''}“ gibt es schon – bitte „Zusammenführen“ benutzen.")
        cat = self._check_category(category_id) if category_id is not None else None
        store = self._check_store(store_id) if store_id is not None else None
        if unit and unit not in UNIT_CHOICES:
            raise ValueError("Diese Einheit gibt es nicht.")
        if category_id is not None and cat != prod["category_id"]:
            self._learn_category(new_name, cat)
        for thing in self.items + [ri for r in self.recipes for ri in r["items"]]:
            if product_key(thing["name"], thing.get("note")) == key:
                thing["name"], thing["note"] = new_name, new_note
                if category_id is not None:
                    thing["category_id"] = cat
        if store_id is not None:
            # Geschäft im Katalog hat Vorrang: Rezepte ziehen immer mit,
            # bereits abgehakte Artikel auf der Liste auch – aber offene
            # Artikel bleiben stehen, damit beim Einkaufen nichts "springt".
            for recipe in self.recipes:
                for ri in recipe["items"]:
                    if product_key(ri["name"], ri.get("note")) == new_key:
                        ri["store_id"] = store
            for item in list(self.items):
                if product_key(item["name"], item.get("note")) != new_key or not item["checked"]:
                    continue
                twin = self._find_same(
                    item["name"], item.get("note"), item.get("for_whom"), store,
                    item.get("recipe_id"), skip_id=item["id"],
                )
                if twin is not None:
                    self.items.remove(item)
                else:
                    item["store_id"] = store
        for bc in self.barcodes.values():
            if product_key(bc.get("name"), bc.get("note")) == key:
                bc.update(name=new_name, note=new_note)
                bc.pop("new", None)  # 📷 im Katalog gespeichert = geprüft
                if category_id is not None:
                    bc["category_id"] = cat
                if store_id is not None:
                    bc["store_id"] = store
        self._al_retarget(key, new_name, new_note)  # 🏷️ Spitznamen zeigen aufs neue Produkt
        self._fav_move(key, new_name, new_note)  # ⭐ Favorit zieht mit
        if new_key != key and key in self.catalog_extra:
            self.catalog_extra.pop(key)
            self.catalog_extra[new_key] = {"name": new_name, "note": new_note}
        if new_key != key and key in self.own_notes:  # ✏️ Eigene Notiz zieht mit um
            self.own_notes.setdefault(new_key, self.own_notes.pop(key))
        if new_key != key and key in self.photos and new_key not in self.photos:
            self.photos[new_key] = self.photos.pop(key)
            self.photos[new_key]["name"] = new_key
        elif new_key == key and key in self.photos:
            self.photos[key]["name"] = new_key
        old_hist = self.history.get(prod["name"].lower())
        if old_hist is not None:
            old_hist["name"] = new_name
            if new_name.lower() != prod["name"].lower():
                self.history.pop(prod["name"].lower(), None)
                self.history.setdefault(new_name.lower(), old_hist)
            target = self.history[new_name.lower()]
            if category_id is not None:
                target["category_id"] = cat
            if store_id is not None:
                target["store_id"] = store
        elif category_id is not None or store_id is not None or unit:
            self.history[new_name.lower()] = {
                "name": new_name, "count": 0, "last_used": _now_iso(),
                "store_id": store if store_id is not None else prod["store_id"],
                "category_id": cat if category_id is not None else prod["category_id"],
            }
        if stores is not None:  # 🏪 „Gibt's bei“: mehrere Geschäfte
            valid = [sid for sid in dict.fromkeys(stores) if self.store_by_id(sid)]
            target = self.history.setdefault(new_name.lower(), {
                "name": new_name, "count": 0, "last_used": _now_iso(),
                "store_id": prod["store_id"], "category_id": prod["category_id"]})
            target["stores"] = valid
        if own_note is not None:  # ✏️ Eigene Notiz beim Produkt (und bei seinen Artikeln auf der Liste)
            self._set_own_note(new_name, new_note, _own(own_note))
        if unit is not None and new_name.lower() in self.history:
            target = self.history[new_name.lower()]
            if unit:  # 📏 im Katalog fest eingestellt – wird nicht mehr überschrieben
                target.update(unit=unit, unit_fixed=True)
            else:  # „automatisch“: wieder aus dem Eintragen lernen
                target.pop("unit", None)
                target.pop("unit_fixed", None)
        self._changed()
        return next((p for p in self.products() if p["key"] == new_key), {"key": new_key})

    def _learn_store(self, name: str, store_id: str | None, usual: bool = True) -> None:
        """Wo etwas gekauft wurde, gibt es das auch – für „Gibt's bei“ (mehrere Geschäfte pro Produkt).

        usual=False: 🚫 „Egal wo“ mit „Nicht bei …“ – zählt für „Gibt's bei“, schlägt beim Eintragen aber kein Geschäft vor."""
        if not store_id or not self.store_by_id(store_id):
            return
        hist = self.history.get((name or "").lower())
        if hist is None:
            return
        stores = hist.setdefault("stores", [])
        if store_id not in stores:
            stores.append(store_id)
        # 🧠 Wo wird es wirklich gekauft? Jedes Abhaken zählt – das Geschäft mit den meisten Haken (ab 2×) ist „meist dort“
        bought = hist.setdefault("bought", {})
        bought[store_id] = int(bought.get(store_id, 0)) + 1
        if not usual:
            return
        best = max(bought.items(), key=lambda kv: kv[1])
        if best[1] >= 2 and sum(1 for v in bought.values() if v == best[1]) == 1 and self.store_by_id(best[0]):
            hist["usual"] = best[0]
        else:
            hist.pop("usual", None)

    def confirm_scanned(self, key: str) -> None:
        """📷 „Passt so“: neu gescanntes Produkt ist geprüft."""
        key = (key or "").lower()
        for bc in self.barcodes.values():
            if product_key(bc.get("name"), bc.get("note")) == key:
                bc.pop("new", None)
        self._changed()

    def resolve_alias(self, name: str | None, note: str | None) -> tuple[str | None, str | None]:
        """🧠 Gelernter Tippfehler -> richtiges Wort („Mlich“ -> Milch, ab dem 2. Mal).

        🏷️ Spitznamen sind NUR zum Suchen und Finden da („Gurken“ findet Cornichons): Beim Speichern (Liste und Rezept)
        bleibt der eingetippte Name stehen und wird nie auf das Spitznamen-Produkt umgeschrieben.
        """
        low = (name or "").strip().lower()
        typo = self.typos.get(low)
        if typo and typo.get("n", 0) >= TYPO_LEARN_AFTER:
            return typo["right"], note
        return name, note

    # ------------------------------------------------------------------ 🧠 Tippfehler lernen
    def learn_typo(self, wrong: str, right: str) -> dict[str, Any]:
        """„Meintest du …?“ wurde angenommen: merken. Ab dem 2. Mal wird der Tippfehler von selbst korrigiert."""
        wrong_l = " ".join((wrong or "").split()).lower()
        right = _nice(right)
        if not wrong_l or not right or wrong_l == right.lower():
            return {"learned": False}
        entry = self.typos.get(wrong_l)
        if entry and entry.get("right", "").lower() == right.lower():
            entry["n"] = entry.get("n", 0) + 1
        else:
            entry = self.typos[wrong_l] = {"right": right, "n": 1}
        if len(self.typos) > 300:  # nicht endlos wachsen: die seltensten fliegen raus
            for k in sorted(self.typos, key=lambda k: self.typos[k].get("n", 0))[: len(self.typos) - 300]:
                self.typos.pop(k, None)
        self._changed()
        return {"learned": entry["n"] >= TYPO_LEARN_AFTER, "count": entry["n"]}

    def forget_typo(self, wrong: str) -> None:
        self.typos.pop((wrong or "").strip().lower(), None)
        self._changed()

    # ------------------------------------------------------------------ 🔒 PIN für die Einstellungen
    @staticmethod
    def _pin_hash(pin: str, salt: str) -> str:
        return salt + "$" + hashlib.sha256((salt + str(pin)).encode()).hexdigest()

    def _pin_guard(self) -> None:
        """🛡️ Gegen Durchprobieren: nach PIN_MAX_FAILS Fehlversuchen PIN_LOCK_SECONDS Sperre (nur im Speicher)."""
        left = self._pin_locked_until - _monotonic()
        if left > 0:
            raise ValueError(f"Zu viele falsche PIN-Eingaben. Bitte in {int(left) + 1} Sekunden noch einmal versuchen.")

    def _pin_fail(self) -> None:
        self._pin_fails += 1
        if self._pin_fails >= PIN_MAX_FAILS:
            self._pin_fails = 0
            self._pin_locked_until = _monotonic() + PIN_LOCK_SECONDS

    def check_pin(self, pin: str | None) -> bool:
        if not self.pin_hash:
            return True
        self._pin_guard()
        salt = self.pin_hash.split("$", 1)[0]
        ok = hmac.compare_digest(self._pin_hash(str(pin or ""), salt), self.pin_hash)
        if ok:
            self._pin_fails = 0
        else:
            self._pin_fail()
        return ok

    def set_pin(self, pin: str | None, old: str | None = None) -> None:
        """Neue PIN (4–8 Ziffern) setzen; leer = PIN aus. Gibt es schon eine, muss die alte stimmen."""
        if self.pin_hash and not self.check_pin(old):  # (wirft bei Sperre selbst einen Fehler)
            raise ValueError("Die alte PIN stimmt nicht.")
        pin = (pin or "").strip()
        if pin and not re.fullmatch(r"\d{4,8}", pin):
            raise ValueError("Die PIN muss aus 4 bis 8 Ziffern bestehen.")
        self.pin_hash = self._pin_hash(pin, secrets.token_hex(8)) if pin else None
        self._changed()

    def clear_pin(self) -> None:
        """PIN vergessen? Admin setzt sie unter Geräte & Dienste → Einkaufsliste → Konfigurieren zurück."""
        self.pin_hash = None
        self._changed()

    def _migrate_own_notes(self) -> None:
        """✏️ Früher hing die Eigene Notiz am Namen: jetzt bekommt jede Variante (Name + Notiz) ihre eigene."""
        for hist in self.history.values():
            text = hist.pop("own_note", None)
            if not text:
                continue
            name = hist["name"].lower()
            keys = {product_key(i["name"], i.get("note")) for i in self.items if i["name"].lower() == name and not i.get("recipe_id")}
            keys |= {product_key(bc["name"], bc.get("note")) for bc in self.barcodes.values() if bc.get("name") and bc["name"].lower() == name}
            keys.add(product_key(hist["name"], None))
            for k in keys:
                self.own_notes.setdefault(k, text)
        for item in self.items:  # Artikel und Merkzettel gleichziehen
            okey = product_key(item["name"], item.get("note"))
            if item.get("own_note"):
                self.own_notes.setdefault(okey, item["own_note"])
            elif self.own_notes.get(okey):
                item["own_note"] = self.own_notes[okey]

    def _set_own_note(self, name: str, note: str | None, text: str | None) -> None:
        """✏️ Eigene Notiz eines Produkts setzen/löschen – auch bei seinen Artikeln auf der Liste."""
        key = product_key(name, note)
        if text:
            self.own_notes[key] = text
        else:
            self.own_notes.pop(key, None)
        for thing in self.items:
            if product_key(thing["name"], thing.get("note")) == key:
                if text:
                    thing["own_note"] = text
                else:
                    thing.pop("own_note", None)

    # 🏷️ Ein Spitzname darf zu mehreren Produkten gehören: erstes Ziel in name/note, weitere in „also“
    @staticmethod
    def _al_targets(entry: dict[str, Any]) -> list[dict[str, Any]]:
        return [entry, *entry.get("also", [])]

    def _al_set(self, alias: str, targets: list[dict[str, Any]]) -> None:
        if not targets:
            self.aliases.pop(alias, None)
            return
        first = {"name": targets[0]["name"], "note": targets[0].get("note")}
        if len(targets) > 1:
            first["also"] = [{"name": t["name"], "note": t.get("note")} for t in targets[1:]]
        self.aliases[alias] = first

    def _al_remove(self, key: str) -> None:
        for a, e in list(self.aliases.items()):
            self._al_set(a, [t for t in self._al_targets(e) if product_key(t["name"], t.get("note")) != key])

    def _al_add(self, alias: str, name: str, note: str | None) -> None:
        targets = self._al_targets(self.aliases[alias]) if alias in self.aliases else []
        key = product_key(name, note)
        if not any(product_key(t["name"], t.get("note")) == key for t in targets):
            targets = [*targets, {"name": name, "note": note}]
        self._al_set(alias, targets)

    def _al_retarget(self, from_key: str, name: str, note: str | None) -> None:
        for a, e in list(self.aliases.items()):
            targets = [{"name": name, "note": note} if product_key(t["name"], t.get("note")) == from_key else t for t in self._al_targets(e)]
            seen: list[dict[str, Any]] = []
            for t in targets:  # nach Umbenennen/Zusammenführen keine doppelten Ziele
                if not any(product_key(x["name"], x.get("note")) == product_key(t["name"], t.get("note")) for x in seen):
                    seen.append(t)
            self._al_set(a, seen)

    def set_aliases(self, key: str, aliases: list[str]) -> None:
        """Spitznamen eines Produkts setzen (alte werden ersetzt; gehört ein Name schon woanders hin, zieht er um)."""
        key = (key or "").lower()
        prod = next((p for p in self.products() if p["key"] == key), None)
        if prod is None:
            raise ValueError("Dieses Produkt gibt es nicht (mehr).")
        self._al_remove(key)
        for raw in aliases:
            alias = " ".join(str(raw).split()).lower()[:40]
            if not alias or alias == prod["name"].lower():
                continue
            self._al_add(alias, prod["name"], prod["note"])
        self._changed()

    def recipes_with(self, key: str) -> list[str]:
        """In welchen Rezepten steht dieses Produkt (Name + Notiz) noch?"""
        key = (key or "").lower()
        return [r["name"] for r in self.recipes if any(product_key(ri["name"], ri.get("note")) == key for ri in r["items"])]

    async def async_delete_product(self, key: str) -> dict[str, Any]:
        """🗑️ Produkt ganz löschen: Fotos, Barcodes, Vorschlag UND alle Artikel auf der Liste (offen + erledigt).

        Rezepte werden NICHT still geändert – zurück kommt, in welchen es noch steht.
        """
        key = (key or "").lower()
        in_recipes = self.recipes_with(key)
        gone = [i for i in self.items if not i.get("recipe_id") and product_key(i["name"], i.get("note")) == key]
        for item in gone:
            self.items.remove(item)
            self._log("remove", item)
        await self.async_forget_product(key)
        self._al_remove(key)
        self._changed()
        return {"removed": len(gone), "recipes": in_recipes}

    def _keep_note_in_catalog(self, item: dict[str, Any]) -> None:
        """📦 Wird ein Artikel mit Notiz („Dose“, „1 kg“ …) von der Liste genommen, bleibt diese Variante im Katalog –
        samt Eigener Notiz (die hängt am Produkt-Schlüssel). Rezept-Zutaten gehören zum Rezept und zählen nicht."""
        note = (item.get("note") or "").strip()
        if note and not item.get("recipe_id"):
            self.catalog_extra.setdefault(product_key(item["name"], note), {"name": item["name"], "note": note})

    def _keep_note_in_catalog(self, item: dict[str, Any]) -> None:
        """📦 Wird ein Artikel mit Notiz („Dose“, „1 kg“ …) von der Liste genommen, bleibt diese Variante im Katalog –
        samt Eigener Notiz (die hängt am Produkt-Schlüssel). Rezept-Zutaten gehören zum Rezept und zählen nicht."""
        note = (item.get("note") or "").strip()
        if note and not item.get("recipe_id"):
            self.catalog_extra.setdefault(product_key(item["name"], note), {"name": item["name"], "note": note})

    def _keep_note_in_catalog(self, item: dict[str, Any]) -> None:
        """📦 Wird ein Artikel mit Notiz („Dose“, „1 kg“ …) von der Liste genommen, bleibt diese Variante im Katalog –
        samt Eigener Notiz (die hängt am Produkt-Schlüssel). Rezept-Zutaten gehören zum Rezept und zählen nicht."""
        note = (item.get("note") or "").strip()
        if note and not item.get("recipe_id"):
            self.catalog_extra.setdefault(product_key(item["name"], note), {"name": item["name"], "note": note})

    def purge_items(self, scope: str = "done", store: str | None = None) -> dict[str, Any]:
        """🧽 Artikel von der Liste löschen – der Katalog (Vorschläge, Fotos, Barcodes, Notizen …) bleibt.

        scope "done" = nur Erledigte, "all" = offene und erledigte.
        store: Geschäfts-ID, "none" = „Egal wo“, leer/None = alle Geschäfte.
        """
        if scope not in ("done", "all"):
            raise ValueError("scope muss „done“ oder „all“ sein")
        gone = []
        for item in list(self.items):
            if scope == "done" and not item["checked"]:
                continue
            if store == "none" and item.get("store_id"):
                continue
            if store and store != "none" and item.get("store_id") != store:
                continue
            self.items.remove(item)
            self._log("remove", item)
            self._keep_note_in_catalog(item)
            gone.append(item)
        if gone:
            self._changed()
        return {"removed": len(gone)}

    async def async_delete_all_products(self) -> dict[str, Any]:
        """🧹 ALLES weg: Einkaufsliste (offen + erledigt), ganzer Katalog, alle Fotos, Barcodes, Spitznamen,
        Eigene Notizen, Favoriten, gelernte Tippfehler und Verlauf. Geschäfte, Kategorien, Personen, Rezepte,
        Kundenkarten und Einstellungen bleiben."""
        removed_items = len(self.items)
        for item in list(self.items):
            self.items.remove(item)
            self._log("remove", item)
        removed_products = len(self.products())
        for key in list(self.photos):
            await self.async_remove_photo(key)
        for key in list(self.photos):  # falls etwas übrig blieb
            self.photos.pop(key, None)
        self.barcodes.clear()
        self.history.clear()
        self.own_notes.clear()
        self.catalog_extra.clear()
        self.aliases.clear()
        self.favorites.clear()
        self.typos.clear()
        self.cat_words.clear()
        self.offers_data.clear()
        self.offers_ext.clear()
        self.missed_hidden.clear()
        self._changed()
        return {"items": removed_items, "products": removed_products}

    async def async_merge_products(self, from_key: str, into_key: str) -> dict[str, Any]:
        """🧲 Zwei Produkte zu einem machen („Tomaten“ -> „Tomate“): Artikel, Rezept-Zutaten, Barcodes, Fotos,
        Spitznamen und Gedächtnis ziehen um. Der alte Name wird ein Spitzname, damit er künftig beim richtigen landet."""
        from_key, into_key = (from_key or "").lower(), (into_key or "").lower()
        if from_key == into_key:
            raise ValueError("Das ist dasselbe Produkt – zum Zusammenführen brauche ich zwei verschiedene.")
        prods = {p["key"]: p for p in self.products()}
        src, dst = prods.get(from_key), prods.get(into_key)
        if src is None or dst is None:
            raise ValueError("Eines der beiden Produkte gibt es nicht (mehr).")
        name, note = dst["name"], dst["note"]
        moved = merged = 0
        for item in list(self.items):
            if item.get("recipe_id") or product_key(item["name"], item.get("note")) != from_key:
                continue
            same = self._find_same(name, note, item.get("for_whom"), item.get("store_id"), None, skip_id=item["id"])
            if same is not None:  # gibt es dort schon: nicht doppelt – ein offener Eintrag holt den erledigten zurück
                if not item["checked"] and same["checked"]:
                    self.set_checked(same["id"], False, None, None)
                self.items.remove(item)
                merged += 1
                continue
            before = dict(item)
            item["name"], item["note"] = name, note
            self._log_changes(before, item)
            moved += 1
        for recipe in self.recipes:
            for ri in recipe["items"]:
                if product_key(ri["name"], ri.get("note")) == from_key:
                    ri["name"], ri["note"] = name, note
                    moved += 1
        for bc in self.barcodes.values():
            if bc.get("name") and product_key(bc["name"], bc.get("note")) == from_key:
                bc["name"], bc["note"] = name, note
        self._al_retarget(from_key, name, note)
        self._fav_move(from_key, name, note)  # ⭐ ist eines von beiden Favorit, bleibt das Ziel Favorit
        self.catalog_extra.pop(from_key, None)
        if from_key in self.own_notes:  # ✏️ Eigene Notiz: die vom Ziel bleibt, sonst zieht sie um
            moved_own = self.own_notes.pop(from_key)
            if into_key not in self.own_notes:
                self._set_own_note(name, note, moved_own)
        if not src["note"] and src["name"].lower() != name.lower() and src["name"].lower() not in self.aliases:
            self.aliases[src["name"].lower()] = {"name": name, "note": note}  # 🏷️ „Tomaten“ landet künftig bei „Tomate“
        # 📷 Fotos: zum Ziel dazu (höchstens MAX_PHOTOS), der Rest wird gelöscht
        photo = self.photos.pop(from_key, None)
        if photo is not None:
            ids = self._photo_ids(photo)
            target = self.photos.get(into_key)
            if target is None:
                self.photos[into_key] = {"id": ids[0], "updated": _now_iso(), "name": dst["name"] + (f"|{note}" if note else ""),
                                         "more": ids[1:MAX_PHOTOS]}
                ids = ids[MAX_PHOTOS:]
            else:
                room = MAX_PHOTOS - len(self._photo_ids(target))
                target.setdefault("more", []).extend(ids[:max(room, 0)])
                target["updated"] = _now_iso()
                ids = ids[max(room, 0):]
            for photo_id in ids:
                await self._async_delete_file(photo_id)
        # 🧠 Gedächtnis: Zählung, Geschäfte und „meist dort“ zusammenlegen
        old_hist = self.history.get(src["name"].lower())
        new_hist = self.history.get(name.lower())
        others = [p for p in self.products() if p["name"].lower() == src["name"].lower() and p["key"] != from_key]
        if old_hist and new_hist is not None and old_hist is not new_hist:
            new_hist["count"] = new_hist.get("count", 0) + old_hist.get("count", 0)
            for sid in old_hist.get("stores", []):
                if sid not in new_hist.setdefault("stores", []):
                    new_hist["stores"].append(sid)
            for sid, n in (old_hist.get("bought") or {}).items():
                bought = new_hist.setdefault("bought", {})
                bought[sid] = int(bought.get(sid, 0)) + int(n)
            if not others:
                self.history.pop(src["name"].lower(), None)
        self._changed()
        return {"moved": moved, "merged": merged, "into": name}

    @callback
    def mark_out(self, item_id: str) -> dict[str, Any]:
        """⇄ „Nächstes Mal wieder hier“: Artikel bleibt offen, bekommt „war aus (Tag)“,
        und die Frist fürs automatische Aufräumen zählt ab heute neu."""
        item = self.get_item(item_id)
        if item["checked"]:
            raise ValueError("Der Artikel ist schon abgehakt.")
        item["out_at"] = _now_iso()
        item.pop("gone_at", None)  # ❌ doch nochmal versuchen
        self._log("out", item, "war aus")
        self._changed()
        return item

    @callback
    def pin_item(self, item_id: str, pinned: bool) -> dict[str, Any]:
        """📌 Anpinnen: der Artikel wird beim automatischen Aufräumen übersprungen (nur wenn ⚙️ → Aufräumen → Anpinnen an ist)."""
        if pinned and not self.pin_on:
            raise ValueError("Anpinnen ist aus – einschalten unter ⚙️ → Aufräumen.")
        item = self.get_item(item_id)
        if pinned:
            item["pinned"] = True
        else:
            item.pop("pinned", None)
        self._log("pin" if pinned else "unpin", item, "angepinnt" if pinned else "nicht mehr angepinnt")
        self._changed()
        return item

    GONE_DAYS = 2  # ❌ so viele Tage bleibt „war nicht da“ sichtbar, dann wird ohne Kauf abgehakt

    @callback
    def mark_gone(self, item_id: str) -> dict[str, Any]:
        """❌ „War nicht da“ (brauch ich nicht mehr): bleibt für alle sichtbar stehen (grau, „war nicht da“)
        und wird nach GONE_DAYS Tagen automatisch abgehakt – zählt aber NICHT als gekauft."""
        item = self.get_item(item_id)
        if item["checked"]:
            raise ValueError("Der Artikel ist schon abgehakt.")
        item["gone_at"] = _now_iso()
        item["out_at"] = None  # das „war aus“-Schild wird ersetzt
        self._log("gone", item, "war nicht da")
        self._changed()
        return item

    @callback
    def expire_gone(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """❌ Abgelaufene „war nicht da“-Artikel ohne Kauf abhaken (kein Kauf-Ereignis, keine Statistik).
        Rezept-Zutaten verschwinden dabei ganz (wie beim Aufräumen)."""
        cutoff = (now or dt_util.utcnow()) - timedelta(days=self.GONE_DAYS)
        done: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        stamp = _now_iso()
        for item in self.items:
            keep.append(item)
            if item["checked"] or not item.get("gone_at"):
                continue
            at = dt_util.parse_datetime(item["gone_at"])
            if at is None or at > cutoff:
                continue
            item.update(checked=True, checked_at=stamp, checked_by=None, out_at=None)
            with self._via("cleanup"):
                self._log("gone_done", item, who="")
            done.append(item)
            if item.get("recipe_id"):
                keep.pop()
        if done:
            self.items = keep
            self._changed()
        return done

    @callback
    def remove_barcode(self, code: str) -> None:
        """▥ Einen einzelnen Barcode vom Produkt lösen (das Produkt bleibt)."""
        if self.barcodes.pop(str(code).strip(), None) is None:
            raise ValueError("Diesen Barcode gibt es nicht (mehr).")
        self._changed()

    async def async_forget_product(self, key: str) -> None:
        """Produkt vergessen: Fotos, Barcodes und Verlauf weg (Artikel auf der Liste bleiben)."""
        key = (key or "").lower()
        prod = next((p for p in self.products() if p["key"] == key), None)
        if prod is None:
            return
        for code in [c for c, bc in self.barcodes.items() if product_key(bc.get("name"), bc.get("note")) == key]:
            self.barcodes.pop(code, None)
        others = [p for p in self.products() if p["name"].lower() == prod["name"].lower() and p["key"] != key]
        if not others:
            self.history.pop(prod["name"].lower(), None)
        await self.async_remove_photo(key)
        self.own_notes.pop(key, None)
        self.catalog_extra.pop(key, None)
        self.favorites.pop(key, None)
        self._changed()

    # ------------------------------------------------------------------ Fehler-Protokoll
    def log_error(self, where: str, text: str) -> None:
        """🐞 Merkt sich einen technischen Fehler (für ⚙️ → Fehler-Protokoll). Gleiche Meldung nacheinander zählt hoch."""
        where = str(where or "?")[:60]
        text = str(text or "?").strip()[:400]
        now = _now_iso()
        if self.errors and self.errors[-1].get("w") == where and self.errors[-1].get("m") == text:
            self.errors[-1]["n"] = int(self.errors[-1].get("n", 1)) + 1
            self.errors[-1]["t"] = now
        else:
            self.errors.append({"t": now, "w": where, "m": text, "n": 1})
            del self.errors[:-ERROR_LIMIT]
        self._schedule_save()

    def _errors_since(self, span: timedelta) -> int:
        limit = dt_util.utcnow() - span
        return sum(1 for e in self.errors if (dt_util.parse_datetime(str(e.get("t") or "")) or limit) > limit)

    def get_errors(self) -> dict[str, Any]:
        return {"errors": list(reversed(self.errors)), "version": VERSION}

    def clear_errors(self) -> dict[str, Any]:
        self.errors = []
        self._changed()
        return self.get_errors()

    # ------------------------------------------------------------------ Verlauf
    # 👤 Wer gerade etwas tut – pro Befehl getrennt (ContextVar), damit sich gleichzeitige Befehle nicht vermischen
    @property
    def _actor(self) -> dict[str, Any]:
        return _ACTOR.get()

    @_actor.setter
    def _actor(self, value: dict[str, Any]) -> None:
        _ACTOR.set(value)

    @contextmanager
    def acting(self, who: str | None, who_id: str | None, via: str | None) -> Iterator[None]:
        """Merkt sich für die Dauer eines Befehls, wer ihn wie ausgelöst hat (für den Verlauf)."""
        old = self._actor
        self._actor = {"who": who, "who_id": who_id, "via": via or old.get("via")}
        try:
            yield
        finally:
            self._actor = old

    @contextmanager
    def _via(self, via: str) -> Iterator[None]:
        old = self._actor
        self._actor = {**old, "via": via}
        try:
            yield
        finally:
            self._actor = old

    def _log(
        self,
        action: str,
        item: dict[str, Any],
        detail: str | None = None,
        who: str | None = None,
    ) -> None:
        actor = self._actor
        self.log.append(
            {
                "t": _now_iso(),
                "a": action,
                "n": item.get("name"),
                "s": item.get("store_id"),
                "w": who if who is not None else actor.get("who"),
                "v": actor.get("via") or "service",
                **({"d": detail} if detail else {}),
            }
        )
        if len(self.log) > LOG_LIMIT or len(self.log) % 50 == 0:
            self._prune_log()

    def _prune_log(self) -> None:
        cutoff = (dt_util.utcnow() - timedelta(days=self.log_days)).isoformat()
        self.log = [e for e in self.log if e.get("t", "") >= cutoff][-LOG_LIMIT:]

    def get_log(self) -> dict[str, Any]:
        self._prune_log()
        return {"days": self.log_days, "entries": list(reversed(self.log))}

    def set_log_days(self, days: int) -> dict[str, Any]:
        days = int(days)
        if days not in LOG_DAY_CHOICES:
            raise ValueError("Diese Aufbewahrungszeit gibt es nicht.")
        self.log_days = days
        self._prune_log()
        self._schedule_save()
        return {"days": days}

    def clear_log(self) -> None:
        self.log = []
        self._changed()

    # ------------------------------------------------------------------ Suchen
    def get_item(self, item_id: str) -> dict[str, Any]:
        for item in self.items:
            if item["id"] == item_id:
                return item
        raise ValueError("Diesen Artikel gibt es nicht (mehr).")

    def store_by_id(self, store_id: str | None) -> dict[str, Any] | None:
        return next((s for s in self.stores if s["id"] == store_id), None)

    def category_by_id(self, cat_id: str | None) -> dict[str, Any] | None:
        return next((c for c in self.categories if c["id"] == cat_id), None)

    def recipe_by_id(self, recipe_id: str | None) -> dict[str, Any] | None:
        return next((r for r in self.recipes if r["id"] == recipe_id), None)

    def find_store(self, value: str | None) -> str | None:
        """Findet ein Geschäft per ID oder Name (Groß/klein egal)."""
        value = _clean(value)
        if value is None:
            return None
        for store in self.stores:
            if store["id"] == value or store["name"].lower() == value.lower():
                return store["id"]
        raise ValueError(f"Das Geschäft „{value}“ gibt es nicht auf der Liste.")

    def find_category(self, value: str | None) -> str | None:
        value = _clean(value)
        if value is None:
            return None
        for cat in self.categories:
            if cat["id"] == value or cat["name"].lower() == value.lower():
                return cat["id"]
        raise ValueError(f"Die Kategorie „{value}“ gibt es nicht.")

    def find_recipe(self, value: str | None) -> dict[str, Any]:
        value = _clean(value) or ""
        for recipe in self.recipes:
            if recipe["id"] == value or recipe["name"].lower() == value.lower():
                return recipe
        raise ValueError(f"Das Rezept „{value}“ gibt es nicht.")

    def find_item(self, name: str, store_id: str | None = None) -> dict[str, Any]:
        wanted = (_clean(name) or "").lower()
        matches = [
            i
            for i in self.items
            if i["name"].lower() == wanted and (store_id is None or i["store_id"] == store_id)
        ]
        if not matches:
            raise ValueError(f"„{name}“ steht nicht auf der Liste.")
        matches.sort(key=lambda i: i["checked"])  # offene zuerst
        return matches[0]

    def find_items(self, name: str, store_id: str | None = None) -> list[dict[str, Any]]:
        """🧹 Für remove_item mit all: ALLE Artikel mit diesem Namen (optional nur in einem Geschäft)."""
        wanted = (_clean(name) or "").lower()
        matches = [
            i for i in self.items
            if i["name"].lower() == wanted and (store_id is None or i["store_id"] == store_id)
        ]
        if not matches:
            raise ValueError(f"„{name}“ steht nicht auf der Liste.")
        return matches

    def _clean_not_in(self, value: Any) -> list[str]:
        """🚫 „Nicht bei …“: nur echte Geschäfts-IDs, jede nur einmal, Reihenfolge wie die Geschäfte."""
        wanted = {str(v) for v in (value or []) if v}
        return [st["id"] for st in self.stores if st["id"] in wanted]

    def shows_in_store(self, item: dict[str, Any], store: dict[str, Any] | None) -> bool:
        """🛒 Steht der Artikel im Reiter dieses Geschäfts? Eigenes Geschäft = ja; „Egal wo“ = ja,
        außer das Geschäft blendet „Egal wo“ ganz aus (no_any) oder der Artikel sagt „🚫 Nicht bei …“ dieses Geschäft."""
        if store is None:
            return True
        if item.get("store_id"):
            return item["store_id"] == store["id"]
        return not store.get("no_any") and store["id"] not in (item.get("not_in") or [])

    def guess_category(self, name: str) -> str | None:
        return guess_category(name, self.categories)

    def _auto_category(self, name: str) -> str | None:
        """Kategorie von letztem Mal, sonst gelernte Wortteile, sonst aus dem Wörterbuch."""
        cat = (self.history_for(name) or {}).get("category_id")
        if self.category_by_id(cat):
            return cat
        return self._learned_category(name) or self.guess_category(name)

    def _learned_words(self) -> dict[str, str]:
        """🧠 Wortteile, die sicher gelernt sind: mindestens 2× in dieselbe Kategorie verschoben, und die liegt klar vorn."""
        out: dict[str, str] = {}
        for word, counts in self.cat_words.items():
            if not counts:
                continue
            best = max(counts.values())
            top = [c for c, n in counts.items() if n == best]
            if best >= CAT_LEARN_AFTER and len(top) == 1 and self.category_by_id(top[0]):
                out[word] = top[0]
        return out

    def _learned_category(self, name: str) -> str | None:
        """Steckt ein gelernter Wortteil im Namen? Der längste gewinnt („Räuchertofu“ -> „tofu“)."""
        text = (name or "").lower()
        hits = [(len(w), c) for w, c in self._learned_words().items() if w in text]
        return max(hits)[1] if hits else None

    def _learn_category(self, name: str, cat_id: str | None) -> None:
        """🧠 Artikel von Hand in eine Kategorie verschoben: die Wörter im Namen merken sich das."""
        if not cat_id or not self.category_by_id(cat_id):
            return
        if self.guess_category(name) == cat_id:
            return  # das Wörterbuch wusste es schon – nichts zu lernen
        for word in dict.fromkeys(_cat_tokens(name)):
            counts = self.cat_words.setdefault(word, {})
            counts[cat_id] = counts.get(cat_id, 0) + 1
        if len(self.cat_words) > 500:  # nicht endlos wachsen: die seltensten fliegen raus
            for k in sorted(self.cat_words, key=lambda k: max(self.cat_words[k].values() or [0]))[: len(self.cat_words) - 500]:
                self.cat_words.pop(k, None)

    def history_for(self, name: str) -> dict[str, Any] | None:
        return self.history.get(name.strip().lower())

    def _check_store(self, store_id: str | None) -> str | None:
        if store_id and self.store_by_id(store_id) is None:
            raise ValueError("Unbekanntes Geschäft.")
        return store_id or None

    def _check_category(self, cat_id: str | None) -> str | None:
        if cat_id and self.category_by_id(cat_id) is None:
            raise ValueError("Unbekannte Kategorie.")
        return cat_id or None

    def _find_same(
        self,
        name: str | None,
        note: str | None,
        for_whom: str | None,
        store_id: str | None,
        recipe_id: str | None = None,
        skip_id: str | None = None,
    ) -> dict[str, Any] | None:
        key = _key(name, note, for_whom, store_id, recipe_id)
        return next(
            (
                i
                for i in self.items
                if i["id"] != skip_id and _key(i["name"], i.get("note"), i.get("for_whom"), i.get("store_id"), i.get("recipe_id"))
                == key
            ),
            None,
        )

    def _remember(self, item: dict[str, Any]) -> None:
        key = item["name"].lower()
        entry = self.history.get(key, {"name": item["name"], "count": 0})
        entry.update(
            name=item["name"],
            store_id=item["store_id"],
            category_id=item["category_id"],
            count=entry.get("count", 0) + 1,
            last_used=_now_iso(),
        )
        self._remember_not_in(entry, item)
        # 📏 Einheit merken („Backpulver“ -> Pck.) – nur beim direkten Eintragen, nicht aus Rezepten,
        # und nicht, wenn sie im Katalog fest eingestellt ist
        if not item.get("recipe_id") and not entry.get("unit_fixed"):
            unit = unit_of(item.get("quantity"))
            if unit:
                entry["unit"] = unit
        if not item.get("recipe_id") and item.get("quantity"):
            entry["qty"] = item["quantity"]  # 🔁 für „wie zuletzt“
        entry.pop("own_note", None)
        if not item.get("recipe_id"):
            okey = product_key(item["name"], item.get("note"))
            if item.get("own_note"):
                self.own_notes[okey] = item["own_note"]  # ✏️ Eigene Notiz bleibt beim Produkt (Vorschläge füllen sie wieder ein)
            else:
                self.own_notes.pop(okey, None)
        self.history[key] = entry
        if len(self.history) > HISTORY_LIMIT:
            oldest = sorted(self.history.items(), key=lambda kv: kv[1].get("last_used", ""))
            for k, _ in oldest[: len(self.history) - HISTORY_LIMIT]:
                self.history.pop(k, None)

    @staticmethod
    def _remember_not_in(entry: dict[str, Any], item: dict[str, Any]) -> None:
        """🚫 „Nicht bei …“ beim Produkt merken (nur bei „Egal wo“) – kommt beim nächsten Eintragen wieder mit."""
        if item.get("recipe_id"):
            return
        if not item.get("store_id") and item.get("not_in"):
            entry["not_in"] = list(item["not_in"])
        else:
            entry.pop("not_in", None)

    def _year_count(self, kind: str, item: dict[str, Any], who: str | None) -> None:
        """🎁 Jahresrückblick: nur zählen (Anzahl pro Produkt, Person, Geschäft und Monat) – keine Einzelheiten, bleibt in Home Assistant."""
        if not self.year_on:
            return
        now = dt_util.now()
        s = self.year_stats.setdefault(
            str(now.year), {"added": 0, "bought": 0, "who": {}, "items": {}, "stores": {}, "months": [0] * 12}
        )
        if self.year_since is None:
            self.year_since = now.date().isoformat()
        name = str(item.get("name") or "").strip()
        if kind == "add":
            s["added"] += 1
            if who and len(s["who"]) < 30:
                s["who"][who] = s["who"].get(who, 0) + 1
            elif who in s["who"]:
                s["who"][who] += 1
            return
        s["bought"] += 1
        s["months"][now.month - 1] += 1
        buyers = s.setdefault("buyers", {})  # 📊 Statistik: wer hakt ab (= kauft)?
        if who and (who in buyers or len(buyers) < 30):
            buyers[who] = buyers.get(who, 0) + 1
        if name:
            s["items"][name] = s["items"].get(name, 0) + 1
            if len(s["items"]) > 400:  # klein halten: die seltensten Produkte fallen raus
                keep = sorted(s["items"].items(), key=lambda kv: -kv[1])[:300]
                s["items"] = dict(keep)
        sid = item.get("store_id")
        if sid:
            s["stores"][sid] = s["stores"].get(sid, 0) + 1

    def year_summary(self, year: int | None = None) -> dict[str, Any]:
        """🎁 Jahresrückblick für die Karte: Gesamtzahlen und Bestenlisten (höchstens 5 Produkte)."""
        years = sorted(self.year_stats)
        y = str(year) if year and str(year) in self.year_stats else (years[-1] if years else str(dt_util.now().year))
        s = self.year_stats.get(y) or {"added": 0, "bought": 0, "who": {}, "items": {}, "stores": {}, "months": [0] * 12}
        top = lambda d, n: [[k, v] for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]  # noqa: E731
        stores = []
        for sid, n in top(s["stores"], 3):
            st = self.store_by_id(sid)
            if st:
                stores.append([st["name"], n])
        months = list(s["months"])
        best = max(range(12), key=lambda i: months[i]) if any(months) else None
        return {
            "on": self.year_on,
            "year": int(y),
            "years": [int(v) for v in years],
            "since": self.year_since,
            "added": s["added"],
            "bought": s["bought"],
            "items": top(s["items"], 5),
            "who": top(s["who"], 3),
            "stores": stores,
            "months": months,
            "best_month": best,
        }

    def stats_summary(self) -> dict[str, Any]:
        """📊 Statistik-Reiter: meistgekaufte Artikel, Einkäufe je Geschäft, Person und Monat (die letzten 12 Monate).

        Nutzt die Zähler vom Jahresrückblick (nur Anzahlen, bleiben in Home Assistant) und – falls an –
        die Beträge aus dem Einkaufs-Protokoll 🧾.
        """
        now = dt_util.now()
        items: dict[str, int] = {}
        stores: dict[str, int] = {}
        buyers: dict[str, int] = {}
        adders: dict[str, int] = {}
        for y in (str(now.year - 1), str(now.year)):  # dieses und letztes Jahr zusammen
            s = self.year_stats.get(y) or {}
            for src, dst in ((s.get("items"), items), (s.get("stores"), stores), (s.get("buyers"), buyers), (s.get("who"), adders)):
                for k, v in (src or {}).items():
                    dst[k] = dst.get(k, 0) + int(v or 0)
        months: list[dict[str, Any]] = []
        for back in range(11, -1, -1):  # 12 Monate bis heute, ältester zuerst
            y, mo = now.year, now.month - back
            while mo < 1:
                y, mo = y - 1, mo + 12
            row = (self.year_stats.get(str(y)) or {}).get("months") or [0] * 12
            months.append({"y": y, "m": mo, "n": int(row[mo - 1] or 0), "eur": 0.0})
        money: dict[str, float] = {}
        trips: dict[str, int] = {}
        if self.spend:
            first = f"{months[0]['y']:04d}-{months[0]['m']:02d}"
            for e in self.purchases:
                t = str(e.get("t") or "")[:7]
                if t < first:
                    continue
                for row in months:
                    if t == f"{row['y']:04d}-{row['m']:02d}":
                        row["eur"] = round(row["eur"] + float(e.get("a") or 0), 2)
                sid = e.get("s")
                money[sid] = round(money.get(sid, 0.0) + float(e.get("a") or 0), 2)
                trips[sid] = trips.get(sid, 0) + 1
        top = lambda d, n: [[k, v] for k, v in sorted(d.items(), key=lambda kv: (-kv[1], str(kv[0])))[:n]]  # noqa: E731
        store_rows = []
        for sid in sorted(set(stores) | set(money), key=lambda k: (-stores.get(k, 0), -money.get(k, 0))):
            st = self.store_by_id(sid)
            if st:
                store_rows.append({"name": st["name"], "color": st.get("color"), "n": stores.get(sid, 0),
                                   "eur": money.get(sid), "trips": trips.get(sid)})
        return {
            "on": self.year_on,
            "spend": self.spend,
            "since": self.year_since,
            "items": top(items, 10),
            "stores": store_rows[:12],
            "buyers": top(buyers, 8),
            "adders": top(adders, 8),
            "months": months,
        }

    def set_year_on(self, on: bool) -> None:
        """🎁 Jahresrückblick für alle an/aus (gezählte Werte bleiben erhalten)."""
        self.year_on = bool(on)
        self._changed()

    def reset_year(self) -> None:
        """🎁 Alle Zähler des Jahresrückblicks löschen."""
        self.year_stats = {}
        self.year_since = None
        self._changed()

    def _fire_added(self, item: dict[str, Any], readded: bool) -> None:
        if not readded:
            self._year_count("add", item, item.get("added_by"))
        store = self.store_by_id(item["store_id"])
        cat = self.category_by_id(item["category_id"])
        recipe = self.recipe_by_id(item.get("recipe_id"))
        self.hass.bus.async_fire(
            EVENT_ITEM_ADDED,
            {
                "item_id": item["id"],
                "name": item["name"],
                "quantity": item.get("quantity"),
                "note": item.get("note"),
                "for_whom": item.get("for_whom"),
                "store": store["name"] if store else None,
                "category": cat["name"] if cat else None,
                "recipe": recipe["name"] if recipe else None,
                "added_by": item.get("added_by"),
                "readded": readded,
            },
        )

    def _fire_bought(self, item: dict[str, Any], by: str | None) -> None:
        """🛍️ Ein Artikel wurde abgehakt (= gekauft) – für eigene Automationen, z. B. Inventar."""
        self._year_count("bought", item, by)
        store = self.store_by_id(item.get("store_id"))
        cat = self.category_by_id(item.get("category_id"))
        recipe = self.recipe_by_id(item.get("recipe_id"))
        self.hass.bus.async_fire(
            EVENT_ITEM_BOUGHT,
            {
                "item_id": item["id"],
                "name": item["name"],
                "quantity": item.get("quantity"),
                "note": item.get("note"),
                "for_whom": item.get("for_whom"),
                "store": store["name"] if store else None,
                "category": cat["name"] if cat else None,
                "recipe": recipe["name"] if recipe else None,
                "added_by": item.get("added_by"),
                "bought_by": by,
            },
        )

    # ------------------------------------------------------------------ Artikel
    @callback
    def add_item(
        self,
        name: str,
        store_id: str | None = None,
        category_id: Any = AUTO_CATEGORY,
        quantity: str | None = None,
        note: str | None = None,
        for_whom: str | None = None,
        added_by: str | None = None,
        recipe_id: str | None = None,
        notify: bool = True,
        barcode: str | None = None,
        added_by_id: str | None = None,
        from_offer: bool = False,
        own_note: str | None = None,
        not_in: list[str] | None = None,
    ) -> dict[str, Any]:
        """Artikel hinzufügen.

        not_in: 🚫 nur bei „Egal wo“ – in diesen Geschäften (IDs) steht der Artikel nicht (None = nicht ändern).

        Gibt es schon einen Artikel mit gleichem Namen, gleicher Notiz, gleichem
        „für wen“ und gleichem Geschäft, wird kein zweiter angelegt: Ist er abgehakt, kommt er wieder
        auf die Liste (Haken raus), sonst werden nur die Angaben aktualisiert.
        """
        if not _clean(quantity):
            name, quantity, bare = split_qty_ex(name)  # „3 milch“ -> Milch · 3x
        else:
            bare = is_bare(quantity)
        name, note = self.resolve_alias(_nice(name), note)  # 🧠 gelernter Tippfehler (Spitznamen schreiben nichts um)
        if not name:
            raise ValueError("Ohne Namen geht's nicht – was soll denn gekauft werden?")
        store_id = self._check_store(store_id)
        # 🗂️ Keine Kategorie mitgegeben (Angebote, E-Mail, Alexa, Text-Import …)? Dann raten – erst „wie beim letzten Mal“,
        # sonst das Wörterbuch. Eine ausdrücklich gewählte Kategorie (auch „Ohne“ = None) bleibt, wie sie ist.
        auto = category_id is AUTO_CATEGORY
        category_id = None if auto else self._check_category(category_id)
        guessed = self._auto_category(name) if auto else None
        quantity, note, for_whom = norm_qty(_clean(quantity)), _note(note), _clean(for_whom)
        # ✏️ Eigene Notiz ist bei Produkten OHNE Barcode das Erkennungsmerkmal („Batterien“ + „AAA“ ≠ „Batterien“ + „AA“)
        if own_note is not None and recipe_id is None and not note and not _clean(barcode):
            own_txt = _own(own_note)
            if own_txt and own_txt != self.own_notes.get(product_key(name, None)) and not self.barcodes_for(product_key(name, None)):
                note, own_note = _note(own_txt), ""  # (gleiche Notiz wie beim Produkt schon gemerkt: bleibt dort)
        if _clean(barcode):
            code = str(barcode).strip()
            is_new = code not in self.barcodes
            self.learn_barcode(code, name, store_id, category_id or guessed, note, for_whom)
            if is_new:
                self.barcodes[code]["new"] = True  # 📷 neu gescannt: im Katalog unter „Neu gescannt“ prüfen

        # Rezept-Zutaten kommen zusätzlich auf die Liste (eigener Eintrag pro Rezept)
        recipe_id = recipe_id if self.recipe_by_id(recipe_id) else None
        # ✏️ Eigene Notiz: nichts mitgegeben (None) = die vom letzten Mal beim Produkt nehmen, "" = ausdrücklich keine
        if recipe_id is not None:  # ✏️ Rezept-Zutaten tragen die Eigene Notiz ihres Produkts (nie eine mitgegebene)
            own = self.own_notes.get(product_key(name, note))
        elif own_note is None:
            own = self.own_notes.get(product_key(name, note))
        else:
            own = _own(own_note)
        if bare and quantity and recipe_id is None:  # 📏 nur eine Zahl? Dann die gemerkte Einheit („2“ -> 2 Pck.)
            unit = (self.history_for(name) or {}).get("unit")
            if unit:
                quantity = apply_unit(quantity, unit)
        bare_default = not quantity and recipe_id is None
        if not quantity and recipe_id is None:  # 🔢 keine Menge angegeben? Dann immer 1x (oder 1 mit der gemerkten Einheit)
            unit = (self.history_for(name) or {}).get("unit")
            quantity = apply_unit("1", unit) if unit else "1x"
        existing = self._find_same(name, note, for_whom, store_id, recipe_id)
        if existing is not None:
            if not from_offer and recipe_id is None and existing.get("from_offer"):
                # ✍️ von Hand (nochmal) eingetragen: ab jetzt dein Artikel, verschwindet nicht mit dem Angebot
                for k in ("from_offer", "offer", "orig"):
                    existing.pop(k, None)
            readded = existing["checked"]
            if readded:
                existing.update(
                    checked=False,
                    checked_at=None,
                    checked_by=None,
                    added_at=_now_iso(),
                    added_by=added_by,
                    added_by_id=added_by_id,
                )
            if category_id:
                existing["category_id"] = category_id
            if not_in is not None and existing.get("store_id") is None:
                self._set_not_in(existing, not_in)
            if own_note is not None and recipe_id is None:
                if own:
                    existing["own_note"] = own
                else:
                    existing.pop("own_note", None)
            elif own and recipe_id is None and not existing.get("own_note"):
                existing["own_note"] = own
            old_qty = existing.get("quantity")
            # 🔢 Menge merken aus (#56): ein erledigter Eintrag kommt ohne Mengenangabe wieder mit 1 auf die Liste
            if quantity and not (old_qty and bare_default and (self.qty_memory or not readded)):
                existing["quantity"] = quantity
            if readded:
                self._log("readd", existing, who=added_by)
            elif quantity and quantity != old_qty:
                self._log("edit", existing, f"Menge {old_qty or '–'} → {quantity}", who=added_by)
            self._remember(existing)
            if notify:
                self._changed()
            if readded:
                self._fire_added(existing, True)
            return existing

        item = {
            "id": _new_id(),
            "name": name,
            "store_id": store_id,
            "category_id": category_id or guessed,
            "quantity": quantity,
            "note": note,
            "own_note": own,
            "for_whom": for_whom,
            "recipe_id": recipe_id,
            "checked": False,
            "added_by": added_by,
            "added_by_id": added_by_id,
            "added_at": _now_iso(),
            "checked_by": None,
            "checked_at": None,
        }
        if store_id is None and not_in is None and recipe_id is None:  # 🚫 nichts mitgegeben: wie beim letzten Mal
            hist = self.history_for(name) or {}
            if not hist.get("store_id"):
                not_in = hist.get("not_in")
        if store_id is None and not_in:
            self._set_not_in(item, not_in)
        self.items.append(item)
        self._log("add", item, who=added_by)
        self._remember(item)
        if notify:
            self._changed()
        self._fire_added(item, False)
        return item

    def _set_not_in(self, item: dict[str, Any], value: Any) -> None:
        """🚫 „Nicht bei …“ setzen – leer = Feld ganz weg (alte Artikel bleiben unverändert)."""
        clean = self._clean_not_in(value)
        if clean:
            item["not_in"] = clean
        else:
            item.pop("not_in", None)

    @callback
    def update_item(self, item_id: str, **fields: Any) -> dict[str, Any]:
        item = self.get_item(item_id)
        aliases = fields.pop("aliases", None)  # 🏷️ Spitznamen des Produkts (None = nicht ändern)
        old_pkey = product_key(item["name"], item.get("note"))
        new = {
            "name": _nice(fields.get("name", item["name"])),
            "note": _note(fields.get("note", item.get("note"))),
            "for_whom": _clean(fields.get("for_whom", item.get("for_whom"))),
        }
        if not new["name"]:
            raise ValueError("Der Name darf nicht leer sein.")
        # ✏️ neue Eigene Notiz bei einem Produkt ohne Notiz und ohne Barcode: sie wird zum Erkennungsmerkmal
        if fields.get("own_note") and not item.get("recipe_id") and not new["note"]:
            txt = _own(fields["own_note"])
            if txt and txt != (item.get("own_note") or "") and not self.barcodes_for(product_key(new["name"], None)):
                new["note"] = _note(txt)
                fields = {**fields, "own_note": ""}
        new["store_id"] = (
            self._check_store(fields["store_id"]) if "store_id" in fields else item["store_id"]
        )
        same = self._find_same(
            new["name"],
            new["note"],
            new["for_whom"],
            new["store_id"],
            item.get("recipe_id"),
            skip_id=item_id,
        )
        # 🔀 #55: Ist der Doppelte nur ein erledigter Eintrag („Milch“ unter Erledigt), nimmt der bearbeitete Eintrag
        # seinen Platz ein (weiter unten), statt mit „gibt es schon“ abzubrechen
        if same is not None and not (same.get("checked") and not item.get("checked")):
            raise ValueError(
                f"„{new['name']}“ gibt es schon – unterscheide ihn über Notiz, „für wen“ oder Geschäft."
            )
        before = dict(item)
        everywhere = fields.pop("everywhere", False)
        switched = False  # 🔀 auf ein anderes, schon bekanntes Produkt gewechselt („Milch?“ -> „Milch“, #55)
        target_pkey = product_key(new["name"], new["note"])
        if everywhere and target_pkey != old_pkey:
            keys = {p["key"] for p in self.products()}
            if target_pkey in keys and old_pkey in keys:
                # 🔀 Das neue Produkt gibt es schon: der Eintrag wechselt einfach dorthin (kein Fehler mehr).
                # Steht das alte Produkt noch in Rezepten/Favoriten/anderen Einträgen, hilft nur „Zusammenführen“.
                used = (old_pkey in self.favorites
                        or any(i["id"] != item_id and product_key(i["name"], i.get("note")) == old_pkey for i in self.items)
                        or any(product_key(ri["name"], ri.get("note")) == old_pkey for r in self.recipes for ri in r["items"]))
                if used:
                    raise ValueError(
                        f"„{new['name']}{' – ' + new['note'] if new['note'] else ''}“ gibt es schon – bitte „Zusammenführen“ benutzen.")
                switched = True
            elif old_pkey in keys:
                # 🔁 „Überall umbenennen“: Katalog, Rezepte, Favoriten, Fotos, Barcodes, Verlauf ziehen mit
                self.update_product(old_pkey, name=new["name"], note=new["note"] or "")
                old_pkey = product_key(item["name"], item.get("note"))
        if same is not None:  # 🔀 erledigten Doppelgänger wegräumen (nur ein alter Haken, kein Foto/Barcode hängt am Eintrag)
            self.items.remove(same)
        item.update(new)
        old_key = old_pkey
        new_key = product_key(item["name"], item.get("note"))
        if old_key != new_key:
            self._move_photo(old_key, new_key)
            for entry in self.barcodes.values():  # gelernte Barcodes mitziehen
                if product_key(entry.get("name"), entry.get("note")) == old_key:
                    entry.update(name=item["name"], note=item.get("note"))
        if "category_id" in fields:
            item["category_id"] = self._check_category(fields["category_id"])
            if item["category_id"] != before.get("category_id"):
                self._learn_category(item["name"], item["category_id"])
        if "quantity" in fields:
            item["quantity"] = norm_qty(_clean(fields["quantity"]))
        if "own_note" in fields:
            item["own_note"] = _own(fields["own_note"])
        if "not_in" in fields:
            self._set_not_in(item, fields["not_in"])
        if item.get("store_id"):  # 🚫 festes Geschäft: „Nicht bei …“ ergibt keinen Sinn mehr
            item.pop("not_in", None)
        key = item["name"].lower()
        if key in self.history:
            self.history[key].update(store_id=item["store_id"], category_id=item["category_id"])
            if "not_in" in fields or "store_id" in fields:
                self._remember_not_in(self.history[key], item)
        if "own_note" in fields:
            self._set_own_note(item["name"], item.get("note"), item.get("own_note"))
        self._log_changes(before, item)
        if aliases is not None:
            new_pkey = product_key(item["name"], item.get("note"))
            if old_pkey != new_pkey:  # umbenannt: die alten Spitznamen ziehen mit
                self._al_retarget(old_pkey, item["name"], item.get("note"))
            self.set_aliases(new_pkey, aliases)
        new_fav_key = product_key(item["name"], item.get("note"))
        if old_pkey != new_fav_key:  # ⭐ umbenannt: der Favorit zieht mit
            self._fav_move(old_pkey, item["name"], item.get("note"))
        if switched:
            self._drop_unused_product(old_pkey, before["name"])
        self._changed()
        return item

    def _drop_unused_product(self, pkey: str, name: str) -> None:
        """🧹 Nach dem Wechsel auf ein bestehendes Produkt: das alte Wegwerf-Produkt („Milch?“) aus dem Katalog nehmen –
        nur wenn es wirklich nirgends mehr gebraucht wird (kein Eintrag, kein Rezept, kein Favorit, kein Foto, kein Barcode)."""
        if self._name_in_use(pkey) or pkey in self.favorites or pkey in self.photos or self.barcodes_for(pkey):
            return
        self.catalog_extra.pop(pkey, None)
        self.own_notes.pop(pkey, None)
        low = (name or "").lower()
        if low and not any(i["name"].lower() == low for i in self.items) and not any(
                ri["name"].lower() == low for r in self.recipes for ri in r["items"]):
            self.history.pop(low, None)

    def _log_changes(self, before: dict[str, Any], item: dict[str, Any]) -> None:
        def store_name(sid: str | None) -> str:
            st = self.store_by_id(sid)
            return st["name"] if st else "Egal wo"

        def cat_name(cid: str | None) -> str:
            cat = self.category_by_id(cid)
            return cat["name"] if cat else "ohne"

        parts: list[str] = []
        if before["name"] != item["name"]:
            parts.append(f"Name {before['name']} → {item['name']}")
        for key, label in (("quantity", "Menge"), ("note", "Notiz"), ("own_note", "Eigene Notiz"), ("for_whom", "Für wen")):
            if (before.get(key) or None) != (item.get(key) or None):
                parts.append(f"{label} {before.get(key) or '–'} → {item.get(key) or '–'}")
        if before.get("category_id") != item.get("category_id"):
            parts.append(f"Kategorie {cat_name(before.get('category_id'))} → {cat_name(item.get('category_id'))}")
        moved = before.get("store_id") != item.get("store_id")
        if moved and not parts:
            self._log("move", item, f"{store_name(before.get('store_id'))} → {store_name(item.get('store_id'))}")
            return
        if moved:
            parts.append(f"Geschäft {store_name(before.get('store_id'))} → {store_name(item.get('store_id'))}")
        if (before.get("not_in") or []) != (item.get("not_in") or []) and not item.get("store_id"):
            def names(ids: list[str] | None) -> str:
                return ", ".join(store_name(x) for x in ids or []) or "–"
            parts.append(f"Nicht bei {names(before.get('not_in'))} → {names(item.get('not_in'))}")
        if parts:
            self._log("edit", item, " · ".join(parts))

    @callback
    def set_checked(
        self,
        item_id: str,
        checked: bool | None = None,
        by: str | None = None,
        by_id: str | None = None,
        at_store: str | None = None,
        undo: bool = False,
    ) -> dict[str, Any]:
        """Abhaken oder wieder auf die Liste nehmen (None = umschalten).

        undo: ↩️ „Rückgängig“ – war nur ein Versehen, also Datum und Eintrager bleiben wie vorher.

        at_store: 🤷 ein „Egal wo“-Artikel wird in diesem Geschäft abgehakt -> gehört ab jetzt dorthin
        (dort unter „Erledigt“, bei den anderen weg; wieder draufgesetzt landet er dort).
        """
        item = self.get_item(item_id)
        if checked is None:
            checked = not item["checked"]
        if checked == item["checked"]:
            return item
        # 🚫 mit „Nicht bei …“ hast du schon entschieden („überall außer …“) – dann bleibt er „Egal wo“
        if checked and item["store_id"] is None and not item.get("recipe_id") and not item.get("not_in") and self.store_by_id(at_store):
            old = self._find_same(item["name"], item.get("note"), item.get("for_whom"), at_store, None)
            if old is not None and old is not item and old["checked"]:
                self.items.remove(old)  # der alte abgehakte Eintrag dort wird ersetzt
                self._relink(old["id"], item["id"])
            if old is None or old["checked"]:
                item["store_id"] = at_store
        self._log("check" if checked else "readd", item, who=by)
        if checked and (item.get("recipe_id") or item.get("from_offer")):
            # Rezept-Zutaten und Artikel aus Angeboten verschwinden beim Abhaken ganz von der Liste
            recipe = self.recipe_by_id(item.get("recipe_id"))
            if recipe is not None:  # 🛍️ sonst wüsste danach niemand mehr, für welche Rezepte eingekauft wurde
                recipe["bought_at"] = _now_iso()
            self.items.remove(item)
            self._fire_bought(item, by)
            self._changed()
            return {**item, "checked": True, "checked_at": _now_iso(), "checked_by": by, "removed": True}
        if checked:
            item.update(checked=True, checked_at=_now_iso(), checked_by=by, out_at=None)
            item.pop("gone_at", None)  # ❌ doch noch bekommen = normal gekauft
            if item.get("store_id"):
                self._learn_store(item["name"], item["store_id"])  # 🏪 hier gekauft = gibt's hier
            elif item.get("not_in") and self.store_by_id(at_store):  # 🚫 bleibt „Egal wo“, der Kauf zählt trotzdem
                self._learn_store(item["name"], at_store, usual=False)
            self._fire_bought(item, by)
        elif undo:
            # ↩️ Rückgängig: nur den Haken weg – altes Datum und Eintrager bleiben
            item.update(checked=False, checked_at=None, checked_by=None)
            self._changed()
            return item
        else:
            # Wieder drauf: neues Datum, und wer ihn reinnimmt, steht dahinter
            item.pop("gone_at", None)
            item.update(
                checked=False,
                checked_at=None,
                checked_by=None,
                added_at=_now_iso(),
                added_by=by,
                added_by_id=by_id,
            )
            self._remember(item)
            self._fire_added(item, True)
        self._changed()
        return item

    @callback
    def check_partial(self, item_id: str, got: Any, by: str | None = None, by_id: str | None = None,
                      at_store: str | None = None) -> dict[str, Any]:
        """🧺 Teilweise gekauft: „2 von 3 bekommen“.

        Das Gekaufte zählt wie abgehakt (Verlauf, Jahresrückblick, Ereignis einkaufsliste_item_bought mit der
        gekauften Menge), der Rest bleibt offen auf der Liste – mit gleicher Einheit („3 Pck.“ -> „1 Pck.“).
        Alles bekommen? Dann ist es ganz normales Abhaken.
        """
        item = self.get_item(item_id)
        if item["checked"]:
            raise ValueError("Der Artikel ist schon abgehakt.")
        total = amount_of(item.get("quantity"))
        if total is None:
            raise ValueError("Bei dieser Menge kann ich nicht rechnen – bitte einfach abhaken.")
        try:
            value = float(str(got).replace(",", "."))
        except (TypeError, ValueError) as err:
            raise ValueError("Wie viele hast du bekommen? Bitte eine Zahl.") from err
        if value <= 0:
            raise ValueError("Wie viele hast du bekommen? Bitte mehr als 0.")
        if value >= total:
            return self.set_checked(item_id, True, by, by_id, at_store)
        bought_qty, rest_qty = with_amount(item.get("quantity"), value), with_amount(item.get("quantity"), total - value)
        old = item.get("quantity")
        item["quantity"] = rest_qty
        self._log("partial", item, f"{bought_qty} von {old} bekommen · Rest {rest_qty}", who=by)
        self._learn_store(item["name"], item.get("store_id") or (at_store if self.store_by_id(at_store) else None))
        self._fire_bought({**item, "quantity": bought_qty}, by)
        self._changed()
        return {**item, "bought": bought_qty}

    @callback
    def move_item(
        self, item_id: str, store_id: str | None, by: str | None = None, by_id: str | None = None
    ) -> dict[str, Any]:
        """⇄ „War aus“: beim alten Geschäft abhaken, beim neuen offen auf die Liste.

        Beide Einträge bleiben erhalten (der alte unten bei „Erledigt“), damit man ihn
        beim nächsten Mal in jedem Geschäft wieder antippen kann.
        """
        item = self.get_item(item_id)
        item.pop("gone_at", None)  # ❌ woanders probieren = wieder ganz normal offen
        target = self._check_store(None if store_id == "~none" else store_id)
        if target == item["store_id"]:
            return item
        if target is None:  # 🤷 nach „Egal wo“: steht dann in jedem Geschäft – einfach umziehen
            source = (self.store_by_id(item["store_id"]) or {}).get("name", "?")
            twin = self._find_same(item["name"], item.get("note"), item.get("for_whom"), None, item.get("recipe_id"))
            if twin is not None and twin is not item:
                if not item["checked"] and twin["checked"]:
                    twin.update(checked=False, checked_at=None, checked_by=None, added_at=_now_iso(), added_by=by, added_by_id=by_id)
                if item.get("quantity"):
                    twin["quantity"] = item["quantity"]
                self.items.remove(item)
                self._relink(item["id"], twin["id"])
                new = twin
            else:
                item["store_id"] = None
                new = item
            self._log("move", new, f"{source} → Egal wo", who=by)
            self._changed()
            return new
        now = _now_iso()
        source_name = (self.store_by_id(item["store_id"]) or {}).get("name", "Egal wo")
        target_name = self.store_by_id(target)["name"]
        twin = self._find_same(
            item["name"], item.get("note"), item.get("for_whom"), target, item.get("recipe_id")
        )
        if item["store_id"] is None and not item["checked"]:
            # 🤷 aus „Egal wo“: einfach umziehen – kein abgehakter Rest bleibt zurück
            if twin is not None and not twin["checked"]:  # dort schon offen -> zusammenlegen
                if item.get("quantity"):
                    twin["quantity"] = item["quantity"]
                self.items.remove(item)
                self._relink(item["id"], twin["id"])
                new = twin
            else:
                if twin is not None:  # alter abgehakter Eintrag dort wird ersetzt
                    self.items.remove(twin)
                    self._relink(twin["id"], item["id"])
                item["store_id"] = target
                new = item
            self._remember(new)
            self._log("move", new, f"{source_name} → {target_name}", who=by)
            self._changed()
            return new
        # alter Laden: abhaken (Rezept-Zutaten verschwinden wie beim normalen Abhaken)
        if not item["checked"]:
            if item.get("recipe_id"):
                self.items.remove(item)
            else:
                item.update(checked=True, checked_at=now, checked_by=by)
        # neuer Laden: offen
        if twin is not None:
            if twin["checked"]:
                twin.update(
                    checked=False, checked_at=None, checked_by=None,
                    added_at=now, added_by=by, added_by_id=by_id,
                )
            if item.get("quantity"):
                twin["quantity"] = item["quantity"]
            new = twin
        else:
            new = {
                "id": _new_id(),
                "name": item["name"],
                "store_id": target,
                "category_id": item.get("category_id"),
                "quantity": item.get("quantity"),
                "note": item.get("note"),
                "for_whom": item.get("for_whom"),
                "recipe_id": item.get("recipe_id"),
                "checked": False,
                "added_by": by,
                "added_by_id": by_id,
                "added_at": now,
                "checked_by": None,
                "checked_at": None,
            }
            self.items.append(new)
        self._remember(new)
        self._log("move", new, f"{source_name} → {target_name}", who=by)
        self._changed()
        return new

    def _relink(self, old_id: str, new_id: str) -> None:
        """🔁 Verknüpfungen der To-do-Liste auf den verbleibenden Eintrag umbiegen."""
        for cfg in self.todo_syncs:
            links = cfg.get("links") or {}
            if any(v.get("item") == new_id for v in links.values()):
                continue  # schon verknüpft: der doppelte Eintrag drüben wird beim Abgleich gelöscht
            for v in links.values():
                if v.get("item") == old_id:
                    v["item"] = new_id

    @callback
    def remove_item(self, item_id: str) -> None:
        item = self.get_item(item_id)
        self.items.remove(item)
        self._log("remove", item)
        self._keep_note_in_catalog(item)
        key = product_key(item["name"], item.get("note"))
        if not self._name_in_use(key):
            # Artikel ganz gelöscht -> Foto kommt mit weg
            self.hass.async_create_task(self.async_remove_photo(key))
        self._changed()

    # ------------------------------------------------------------------ Fotos
    def _name_in_use(self, key: str) -> bool:
        """Wird dieses Produkt (Name + Notiz) noch irgendwo gebraucht?"""
        key = key.lower()
        return any(product_key(i["name"], i.get("note")) == key for i in self.items) or any(
            product_key(ri["name"], ri.get("note")) == key for r in self.recipes for ri in r["items"]
        )

    def _move_photo(self, old: str, new: str) -> None:
        old_key, new_key = old.lower(), new.lower()
        if old_key in self.photos and new_key not in self.photos and not self._name_in_use(old):
            self.photos[new_key] = self.photos.pop(old_key)

    def _photo_path(self, photo_id: str) -> Path:
        return self.photo_dir / f"{photo_id}.jpg"

    @staticmethod
    def _photo_ids(entry: dict[str, Any]) -> list[str]:
        return [entry["id"], *entry.get("more", [])]

    async def async_replace_db_photo(self, key: str, raw: bytes) -> str:
        """🔄 Datenbank-Foto durch das aktuelle ersetzen – eigene Fotos bleiben, nichts kommt doppelt dazu.

        Gibt zurück: "same" (schon aktuell), "replaced" (altes Datenbank-Foto ersetzt), "added" (neu dazu)
        oder "full" (schon MAX_PHOTOS eigene Fotos – kein Platz).
        """
        entry = self.photos.get(key)
        if entry is None:
            await self.async_set_photo(self.product_label(key), base64.b64encode(raw).decode(), db=True)
            return "added"
        ids = self._photo_ids(entry)
        new_md5 = hashlib.md5(raw).hexdigest()

        def _md5s() -> dict[str, str]:
            out: dict[str, str] = {}
            for pid in ids:
                try:
                    out[pid] = hashlib.md5(self._photo_path(pid).read_bytes()).hexdigest()
                except OSError:
                    pass
            return out

        sums = await self.hass.async_add_executor_job(_md5s)
        dbs = entry.setdefault("db", [])
        same_ids = [pid for pid in ids if sums.get(pid) == new_md5]
        if same_ids:  # genau dieses Foto ist schon da (= stammt aus der Datenbank)
            keep, dup = same_ids[0], same_ids[1:]
            if keep not in dbs:
                dbs.append(keep)
                self._changed()
            if dup:  # Doppelte (gleiche Datei mehrfach) räumen wir auf: nur eines bleibt
                ids = [i for i in ids if i not in dup]
                for pid in dup:
                    await self._async_delete_file(pid)
                entry.update(id=ids[0], more=ids[1:], db=[i for i in dbs if i not in dup])
                self._changed()
            return "same"
        old_db = [i for i in ids if i in dbs]
        if not old_db and len(ids) >= MAX_PHOTOS:
            return "full"
        if len(raw) > 3 * 1024 * 1024 or not (raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[8:12] == b"WEBP"):
            raise ValueError("Das Foto aus der Datenbank ist kein brauchbares Foto.")
        new_id = _new_id()

        def _write() -> None:
            self.photo_dir.mkdir(parents=True, exist_ok=True)
            self._photo_path(new_id).write_bytes(raw)

        await self.hass.async_add_executor_job(_write)
        if old_db:
            ids[ids.index(old_db[0])] = new_id  # an derselben Stelle (auch als Hauptfoto)
            drop = old_db
        else:
            ids.append(new_id)
            drop = []
        ids = [i for i in ids if i not in drop[1:]]
        for pid in drop:
            await self._async_delete_file(pid)
        entry.update(id=ids[0], more=ids[1:], db=[new_id], updated=_now_iso())
        self._changed()
        return "replaced" if old_db else "added"

    async def async_set_photo(self, name: str, data: str, add: bool = False, db: bool = False) -> dict[str, Any]:
        """Foto zu einem Produkt speichern (Base64, vom Handy schon verkleinert).

        add=True: zusätzliches Foto (z. B. Rückseite), sonst wird das Haupt-Foto ersetzt.
        """
        name = _clean(name)
        if not name:
            raise ValueError("Zu welchem Artikel gehört das Foto?")
        if "," in data[:100]:
            data = data.split(",", 1)[1]
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as err:
            raise ValueError("Das Foto konnte nicht gelesen werden.") from err
        if len(raw) > 3 * 1024 * 1024:
            raise ValueError("Das Foto ist zu groß (max. 3 MB).")
        if not (raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[8:12] == b"WEBP"):
            raise ValueError("Das ist kein Foto (JPG/PNG/WebP).")
        photo_id = _new_id()
        path = self._photo_path(photo_id)

        def _write() -> None:
            self.photo_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)

        await self.hass.async_add_executor_job(_write)
        key = name.lower()
        old = self.photos.get(key)
        if old and add:
            if len(self._photo_ids(old)) >= MAX_PHOTOS:
                await self._async_delete_file(photo_id)
                raise ValueError(f"Mehr als {MAX_PHOTOS} Fotos pro Produkt gehen nicht.")
            old.setdefault("more", []).append(photo_id)
            old["updated"] = _now_iso()
        else:
            self.photos[key] = {"id": photo_id, "updated": _now_iso(), "name": name, "more": old.get("more", []) if old else []}
            if old:
                kept = [pid for pid in old.get("db", []) if pid in self._photo_ids(self.photos[key])]
                if kept:
                    self.photos[key]["db"] = kept
                await self._async_delete_file(old["id"])
        if db:  # 🏷️ merken: dieses Foto stammt aus der Datenbank (wird bei „Alle Fotos neu holen“ ersetzt)
            self.photos[key].setdefault("db", []).append(photo_id)
        self._changed()
        entry = self.photos[key]
        return {"name": name, "updated": entry["updated"], "count": len(self._photo_ids(entry))}

    def barcodes_for(self, key: str) -> list[str]:
        """Alle Barcodes, die zu diesem Produkt (Name + Notiz) gehören."""
        return [c for c, bc in self.barcodes.items() if bc.get("name") and product_key(bc["name"], bc.get("note")) == key]

    def barcode_product_keys(self) -> list[str]:
        """Alle Produkte (Name + Notiz), die mindestens einen Barcode haben."""
        keys: list[str] = []
        for bc in self.barcodes.values():
            if bc.get("name"):
                k = product_key(bc["name"], bc.get("note"))
                if k not in keys:
                    keys.append(k)
        return keys

    async def async_photo_refresh_plan(self) -> dict[str, Any]:
        """🔄 Welche Produkte mit Barcode brauchen ein Foto? (keins da oder ein abgeschnittenes dabei)"""
        keys = self.barcode_product_keys()

        def _plan() -> list[str]:
            todo: list[str] = []
            for k in keys:
                entry = self.photos.get(k)
                if entry is None or any(not photo_file_complete(self._photo_path(pid)) for pid in self._photo_ids(entry)):
                    todo.append(k)
            return todo

        todo = await self.hass.async_add_executor_job(_plan)
        names = {k: self.product_label(k).replace("|", " · ") for k in keys}
        return {"keys": todo, "total": len(keys), "all": keys, "names": names}

    def product_label(self, key: str) -> str:
        """Name des Produkts in Originalschreibweise (Name|Notiz) – für ein neues Foto."""
        for code in self.barcodes_for(key):
            bc = self.barcodes[code]
            return bc["name"] + (f"|{bc['note']}" if bc.get("note") else "")
        return key

    async def async_drop_cut_photos(self, key: str) -> int:
        """Abgeschnittene (unvollständige) Fotos eines Produkts löschen. Gibt zurück, wie viele es waren."""
        entry = self.photos.get(key)
        if entry is None:
            return 0
        ids = self._photo_ids(entry)

        def _cut() -> list[str]:
            return [pid for pid in ids if not photo_file_complete(self._photo_path(pid))]

        cut = await self.hass.async_add_executor_job(_cut)
        if not cut:
            return 0
        keep = [pid for pid in ids if pid not in cut]
        if keep:
            entry["id"], entry["more"] = keep[0], keep[1:]
            entry["updated"] = _now_iso()
        else:
            self.photos.pop(key, None)
        for pid in cut:
            await self._async_delete_file(pid)
        self._changed()
        return len(cut)

    async def async_get_photo(self, name: str, index: int = 0) -> str:
        entry = self.photos.get((_clean(name) or "").lower())
        if entry is None:
            raise ValueError("Zu diesem Artikel gibt es kein Foto.")
        ids = self._photo_ids(entry)
        path = self._photo_path(ids[max(0, min(int(index or 0), len(ids) - 1))])

        def _read() -> bytes | None:
            return path.read_bytes() if path.exists() else None

        raw = await self.hass.async_add_executor_job(_read)
        if raw is None:
            raise ValueError("Das Foto ist nicht mehr da.")
        mime = "image/png" if raw[:4] == b"\x89PNG" else "image/webp" if raw[8:12] == b"WEBP" else "image/jpeg"
        return f"data:{mime};base64,{base64.b64encode(raw).decode()}"

    async def async_remove_photo(self, name: str, index: int | None = None) -> None:
        """Foto(s) löschen: index=None alle, sonst nur dieses eine."""
        key = (_clean(name) or "").lower()
        entry = self.photos.get(key)
        if entry is None:
            return
        ids = self._photo_ids(entry)
        if index is None or len(ids) <= 1:
            self.photos.pop(key, None)
            for pid in ids:
                await self._async_delete_file(pid)
        else:
            index = max(0, min(int(index), len(ids) - 1))
            gone = ids.pop(index)
            if entry.get("db"):
                entry["db"] = [pid for pid in entry["db"] if pid != gone]
                if not entry["db"]:
                    entry.pop("db")
            entry["id"], entry["more"] = ids[0], ids[1:]
            entry["updated"] = _now_iso()
            await self._async_delete_file(gone)
        self._changed()

    @callback
    def move_photo(self, name: str, index: int, to: int) -> None:
        """↔️ Foto in der Reihenfolge verschieben (to=0 = ⭐ Hauptfoto)."""
        entry = self.photos.get((_clean(name) or "").lower())
        if entry is None:
            raise ValueError("Zu diesem Artikel gibt es kein Foto.")
        ids = self._photo_ids(entry)
        if not 0 <= int(index) < len(ids):
            raise ValueError("Dieses Foto gibt es nicht (mehr).")
        to = max(0, min(int(to), len(ids) - 1))
        ids.insert(to, ids.pop(int(index)))
        entry["id"], entry["more"] = ids[0], ids[1:]
        entry["updated"] = _now_iso()
        self._changed()

    # ------------------------------------------------------------ ✅ Alles ok?
    async def async_stats(self) -> dict[str, Any]:
        """📊 Wie viel Platz braucht die Einkaufsliste? (Dateien auf der Platte + wie viel drinsteht)"""
        data_file = Path(self.hass.config.path(".storage", STORAGE_KEY))
        photo_dir = self.photo_dir

        def _sizes() -> tuple[int, int, int]:
            data = data_file.stat().st_size if data_file.exists() else 0
            files = list(photo_dir.glob("*.jpg")) if photo_dir.exists() else []
            return data, sum(f.stat().st_size for f in files), len(files)

        data_bytes, photo_bytes, photo_files = await self.hass.async_add_executor_job(_sizes)
        return {
            "data_bytes": data_bytes,
            "photo_bytes": photo_bytes,
            "photo_files": photo_files,
            "items": len(self.items),
            "open": sum(1 for i in self.items if not i["checked"]),
            "products": len(self.history),
            "recipes": len(self.recipes),
            "barcodes": len(self.barcodes),
            "log": len(self.log),
            "log_days": self.log_days,
        }

    async def async_check(self, fix: bool = False, fixes: dict[str, str] | None = None) -> dict[str, Any]:
        """✅ Alles ok? – sucht kaputte oder unvollständige Einträge.

        Jeder Fund ist ein eigener Eintrag mit: was genau los ist (text), wie repariert wird (how)
        und – wo man wählen kann – Auswahl (options) samt Vorschlag (default).
        fixes = {Fund-ID: gewählter Wert}: nur diese werden repariert (Wert "" = so wie vorgeschlagen,
        bei Auswahl-Funden „leer lassen“). fix=True repariert alles mit Vorschlag.
        """
        found: list[dict[str, Any]] = []
        actions: dict[str, Any] = {}
        stores = {s["id"] for s in self.stores}
        cats = {c["id"] for c in self.categories}
        recipes = {r["id"]: r for r in self.recipes}
        groups = {g["id"] for g in self.recipe_groups}
        recipe_keys = {recipe_photo_key(rid): r["name"] for rid, r in recipes.items()}
        store_opts = [{"value": s["id"], "label": s["name"]} for s in self.stores]
        cat_opts = [{"value": c["id"], "label": c["name"]} for c in self.categories]
        group_opts = [{"value": g["id"], "label": g["name"]} for g in self.recipe_groups]
        DEL = "__delete__"  # 🗑️ gibt's gar nicht? -> Produkt ganz löschen

        def del_opt(key: str) -> dict[str, str]:
            where = self.recipes_with(key)
            return {"value": DEL, "label": "🗑️ Produkt ganz löschen" + (f" (bleibt in Rezept: {', '.join(where)})" if where else "")}

        def add(pid: str, text: str, how: str, action: Any, options: list | None = None,
                default: str | None = None, empty: str | None = None, edit: dict[str, str] | None = None) -> None:
            entry: dict[str, Any] = {"id": pid, "text": text, "how": how}
            if edit:  # ✏️ „Selbst ändern“: wohin die Karte springen soll
                entry["edit"] = edit
            if options is not None:
                entry.update(options=options, default=default or "", empty=empty)
            found.append(entry)
            actions[pid] = (action, entry)

        def _files() -> set[str]:
            return {f.stem for f in self.photo_dir.glob("*.jpg")} if self.photo_dir.exists() else set()

        files = await self.hass.async_add_executor_job(_files)

        def _cut_files() -> set[str]:
            return {f.stem for f in self.photo_dir.glob("*.jpg") if not photo_file_complete(f)} if self.photo_dir.exists() else set()

        cut_ids = await self.hass.async_add_executor_job(_cut_files)
        used: set[str] = set()
        for key, entry in list(self.photos.items()):
            ids = self._photo_ids(entry)
            used |= set(ids)
            if key.startswith("bon#"):  # 🧾📷 Bon-Foto: gehört zu einem Eintrag im Einkaufs-Protokoll
                if key[4:] not in {str(e["id"]).lower() for e in self.purchases}:
                    add(f"photo_bon:{key}", f"📷 {len(ids)} Bon-Foto(s) gehören zu einem Einkauf, den es nicht mehr gibt",
                        "Fotos löschen", lambda _v, key=key: self.async_remove_photo(key))
                continue
            base, _sep, step_part = key.partition("#s") if key.startswith("rezept#") and "#s" in key else (key, "", "")
            label = recipe_keys.get(base) or (entry.get("name") or key).replace("|", " · ")
            if step_part.isdigit() and base in recipe_keys:
                label = f"{label} – Schritt {int(step_part) + 1}"
            if key.startswith("rezept#") and base not in recipe_keys:
                add(f"photo_recipe:{key}", f"📷 {len(ids)} Foto(s) gehören zu einem Rezept, das es nicht mehr gibt",
                    "Fotos löschen", lambda _v, key=key: self.async_remove_photo(key))
                continue
            if step_part.isdigit():
                recipe = recipes.get(base.split("#", 1)[1])
                if recipe is not None and int(step_part) >= recipe_step_count(recipe):
                    add(f"photo_step:{key}", f"📷 {label}: den Schritt gibt es nicht mehr (Zubereitung wurde kürzer)",
                        "Foto löschen", lambda _v, key=key: self.async_remove_photo(key))
                    continue
            cut = [pid for pid in ids if pid in files and pid in cut_ids]
            if cut and not key.startswith(("rezept#", "bon#")):
                async def refetch(_v, key=key):
                    await self.async_drop_cut_photos(key)
                    from .barcode import async_auto_photo  # noqa: PLC0415 – erst hier, damit nichts im Kreis importiert wird
                    for code in self.barcodes_for(key):
                        if await async_auto_photo(self.hass, self, code, self.product_label(key)):
                            break
                has_bc = bool(self.barcodes_for(key))

                async def cut_fix(v, key=key, refetch=refetch):
                    if v == "drop":
                        await self.async_drop_cut_photos(key)
                    else:
                        await refetch(v)
                cut_opts = ([{"value": "refetch", "label": "🔄 Löschen und neu aus der Datenbank holen"}] if has_bc else []) \
                    + [{"value": "drop", "label": "🗑️ Nur die abgeschnittenen löschen"}]
                add(f"photo_cut:{key}", f"📷 „{label}“: {len(cut)} von {len(ids)} Foto(s) sind abgeschnitten (nur halb geladen)",
                    "Abgeschnittene Fotos löschen" + (" und neu aus der Datenbank holen" if has_bc else ""), cut_fix,
                    cut_opts, cut_opts[0]["value"], edit={"kind": "product", "id": key})
            missing = [pid for pid in ids if pid not in files]
            if missing:
                def drop(_v, key=key, entry=entry, ids=ids):
                    keep = [pid for pid in ids if pid in files]
                    if keep:
                        entry["id"], entry["more"] = keep[0], keep[1:]
                    else:
                        self.photos.pop(key, None)
                keep_n = len(ids) - len(missing)
                add(f"photo_missing:{key}",
                    f"📷 „{label}“: {len(missing)} von {len(ids)} Foto(s) fehlen auf der Festplatte",
                    f"Fehlende Fotos austragen{f' ({keep_n} vorhandene bleiben)' if keep_n else ' (Produkt hat dann kein Foto mehr)'}", drop,
                    edit=None if key.startswith(("rezept#", "bon#")) else {"kind": "product", "id": key})
        # 👯 Zwei Produkte mit genau demselben Foto (oder ein Foto doppelt beim selben Produkt)
        prod_photos = [(k, pid) for k, e in self.photos.items() if not k.startswith(("rezept#", "bon#"))
                       for pid in self._photo_ids(e) if pid in files and pid not in cut_ids]

        def _hash_files() -> dict[str, str]:
            out: dict[str, str] = {}
            for _k, pid in prod_photos:
                try:
                    out[pid] = hashlib.md5(self._photo_path(pid).read_bytes()).hexdigest()  # noqa: S324 – nur zum Vergleichen
                except OSError:
                    continue
            return out

        digest = await self.hass.async_add_executor_job(_hash_files)
        first_of: dict[str, tuple[str, str]] = {}
        for k, pid in sorted(prod_photos, key=lambda x: (x[0], self._photo_ids(self.photos[x[0]]).index(x[1]))):
            h = digest.get(pid)
            if not h:
                continue
            if h not in first_of:
                first_of[h] = (k, pid)
                continue
            k0, _pid0 = first_of[h]
            e = self.photos[k]
            lab = (e.get("name") or k).replace("|", " · ")
            lab0 = (self.photos[k0].get("name") or k0).replace("|", " · ")
            if k == k0:
                text, how = f"📷 „{lab}“: ein Foto ist doppelt vorhanden", "Das doppelte Foto löschen"
            else:
                text, how = (f"📷 „{lab}“ hat genau dasselbe Foto wie „{lab0}“",
                             f"Foto bei „{lab}“ löschen (bei „{lab0}“ bleibt es)")
            if k == k0:
                add(f"photo_dup:{k}:{pid}", text, how, lambda _v, k=k, pid=pid: self._drop_photo_by_id(k, pid),
                    edit={"kind": "product", "id": k})
            else:
                dup_opts = [{"value": "this", "label": f"🗑️ Bei „{lab}“ löschen"}, {"value": "other", "label": f"🗑️ Bei „{lab0}“ löschen"}]
                add(f"photo_dup:{k}:{pid}", text, how,
                    lambda v, k=k, pid=pid, k0=k0, pid0=_pid0: self._drop_photo_by_id(k0, pid0) if v == "other" else self._drop_photo_by_id(k, pid),
                    dup_opts, "this", edit={"kind": "product", "id": k})
        orphans = files - used
        if orphans:
            async def wipe(_v, orphans=sorted(orphans)):
                for pid in orphans:
                    await self._async_delete_file(pid)
            add("photo_orphans", f"🗂️ {len(orphans)} Foto-Datei(en) auf der Festplatte gehören zu keinem Produkt mehr",
                "Dateien löschen (Platz sparen)", wipe)

        for code, bc in list(self.barcodes.items()):
            if not bc.get("name"):
                add(f"bc_noname:{code}", f"▥ Barcode {code} hat keinen Produktnamen", "Barcode löschen",
                    lambda _v, code=code: self.barcodes.pop(code, None))

        # ▥ Derselbe Barcode zweimal (nur mit anderen Nullen geschrieben) – bei einem Produkt oder bei zwei verschiedenen
        by_norm: dict[str, list[str]] = {}
        for code, bc in self.barcodes.items():
            if bc.get("name"):
                by_norm.setdefault(self._bc_norm(code), []).append(code)
        for norm, codes in by_norm.items():
            if len(codes) < 2:
                continue
            codes = sorted(codes, key=lambda c: (-len(c), c))  # der längste (meist EAN-13) bleibt
            first = codes[0]
            for other in codes[1:]:
                a, b = self.barcodes[first], self.barcodes[other]
                la = (a["name"] + (f" · {a['note']}" if a.get("note") else ""))
                lb = (b["name"] + (f" · {b['note']}" if b.get("note") else ""))
                if product_key(a["name"], a.get("note")) == product_key(b["name"], b.get("note")):
                    add(f"bc_dup:{other}", f"▥ „{la}“ hat denselben Barcode zweimal: {first} und {other} (nur Nullen anders)",
                        f"{other} löschen, {first} bleibt", lambda _v, other=other: self.barcodes.pop(other, None),
                        edit={"kind": "product", "id": product_key(a["name"], a.get("note"))})
                else:
                    opts = [{"value": "this", "label": f"🗑️ Barcode {other} bei „{lb}“ löschen"},
                            {"value": "other", "label": f"🗑️ Barcode {first} bei „{la}“ löschen"}]
                    add(f"bc_dup:{other}", f"▥ Barcode {first} („{la}“) und {other} („{lb}“) sind dieselbe Packung – aber bei zwei Produkten",
                        "Beim falschen Produkt löschen", lambda v, other=other, first=first: self.barcodes.pop(first if v == "other" else other, None),
                        opts, "this", edit={"kind": "product", "id": product_key(b["name"], b.get("note"))})

        def ref(pid: str, thing: dict[str, Any], label: str, fields: tuple[str, ...] = ("store_id", "category_id"),
                edit: dict[str, str] | None = None) -> None:
            for field in fields:
                if not thing.get(field):
                    continue
                if field == "store_id" and thing[field] not in stores:
                    add(f"ref:{pid}:store", f"🔗 {label}: das Geschäft gibt es nicht mehr",
                        "Anderes Geschäft wählen", lambda v, t=thing: t.__setitem__("store_id", v or None),
                        store_opts, None, "🤷 Egal wo / wie zuletzt", edit)
                if field == "category_id" and thing[field] not in cats:
                    guess = self.guess_category(thing.get("name") or "")
                    add(f"ref:{pid}:cat", f"🔗 {label}: die Kategorie gibt es nicht mehr",
                        "Andere Kategorie wählen", lambda v, t=thing: t.__setitem__("category_id", v or None),
                        cat_opts, guess, "📦 Ohne Kategorie", edit)

        for code, bc in self.barcodes.items():
            if bc.get("name"):
                ref(f"bc:{code}", bc, f"Barcode „{bc['name']}“", edit={"kind": "product", "id": product_key(bc["name"], bc.get("note"))})
        for recipe in self.recipes:
            for n, ri in enumerate(recipe["items"]):
                ref(f"ri:{recipe['id']}:{n}", ri, f"Zutat „{ri['name']}“ in „{recipe['name']}“", edit={"kind": "recipe", "id": recipe["id"]})
            if recipe.get("group") and recipe["group"] not in groups:
                add(f"rgroup:{recipe['id']}", f"🏷️ Rezept „{recipe['name']}“: die Rezept-Gruppe gibt es nicht mehr",
                    "Andere Gruppe wählen", lambda v, r=recipe: r.__setitem__("group", v or None),
                    group_opts, None, "Ohne Gruppe", {"kind": "recipe", "id": recipe["id"]})
        for hkey, hist in self.history.items():
            ref(f"hist:{hkey}", hist, f"Gedächtnis „{hist.get('name', '?')}“")
        for item in self.items:
            label = item["name"] + (f" · {item['note']}" if item.get("note") else "")
            ref(f"item:{item['id']}", item, f"Artikel „{label}“", ("category_id",), {"kind": "item", "id": item["id"]})
            if item.get("recipe_id") and item["recipe_id"] not in recipes:
                add(f"item_recipe:{item['id']}", f"🍽️ Artikel „{label}“ gehört zu einem Rezept, das es nicht mehr gibt",
                    "Rezept-Hinweis entfernen (der Artikel bleibt auf der Liste)",
                    lambda _v, i=item: i.__setitem__("recipe_id", None), edit={"kind": "item", "id": item["id"]})
            # 🛒 kein (gültiges) Geschäft – Vorschlag: so wie zuletzt gekauft
            # „Egal wo“ (kein Geschäft) ist erlaubt – nur melden, wenn das eingetragene Geschäft fehlt
            if item.get("store_id") and item["store_id"] not in stores:
                last = (self.history_for(item["name"]) or {}).get("store_id")
                state = "offen" if not item["checked"] else "erledigt"
                pkey = product_key(item["name"], item.get("note"))

                def set_store(v, i=item, pkey=pkey):
                    if v == DEL:
                        return self.async_delete_product(pkey)
                    i["store_id"] = v or None
                    return None
                add(f"nostore:{item['id']}",
                    f"🛒 „{label}“ ({state}) hat kein Geschäft" + (" – das alte gibt es nicht mehr" if item.get("store_id") else " („Egal wo“)"),
                    "Geschäft setzen" + (" (Vorschlag: wie zuletzt)" if last in stores else "") + " – oder ganz löschen, falls es das nicht gibt",
                    set_store, store_opts + ([] if item.get("recipe_id") else [del_opt(pkey)]),
                    last if last in stores else None, "🤷 Egal wo lassen", {"kind": "item", "id": item["id"]})
        # 📦 Produkte im Katalog ohne Kategorie – Vorschlag aus dem Wörterbuch
        for prod in self.products():
            if prod["category_id"] and prod["category_id"] in cats:
                continue
            label = prod["name"] + (f" · {prod['note']}" if prod["note"] else "")
            guess = self.guess_category(prod["name"])

            def set_cat(v, key=prod["key"]):
                if v == DEL:
                    return self.async_delete_product(key)
                return v and self.update_product(key, category_id=v)
            add(f"nocat:{prod['key']}", f"📦 „{label}“ hat keine Kategorie",
                "Kategorie setzen" + (" (Vorschlag aus dem Wörterbuch)" if guess else " – bitte selbst wählen") + " – oder ganz löschen, falls es das nicht gibt",
                set_cat, cat_opts + [del_opt(prod["key"])], guess, "📦 Ohne Kategorie lassen", {"kind": "product", "id": prod["key"]})

        # 🔧 Reparieren: nur was ausgewählt ist (bzw. bei fix=True alles mit Vorschlag)
        todo: dict[str, str] = dict(fixes or {})
        if fix and not fixes:
            todo = {pid: e.get("default") or "" for pid, (_a, e) in actions.items() if "options" not in e or e.get("default")}
        fixed = 0
        try:
            for pid, value in todo.items():
                if pid not in actions:
                    continue
                action, _entry = actions[pid]
                try:
                    result = action(value or "")
                    if hasattr(result, "__await__"):
                        await result
                except ValueError:  # hat sich durch eine andere Reparatur schon erledigt (z. B. Produkt weg)
                    continue
                except Exception:  # noqa: BLE001 – eine kaputte Reparatur darf die anderen nicht stoppen
                    _LOGGER.exception("Reparatur %s fehlgeschlagen", pid)
                    continue
                fixed += 1
        finally:
            if todo:
                self._changed()
        problems = [e["text"] for e in found]
        return {"items": found, "problems": problems, "count": len(found), "fixed": fixed}

    async def _drop_photo_by_id(self, key: str, pid: str) -> None:
        """Ein bestimmtes Foto eines Produkts löschen (nach Datei-ID, nicht nach Platz – der kann sich verschieben)."""
        entry = self.photos.get(key)
        if entry is None or pid not in self._photo_ids(entry):
            return
        await self.async_remove_photo(key, self._photo_ids(entry).index(pid))

    async def _async_delete_file(self, photo_id: str) -> None:
        path = self._photo_path(photo_id)
        await self.hass.async_add_executor_job(lambda: path.unlink(missing_ok=True))

    # ------------------------------------------------------------------ Barcodes
    @callback
    def learn_barcode(
        self,
        code: str,
        name: str,
        store_id: str | None,
        category_id: str | None,
        note: str | None = None,
        for_whom: str | None = None,
    ) -> None:
        """Merkt sich, welcher Artikel (Name + Notiz) zu einem Barcode gehört."""
        del for_whom  # die Packung weiß nicht, für wen sie ist
        self.barcodes[code] = {
            "name": name,
            "note": _note(note),
            "store_id": store_id,
            "category_id": category_id,
            "updated": _now_iso(),
        }

    @callback
    def assign_barcode(self, item_id: str, code: str) -> dict[str, Any]:
        """Einem Artikel, der schon auf der Liste steht, einen Barcode zuordnen."""
        item = self.get_item(item_id)
        code = "".join(ch for ch in str(code or "") if ch.isdigit())
        if not code:
            raise ValueError("Das ist kein gültiger Barcode.")
        self.learn_barcode(
            code, item["name"], item["store_id"], item["category_id"], item.get("note"), item.get("for_whom")
        )
        self._changed()
        return {"code": code, "name": item["name"], "note": item.get("note")}

    @callback
    def add_product_barcode(self, key: str, code: str) -> dict[str, Any]:
        """📦 Einem Katalog-Produkt nachträglich einen Barcode zuordnen (getippt oder gescannt)."""
        key = (key or "").lower()
        prod = next((p for p in self.products() if p["key"] == key), None)
        if prod is None:
            raise ValueError("Dieses Produkt gibt es nicht (mehr).")
        code = "".join(ch for ch in str(code or "") if ch.isdigit())
        if len(code) < 6:
            raise ValueError("Das ist kein gültiger Barcode (mindestens 6 Ziffern).")
        known = self.barcodes.get(code)
        if known and known.get("name") and product_key(known["name"], known.get("note")) != key:
            raise ValueError(f"Dieser Barcode gehört schon zu „{known['name']}“.")
        twin = self._barcode_twin(code)
        if twin and product_key(twin[1]["name"], twin[1].get("note")) != key:
            raise ValueError(f"Diesen Barcode gibt es schon, nur mit anderen Nullen geschrieben ({twin[0]}): er gehört zu „{twin[1]['name']}“.")
        self.learn_barcode(code, prod["name"], prod.get("store_id"), prod.get("category_id"), prod.get("note"))
        self._changed()
        return {"code": code, "name": prod["name"], "note": prod.get("note"), "key": key}

    # ------------------------------------------------------------------ Gesehen
    @callback
    def mark_seen(self, user_id: str, store: str) -> None:
        """Merkt sich, wann jemand ein Geschäft (oder „all“) zuletzt angeschaut hat."""
        now = _now_iso()
        mine = self.seen.setdefault(user_id, {})
        if store in ("all", "init"):
            # „all“ = ✨ überall angeschaut; „init“ (erster Besuch) = zusätzlich alle 🔴 Blasen weg
            for key in [s["id"] for s in self.stores] + ["none", "all"]:
                mine[key] = now
                if store == "init":
                    mine["b:" + key] = now
        else:
            mine[str(store)[:80]] = now
        # ✨ „n:<Artikel>“ = dieser Artikel wurde als gesehen angetippt – nach 2 Tagen ist das nicht mehr nötig
        limit = (dt_util.utcnow() - timedelta(days=2)).isoformat()
        for key in [k for k, v in mine.items() if k.startswith("n:") and str(v) < limit]:
            del mine[key]
        self._changed()

    # ------------------------------------------------------------------ 🩺 Gesundheit (für den Sensor)
    def load_info(self) -> dict[str, Any]:
        """📊 Last-Zahlen für ⚙️ → Alles ok?: Änderungen, gesendete Pakete, Größe eines Pakets."""
        mins = max((_monotonic() - self.stat_start) / 60, 1 / 60)
        try:
            kb = len(json.dumps(self.as_dict(), default=str)) // 1024
        except (TypeError, ValueError):
            kb = None
        return {
            "changes": self.stat_changes,
            "per_minute": round(self.stat_changes / mins, 2),
            "pushes": self.stat_pushes,
            "minutes": round(mins),
            "packet_kb": kb,
            "items": len(self.items),
            "products": len(self.products()),
        }

    async def async_health(self) -> dict[str, Any]:
        """Prüft wie „Alles ok?“ (ohne etwas zu reparieren) und merkt sich das Ergebnis: ok / hinweis / problem."""
        try:
            res = await self.async_check(fix=False)
            n = len(res.get("items") or [])
        except Exception:  # noqa: BLE001 – der Sensor soll nie die Integration stören
            n = -1
        recent = self._errors_since(timedelta(hours=24))
        if n < 0:
            level = "unbekannt"
        elif n > 5:
            level = "problem"
        elif n > 0 or recent:
            level = "hinweis"
        else:
            level = "ok"
        self.health_cache = {"level": level, "probleme": max(n, 0), "fehler_24h": recent, "geprueft": _now_iso()}
        return self.health_cache

    # ------------------------------------------------------------------ Aufräumen
    @callback
    def cleanup(
        self,
        reference: datetime | None = None,
        force: bool = False,
        min_age_days: int | None = None,
        scheduled: bool = False,
    ) -> list[dict[str, Any]]:
        """Hakt alte Einträge automatisch ab – gelöscht wird nichts.

        Rezept-Zutaten werden dabei ganz entfernt (wie beim normalen Abhaken).
        Ein offener Artikel wird abgehakt, wenn er am Aufräum-Tag mindestens
        `min_age_days` Tage auf der Liste steht. Beispiel: Dienstag eingetragen,
        Aufräumen sonntags -> der erste Sonntag (5 Tage) lässt ihn offen,
        der zweite Sonntag (12 Tage) hakt ihn ab.
        """
        ref_date = dt_util.as_local(reference or dt_util.now()).date()
        min_age = self.min_age_days if min_age_days is None else int(min_age_days)
        done: list[dict[str, Any]] = []
        now = _now_iso()
        keep: list[dict[str, Any]] = []
        skip = set() if force else set(self.cleanup_skip_stores)  # 🏬 ausgenommene Geschäfte bleiben (außer bei „Alles abhaken“)
        pins = self.pin_on and not force  # 📌 angepinnte Artikel bleiben (außer bei „Alles abhaken“ oder wenn Anpinnen aus ist)
        for item in self.items:
            keep.append(item)
            if item["checked"] or (skip and item.get("store_id") in skip) or (pins and item.get("pinned")):
                continue
            # „war aus“ startet die Frist neu: gezählt wird ab dem späteren Datum
            added = max(filter(None, (_local_date(item.get("added_at")), _local_date(item.get("out_at")))), default=ref_date)
            if force or (ref_date - added).days >= min_age:
                item.update(checked=True, checked_at=now, checked_by=None, out_at=None)
                with self._via("cleanup"):
                    self._log("check", item, who="")
                done.append(item)
                if item.get("recipe_id"):
                    keep.pop()  # Rezept-Zutaten verschwinden statt abgehakt zu bleiben
        self.items = keep
        if scheduled:
            self.last_cleanup = now
        if done or scheduled:
            self._changed()
        self.hass.bus.async_fire(
            EVENT_CLEANUP,
            {
                "checked": len(done),
                "names": [i["name"] for i in done],
                "still_open": sum(1 for i in self.items if not i["checked"]),
                "force": force,
                "scheduled": scheduled,
            },
        )
        _LOGGER.debug("Einkaufsliste aufgeräumt: %s Artikel abgehakt", len(done))
        return done

    # ------------------------------------------------------------------ ⏲️ Kochtimer
    TIMER_MAX = 12  # so viele Timer gleichzeitig
    TIMER_KEEP = timedelta(hours=1)  # abgelaufene bleiben so lange sichtbar (bis jemand ✕ tippt)

    def _timer_by_id(self, timer_id: str) -> dict[str, Any] | None:
        return next((t for t in self.timers if t["id"] == timer_id), None)

    def start_timer(
        self, seconds: Any, label: str | None = None, recipe_id: str | None = None,
        step: int | None = None, by: str | None = None, by_id: str | None = None,
    ) -> dict[str, Any]:
        """⏲️ Kochtimer starten: läuft hier in Home Assistant weiter, auch wenn die Karte zu ist."""
        try:
            sec = int(seconds)
        except (TypeError, ValueError):
            raise ValueError("Die Zeit ist keine Zahl.") from None
        if not 1 <= sec <= 24 * 3600:
            raise ValueError("Ein Timer geht von 1 Sekunde bis 24 Stunden.")
        self._prune_timers()
        if len(self.timers) >= self.TIMER_MAX:
            raise ValueError(f"Es laufen schon {self.TIMER_MAX} Timer – bitte erst einen löschen.")
        recipe = self.recipe_by_id(recipe_id) if recipe_id else None
        timer = {
            "id": uuid.uuid4().hex[:8],
            "label": (_clean(label) or (recipe["name"] if recipe else "Timer"))[:60],
            "recipe_id": recipe["id"] if recipe else None,
            "step": int(step) if isinstance(step, int) and not isinstance(step, bool) and step >= 1 else None,
            "seconds": sec,
            "end": (dt_util.utcnow() + timedelta(seconds=sec)).isoformat(),
            "by": by,
            "by_id": by_id,  # 🔔 nur dieses Konto bekommt Piepen/Meldung (leer = alle)
            "done": False,
        }
        self.timers.append(timer)
        self._schedule_timer(timer)
        self._changed()
        return timer

    @callback
    def cancel_timer(self, timer_id: str) -> None:
        """⏲️ Timer löschen (laufend oder schon abgelaufen)."""
        timer = self._timer_by_id(timer_id)
        if timer is None:
            return
        self.timers.remove(timer)
        unsub = self._unsub_timers.pop(timer_id, None)
        if unsub:
            unsub()
        self._changed()

    # ------------------------------------------------------------------ 👨‍🍳 Kochmodus-Anzeige
    COOK_KEEP = timedelta(hours=6)  # so lange ohne Umblättern bleibt die Anzeige stehen (danach: aus)
    COOK_LAST = timedelta(minutes=30)  # 💤 auf dem letzten Schritt: nach 30 Min ohne laufenden Timer von selbst aus

    @callback
    def set_cooking(self, data: dict[str, Any], by: str | None = None) -> dict[str, Any]:
        """👨‍🍳 Die Karte meldet beim Umblättern Rezept und Schritt – für sensor.einkaufsliste_kochmodus (z. B. Fire TV in der Küche).
        Nur im Speicher: es wird nichts gespeichert und kein Paket an die Karten geschickt (spart Last)."""
        def txt(v: Any, n: int) -> str:
            return (_clean(v) or "")[:n] if isinstance(v, str) else ""

        def lst(v: Any, n: int, m: int) -> list[str]:
            return [t for t in (txt(x, m) for x in (v if isinstance(v, list) else [])[:n]) if t]

        name = txt(data.get("name"), 120)
        if not name:
            raise ValueError("Ohne Rezeptname gibt es nichts anzuzeigen.")
        total = max(1, min(int(data.get("total") or 1), 999))
        now = dt_util.utcnow().isoformat()
        old = self.cooking or {}
        sid = txt(data.get("sid"), 40)
        same = old.get("sid") == sid and old.get("recipe_id") == data.get("recipe_id")
        self.cooking = {
            "sid": sid,
            "recipe_id": txt(data.get("recipe_id"), 40) or None,
            "name": name,
            "step": max(1, min(int(data.get("step") or 1), total)),
            "total": total,
            "text": txt(data.get("text"), 2000),
            "next": txt(data.get("next"), 2000),
            "persons": int(data["persons"]) if isinstance(data.get("persons"), int) and not isinstance(data.get("persons"), bool) else None,
            "unit": txt(data.get("unit"), 30),
            "items": lst(data.get("items"), 80, 200),
            "done": sorted({int(n) for n in (data.get("done") if isinstance(data.get("done"), list) else []) if isinstance(n, int) and 0 <= n < 80}),  # ✔️ schon drin (durchgestrichen)
            "heat": lst(data.get("heat"), 10, 200),
            "note": txt(data.get("note"), 500),
            "photo": bool(data.get("photo")),
            "photo_key": txt(data.get("photo_key"), 120).lower() or None,  # 📷 Foto zum Schritt (Name wie bei einkaufsliste/photo/get)
            "by": by,
            "since": old.get("since") if same and old.get("since") else now,
            "updated": now,
        }
        if self._unsub_cooking:
            self._unsub_cooking()
        keep = self.COOK_LAST if self.cooking["step"] >= total else self.COOK_KEEP  # 💤 letzter Schritt = kürzer
        self._unsub_cooking = async_call_later(self.hass, keep.total_seconds(), self._cooking_expired)
        async_dispatcher_send(self.hass, SIGNAL_COOKING)
        return self.cooking

    @callback
    def clear_cooking(self, sid: str | None = None) -> None:
        """👨‍🍳 Kochmodus zu: Anzeige aus. Mit sid nur, wenn noch dieses Koch-Fenster gemeldet ist (sonst kocht gerade jemand anderes)."""
        if self.cooking is None or (sid and self.cooking.get("sid") and self.cooking["sid"] != sid):
            return
        self.cooking = None
        if self._unsub_cooking:
            self._unsub_cooking()
            self._unsub_cooking = None
        async_dispatcher_send(self.hass, SIGNAL_COOKING)

    @callback
    def _cooking_expired(self, _now: Any = None) -> None:
        self._unsub_cooking = None
        # ⏲️ Läuft noch ein Timer? Dann bleibt die Anzeige an – bis 30 Min nach dem letzten Timer-Ende
        ends = [e for e in (dt_util.parse_datetime(t.get("end") or "") for t in self.timers if not t.get("done")) if e]
        if self.cooking is not None and ends:
            wait = (max(ends) - dt_util.utcnow() + self.COOK_LAST).total_seconds()
            self._unsub_cooking = async_call_later(self.hass, max(60.0, wait), self._cooking_expired)
            return
        self.clear_cooking()

    def _prune_timers(self) -> None:
        now = dt_util.utcnow()
        for t in list(self.timers):
            end = dt_util.parse_datetime(t["end"])
            if t.get("done") and (end is None or now - end > self.TIMER_KEEP):
                self.timers.remove(t)
                self._unsub_timers.pop(t["id"], None)

    @callback
    def _schedule_timer(self, timer: dict[str, Any]) -> None:
        end = dt_util.parse_datetime(timer["end"])
        if end is None or timer.get("done"):
            return
        old = self._unsub_timers.pop(timer["id"], None)
        if old:
            old()
        tid = timer["id"]

        @callback
        def _fire(_now: datetime) -> None:  # @callback: läuft im Event-Loop (ein Lambda liefe in einem Thread)
            self._timer_due(tid)

        self._unsub_timers[tid] = async_track_point_in_utc_time(self.hass, _fire, end)

    @callback
    def _schedule_prune(self, timer: dict[str, Any]) -> None:
        """⏲️ Ein abgelaufener Timer bleibt TIMER_KEEP stehen und verschwindet dann von selbst (Sensor wird leer)."""
        end = dt_util.parse_datetime(timer["end"])
        if end is None:
            return
        tid = timer["id"]
        old = self._unsub_timers.pop(tid, None)
        if old:
            old()

        @callback
        def _fire(_now: datetime) -> None:
            self._unsub_timers.pop(tid, None)
            self._prune_timers()
            self._changed()

        self._unsub_timers[tid] = async_track_point_in_utc_time(self.hass, _fire, end + self.TIMER_KEEP + timedelta(seconds=1))

    @callback
    def _timer_due(self, timer_id: str, quiet: bool = False) -> None:
        """⏲️ Zeit um: als fertig merken und das Ereignis feuern (für Automationen, z. B. Alexa-Ansage)."""
        self._unsub_timers.pop(timer_id, None)
        timer = self._timer_by_id(timer_id)
        if timer is None or timer.get("done"):
            return
        timer["done"] = True
        self._schedule_prune(timer)
        if not quiet:
            recipe = self.recipe_by_id(timer.get("recipe_id"))
            self.hass.bus.async_fire(
                EVENT_TIMER,
                {
                    "timer_id": timer["id"],
                    "label": timer["label"],
                    "recipe": recipe["name"] if recipe else None,
                    "step": timer.get("step"),
                    "seconds": timer["seconds"],
                    "by": timer.get("by"),
                },
            )
            if self.timer_notify:
                self.hass.async_create_task(self._send_timer_notify(timer, recipe))
        self._changed()

    @callback
    def _restore_timers(self) -> None:
        """⏲️ Nach einem Neustart: laufende Timer neu stellen, kurz verpasste sofort klingeln lassen."""
        now = dt_util.utcnow()
        self._prune_timers()
        for t in list(self.timers):
            end = dt_util.parse_datetime(t["end"])
            if end is None:
                self.timers.remove(t)
            elif t.get("done"):
                self._schedule_prune(t)
            elif end > now:
                self._schedule_timer(t)
            else:  # verpasst: nur kurz danach noch melden, sonst still als „fertig“ merken
                self._timer_due(t["id"], quiet=(now - end) > timedelta(minutes=2))

    @callback
    def _holidays_tick(self, _now=None) -> None:
        self.hass.async_create_task(self.async_refresh_holidays())

    @callback
    def _holidays_retry(self) -> None:
        """⏳ Feiertags-Kalender noch nicht bereit: später nochmal (höchstens 15× = eine halbe Stunde)."""
        self._holiday_tries = getattr(self, "_holiday_tries", 0) + 1
        if self._holiday_tries > 15:
            self.log_error("feiertage", "Feiertags-Kalender antwortet nicht – ist die Integration „Feiertage“ geladen?")
            self._holiday_tries = 0
            return
        unsub = async_call_later(self.hass, 120, self._holidays_tick)
        self._unsub_holiday_retry = unsub

    async def async_refresh_holidays(self) -> None:
        """🎌 Feiertage aus der HA-Integration „Feiertage“ holen (alle Kalender dieser Integration, nächste 40 Tage).

        Für Doofe: Statt fest eingebauter deutscher Bundesländer fragt die Liste den Feiertags-Kalender von
        Home Assistant – damit klappt es in jedem Land (z. B. 1. August in der Schweiz). Ohne Kalender: keine Feiertage.
        """
        from homeassistant.helpers import entity_registry as er

        reg = er.async_get(self.hass)
        cals = sorted(e.entity_id for e in reg.entities.values() if e.platform == "holiday" and e.domain == "calendar" and not e.disabled_by)
        found: dict[str, str] = {}
        by_cal: dict[str, dict[str, str]] = {}
        start = dt_util.start_of_local_day()
        # ⏳ Kalender noch nicht fertig geladen (z. B. kurz nach dem HA-Start)? Kein Fehler – in 2 Minuten nochmal,
        # bis dahin bleiben die alten Feiertage stehen.
        if cals and (not self.hass.services.has_service("calendar", "get_events") or any(self.hass.states.get(c) is None for c in cals)):
            self._holidays_retry()
            return
        self._holiday_tries = 0
        for cal in cals:
            try:
                res = await self.hass.services.async_call(
                    "calendar", "get_events", {"entity_id": cal, "start_date_time": start, "end_date_time": start + timedelta(days=40)},
                    blocking=True, return_response=True,
                )
            except Exception as err:  # noqa: BLE001 – Kalender kaputt: dann eben ohne
                self.log_error("feiertage", f"{cal}: {err}")
                continue
            for ev in ((res or {}).get(cal) or {}).get("events", []):
                day = str(ev.get("start") or "")[:10]
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    name = str(ev.get("summary") or "Feiertag")[:60]
                    found.setdefault(day, name)
                    by_cal.setdefault(cal, {}).setdefault(day, name)
        if found != self.holidays or cals != self.holiday_cals or by_cal != self.holidays_by_cal:
            self.holidays, self.holiday_cals, self.holidays_by_cal = found, cals, by_cal
            self._changed()

    def holidays_for(self, store: dict[str, Any] | None) -> dict[str, str]:
        """🎌 Welche Feiertage gelten für dieses Geschäft?

        Für Doofe: „Automatisch“ (leer) = alle Feiertags-Kalender zusammen, „Keine“ = Kiosk & Co. haben nie
        Feiertag, sonst nur der gewählte Kalender (z. B. Schweiz für den Laden hinter der Grenze).
        Ist der gewählte Kalender weg, gilt wieder „Automatisch“.
        """
        cal = (store or {}).get("holiday_cal")
        if cal == "none":
            return {}
        if cal and cal in self.holiday_cals:
            return self.holidays_by_cal.get(cal, {})
        return self.holidays

    @callback
    def _hourly_expire(self, _now: datetime) -> None:
        """⌛ Jede Stunde Abgelaufenes wegräumen. @callback: läuft im Event-Loop (ein Lambda liefe in einem Thread, #62)."""
        self.expire_offers()
        self.expire_gone()
        self.prune_offers_ext()

    @callback
    def async_start_scheduler(self) -> None:
        self._restore_timers()
        self.expire_offers()
        self.expire_gone()  # ❌ verpasst (HA war aus)? Gleich nachholen
        self._unsub_offer_exp = async_track_time_interval(self.hass, self._hourly_expire, timedelta(hours=1))
        self._unsub_holidays = async_track_time_interval(self.hass, self._holidays_tick, timedelta(hours=6))
        async_at_started(self.hass, self._holidays_tick)  # 🎌 erst wenn HA ganz gestartet ist (vorher fehlen die Kalender)
        async_at_started(self.hass, self.schedule_geo)  # 📍 fehlende Punkte zu Adressen nachschlagen
        self._unsub_geo = async_track_time_interval(self.hass, self.schedule_geo, timedelta(hours=6))
        self._schedule_cleanup()
        self._schedule_plan_reset()
        if self.plan_reset_on:  # 📅 verpasst (HA war aus)? Dann jetzt nachholen
            planned = self._last_planned_plan_reset()
            done = dt_util.parse_datetime(self.plan_last_reset or "")
            if done is None:
                self.plan_last_reset = planned.isoformat()  # erster Start: nichts löschen, nur merken
            elif done < planned:
                self.reset_plan(reference=planned)
        # Verpasst (z. B. HA war zur Aufräumzeit aus)? Dann jetzt nachholen.
        last_planned = self.last_scheduled_cleanup()
        last_done = dt_util.parse_datetime(self.last_cleanup or "")
        if self.cleanup_on and (last_done is None or last_done < last_planned):
            self.cleanup(reference=last_planned, scheduled=True)

    @callback
    def _schedule_cleanup(self) -> None:
        """🧹 Wecker fürs Aufräumen (neu) stellen – nach jeder Änderung in ⚙️ → Aufräumen."""
        if self._unsub_time:
            self._unsub_time()
            self._unsub_time = None
        if not self.cleanup_on:
            return
        hour, minute = self.cleanup_time
        self._unsub_time = async_track_time_change(
            self.hass, self._handle_time, hour=hour, minute=minute, second=0
        )

    @callback
    def _handle_time(self, now: datetime) -> None:
        now = dt_util.as_local(now)
        if self.cleanup_on and now.weekday() == self.cleanup_weekday:
            self.cleanup(reference=now, scheduled=True)

    @callback
    def async_stop(self) -> None:
        if getattr(self, "sync", None) is not None:
            self.sync.stop()
        if getattr(self, "mail", None) is not None:
            self.mail.stop()
        if getattr(self, "offers", None) is not None:
            self.offers.stop()
        if getattr(self, "recalls", None) is not None:
            self.recalls.stop()
        if getattr(self, "grocy_sync", None) is not None:
            self.grocy_sync.stop()
        if getattr(self, "_unsub_holidays", None):
            self._unsub_holidays()
            self._unsub_holidays = None
        if getattr(self, "_unsub_geo", None):
            self._unsub_geo()
            self._unsub_geo = None
        if getattr(self, "_geo_task", None) and not self._geo_task.done():
            self._geo_task.cancel()
        if getattr(self, "_unsub_holiday_retry", None):
            self._unsub_holiday_retry()
            self._unsub_holiday_retry = None
        if getattr(self, "_unsub_offer_exp", None):
            self._unsub_offer_exp()
            self._unsub_offer_exp = None
        if self._unsub_plan:
            self._unsub_plan()
            self._unsub_plan = None
        if self._unsub_time:
            self._unsub_time()
            self._unsub_time = None
        for unsub in list(self._unsub_timers.values()):
            unsub()
        self._unsub_timers.clear()
        if self._unsub_cooking:
            self._unsub_cooking()
            self._unsub_cooking = None

    # ------------------------------------------------------------------ Rezepte
    def _recipe_items(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        seen = set()
        for raw in items:
            raw_name, qty = raw.get("name"), raw.get("quantity")
            if not _clean(qty):
                raw_name, qty = split_qty(raw_name)
            name, alias_note = self.resolve_alias(_nice(raw_name), raw.get("note"))  # 🧠 gelernter Tippfehler (Spitznamen schreiben nichts um)
            if not name:
                continue
            entry = {
                "name": name,
                "quantity": norm_qty(_clean(qty)),
                "note": _note(alias_note),
                "for_whom": _clean(raw.get("for_whom")),
                "store_id": self._check_store(raw.get("store_id")),
                "category_id": self._check_category(raw.get("category_id")),
                "basic": False,  # 🧂 Grundvorrat steht nur noch auf der zentralen Liste (gilt in allen Rezepten)
            }
            if raw.get("basic"):  # 🧂 im Rezept (oder Import) als Grundvorrat markiert -> auf die zentrale Liste
                self._add_basic(name)
                self.basics_on = True
            key = _key(entry["name"], entry["note"], entry["for_whom"], entry["store_id"])
            if key in seen:
                raise ValueError(f"„{name}“ steht doppelt im Rezept.")
            seen.add(key)
            out.append(entry)
            if "own_note" in raw:  # ✏️ Eigene Notiz im Rezept eingetragen: gehört zum Produkt (Name + Notiz), auch auf der Liste
                self._set_own_note(name, entry["note"], _own(raw.get("own_note")))
            code = "".join(ch for ch in str(raw.get("barcode") or "") if ch.isdigit())
            if code:  # im Rezept gescannt -> Barcode gehört ab jetzt zu diesem Produkt
                self.learn_barcode(code, name, entry["store_id"], entry["category_id"], entry["note"])
        return out  # 🔀 Reihenfolge wie übergeben (Import = wie im Rezept, Eintippen sortiert die Karte selbst)

    def _group(self, value: Any) -> str | None:
        """🏷️ Rezept-Gruppe – nur eine, die es in der Liste gibt, sonst leer."""
        return value if any(g["id"] == value for g in self.recipe_groups) else None

    def _recipe_name(self, name: str | None, skip_id: str | None = None) -> str:
        name = _nice(name)
        if not name:
            raise ValueError("Das Rezept braucht einen Namen.")
        for recipe in self.recipes:
            if recipe["id"] != skip_id and recipe["name"].lower() == name.lower():
                raise ValueError(f"Das Rezept „{name}“ gibt es schon.")
        return name

    @callback
    def add_recipe(
        self,
        name: str,
        items: list[dict[str, Any]] | None = None,
        icon: str | None = None,
        steps: str | None = None,
        heat: list[dict[str, Any]] | None = None,
        servings: int | None = None,
        servings_unit: str | None = None,
        group: str | None = None,
        ai: bool = False,
        source: str | None = None,
        minutes: int | None = None,
        step_items: list[Any] | None = None,
        nutrition: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        recipe = {
            "id": _new_id(),
            "name": self._recipe_name(name),
            "icon": _icon(icon, "mdi:silverware-fork-knife"),
            "items": self._recipe_items(items or []),
            "steps": _clean_steps(steps),
            "heat": _clean_heat(heat),
            "servings": _servings(servings),
            "servings_unit": _servings_unit(servings_unit),
            "group": self._group(group),
            "plan": "",
        }
        src = _clean_source(source)
        if src:  # 🔗 Woher das Rezept kommt (Link) – für „Original öffnen“
            recipe["source"] = src
        if _minutes(minutes):  # ⏱️ Dauer ca. (steht in der Kochmütze neben der Personenzahl)
            recipe["minutes"] = _minutes(minutes)
        si = _step_items(step_items, recipe_step_count(recipe))
        if si:  # 🥕 Zutaten pro Schritt (im Editor festgelegt)
            recipe["step_items"] = si
        nut = clean_nutrition(nutrition)
        if nut:  # 🧮 Nährwerte pro Portion
            recipe["nutrition"] = nut
        if ai:  # 🤖 von der KI vorgeschlagen – bleibt für immer dran, auch nach dem Bearbeiten
            recipe["ai"] = True
        self.recipes.append(recipe)
        self._changed()
        return recipe

    # ------------------------------------------------------------------ Rezept-Vorschläge
    def proposal_by_id(self, proposal_id: str | None) -> dict[str, Any] | None:
        return next((p for p in self.proposals if p["id"] == proposal_id), None)

    @callback
    def add_proposal(
        self,
        name: str,
        text: str | None = None,
        by: str | None = None,
        ingredients: str | None = None,
        heat: str | None = None,
        steps: str | None = None,
        recipe_id: str | None = None,
        step: int | None = None,
    ) -> dict[str, Any]:
        """📝 Jemand schlägt ein Rezept vor (Zutaten, Backofen & Co., Zubereitung – als Text oder Link). Es landet auf der Warteliste, bis es freigegeben wird."""
        name = (_nice(name) or "")[:60]
        text = str(text or "").strip()[:8000]  # ältere Vorschläge: alles in einem Feld
        ingredients = str(ingredients or "").strip()[:8000]
        heat = str(heat or "").strip()[:2000]
        steps = str(steps or "").strip()[:8000]
        if not name:
            raise ValueError("Der Vorschlag braucht einen Namen.")
        if not (text or ingredients or steps):
            raise ValueError("Schreib bitte mindestens die Zutaten oder die Zubereitung auf – oder füge einen Link ein.")
        if len([p for p in self.proposals if p.get("status") != "rejected"]) >= MAX_PROPOSALS:
            raise ValueError("Es warten schon viele Vorschläge – sie müssen erst freigegeben oder abgelehnt werden.")
        self._prune_proposals()
        proposal = {"id": _new_id(), "name": name, "text": text, "ingredients": ingredients, "heat": heat, "steps": steps, "by": (_clean(by) or "")[:40], "created": _now_iso()}
        if recipe_id and self.recipe_by_id(str(recipe_id)) is not None:  # ✏️ Änderungswunsch zu einem bestehenden Rezept (und Schritt)
            proposal["recipe_id"] = str(recipe_id)
            try:
                if step and 0 < int(step) <= 99:
                    proposal["step"] = int(step)
            except (TypeError, ValueError):
                pass
        self.proposals.append(proposal)
        self._changed()
        return proposal

    @callback
    def accept_proposal(self, proposal_id: str, recipe_id: str | None = None) -> None:
        """✅ Freigegeben: der Vorschlag verschwindet von der Warteliste, sein Foto geht ans fertige Rezept."""
        proposal = self.proposal_by_id(proposal_id)
        if proposal is None or proposal.get("status") == "rejected":
            raise ValueError("Diesen Vorschlag gibt es nicht (mehr).")
        old, new = proposal_photo_key(proposal_id), recipe_photo_key(recipe_id) if recipe_id else ""
        if new and old in self.photos and self.recipe_by_id(recipe_id) is not None:
            if new not in self.photos:
                self.photos[new] = self.photos.pop(old)
            else:  # das Rezept hat schon ein Foto: das Vorschlags-Foto wird nicht mehr gebraucht
                self.hass.async_create_task(self.async_remove_photo(old))
        self.proposals.remove(proposal)
        self._changed()

    async def async_reject_proposal(self, proposal_id: str) -> None:
        """❌ Abgelehnt: das Foto wird gelöscht, der Vorschlag bleibt einen Tag lang als „abgelehnt“ (✖) sichtbar und verschwindet dann."""
        proposal = self.proposal_by_id(proposal_id)
        if proposal is None:
            raise ValueError("Diesen Vorschlag gibt es nicht (mehr).")
        proposal["status"] = "rejected"
        proposal["rejected_at"] = _now_iso()
        for k in ("text", "ingredients", "heat", "steps"):  # der Inhalt wird nicht mehr gebraucht
            proposal[k] = ""
        await self.async_remove_photo(proposal_photo_key(proposal_id))
        self._changed()

    @callback
    def delete_proposal(self, proposal_id: str) -> None:
        """🗑️ Einen abgelehnten Vorschlag sofort löschen (ohne die 24 Stunden abzuwarten). Wartende gehen so nicht weg."""
        proposal = self.proposal_by_id(proposal_id)
        if proposal is None:
            return
        if proposal.get("status") != "rejected":
            raise ValueError("Nur abgelehnte Vorschläge lassen sich so löschen.")
        self.proposals.remove(proposal)
        self._changed()

    def _visible_proposals(self) -> list[dict[str, Any]]:
        self._prune_proposals()
        return self.proposals

    def _prune_proposals(self) -> None:
        """Abgelehnte Vorschläge sind nach 24 Stunden weg."""
        now = dt_util.utcnow()
        keep = []
        for p in self.proposals:
            if p.get("status") == "rejected":
                at = dt_util.parse_datetime(str(p.get("rejected_at") or ""))
                if at is None or (now - dt_util.as_utc(at)).total_seconds() > 86400:
                    continue
            keep.append(p)
        if len(keep) != len(self.proposals):
            self.proposals = keep
            self._schedule_save()

    @callback
    def rate_recipe(self, recipe_id: str, user_id: str | None, name: str | None, stars: Any) -> dict[str, Any]:
        """⭐ Sterne pro Person: jeder vergibt eigene 1–5 Sterne, am Rezept steht der Durchschnitt.

        0 = eigene Bewertung weg. Gibt es noch eine alte Einzel-Bewertung (ohne Person, vor 2.76.29-beta.4),
        übernimmt die erste persönliche Bewertung deren Platz.
        """
        recipe = self.recipe_by_id(recipe_id)
        if recipe is None:
            raise ValueError("Dieses Rezept gibt es nicht (mehr).")
        try:
            stars = int(stars or 0)
        except (TypeError, ValueError):
            stars = 0
        key = str(user_id or name or "?")[:64]
        ratings = _ratings_of(recipe)
        ratings.pop("_alt", None)
        if 1 <= stars <= 5:
            ratings[key] = {"s": stars, **({"n": str(name)[:40]} if name else {})}
        else:
            ratings.pop(key, None)
        recipe["ratings"] = ratings
        _recipe_stars(recipe)
        self._changed()
        return recipe

    def update_recipe(self, recipe_id: str, **fields: Any) -> dict[str, Any]:
        recipe = self.recipe_by_id(recipe_id)
        if recipe is None:
            raise ValueError("Dieses Rezept gibt es nicht (mehr).")
        new_name = self._recipe_name(fields["name"], recipe_id) if "name" in fields else None
        new_icon = _icon(fields["icon"], recipe.get("icon", "mdi:silverware-fork-knife")) if "icon" in fields else None
        new_items = self._recipe_items(fields["items"]) if "items" in fields else None
        if "name" in fields:
            recipe["name"] = new_name
        if "icon" in fields:
            recipe["icon"] = new_icon
        if "items" in fields:
            recipe["items"] = new_items
        if "steps" in fields:
            recipe["steps"] = _clean_steps(fields["steps"])
            if fields.get("step_map") is not None:
                self._remap_step_photos(recipe_id, fields["step_map"], recipe_step_count(recipe))
                if "step_items" not in fields and recipe.get("step_items"):  # 🥕 Zutaten-Zuordnung wandert mit den Schritten
                    old = recipe["step_items"]
                    fields["step_items"] = [old[o] if o is not None and 0 <= o < len(old) else None for o in fields["step_map"]]
        if "step_items" in fields or ("steps" in fields and recipe.get("step_items")):
            si = _step_items(fields.get("step_items", recipe.get("step_items")), recipe_step_count(recipe))
            if si:
                recipe["step_items"] = si
            else:
                recipe.pop("step_items", None)
        if "heat" in fields:
            recipe["heat"] = _clean_heat(fields["heat"])
        if "servings" in fields:
            recipe["servings"] = _servings(fields["servings"])
        if "servings_unit" in fields:
            recipe["servings_unit"] = _servings_unit(fields["servings_unit"])
        if "group" in fields:
            recipe["group"] = self._group(fields["group"])
        if "plan" in fields:
            recipe["plan"] = _plan(fields["plan"])
        if fields.get("bought") is False:  # 🛍️ gekocht: raus aus „Eingekauft“
            recipe.pop("bought_at", None)
        if "cook_note" in fields:  # 📝 Notiz fürs nächste Mal (nach dem Kochen), leer = weg
            note = re.sub(r"\s+", " ", str(fields["cook_note"] or "")).strip()[:300]
            if note:
                recipe["cook_note"] = note
            else:
                recipe.pop("cook_note", None)
        if "source" in fields:
            src = _clean_source(fields["source"])
            if src:
                recipe["source"] = src
            else:
                recipe.pop("source", None)
        if "nutrition" in fields:  # 🧮 Nährwerte pro Portion, leer = weg
            nut = clean_nutrition(fields["nutrition"])
            if nut:
                recipe["nutrition"] = nut
            else:
                recipe.pop("nutrition", None)
        if "stars" in fields:  # ⭐ alte Einzel-Bewertung (ohne Person): gilt als eine Stimme „früher“, 0/leer = weg
            try:
                stars = int(fields["stars"] or 0)
            except (TypeError, ValueError):
                stars = 0
            recipe["ratings"] = {"_alt": {"s": stars}} if 1 <= stars <= 5 else {}
            _recipe_stars(recipe)
        if "minutes" in fields:  # ⏱️ Dauer ca., leer = weg
            mins = _minutes(fields["minutes"])
            if mins:
                recipe["minutes"] = mins
            else:
                recipe.pop("minutes", None)
        self._changed()
        return recipe

    def _remap_step_photos(self, recipe_id: str, step_map: list[int | None], count: int) -> None:
        """↕️ Schritte wurden verschoben/gelöscht: die Schritt-Fotos wandern mit.

        step_map[neu] = alter Platz des Schritts (None = neuer Schritt). Fotos von Schritten,
        die es nicht mehr gibt, werden gelöscht.
        """
        base = recipe_photo_key(recipe_id) + "#s"
        old: dict[int, dict[str, Any]] = {}
        for key in [k for k in self.photos if k.startswith(base) and k[len(base):].isdigit()]:
            old[int(key[len(base):])] = self.photos.pop(key)
        if not old:
            return
        used: set[int] = set()
        for new_i, old_i in enumerate(list(step_map)[:count]):
            if isinstance(old_i, int) and not isinstance(old_i, bool) and old_i in old and old_i not in used:
                self.photos[recipe_step_photo_key(recipe_id, new_i)] = old[old_i]
                used.add(old_i)
        for old_i, entry in old.items():
            if old_i not in used:
                for pid in self._photo_ids(entry):
                    self.hass.async_create_task(self._async_delete_file(pid))

    @callback
    def remove_recipe(self, recipe_id: str) -> None:
        recipe = self.recipe_by_id(recipe_id)
        if recipe is None:
            raise ValueError("Dieses Rezept gibt es nicht (mehr).")
        self.recipes.remove(recipe)
        # Zutaten dieses Rezepts: offene bleiben als normale Artikel, sofern es sie
        # nicht schon normal gibt; abgehakte Rezept-Einträge verschwinden.
        keep = []
        drop: list[str] = []
        for item in self.items:
            if item.get("recipe_id") != recipe_id:
                keep.append(item)
                continue
            item["recipe_id"] = None
            twin = self._find_same(
                item["name"], item.get("note"), item.get("for_whom"), item["store_id"], None, item["id"]
            )
            if not item["checked"] and (twin is None or twin["checked"]):
                keep.append(item)
                if twin is not None:  # abgehakter Zwilling: der offene Eintrag bleibt, Doppel vermeiden
                    drop.append(twin["id"])
        self.items = [i for i in keep if i["id"] not in drop]
        base = recipe_photo_key(recipe_id)
        for pkey in [k for k in self.photos if k == base or k.startswith(base + "#")]:  # Rezept-Fotos und Schritt-Fotos
            self.hass.async_create_task(self.async_remove_photo(pkey))
        self._changed()

    @callback
    def apply_recipe(
        self,
        recipe_id: str,
        added_by: str | None = None,
        only: list[int] | None = None,
        overrides: dict[Any, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Zutaten eines Rezepts auf die Liste setzen (alle oder nur die ausgewählten Nummern)."""
        recipe = self.recipe_by_id(recipe_id)
        if recipe is None:
            raise ValueError("Dieses Rezept gibt es nicht (mehr).")
        if not recipe["items"]:
            raise ValueError("Das Rezept hat noch keine Zutaten.")
        # overrides: {Nummer: {"quantity": "600 g", "store_id": "…" oder "" für Egal wo}}
        over = {int(k): v or {} for k, v in (overrides or {}).items()}
        numbered = list(enumerate(recipe["items"]))
        if only is not None:
            wanted = set(only)
            numbered = [(n, e) for n, e in numbered if n in wanted]
            if not numbered:
                raise ValueError("Du hast keine Zutat ausgewählt.")
        added = 0
        already = 0
        for n, entry in numbered:
            ov = over.get(n, {})
            hist = self.history_for(entry["name"]) or {}
            if "store_id" in ov:  # 🛒 beim Draufsetzen gewählt (noch nie gekauft)
                store_id = ov["store_id"] or None
            else:
                store_id = entry["store_id"] or hist.get("store_id")
            store_id = store_id if self.store_by_id(store_id) else None
            quantity = norm_qty(_clean(ov["quantity"])) if "quantity" in ov else entry["quantity"]
            cat_id = entry["category_id"] or hist.get("category_id") or self.guess_category(entry["name"])
            same = self._find_same(
                entry["name"], entry["note"], entry["for_whom"], store_id, recipe_id
            )
            if same is not None and not same["checked"]:
                already += 1
            else:
                added += 1
            with self._via("recipe"):
                self.add_item(
                    entry["name"],
                    store_id=store_id,
                    category_id=cat_id if self.category_by_id(cat_id) else None,
                    quantity=quantity,
                    note=entry["note"],
                    for_whom=entry["for_whom"],
                    added_by=added_by,
                    recipe_id=recipe_id,
                    notify=False,
                )
        self._changed()
        return {"added": added, "already": already}

    @callback
    def unapply_recipe(self, recipe_id: str) -> dict[str, Any]:
        """Alle offenen Zutaten eines Rezepts wieder von der Liste nehmen."""
        recipe = self.recipe_by_id(recipe_id)
        if recipe is None:
            raise ValueError("Dieses Rezept gibt es nicht (mehr).")
        gone = [i for i in self.items if i.get("recipe_id") == recipe_id and not i["checked"]]
        with self._via("recipe"):
            for item in gone:
                self.items.remove(item)
                self._log("remove", item, f"Rezept „{recipe['name']}“ von der Liste genommen")
        if gone:
            self._changed()
        return {"removed": len(gone)}

    # ------------------------------------------------------ Geschäfte/Kategorien
    def _list(self, kind: str) -> list[dict[str, Any]]:
        if kind == "stores":
            return self.stores
        if kind == "categories":
            return self.categories
        if kind == "recipes":
            return self.recipes
        if kind == "persons":
            return self.persons
        if kind == "recipe_groups":
            return self.recipe_groups
        raise ValueError("Unbekannte Liste.")

    def _unique_name(self, kind: str, name: str | None, skip_id: str | None = None) -> str:
        name = _nice(name)
        if not name:
            raise ValueError("Der Name darf nicht leer sein.")
        for entry in self._list(kind):
            if entry["id"] != skip_id and entry["name"].lower() == name.lower():
                raise ValueError(f"„{name}“ gibt es schon.")
        return name

    @callback
    def add_group(self, kind: str, name: str, color: str | None = None, icon: str | None = None) -> dict[str, Any]:
        entry: dict[str, Any] = {"id": _new_id(), "name": self._unique_name(kind, name)}
        if kind == "stores":
            entry["color"] = _clean(color) or "#607d8b"
            entry["icon"] = _icon(icon, "mdi:cart")
            entry["zone"] = None
            entry["zones"] = []
        elif kind == "persons":
            entry["color"] = _clean(color) or PERSON_COLORS[len(self.persons) % len(PERSON_COLORS)]
        elif kind == "recipe_groups":
            entry["icon"] = _icon(icon, "mdi:silverware-fork-knife")
            entry["color"] = _clean(color) or CATEGORY_COLORS[len(self.recipe_groups) % len(CATEGORY_COLORS)]
        else:
            entry["icon"] = _icon(icon, "mdi:tag-outline")
            if kind == "categories":
                entry["color"] = _clean(color) or CATEGORY_COLORS[len(self.categories) % len(CATEGORY_COLORS)]
        self._list(kind).append(entry)
        self._changed()
        return entry

    def ensure_group(self, kind: str, name: str, color: str | None = None, icon: str | None = None) -> dict[str, Any]:
        """🆕 Für die Aktionen add_store/add_category: anlegen, nur wenn es den Namen (Groß/klein egal) noch nicht gibt."""
        wanted = (_clean(name) or "").lower()
        if not wanted:
            raise ValueError("Ohne Namen geht's nicht.")
        for entry in self._list(kind):
            if entry["name"].lower() == wanted:
                return {"created": False, "id": entry["id"], "name": entry["name"]}
        entry = self.add_group(kind, name, color, icon)
        return {"created": True, "id": entry["id"], "name": entry["name"]}

    def service_recipes(self, name: str | None = None, week: bool = False) -> list[dict[str, Any]]:
        """📖 Für die Aktion get_recipes: Rezepte in lesbarer Form (Namen statt IDs) – nichts wird geändert.

        name = Rezept-Name oder ID; passt ein Name genau, kommt nur dieses Rezept, sonst alle, die das Wort enthalten.
        week = nur die Rezepte aus „📅 Diese Woche“.
        """
        recipes = [r for r in self.recipes if not week or r.get("plan") == "week"]
        wanted = (_clean(name) or "").lower()
        if wanted:
            exact = [r for r in recipes if r["id"] == (_clean(name) or "") or r["name"].lower() == wanted]
            recipes = exact or [r for r in recipes if wanted in r["name"].lower()]
        out = []
        for r in recipes:
            group = next((g for g in self.recipe_groups if g["id"] == r.get("group")), None)
            ingredients = []
            for i in r.get("items", []):
                text = " ".join(x for x in (i.get("quantity"), i["name"]) if x)
                if i.get("note"):
                    text += f" ({i['note']})"
                ingredients.append({"name": i["name"], "quantity": i.get("quantity") or None, "note": i.get("note") or None, "text": text})
            steps = str(r.get("steps") or "").strip()
            out.append({
                "id": r["id"],
                "name": r["name"],
                "servings": r.get("servings"),
                "servings_unit": r.get("servings_unit") or "persons",
                "minutes": r.get("minutes"),
                "group": group["name"] if group else None,
                "plan": r.get("plan") or None,
                "source": r.get("source"),
                "ingredients": ingredients,
                "ingredients_text": "\n".join(x["text"] for x in ingredients),
                "steps": steps,
                "step_list": [ln.strip() for ln in re.split(r"\n+", steps) if ln.strip()],
                "photo": recipe_photo_key(r["id"]) in self.photos,
            })
        return out

    def service_items(self, status: str, store_id: str | None = None) -> list[dict[str, Any]]:
        """📋 Für die Aktion get_items: die Liste in lesbarer Form (Namen statt IDs) – nichts wird geändert."""
        def store_name(sid: str | None) -> str | None:
            return (self.store_by_id(sid) or {}).get("name")

        def cat_name(cid: str | None) -> str | None:
            return (self.category_by_id(cid) or {}).get("name")

        if status == "history":
            out = []
            for p in self.products():
                if not p.get("count") and not p.get("last_bought"):
                    continue  # nur, was wirklich schon mal auf der Liste war
                if store_id and p.get("store_id") != store_id:
                    continue
                out.append({
                    "name": p["name"], "note": p.get("note"), "store": store_name(p.get("store_id")),
                    "category": cat_name(p.get("category_id")), "count": p.get("count", 0),
                    "last_bought": p.get("last_bought"), "last_used": p.get("last_used"),
                })
            return out
        want_checked = status == "checked"
        return [
            {
                "name": i["name"], "store": store_name(i.get("store_id")), "category": cat_name(i.get("category_id")),
                "quantity": i.get("quantity"), "note": i.get("note"), "for_whom": i.get("for_whom"),
                "added_by": i.get("added_by"), "added_at": i.get("added_at"), "checked_at": i.get("checked_at"),
            }
            for i in self.items
            if bool(i["checked"]) == want_checked and (store_id is None or i.get("store_id") == store_id)
        ]

    @callback
    def update_group(self, kind: str, group_id: str, **fields: Any) -> dict[str, Any]:
        entry = next((e for e in self._list(kind) if e["id"] == group_id), None)
        if entry is None:
            raise ValueError("Gibt es nicht (mehr).")
        if "name" in fields:
            old = entry["name"]
            entry["name"] = self._unique_name(kind, fields["name"], group_id)
            if kind == "persons" and old != entry["name"]:
                # Umbenennen: überall mitziehen
                for thing in self.items + [ri for r in self.recipes for ri in r["items"]]:
                    if (thing.get("for_whom") or "").lower() == old.lower():
                        thing["for_whom"] = entry["name"]
        if "zone" in fields and kind == "stores" and "zones" not in fields:  # alt: genau eine Zone
            fields["zones"] = [fields["zone"]] if _clean(fields["zone"]) else []
        if "zones" in fields and kind == "stores":  # 📍 beliebig viele Zonen (z. B. mehrere Filialen)
            zones: list[str] = []
            for zone in fields["zones"] or []:
                zone = _clean(zone)
                if not zone:
                    continue
                if not zone.startswith("zone."):
                    raise ValueError("Das ist keine Zone.")
                if zone not in zones:
                    zones.append(zone)
            entry["zones"] = zones
            entry["zone"] = zones[0] if zones else None
        if "color" in fields and kind in ("stores", "categories", "persons", "recipe_groups"):
            entry["color"] = _clean(fields["color"]) or entry.get("color")
        if "icon" in fields and kind == "stores" and not _clean(fields["icon"]):
            entry["icon"] = None  # 🏪 leer = automatisch (Icon der Zone, sonst Einkaufswagen)
        elif "icon" in fields and kind != "persons":
            entry["icon"] = _icon(fields["icon"], entry.get("icon") or "mdi:tag-outline")
        if "cat_order" in fields and kind == "stores":  # 🗺️ eigene Kategorien-Reihenfolge (None = wie alle)
            if fields["cat_order"] is None:
                entry["cat_order"] = None
            else:
                known = {c["id"] for c in self.categories}
                entry["cat_order"] = [c for c in dict.fromkeys(fields["cat_order"]) if c in known]
        if "cats" in fields and kind == "stores":  # 🗂️ eigene Kategorien nur für dieses Geschäft (None = alle wie überall)
            if fields["cats"] is None:
                entry["cats"] = None
            else:
                known = {c["id"] for c in self.categories}
                entry["cats"] = [c for c in dict.fromkeys(fields["cats"]) if c in known]
        if "brands" in fields and kind == "stores":  # 🏷️ eigene Eigenmarken („Milsani, Moser Roth“)
            entry["brands"] = [b.strip() for b in re.split(r"[,;]", fields["brands"] or "") if b.strip()][:30]
        if "branches" in fields and kind == "stores":  # 🏬 Filialen mit eigenen Öffnungszeiten
            entry["branches"] = _clean_branches(fields["branches"])
        if "flyer" in fields and kind == "stores":  # 🗞️ Prospekt-Link (nur Adresse speichern, es wird nie etwas abgerufen)
            entry["flyer"] = _clean_flyer(fields["flyer"])
        if kind == "stores":  # ℹ️ Steckbrief: Adresse, Telefon, Webseite, eigene Tipps (leer = weg)
            if "address" in fields:
                entry["address"] = _clean_address(fields["address"])
            if "phone" in fields:
                entry["phone"] = _clean_phone(fields["phone"])
            if "website" in fields:
                try:
                    entry["website"] = _clean_flyer(fields["website"])
                except ValueError as err:
                    raise ValueError("Bitte eine Webseite, die mit https:// beginnt.") from err
            if "tips" in fields:
                entry["tips"] = _clean_tips(fields["tips"])
            if "country" in fields:  # 🌍 leer = Land aus Home Assistant
                entry["country"] = _clean_country(fields["country"])
        if "holiday_state" in fields and kind == "stores":  # 🎌 Bundesland: an dessen Feiertagen ist das Geschäft zu (leer = Feiertage ignorieren)
            code = (fields["holiday_state"] or "").strip().upper()
            if code and code not in HOLIDAY_STATES:
                raise ValueError("Das Bundesland kenne ich nicht.")
            entry["holiday_state"] = code or None
        if "holiday_cal" in fields and kind == "stores":  # 🎌 Feiertage pro Geschäft: leer = automatisch, "none" = keine
            cal = (fields["holiday_cal"] or "").strip()
            if cal and cal != "none" and not re.fullmatch(r"calendar\.[a-z0-9_]+", cal):
                raise ValueError("Diesen Feiertags-Kalender kenne ich nicht.")
            entry["holiday_cal"] = cal or None
        if "no_any" in fields and kind == "stores":  # 🤷 „Egal wo“-Artikel hier nicht zeigen (z. B. Cola bei dm)
            if fields["no_any"]:
                entry["no_any"] = True
            else:
                entry.pop("no_any", None)
        if "not_in_all" in fields and kind == "stores":  # 🔨 nicht unter „Alle“ zeigen (z. B. Baumarkt: sammeln, bis sich die Fahrt lohnt)
            if fields["not_in_all"]:
                entry["not_in_all"] = True
            else:
                entry.pop("not_in_all", None)
        if "hours" in fields and kind == "stores":  # 🕒 Öffnungszeiten (7 Tage Mo..So; None = zu; sonst ["08:00","20:00"])
            entry["hours"] = _clean_hours(fields["hours"])
        self._changed()
        if kind == "stores" and {"address", "branches", "country"} & set(fields):
            self.schedule_geo()  # 📍 neue Adresse? Dann gleich den Punkt dazu nachschlagen
        return entry

    @callback
    def remove_group(self, kind: str, group_id: str) -> None:
        lst = self._list(kind)
        entry = next((e for e in lst if e["id"] == group_id), None)
        if entry is None:
            raise ValueError("Gibt es nicht (mehr).")
        lst.remove(entry)
        if kind == "persons":
            # Artikel behalten den Namen als Text – es geht nichts verloren
            self._changed()
            return
        if kind == "recipe_groups":
            # Rezepte bleiben, sie haben dann nur keine Gruppe mehr
            for recipe in self.recipes:
                if recipe.get("group") == group_id:
                    recipe["group"] = None
            self._changed()
            return
        field = "store_id" if kind == "stores" else "category_id"
        for item in self.items:
            if item[field] == group_id:
                item[field] = None
            if kind == "stores" and group_id in (item.get("not_in") or []):  # 🚫 Geschäft weg: aus „Nicht bei …“ streichen
                self._set_not_in(item, [x for x in item["not_in"] if x != group_id])
        for hist in list(self.history.values()) + list(self.barcodes.values()):
            if hist.get(field) == group_id:
                hist[field] = None
            if kind == "stores" and group_id in (hist.get("not_in") or []):
                hist["not_in"] = [x for x in hist["not_in"] if x != group_id]
                if not hist["not_in"]:
                    hist.pop("not_in")
        for recipe in self.recipes:
            for entry_item in recipe["items"]:
                if entry_item.get(field) == group_id:
                    entry_item[field] = None
        self._changed()

    @callback
    def reorder(self, kind: str, ids: list[str]) -> None:
        lst = self._list(kind)
        pos = {gid: n for n, gid in enumerate(ids)}
        lst.sort(key=lambda e: pos.get(e["id"], len(ids)))
        self._changed()
