"""CUPS-Backend: reicht gerasterte Seiten an die Etiketten-App weiter.

CUPS ruft auf: frostikett Auftrag Benutzer Titel Kopien Optionen [Datei]
Nur die App spricht mit dem Drucker, deshalb stören sich PC- und Küchendruck nicht.
"""
import io
import json
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, ImageOps

from .labels import WIDTH
from .media import ROLL_62

URL = "http://127.0.0.1/internal/print-image"
AUTO_HEIGHT = 2700   # nur das Format „62 mm endlos“ ist länger und wird zugeschnitten
HEADER = 1796


def read_exact(stream, size):
    data = b""
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise ValueError("Druckdaten sind unvollständig.")
        data += chunk
    return data


def pages(stream):
    """Liest unkomprimiertes CUPS-Raster (Version 3) mit 8 Bit Graustufen."""
    sync = stream.read(4)
    if sync not in (b"3SaR", b"RaS3"):
        raise ValueError("Unbekanntes Rasterformat.")
    order = "<" if sync == b"3SaR" else ">"
    while first := stream.read(1):
        header = first + read_exact(stream, HEADER - 1)
        width, height, _, _, bits, line, _, space = struct.unpack_from(order + "8I", header, 372)
        if bits != 8 or space not in (0, 3, 18) or not 0 < width <= line <= 2000 or not 0 < height <= 4000:
            raise ValueError("Seitenformat wird nicht unterstützt.")
        image = Image.frombytes("L", (width, height), read_exact(stream, line * height), "raw", "L", line)
        yield ImageOps.invert(image) if space == 3 else image   # 3 = Schwarzanteil statt Helligkeit


def prepare(image):
    """Bringt die Seite auf Druckbreite; None bei leerer Seite."""
    box = image.point(lambda v: 255 if v < 250 else 0).getbbox()
    if box is None:
        return None
    if image.height > AUTO_HEIGHT:
        image = image.crop((0, max(0, box[1] - 12), image.width, min(image.height, box[3] + 12)))
    result = Image.new("L", (WIDTH, max(image.height, ROLL_62.min_length)), 255)
    result.paste(image, ((WIDTH - image.width) // 2, (result.height - image.height) // 2))
    return result


def send(image, title):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    request = urllib.request.Request(URL + "?" + urllib.parse.urlencode({"title": title}),
                                     buffer.getvalue(), {"Content-Type": "image/png"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=90) as response:
            return json.load(response)["message"]
    except urllib.error.HTTPError as exc:
        raise ValueError(json.load(exc).get("error", "Unbekannter Fehler.")) from None
    except OSError:
        raise ValueError("Die Etiketten-App antwortet nicht.") from None


def main(args):
    if not args:
        print('direct frostikett:/ "Frostikett" "Frostikett"')
        return 0
    stream = open(args[5], "rb") if len(args) > 5 else sys.stdin.buffer
    try:
        for number, page in enumerate(pages(stream), 1):
            image = prepare(page)
            if image is not None:
                print(f"INFO: {send(image, args[2])}", file=sys.stderr)
            print(f"PAGE: {number} 1", file=sys.stderr)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
