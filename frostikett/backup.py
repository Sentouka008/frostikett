"""Sicherung als Datei: alles außer dem Passwort der Verwaltung, geprüft beim Einspielen."""
import re
from datetime import date

from .i18n import LANGUAGES
from .labels import MAX_COPIES, MAX_DAYS, SIZES, STYLES, LabelError
from .store import COLORS, HISTORY

VERSION = 1
KEYS = ("presets", "foods", "places", "names", "history", "stock", "stock_number", "stats", "stock_on", "soon",
        "language", "printer", "wifi", "mqtt", "token")


def dump(store):
    return {"frostikett": VERSION, "created": date.today().isoformat(), "data": {key: store.get(key) for key in KEYS}}


def _need(okay):
    if not okay:
        raise ValueError


def _text(value, limit, low=0):
    _need(isinstance(value, str) and low <= len(value) <= limit)
    return value


def _whole(value, low, high):
    _need(isinstance(value, int) and not isinstance(value, bool) and low <= value <= high)
    return value


def _flag(value):
    _need(isinstance(value, bool))
    return value


def _rows(value, limit, check):
    _need(isinstance(value, list) and len(value) <= limit)
    return [check(row) for row in value]


def _unique(rows, key):
    _need(len({row[key] for row in rows}) == len(rows))
    return rows


def _day(value):
    _need(isinstance(value, str))
    return date.fromisoformat(value).isoformat()


def _match(value, pattern):
    _need(isinstance(value, str) and re.fullmatch(pattern, value))
    return value


def _month(value):
    return _match(value, r"\d{4}-(0[1-9]|1[0-2])")


def _preset(row):
    _need(row["color"] in COLORS)
    return {"id": _match(row["id"], r"[a-z0-9-]{1,60}"), "title": _text(row["title"], 40),
            "button": _text(row["button"], 40, 1), "days": _whole(row["days"], 0, MAX_DAYS), "color": row["color"],
            "place": _text(row.get("place", ""), 40)}


def _history(row):
    def line(value):
        text, size = value
        _need(size in SIZES)
        return [_text(text, 300), size]
    entry = {"id": _whole(row["id"], 1, 10**9), "time": _text(row["time"], 40),
             "lines": _rows(row["lines"], 300, line), "copies": _whole(row["copies"], 1, MAX_COPIES),
             "source": _text(row["source"], 40), "image": _flag(row.get("image", False))}     # fehlt in ganz alten Einträgen
    if "beside" in row:
        entry["beside"] = _rows(row["beside"], 20, line)
    if "qr" in row:
        entry["qr"] = _text(row["qr"], 500, 1)
    if "scale" in row:
        entry["scale"] = _whole(row["scale"], 1, 20)
    if "style" in row:
        _need(row["style"] in STYLES)
        entry["style"] = row["style"]
    return entry


def _stock(row):
    copies = _whole(row["copies"], 1, MAX_COPIES)
    return {"id": _whole(row["id"], 1, 10**9), "item": _text(row["item"], 80, 1), "title": _text(row["title"], 40),
            "printed": _day(row["printed"]), "until": None if row["until"] is None else _day(row["until"]),
            "count": _whole(row["count"], 0, copies), "copies": copies, "place": _text(row.get("place", ""), 40),
            "log": [[_month(month), _flag(late)] for month, late in _rows(row.get("log", []), MAX_COPIES, list)]}


def _stats(value):
    _need(isinstance(value, dict) and len(value) <= 100)
    return {_month(month): {key: _whole(row[key], 0, 10**6) for key in ("added", "used", "late")}
            for month, row in value.items()}


def _printer(value):
    if value["type"] == "brother":
        return {"type": "brother", "red": _flag(value["red"])}
    _need(value["type"] == "cups")
    return {"type": "cups", "queue": _match(value["queue"], r"\w[\w.-]{0,126}"),
            "size": _match(value["size"], r"\w[\w.-]{0,126}")}


def _wifi(value):
    _need(len(_text(value["ssid"], 32).encode()) <= 32)
    return {"ssid": value["ssid"], "password": _text(value["password"], 63)}


def _mqtt(value):
    return {"host": _text(value["host"], 255), "port": _whole(value["port"], 1, 65535),
            "user": _text(value["user"], 255), "password": _text(value["password"], 255)}


def load(content, store):
    """Geprüfte Werte zum Übernehmen. Unbekanntes wird ignoriert, Fehlendes bleibt, wie es ist."""
    try:
        _need(_whole(content["frostikett"], 1, VERSION) and isinstance(content["data"], dict))
        data = content["data"]
        presets = _unique(_rows(data["presets"], 20, _preset), "id")
        _need(presets)
        known = {p["id"] for p in presets}

        def food(row):
            _need(row["preset"] in known)
            return {"name": _text(row["name"], 40, 1), "preset": row["preset"], "days": _whole(row["days"], 0, MAX_DAYS)}

        checks = {
            "foods": lambda v: _rows(v, 60, food), "places": lambda v: _rows(v, 30, lambda p: _text(p, 40, 1)),
            "names": lambda v: _rows(v, 30, lambda n: _text(n, 80, 1)), "history": lambda v: _rows(v, HISTORY, _history),
            "stats": _stats, "stock_on": _flag, "soon": lambda v: _whole(v, 0, MAX_DAYS), "printer": _printer,
            "wifi": _wifi, "mqtt": _mqtt, "token": lambda v: _match(v, r"[\w-]{20,200}"),
            "language": lambda v: _match(v, "|".join(LANGUAGES))}
        stock = _unique(_rows(data["stock"], 10000, _stock), "id")
        # Nummern nie doppelt vergeben, auch nicht für schon gedruckte Etiketten.
        number = max([_whole(data.get("stock_number", 0), 0, 10**9), store.get("stock_number"), *(e["id"] for e in stock)])
        return {"presets": presets, "stock": stock, "stock_number": number,
                **{key: check(data[key]) for key, check in checks.items() if key in data}}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LabelError("Das ist keine gültige Sicherung von Frostikett.") from None
