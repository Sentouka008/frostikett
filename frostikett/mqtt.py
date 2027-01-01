"""Verbindung zu Home Assistant über MQTT: Zustand melden und Druckaufträge annehmen."""
import json
import logging
import queue
import threading
import time

import paho.mqtt.client as mqtt

from . import __version__
from .i18n import Text, UserError, tr
from .labels import LabelError
from .printer import PrinterMissing

log = logging.getLogger("frostikett.mqtt")
PREFIX = "frostikett"
ONLINE, PRINTER, STOCK, SOON = (f"{PREFIX}/{t}" for t in ("online", "printer", "stock", "expiring"))
COMMAND, ANSWER = f"{PREFIX}/print", f"{PREFIX}/result"
DISCOVERY = "homeassistant/device/frostikett/config"
INTERVAL = 30


def discovery(language, model, stock_on=True):
    def part(platform, key, name, topic, **more):
        return {"platform": platform, "unique_id": f"frostikett_{key}", "name": tr(language, name),
                "default_entity_id": f"{platform}.frostikett_{key}", "state_topic": topic, **more}
    stock = {
        "stock": part("sensor", "stock", "Vorrat", STOCK, icon="mdi:fridge-outline",
                       value_template="{{ value_json.count }}", json_attributes_topic=STOCK,
                       unit_of_measurement=tr(language, "Stück")),
        "expiring": part("sensor", "expiring", "Läuft bald ab", SOON, icon="mdi:calendar-alert",
                       value_template="{{ value_json.count }}", json_attributes_topic=SOON,
                       unit_of_measurement=tr(language, "Stück")),
    }
    if not stock_on:        # nur die Plattform anzugeben entfernt die Entität in Home Assistant
        stock = {key: {"platform": "sensor"} for key in stock}
    return {
        "device": {"identifiers": ["frostikett"], "name": tr(language, "Etikettendrucker"), "model": model},
        "origin": {"name": "Frostikett", "sw": __version__, "url": "https://github.com/Sentouka008/frostikett"},
        "availability_topic": ONLINE,
        "components": {
            "problem": part("binary_sensor", "problem", "Problem", PRINTER, device_class="problem",
                            value_template="{{ value_json.problem }}", entity_category="diagnostic"),
            "status": part("sensor", "status", "Status", PRINTER, icon="mdi:printer",
                           value_template="{{ value_json.text }}", entity_category="diagnostic"),
            **stock,
        },
    }


def summary(rows):
    """Anzahl und Liste; gekürzt, weil Home Assistant höchstens 16 KB Attribute speichert."""
    return {"count": sum(r["count"] for r in rows),
            "items": [{"id": r["id"], "item": r["item"], "count": r["count"],
                       "place": r["place"], "best_before": r["until"], "days_left": r["days_left"]} for r in rows[:60]],
            "text": "\n".join(f"{r['item']}{' (' + r['place'] + ')' if r['place'] else ''}: {r['left'][0].lower() + r['left'][1:]}" for r in rows[:15])}


class Bridge:
    def __init__(self, desk):
        self.desk = desk
        self.state, self.bad = Text("Nicht eingerichtet."), False
        self._queue = queue.Queue()
        self._sent = {}
        self._client = None
        self._lock = threading.Lock()
        desk.on_change = lambda: self._queue.put(None)
        threading.Thread(target=self._work, daemon=True).start()

    def restart(self):
        """Übernimmt die gespeicherten Zugangsdaten."""
        settings = self.desk.store.get("mqtt")
        with self._lock:
            old, self._client = self._client, None
            if old:
                old.publish(ONLINE, "offline", retain=True)
                old.disconnect()
                old.loop_stop()
            if not settings["host"]:
                self.state, self.bad = Text("Nicht eingerichtet."), False
                return
            self.state, self.bad = Text("Verbindung wird aufgebaut …"), False
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            if settings["user"]:
                client.username_pw_set(settings["user"], settings["password"])
            client.will_set(ONLINE, "offline", retain=True)
            client.reconnect_delay_set(2, 60)
            client.on_connect = self._connected
            client.on_connect_fail = lambda c, u: self._note(c, "MQTT-Server ist nicht erreichbar.")
            client.on_disconnect = self._disconnected
            client.on_message = self._message
            client.connect_async(settings["host"], settings["port"], keepalive=30)
            self._client = client        # vor dem Start, die Rückrufe vergleichen damit
            client.loop_start()

    @property
    def connected(self):
        client = self._client
        return bool(client and client.is_connected())

    def _note(self, client, text, bad=True, **values):
        if client is self._client:
            self.state, self.bad = Text(text, **values), bad

    def _connected(self, client, userdata, flags, reason, properties):
        if client is not self._client:
            return
        if reason.is_failure:
            refused = reason.getName() in ("Not authorized", "Bad user name or password")
            self._note(client, "Benutzer oder Passwort für MQTT ist falsch." if refused
                       else "MQTT-Server lehnt ab: {reason}", reason=str(reason))
            return
        self._note(client, "Mit Home Assistant verbunden.", bad=False)
        client.subscribe(COMMAND)
        self._sent.clear()
        client.publish(ONLINE, "online", retain=True)
        self._queue.put(None)

    def _disconnected(self, client, userdata, flags, reason, properties):
        if reason.is_failure and not self.bad:
            self._note(client, "Verbindung zum MQTT-Server unterbrochen.")

    def _message(self, client, userdata, message):
        # Gespeicherte Nachrichten wären alte Aufträge und würden erneut gedruckt.
        if not message.retain and len(message.payload) <= 10000:
            self._queue.put(message.payload)

    def _work(self):
        while True:
            try:
                command = self._queue.get(timeout=INTERVAL)
            except queue.Empty:
                command = None
            try:
                if command is not None:
                    self._print(command)
                if self.connected:
                    self._report()
            except Exception:            # der Arbeiter darf nie stehen bleiben
                log.exception("MQTT")

    def _print(self, payload):
        started, key = time.monotonic(), None
        try:
            job = json.loads(payload)
            if not isinstance(job, dict):
                raise LabelError("Es wird ein JSON-Objekt erwartet.")
            key = job.pop("request", None)
            answer = self.desk.print_job(job, "Home Assistant")
        except UserError as exc:
            answer = {"ok": False, "message": exc.translate(self.desk.language)}
        except ValueError:
            answer = {"ok": False, "message": self.desk.t("Der Auftrag ist kein gültiges JSON.")}
        except Exception:
            log.exception("Druckauftrag")
            answer = {"ok": False, "message": self.desk.t("Auf dem Pi ist ein Fehler aufgetreten.")}
        # Home Assistant braucht einen Moment, bis es auf die Antwort wartet.
        time.sleep(max(0, 0.7 - (time.monotonic() - started)))
        if self._client:
            self._client.publish(ANSWER, json.dumps({**answer, "request": key}, ensure_ascii=False))

    def _report(self):
        self._send(DISCOVERY, discovery(self.desk.language, self.desk.printer.title,
                                        self.desk.store.get("stock_on")))
        self._send(STOCK, summary(self.desk.stock()))
        self._send(SOON, summary(self.desk.expiring()))
        try:
            self.desk.printer.check()
            state = {"problem": "OFF", "text": self.desk.t("Bereit")}
        except PrinterMissing:
            state = {"problem": "OFF", "text": self.desk.t("Ausgeschaltet")}
        except UserError as exc:
            state = {"problem": "ON", "text": exc.translate(self.desk.language).rstrip(".")[:250]}
        self._send(PRINTER, state)

    def _send(self, topic, data):
        text = json.dumps(data, ensure_ascii=False)
        if self._sent.get(topic) != text:
            self._client.publish(topic, text, retain=True)
            self._sent[topic] = text
