"""Aufträge drucken und den Vorrat führen; genutzt von Webseite, Webhook und MQTT."""
import os
import socket
from datetime import date, datetime

from .labels import (DATE, LabelError, build_label, date_label, parse_copies, parse_spoken,
                     plan_date, render, uses_today, MONTH)
from .i18n import UserError, tr
from .printer import PrinterError, make_printer

TIMESYNC_FILE = "/run/systemd/timesync/synchronized"
LABEL_KEYS = ("lines", "beside", "qr", "scale", "style")


def own_address(port):
    """Adresse dieses Geräts im Heimnetz. Es wird dabei nichts gesendet."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            host = probe.getsockname()[0]
        except OSError:
            host = socket.gethostname() + ".local"
    return f"http://{host}" + ("" if port == 80 else f":{port}")


class Desk:
    def __init__(self, store, printer=None, require_timesync=False, url=None, port=80, device=None):
        self.store, self.device = store, device
        self.fixed = printer is not None      # Simulation: Einstellungen ändern den Drucker nicht
        self.printer = printer or make_printer(store.get("printer"), device)
        self.require_timesync, self.url, self.port = require_timesync, url, port
        self.on_change = lambda: None

    @property
    def language(self):
        return self.store.get("language") or "en"

    def t(self, text, **values):
        return tr(self.language, text, **values)

    def use_printer(self, settings):
        self.store.set(printer=settings)
        if not self.fixed:
            self.printer = make_printer(settings, self.device)
        self.changed()

    def printer_state(self):
        """Prüft den Drucker und beschreibt ihn."""
        media = self.printer.check()
        return self.t("{printer} ist bereit, Etiketten: {media}.", printer=self.printer.title,
                      media=media.title.translate(self.language))

    def _foods(self):
        """Lebensmittel gehören zum Vorrat und gelten nur, wenn er eingeschaltet ist."""
        return self.store.get("foods") if self.store.get("stock_on") else []

    def changed(self):
        self.on_change()

    # Drucken

    def _plan(self, job):
        """Datumsauftrag als Plan, sonst None. Der Plan sagt, ob das Etikett in den Vorrat kommt."""
        if job.get("type") == "voice":
            job = {**parse_spoken(job.get("text"), self.store.get("presets"), self.store.get("places")),
                   **{key: job[key] for key in ("track", "place") if key in job}}
        if job.get("type") != "date":
            return None
        plan = plan_date(job, self.store.get("presets"), self._foods())
        plan["track"] = self.store.get("stock_on") and bool(plan["item"]) and job.get("track", True) is not False
        places = self.store.get("places")
        if job.get("place") is not None:
            plan["place"] = self._place(job["place"])
        elif plan["place"] not in places:
            plan["place"] = ""
        return plan

    def _place(self, wanted):
        """Lagerort in der gespeicherten Schreibweise; leer heißt keiner."""
        places = self.store.get("places")
        name = wanted.strip() if isinstance(wanted, str) else None
        found = "" if name == "" else next((p for p in places if name and p.casefold() == name.casefold()), None)
        if found is None:
            raise LabelError("Unbekannter Lagerort „{name}“. Möglich: {known}", name=str(wanted)[:40], known=", ".join(places))
        return found

    def _label(self, job, plan, number):
        if plan is None:
            return build_label(job, self.store.get("presets"), self._foods(),
                               self.store.get("wifi"), language=self.language)
        if not plan["track"]:
            return date_label(plan, language=self.language)
        address = (self.url or own_address(self.port)).rstrip("/")
        return date_label(plan, number, f"{address}/v/{number}", self.language)

    def preview(self, job):
        label = self._label(job, self._plan(job), self.store.get("stock_number") + 1)
        text = ", ".join(t for t, _ in [*label["lines"], *label.get("beside", [])] if t)
        return text, render(label, self.printer.media)

    def print_job(self, job, source):
        copies = parse_copies(job)
        if self.require_timesync and uses_today(job) and not os.path.exists(TIMESYNC_FILE):
            raise PrinterError("Die Uhr ist nach dem Start noch nicht gestellt, das Datum könnte falsch "
                               "sein. Bitte kurz warten.")
        plan = self._plan(job)
        number = self.store.next_stock_number() if plan and plan["track"] else None
        label = self._label(job, plan, number)
        result = self._output(label, copies, source, private=job.get("type") == "wifi")
        if number:
            self.store.add_stock({
                "id": number, "item": plan["item"], "title": plan["title"],
                "printed": plan["printed"].isoformat(),
                "until": plan["until"].isoformat() if plan["until"] else None,
                "count": copies, "copies": copies, "place": plan["place"], "log": []})
            result["stock"] = number
            self.changed()
        return result

    def print_image(self, image, title):
        # Fotos rastern, Text und QR-Codes mit harten Kanten drucken.
        greys = sum(image.histogram()[48:208]) / (image.width * image.height)
        return self._output({"lines": [[title, "small"]]}, 1, "Netzwerkdrucker", self._page(image),
                            dither=greys > 0.08)

    @staticmethod
    def _page(image):
        def draw(media):
            if media.height or media.width != image.width:
                raise PrinterError("Der Netzwerkdrucker braucht eine 62-mm-Endlosrolle.")
            return image
        return draw

    def reprint(self, wanted):
        entry = next((h for h in self.store.get("history") if h["id"] == wanted), None)
        if entry is None:
            raise LabelError("Dieser Eintrag ist nicht mehr vorhanden.")
        if entry.get("image"):
            raise LabelError("Dieses Etikett lässt sich hier nicht nachdrucken.")
        return self._output({k: entry[k] for k in LABEL_KEYS if k in entry}, 1, "Nachdruck")

    def _output(self, label, copies, source, page=None, dither=False, private=False):
        """`private`: nicht nachdruckbar, damit kein Passwort im Verlauf landet."""
        try:
            confirmed = self.printer.print(page or (lambda media: render(label, media)), copies, dither=dither)
        except UserError:
            self.changed()        # Home Assistant soll den Fehler gleich sehen
            raise
        kept = {"lines": label["lines"]} if private else label
        self.store.add_history({"time": datetime.now().strftime(DATE[self.language] + " %H:%M"), **kept,
                                "copies": copies, "source": source,
                                "image": page is not None or private})
        message = self.t("Gedruckt.") if confirmed else self.t(
            "An den Drucker gesendet, aber nicht bestätigt. Bitte am Drucker nachsehen.")
        return {"ok": True, "confirmed": confirmed, "message": message}

    # Vorrat

    def _view(self, entry):
        until = date.fromisoformat(entry["until"]) if entry["until"] else None
        days = (until - date.today()).days if until else None
        if days is None:
            left = self.t("Ohne Ablaufdatum")
        elif days < 0:
            left = self.t("Seit gestern abgelaufen") if days == -1 else \
                self.t("Seit {days} Tagen abgelaufen", days=-days)
        else:
            left = self.t({0: "Läuft heute ab", 1: "Läuft morgen ab"}.get(days, "Läuft in {days} Tagen ab"), days=days)
        printed = date.fromisoformat(entry["printed"]).strftime(DATE[self.language])
        entry = {key: value for key, value in entry.items() if key != "log"}
        return {"place": "", **entry, "days_left": days, "left": left,
                "since": f"{entry['title'] or self.t('Gedruckt')} {printed}", "printed_text": printed,
                "until_text": until.strftime(DATE[self.language]) if until else None}

    def stock(self):
        """Vorhandenes, was zuerst abläuft steht vorn. Ausgeschaltet ist die Liste leer."""
        if not self.store.get("stock_on"):
            return []
        rows = [self._view(e) for e in self.store.get("stock") if e["count"]]
        return sorted(rows, key=lambda e: (e["until"] is None, e["until"] or "", e["id"]))

    def expiring(self):
        soon = self.store.get("soon")
        return [e for e in self.stock() if e["days_left"] is not None and e["days_left"] <= soon]

    def stock_groups(self):
        soon = self.store.get("soon")
        groups = {"Abgelaufen": [], "Bald verbrauchen": [], "Noch haltbar": [], "Ohne Ablaufdatum": []}
        for entry in self.stock():
            days = entry["days_left"]
            name = "Ohne Ablaufdatum" if days is None else "Abgelaufen" if days < 0 else \
                "Bald verbrauchen" if days <= soon else "Noch haltbar"
            groups[name].append(entry)
        return {name: rows for name, rows in groups.items() if rows}

    def find_stock(self, number):
        entry = next((e for e in self.store.get("stock") if e["id"] == number), None)
        return self._view(entry) if entry else None

    def change_stock(self, number, by):
        entry = self.store.change_stock(number, by)
        if entry is None:
            raise LabelError("Dieses Etikett steht nicht im Vorrat.")
        self.changed()
        return {"ok": True, "count": entry["count"], "item": entry["item"]}

    def move_stock(self, number, place):
        if self.store.move_stock(number, self._place(place)) is None:
            raise LabelError("Dieses Etikett steht nicht im Vorrat.")
        self.changed()
        return {"ok": True}

    def stats(self):
        """Die letzten zwölf Monate, neueste zuerst, und ihre Summe."""
        rows = [{"month": date.fromisoformat(month + "-01").strftime(MONTH[self.language]), **row}
                for month, row in sorted(self.store.get("stats").items(), reverse=True)[:12]]
        total = {key: sum(row[key] for row in rows) for key in ("added", "used", "late")}
        done = total["used"] + total["late"]
        return {"rows": rows, **total, "percent": round(100 * total["used"] / done) if done else None}
