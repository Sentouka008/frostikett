"""Einstellungen und Verlauf in einer JSON-Datei."""
import copy
import json
import os
import secrets
import threading
from datetime import date
from pathlib import Path

HISTORY = 50
COLORS = ("green", "blue", "orange", "purple", "pink", "teal")   # Rot bleibt Fehlern vorbehalten
DEFAULT_PRESETS = [
    {"id": "heute", "title": "", "button": "Heutiges Datum", "days": 0, "color": "green", "place": ""},
    {"id": "eingefroren", "title": "Eingefroren", "button": "Eingefroren", "days": 0, "color": "blue",
     "place": "Gefrierschrank"},
    {"id": "geoeffnet", "title": "Geöffnet", "button": "Geöffnet", "days": 0, "color": "orange",
     "place": "Kühlschrank"},
]
DEFAULT_FOODS = [{"name": "Hackfleisch", "preset": "eingefroren", "days": 90},
                 {"name": "Suppe", "preset": "eingefroren", "days": 180}]
DEFAULT_PLACES = ["Gefrierschrank", "Kühlschrank", "Keller"]
# Vorgaben für eine englische Ersteinrichtung
ENGLISH = {
    "presets": [{"id": "today", "title": "", "button": "Today's date", "days": 0, "color": "green", "place": ""},
                {"id": "frozen", "title": "Frozen", "button": "Frozen", "days": 0, "color": "blue",
                 "place": "Freezer"},
                {"id": "opened", "title": "Opened", "button": "Opened", "days": 0, "color": "orange",
                 "place": "Fridge"}],
    "foods": [{"name": "Minced beef", "preset": "frozen", "days": 90},
              {"name": "Soup", "preset": "frozen", "days": 180}],
    "places": ["Freezer", "Fridge", "Cellar"]}
MONTHS = 24     # so weit reicht die Statistik zurück
USED = 100      # so viele abgehakte Einträge bleiben zum Zurückholen


def _defaults():
    return {"secret": secrets.token_hex(32), "token": secrets.token_urlsafe(32), "password": "",
            "presets": copy.deepcopy(DEFAULT_PRESETS), "foods": copy.deepcopy(DEFAULT_FOODS),
            "places": list(DEFAULT_PLACES), "stats": {}, "names": [], "history": [], "stock": [], "stock_number": 0, "stock_on": True, "soon": 3,
            "setup": False, "language": None, "printer": {"type": "brother", "red": False},
            "wifi": {"ssid": "", "password": ""},
            "mqtt": {"host": "", "port": 1883, "user": "", "password": ""}}


def _add_places(loaded):
    """Dateien aus der Zeit vor den Lagerorten: übliche Orte vorschlagen."""
    if "places" in loaded:
        return
    english = loaded.get("language") == "en"
    loaded["places"] = list(ENGLISH["places"] if english else DEFAULT_PLACES)
    usual = {p["id"]: p["place"] for p in (ENGLISH["presets"] if english else DEFAULT_PRESETS) if "place" in p}
    for preset in loaded.get("presets", []):
        preset.setdefault("place", usual.get(preset["id"], ""))


def _count(stats, month, kind, by):
    """Zählt im Monat mit; nur die letzten Monate bleiben."""
    row = {"added": 0, "used": 0, "late": 0, **stats.get(month, {})}
    row[kind] = max(0, row[kind] + by)
    return dict(sorted({**stats, month: row}.items())[-MONTHS:])


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / "frostikett.json"
        self._lock = threading.Lock()
        if self.path.exists():
            # Ältere Dateien bekommen neue Einstellungen mit Standardwerten.
            loaded = json.loads(self.path.read_text("utf-8"))
            _add_places(loaded)
            # Wer vor der Ersteinrichtung schon ein Passwort hatte, ist fertig eingerichtet.
            # Vor der Mehrsprachigkeit war alles deutsch.
            self._data = {**_defaults(), "setup": bool(loaded.get("password")), "language": "de", **loaded}
        else:
            self._data = _defaults()
            self._save(self._data)

    def _save(self, data):
        # Erst vollständig schreiben, dann ersetzen: übersteht Stromausfälle.
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)

    def get(self, key):
        with self._lock:
            return copy.deepcopy(self._data[key])

    def set(self, **values):
        with self._lock:
            data = {**self._data, **values}
            self._save(data)
            self._data = data

    def add_history(self, entry):
        with self._lock:
            number = max((h["id"] for h in self._data["history"]), default=0) + 1
            history = [{"id": number, **entry}] + self._data["history"]
            data = {**self._data, "history": history[:HISTORY]}
            self._save(data)
            self._data = data

    def next_stock_number(self):
        with self._lock:
            number = self._data["stock_number"] + 1
            data = {**self._data, "stock_number": number}
            self._save(data)
            self._data = data
            return number

    def add_stock(self, entry):
        with self._lock:
            self._write_stock([entry] + self._data["stock"],
                              _count(self._data["stats"], date.today().isoformat()[:7], "added", entry["copies"]))

    def change_stock(self, number, by):
        """Ändert die Stückzahl zwischen 0 und der gedruckten Menge; None, wenn unbekannt."""
        with self._lock:
            stock = copy.deepcopy(self._data["stock"])
            entry = next((e for e in stock if e["id"] == number), None)
            if entry is None:
                return None
            stock.remove(entry)
            before, entry["count"] = entry["count"], min(entry["copies"], max(0, entry["count"] + by))
            stats, log = self._data["stats"], entry.setdefault("log", [])
            today = date.today().isoformat()
            for _ in range(before - entry["count"]):
                log.append([today[:7], bool(entry["until"]) and entry["until"] < today])
                stats = _count(stats, log[-1][0], "late" if log[-1][1] else "used", 1)
            for _ in range(min(entry["count"] - before, len(log))):      # Rückgängig zählt auch zurück
                month, late = log.pop()
                if month in stats:
                    stats = _count(stats, month, "late" if late else "used", -1)
            self._write_stock([entry] + stock, stats)
            return copy.deepcopy(entry)

    def move_stock(self, number, place):
        with self._lock:
            stock = copy.deepcopy(self._data["stock"])
            entry = next((e for e in stock if e["id"] == number), None)
            if entry:
                entry["place"] = place
                self._write_stock(stock)
            return entry

    def _write_stock(self, stock, stats=None):
        used, kept = 0, []
        for entry in stock:          # zuletzt Geändertes steht vorn
            used += entry["count"] == 0
            if entry["count"] or used <= USED:
                kept.append(entry)
        data = {**self._data, "stock": kept, "stats": self._data["stats"] if stats is None else stats}
        self._save(data)
        self._data = data
