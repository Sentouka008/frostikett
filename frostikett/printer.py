"""Druckt auf Brother-QL-Druckern (direkt per USB) und auf allen anderen über CUPS."""
import glob
import io
import os
import re
import select
import subprocess
import threading
import time

from brother_ql.conversion import convert
from brother_ql.raster import BrotherQLRaster
from PIL import Image

from .i18n import UserError
from .media import MODELS, ROLL_62, Media, brother_media

PPD_FOLDER = "/etc/cups/ppd"
STATUS_REQUEST = b"\x00" * 200 + b"\x1b@" + b"\x1biS"
ERRORS_1 = {0: "Keine Etikettenrolle eingelegt", 1: "Etikettenrolle ist leer",
            2: "Abschneider klemmt", 4: "Drucker ist beschäftigt"}
ERRORS_2 = {0: "Falsche Etikettenrolle", 1: "Datenpuffer voll", 2: "Übertragungsfehler",
            4: "Abdeckung ist offen", 6: "Etikett wird nicht eingezogen", 7: "Systemfehler"}


class PrinterError(UserError):
    pass


class PrinterMissing(PrinterError):
    """Ausgeschaltet oder nicht angeschlossen; kein Fehler am Gerät."""


def raster(image, copies=1, dither=False, media=ROLL_62, model="QL-700"):
    qlr = BrotherQLRaster(model)
    qlr.exception_on_warning = True
    if media.rotate:
        image = image.rotate(90, expand=True)
    return convert(qlr=qlr, images=[image] * copies, label=media.id, rotate="0", threshold=70,
                   dither=dither, compress=False, red=media.red, cut=MODELS[model].cutting)


def parse_status(data):
    """Wertet die 32 Byte lange Statusantwort des Druckers aus."""
    if len(data) != 32 or data[:2] != b"\x80\x20":
        raise PrinterError("Unverständliche Antwort vom Drucker.")
    errors = [text for bit, text in ERRORS_1.items() if data[8] >> bit & 1]
    errors += [text for bit, text in ERRORS_2.items() if data[9] >> bit & 1]
    return {"errors": errors, "width": data[10], "media": data[11], "length": data[17],
            "kind": data[18]}


def check_media(status, model="QL-700", red=False):
    """Meldet Fehler, sonst das eingelegte Etikett."""
    if status["errors"]:
        raise PrinterError(status["errors"])
    return brother_media(status["width"], status["length"], model, red)


class Printer:
    """Brother QL. Modell und Rolle erkennt er selbst."""

    def __init__(self, device=None, red=False):
        self.device, self.red = device, red
        self.media = ROLL_62        # zuletzt gesehene Rolle, für die Vorschau
        self.model = "QL-700"
        self._lock = threading.Lock()

    @property
    def title(self):
        return f"Brother {self.model}"

    @staticmethod
    def _identity(device):
        try:
            with open(f"/sys/class/usbmisc/{os.path.basename(device)}/device/ieee1284_id", encoding="ascii",
                      errors="replace") as handle:
                return dict(part.split(":", 1) for part in handle.read().split(";") if ":" in part)
        except OSError:
            return {}

    def _find(self):
        """Gerätedatei; bei mehreren USB-Druckern die des Brother QL."""
        if self.device:
            return self.device
        other = None
        for device in sorted(glob.glob("/dev/usb/lp*")):
            identity = self._identity(device)
            maker = identity.get("MFG", identity.get("MANUFACTURER", ""))
            name = identity.get("MDL", identity.get("MODEL", "")).strip()
            if name in MODELS:
                self.model = name
                return device
            if maker.strip().lower() == "brother":
                other = name
        if other:
            raise PrinterError("Der Brother {model} wird nicht unterstützt.", model=other)
        return "/dev/usb/lp0"

    def _open(self):
        try:
            return os.open(self._find(), os.O_RDWR | os.O_NONBLOCK)
        except PermissionError:
            raise PrinterError("Keine Berechtigung für den Drucker (Gruppe lp fehlt).") from None
        except OSError:
            raise PrinterMissing("Drucker nicht gefunden. Ist er eingeschaltet, per USB verbunden "
                                 "und „Editor Lite“ aus?") from None

    @staticmethod
    def _write(fd, data, timeout):
        view, deadline = memoryview(data), time.monotonic() + timeout
        while view:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([], [fd], [], left)[1]:
                raise PrinterError("Der Drucker nimmt keine Daten an.")
            try:
                view = view[os.write(fd, view[:8192]):]
            except BlockingIOError:
                time.sleep(0.02)

    @staticmethod
    def _read_status(fd, timeout):
        """Nächste Statusantwort oder None nach Ablauf der Zeit."""
        buffer, deadline = b"", time.monotonic() + timeout
        while len(buffer) < 32:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            if select.select([fd], [], [], min(left, 0.2))[0]:
                try:
                    chunk = os.read(fd, 32 - len(buffer))
                except BlockingIOError:
                    chunk = b""
                if chunk:
                    buffer += chunk
                    continue
            time.sleep(0.05)
        return parse_status(buffer)

    def _query(self, fd):
        while self._read_status(fd, 0.1):   # alte Antworten verwerfen
            pass
        self._write(fd, STATUS_REQUEST, 5)
        status = self._read_status(fd, 3)
        if status is None:
            raise PrinterError("Der Drucker antwortet nicht.")
        return status

    def _session(self, action):
        if not self._lock.acquire(timeout=30):
            raise PrinterError("Der Drucker ist noch beschäftigt. Bitte gleich noch einmal versuchen.")
        try:
            fd = self._open()
            try:
                return action(fd)
            except OSError as exc:
                raise PrinterError("Verbindung zum Drucker unterbrochen. Bitte prüfen, ob das "
                                   "Etikett schon gedruckt wurde.") from exc
            finally:
                os.close(fd)
        finally:
            self._lock.release()

    def _ready(self, fd):
        self.media = check_media(self._query(fd), self.model, self.red and MODELS[self.model].two_color)
        return self.media

    def check(self):
        return self._session(self._ready)

    def print(self, draw, copies=1, dither=False):
        """`draw` bekommt das eingelegte Etikett und liefert das Bild dazu.

        True = Drucker hat den Druck bestätigt, False = gesendet, aber unbestätigt.
        """
        def action(fd):
            media = self._ready(fd)
            data = raster(draw(media), copies, dither, media, self.model)
            self._write(fd, data, 30 + 10 * copies)
            done, deadline = 0, time.monotonic() + 15 + 10 * copies
            while done < copies:
                left = deadline - time.monotonic()
                status = self._read_status(fd, left) if left > 0 else None
                if status is None:
                    return False
                if status["errors"] or status["kind"] == 2:
                    raise PrinterError(status["errors"] or ["Unbekannter Druckerfehler"])
                if status["kind"] == 1:
                    done += 1
            return True

        return self._session(action)


def _run(*command, data=None):
    try:
        return subprocess.run(command, input=data, capture_output=True, timeout=20,
                              env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise PrinterError("CUPS antwortet nicht.") from None


def read_ppd(path):
    """Etikettengrößen und Auflösung eines CUPS-Treibers: ({id: Media}, Standardgröße)."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    found = re.search(r"^\*DefaultResolution:\s*(\d+)(?:x\d+)?dpi", text, re.M)
    dpi = int(found[1]) if found else 300
    names = dict(re.findall(r"^\*PageSize\s+([^/:\s]+)(?:/([^:]*))?:", text, re.M))
    sizes = {}
    for name, width, height in re.findall(r'^\*PaperDimension\s+([^/:\s]+)[^:]*:\s*"\s*([\d.]+)\s+([\d.]+)', text, re.M):
        mm = [round(float(v) / 72 * 25.4) for v in (width, height)]
        dots = [round(float(v) / 72 * dpi) for v in (width, height)]
        # Blattgrößen und Winziges weglassen, es geht um Etiketten.
        if name in names and not name.startswith("Custom") and min(mm) >= 15 and max(mm) <= 260 and min(mm) <= 110:
            sizes[name] = Media(name, max(dots), min(dots), (max(mm), min(mm)), dpi=dpi, rotate=dots[1] > dots[0])
    found = re.search(r"^\*DefaultPageSize:\s*(\S+)", text, re.M)
    default = found[1] if found and found[1] in sizes else next(iter(sizes), None)
    return sizes, default


def cups_printers():
    """Andere Etikettendrucker, die in CUPS eingerichtet sind."""
    own = {m[1] for line in _run("lpstat", "-v").stdout.decode(errors="replace").splitlines()
           if (m := re.match(r"device for (\S+): frostikett:", line))}
    result = {}
    for path in sorted(glob.glob(f"{PPD_FOLDER}/*.ppd")):
        queue = os.path.basename(path)[:-4]
        try:
            sizes, default = read_ppd(path)
        except OSError:
            continue
        if queue not in own and sizes:
            result[queue] = (sizes, default)
    return result


class CupsPrinter:
    """Jeder Drucker mit CUPS-Treiber. Was gerade eingelegt ist, kann Linux hier nicht erkennen."""

    def __init__(self, queue, size):
        self.queue, self.title = queue, queue
        try:
            self.media = read_ppd(f"{PPD_FOLDER}/{queue}.ppd")[0].get(size, ROLL_62)
        except OSError:
            self.media = ROLL_62
        self._lock = threading.Lock()

    def check(self):
        state = _run("lpstat", "-p", self.queue)
        if state.returncode:
            raise PrinterMissing("Die Warteschlange „{queue}“ gibt es in CUPS nicht.", queue=self.queue)
        lines = state.stdout.decode(errors="replace").splitlines()
        if lines and " disabled " in lines[0]:
            reason = lines[1].strip() if len(lines) > 1 else "?"
            raise PrinterError("Die Warteschlange „{queue}“ ist angehalten: {reason}", queue=self.queue, reason=reason)
        return self.media

    def print(self, draw, copies=1, dither=False):
        with self._lock:
            media = self.check()
            image = draw(media)
            if media.rotate:
                image = image.rotate(90, expand=True)
            # Ein Bit je Punkt: bleibt scharf, auch die Kästchen der QR-Codes.
            image = image.convert("1", dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE)
            buffer = io.BytesIO()
            image.save(buffer, "PDF", resolution=media.dpi)
            sent = _run("lp", "-d", self.queue, "-n", str(copies), "-o", f"PageSize={media.id}",
                        "-o", "print-scaling=none", "-t", "Frostikett", "-", data=buffer.getvalue())
            found = re.search(rb"request id is (\S+)", sent.stdout)
            if sent.returncode or not found:
                raise PrinterError("Drucken über CUPS ist fehlgeschlagen: {reason}",
                                   reason=sent.stderr.decode(errors="replace").strip()[:200] or "?")
            job, deadline = found[1].decode(), time.monotonic() + 15 + 5 * copies
            while time.monotonic() < deadline:
                waiting = _run("lpstat", "-W", "not-completed", "-o", self.queue).stdout.decode(errors="replace")
                if job not in {line.split(" ", 1)[0] for line in waiting.splitlines()}:
                    return True
                self._stopped(job)
                time.sleep(0.5)
            return False

    def _stopped(self, job):
        try:
            self.check()
        except PrinterError:
            _run("cancel", job)      # sonst käme das Etikett irgendwann später heraus
            raise


class SimulatedPrinter:
    """Zum Ausprobieren ohne Drucker: speichert das letzte Etikett als PNG."""
    title = "Simulation"

    def __init__(self, path, media=ROLL_62):
        self.path, self.media = path, media

    def check(self):
        return self.media

    def print(self, draw, copies=1, dither=False):
        image = draw(self.media)
        if self.media.id == ROLL_62.id:
            raster(image, copies, dither)
        image.save(self.path)
        return True


def make_printer(settings, device=None):
    if settings.get("type") == "cups":
        return CupsPrinter(settings["queue"], settings["size"])
    return Printer(device, settings.get("red", False))
