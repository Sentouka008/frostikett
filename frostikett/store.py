"""Einstellungen und Verlauf in einer JSON-Datei."""
import copy
import json
import os
import secrets
import threading
from pathlib import Path

HISTORY = 50
COLORS = ("green", "blue", "orange", "purple", "pink", "teal")   # Rot bleibt Fehlern vorbehalten
DEFAULT_PRESETS = [
    {"id": "heute", "title": "", "button": "Heutiges Datum", "days": 0, "color": "green"},
    {"id": "eingefroren", "title": "Eingefroren", "button": "Eingefroren", "days": 0, "color": "blue"},
    {"id": "geoeffnet", "title": "Geöffnet", "button": "Geöffnet", "days": 0, "color": "orange"},
]
DEFAULT_FOODS = [{"name": "Hackfleisch", "preset": "eingefroren", "days": 90},
                 {"name": "Suppe", "preset": "eingefroren", "days": 180}]
# Vorgaben für eine englische Ersteinrichtung
ENGLISH = {
    "presets": [{"id": "today", "title": "", "button": "Today's date", "days": 0, "color": "green"},
                {"id": "frozen", "title": "Frozen", "button": "Frozen", "days": 0, "color": "blue"},
                {"id": "opened", "title": "Opened", "button": "Opened", "days": 0, "color": "orange"}],
    "foods": [{"name": "Minced beef", "preset": "frozen", "days": 90},
              {"name": "Soup", "preset": "frozen", "days": 180}]}
USED = 100      # so viele abgehakte Einträge bleiben zum Zurückholen


def _defaults():
    return {"secret": secrets.token_hex(32), "token": secrets.token_urlsafe(32), "password": "",
            "presets": copy.deepcopy(DEFAULT_PRESETS), "foods": copy.deepcopy(DEFAULT_FOODS),
            "names": [], "history": [], "stock": [], "stock_number": 0, "stock_on": True, "soon": 3,
            "setup": False, "language": None, "printer": {"type": "brother", "red": False},
            "wifi": {"ssid": "", "password": ""},
            "mqtt": {"host": "", "port": 1883, "user": "", "password": ""}}


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / "frostikett.json"
        self._lock = threading.Lock()
        if self.path.exists():
            # Ältere Dateien bekommen neue Einstellungen mit Standardwerten.
            loaded = json.loads(self.path.read_text("utf-8"))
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
            self._write_stock([entry] + self._data["stock"])

    def change_stock(self, number, by):
        """Ändert die Stückzahl zwischen 0 und der gedruckten Menge; None, wenn unbekannt."""
        with self._lock:
            stock = copy.deepcopy(self._data["stock"])
            entry = next((e for e in stock if e["id"] == number), None)
            if entry is None:
                return None
            entry["count"] = min(entry["copies"], max(0, entry["count"] + by))
            stock.remove(entry)
            self._write_stock([entry] + stock)
            return copy.deepcopy(entry)

    def _write_stock(self, stock):
        used, kept = 0, []
        for entry in stock:          # zuletzt Geändertes steht vorn
            used += entry["count"] == 0
            if entry["count"] or used <= USED:
                kept.append(entry)
        data = {**self._data, "stock": kept}
        self._save(data)
        self._data = data
