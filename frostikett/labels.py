"""Macht aus einem Druckauftrag ein Etikett und daraus ein Bild."""
import math
import os
import re
from datetime import date, timedelta

import segno
from PIL import Image, ImageDraw, ImageFont

from .i18n import UserError, tr
from .media import ROLL_62

WIDTH = 696          # druckbare Punkte bei 62 mm endlos, 300 dpi; Maßstab 1 für alle Größen
MARGIN = 24
MAX_HEIGHT = 3000    # rund 25 cm, schützt vor Papierverschwendung
MAX_TEXT = 300
MAX_COPIES = 10
MAX_DAYS = 3650
DATE = {"de": "%d.%m.%Y", "en": "%Y-%m-%d"}
MONTH = {"de": "%m.%Y", "en": "%Y-%m"}
SIZES = {"small": 46, "medium": 72, "large": 120}
FONT_DIRS = ("/usr/share/fonts/truetype/dejavu",)


class LabelError(UserError):
    """Der Auftrag ist ungültig."""


class _TooTall(Exception):
    pass


def _clean(value, field, limit, multiline=False):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise LabelError("„{field}“ muss Text sein.", field=field)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(c for c in value if c.isprintable() or (multiline and c == "\n"))
    value = value.strip()
    if len(value) > limit:
        raise LabelError("„{field}“ ist zu lang (höchstens {limit} Zeichen).", field=field, limit=limit)
    return value


def parse_copies(job):
    copies = job.get("copies", 1)
    if isinstance(copies, bool) or not isinstance(copies, int) or not 1 <= copies <= MAX_COPIES:
        raise LabelError("„{field}“ muss eine ganze Zahl von {low} bis {high} sein.",
                         field="copies", low=1, high=MAX_COPIES)
    return copies


def parse_days(value, field="days"):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_DAYS:
        raise LabelError("„{field}“ muss eine ganze Zahl von {low} bis {high} sein.",
                         field=field, low=0, high=MAX_DAYS)
    return value


def uses_today(job):
    return job.get("type") in ("date", "voice") or \
        (job.get("type") in ("name", "spice") and bool(job.get("with_date")))


def _same(a, b):
    return a.strip().casefold() == b.strip().casefold()


def parse_spoken(text, presets, places=()):
    """„Bolognese, eingefroren, im Keller“ → Datumsauftrag."""
    text = _clean(text, "text", MAX_TEXT)
    found = None
    words = [(w, p["id"]) for p in presets for w in (p["button"], p["title"], p["id"]) if w]
    for word, preset_id in sorted(words, key=lambda w: -len(w[0])):
        rest, hits = re.subn(rf"(?<!\w){re.escape(word)}(?!\w)", " ", text, flags=re.I)
        if hits:
            found, text = preset_id, rest
            break
    place = None
    for name in places:      # nur am Ende, sonst träfe es auch Namen wie „Keller-Suppe“
        rest, hits = re.subn(rf"(?:[\s,]+|^)(?:(?:im|in(?: den| der| dem| the)?)\s+)?{re.escape(name)}[\s,.!?]*$", "", text, flags=re.I)
        if hits and rest.strip(" ,"):
            place, text = name, rest
            break
    item = re.sub(r"\s+", " ", re.sub(r"[,;:.!?]+(?=\s|$)", " ", text)).strip(" -")
    if not item and not found:
        raise LabelError("Ich habe nicht verstanden, was auf das Etikett soll.")
    job = {"type": "date", "item": item[:1].upper() + item[1:]}
    if found:
        job["preset"] = found
    if place:
        job["place"] = place
    return job


def plan_date(job, presets, foods=(), today=None):
    """Löst Vorlage und Haltbarkeit eines Datumsauftrags auf."""
    today = today or date.today()
    item = _clean(job.get("item"), "item", 80)
    matches = [f for f in foods if item and _same(f["name"], item)]
    preset_id = job.get("preset") or (matches[0]["preset"] if matches else presets[0]["id"])
    preset = next((p for p in presets if p["id"] == preset_id), None)
    if preset is None:
        known = ", ".join(p["id"] for p in presets)
        raise LabelError("Unbekannte Vorlage „{name}“. Möglich: {known}", name=preset_id, known=known)
    food = next((f for f in matches if f["preset"] == preset["id"]), None)
    if job.get("days") is not None:
        days = parse_days(job["days"])
    else:
        days = food["days"] if food else preset["days"]
    return {"item": item, "title": preset["title"], "place": preset.get("place", ""), "printed": today,
            "until": today + timedelta(days=days) if days else None}


def date_label(plan, number=None, url=None, language="de"):
    """Mit Nummer und Adresse kommt ein QR-Code zum Abhaken dazu."""
    item, title = plan["item"], plan["title"]
    lines, beside = [], []
    if item:
        lines.append([item, "medium"])
    if title:
        lines.append([title, "small" if item else "medium"])
    lines.append([plan["printed"].strftime(DATE[language]), "large"])
    if plan["until"]:
        (beside if url else lines).append([
            tr(language, "Haltbar bis {date}", date=plan["until"].strftime(DATE[language])), "small"])
    if not url:
        return {"lines": lines}
    beside.append([tr(language, "Nr. {number}", number=number), "small"])
    if plan.get("place"):
        beside.append([plan["place"], "small"])
    return {"lines": lines, "beside": beside, "qr": url}


def _wifi_text(ssid, password):
    def esc(value):
        return re.sub(r'([\\;,:"])', r"\\\1", value)
    if not password:
        return f"WIFI:T:nopass;S:{esc(ssid)};;"
    return f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;"


def build_label(job, presets, foods=(), wifi=None, today=None, language="de"):
    """Liefert die Angaben für render()."""
    today = today or date.today()
    kind = job.get("type")
    if kind == "date":
        return date_label(plan_date(job, presets, foods, today), language=language)
    if kind == "name":
        name = _clean(job.get("name"), "name", 80)
        if not name:
            raise LabelError("Bitte einen Namen angeben.")
        lines = [[name, "large"]]
        if job.get("with_date"):
            lines.append([today.strftime(DATE[language]), "small"])
        return {"lines": lines}
    if kind == "text":
        text = _clean(job.get("text"), "text", MAX_TEXT, multiline=True)
        if not text:
            raise LabelError("Bitte einen Text angeben.")
        size = job.get("size", "medium")
        if size not in SIZES:
            raise LabelError("„size“ muss small, medium oder large sein.")
        return {"lines": [[part, size] for part in text.split("\n")]}
    if kind == "wifi":
        if not wifi or not wifi.get("ssid"):
            raise LabelError("Das Gäste-WLAN ist noch nicht in der Verwaltung eingetragen.")
        beside = [[tr(language, "Netz:"), "small"], [wifi["ssid"], "small"]]
        if wifi.get("password"):
            beside += [[tr(language, "Passwort:"), "small"], [wifi["password"], "small"]]
        return {"lines": [[tr(language, "WLAN für Gäste"), "medium"]], "beside": beside,
                "qr": _wifi_text(wifi["ssid"], wifi.get("password", "")), "scale": 9}
    if kind == "spice":
        name = _clean(job.get("name"), "name", 40)
        if not name:
            raise LabelError("Bitte ein Gewürz angeben.")
        lines = [[name, "large"]]
        if job.get("with_date"):
            lines.append([tr(language, "Gefüllt {date}", date=today.strftime(MONTH[language])), "small"])
        return {"lines": lines}
    if kind == "box":
        room = _clean(job.get("room"), "room", 40)
        number = _clean(job.get("number"), "number", 10)
        content = _clean(job.get("content"), "content", MAX_TEXT, multiline=True)
        if not room:
            raise LabelError("Bitte ein Zimmer angeben.")
        lines = [[room, "large"]]
        if number:
            lines.append([tr(language, "Karton {number}", number=number), "medium"])
        lines += [[part, "small"] for part in content.split("\n") if part.strip()]
        return {"lines": lines, "style": "box"}
    if kind == "cable":
        text = _clean(job.get("text"), "text", 40)
        if not text:
            raise LabelError("Bitte eine Beschriftung angeben.")
        return {"lines": [[text, "medium"]], "style": "cable"}
    raise LabelError("„type“ muss date, name, text, wifi, spice, box, cable oder voice sein.")


def _font(size):
    for folder in FONT_DIRS:
        path = os.path.join(folder, "DejaVuSans-Bold.ttf")
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    raise RuntimeError("Schrift fehlt: bitte das Paket fonts-dejavu-core installieren.")


def _wrap(text, font, width):
    """Umbruch an Wörtern; zu lange Wörter werden hart getrennt."""
    rows, row = [], ""
    for word in text.split():
        candidate = f"{row} {word}".strip()
        if font.getlength(candidate) <= width:
            row = candidate
            continue
        if row:
            rows.append(row)
        while font.getlength(word) > width:
            cut = len(word)
            while cut > 1 and font.getlength(word[:cut]) > width:
                cut -= 1
            rows.append(word[:cut])
            word = word[cut:]
        row = word
    rows.append(row)
    return rows


def _fit(lines, width, factor, smallest=0.5):
    """Liefert [(zeile, schrift, höhe), ...] für die gegebene Breite."""
    rows = []
    for text, size_name in lines:
        full = size = int(SIZES[size_name] * factor)
        font = _font(size)
        # Lange Wörter erst verkleinern, dann umbrechen.
        longest = max(text.split() or [""], key=font.getlength)
        while size > max(full * smallest, 14) and font.getlength(longest) > width:
            size -= 2
            font = _font(size)
        rows += [(row, font, int(size * 1.25)) for row in _wrap(text, font, width)]
    return rows


def _height(rows):
    return sum(row[2] for row in rows)


def _draw(draw, rows, x, y, anchor="mm", fill=0):
    for text, font, height in rows:
        draw.text((x, y + height // 2), text, font=font, fill=fill, anchor=anchor)
        y += height
    return y


def _qr(data, scale, media, factor):
    matrix = segno.make(data, error="m", micro=False).matrix
    side = len(matrix)
    image = Image.new("L", (side, side))
    image.putdata([0 if cell else 255 for row in matrix for cell in row])
    # Unter 0,33 mm je Kästchen lesen Handys den Code nicht mehr zuverlässig.
    scale = max(math.ceil(0.33 * media.dpi / 25.4), round(scale * factor))
    return image.resize((side * scale, side * scale), Image.Resampling.NEAREST)


def _canvas(content, media):
    if media.height:
        if content > media.height:
            raise _TooTall
        height = media.height
    else:
        if content > MAX_HEIGHT:
            raise LabelError("Das Etikett wird zu lang. Bitte Text kürzen oder kleiner drucken.")
        height = max(content, media.min_length)
    image = Image.new("L", (media.width, height), 255)
    return image, ImageDraw.Draw(image), (height - content) // 2


def _render_box(label, media, factor):
    """Zimmer weiß auf Schwarz, damit es von Weitem auffällt."""
    margin = round(MARGIN * factor)
    usable = media.width - 2 * margin
    head, rest = _fit(label["lines"][:1], usable, factor), _fit(label["lines"][1:], usable, factor)
    band = _height(head) + margin
    image, draw, _ = _canvas(band + (_height(rest) + 2 * margin if rest else 0), media)
    if not rest:
        band = image.height
    draw.rectangle((0, 0, media.width, band - 1), fill=0)
    _draw(draw, head, media.width // 2, (band - _height(head)) // 2, fill=255)
    _draw(draw, rest, margin, band + margin, anchor="lm")
    return image


def _render_cable(label, media, factor):
    """Fähnchen: in der Mitte ums Kabel legen, der Text steht dann auf beiden Seiten."""
    margin = round(MARGIN * factor)
    gap = round(11 * media.dpi / 25.4)       # mm für das Kabel
    half = (media.width - gap) // 2
    rows = _fit(label["lines"], half - margin * 3 // 2, factor, 0.36)
    image, draw, offset = _canvas(_height(rows) + 2 * margin, media)
    for middle in (half // 2, media.width - half // 2):
        _draw(draw, rows, middle, offset + margin)
    for y in range(0, image.height, 16):     # Falzlinie
        draw.line((media.width // 2, y, media.width // 2, y + 7), fill=0, width=2)
    return image


def _render_plain(label, media, factor):
    margin, gap = round(MARGIN * factor), round(12 * factor)
    lines, beside = label["lines"], label.get("beside", ())
    code = _qr(label["qr"], label.get("scale", 6), media, factor) if label.get("qr") else None
    if code and media.height and media.width > 1.5 * media.height:
        # Flache Etiketten: QR-Code links, der ganze Text rechts daneben.
        left = 2 * margin + code.width + gap
        rows = _fit([*lines, *beside], media.width - left - margin, factor)
        image, draw, _ = _canvas(max(code.height, _height(rows)) + 2 * margin, media)
        image.paste(code, (margin + gap, (media.height - code.height) // 2))
        _draw(draw, rows, left, (media.height - _height(rows)) // 2, anchor="lm")
        return image
    rows = _fit(lines, media.width - 2 * margin, factor)
    content = _height(rows) + 2 * margin
    if code:
        left = 2 * margin + code.width + gap
        side = _fit(beside, media.width - left - margin, factor)
        band = max(code.height, _height(side))
        content += band + gap
    image, draw, offset = _canvas(content, media)
    y = _draw(draw, rows, media.width // 2, offset + margin)
    if code:
        y += gap
        image.paste(code, (margin + gap, y + (band - code.height) // 2))
        _draw(draw, side, left, y + (band - _height(side)) // 2, anchor="lm")
    return image


STYLES = {"plain": _render_plain, "box": _render_box, "cable": _render_cable}


def render(label, media=ROLL_62):
    """Zeichnet ein Etikett; auf festen Größen so klein wie nötig, aber noch lesbar."""
    draw = STYLES[label.get("style", "plain")]
    factor = min(1.4, max(0.7, media.width / WIDTH))
    smallest = 1.9 * media.dpi / 25.4 / SIZES["small"]    # kleine Schrift mindestens 1,9 mm
    while True:
        try:
            return draw(label, media, factor)
        except _TooTall:
            if factor <= smallest:
                raise LabelError("Das passt nicht auf dieses Etikett. Bitte Text kürzen.") from None
            factor = max(smallest, factor * 0.93)
