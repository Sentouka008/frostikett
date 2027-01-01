import ast
import glob
import io
import json
import os
import pty
import re
import subprocess
import struct
import threading
import tty
from datetime import date, timedelta

import pytest

from PIL import Image, ImageDraw

from frostikett import core, cups_backend, mqtt, printer as printer_module
from frostikett.core import Desk
from frostikett.i18n import EN, UserError
from frostikett.media import MODELS, ROLL_62, brother_media
from frostikett.labels import LabelError, WIDTH, build_label, date_label, parse_spoken, render
from frostikett.printer import CupsPrinter, Printer, PrinterError, PrinterMissing, SimulatedPrinter, raster, read_ppd
from frostikett.store import DEFAULT_PRESETS, ENGLISH, Store
from frostikett.web import create_app, set_password

DAY = date(2027, 1, 31)


def status(kind=0, err1=0, err2=0, width=62, length=0):
    data = bytearray(32)
    data[0:2] = b"\x80\x20"
    data[8], data[9], data[10], data[11], data[17], data[18] = err1, err2, width, 0x0A, length, kind
    return bytes(data)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path)
    set_password(s, "geheim123")
    s.set(setup=True, language="de")
    return s


@pytest.fixture
def client(store, tmp_path):
    return create_app(Desk(store, SimulatedPrinter(tmp_path / "x.png"), url="http://pi")).test_client()


def login(client):
    assert client.post("/admin/login", data={"password": "geheim123"}).status_code == 302


def test_lines():
    presets = [{**DEFAULT_PRESETS[1], "days": 30}]
    lines = build_label({"type": "date", "preset": "eingefroren", "item": "Hack"}, presets, today=DAY)["lines"]
    assert [l[0] for l in lines] == ["Hack", "Eingefroren", "31.01.2027", "Haltbar bis 02.03.2027"]
    assert build_label({"type": "name", "name": "Ömer"}, [], today=DAY)["lines"] == [["Ömer", "large"]]


@pytest.mark.parametrize("job", [{}, {"type": "text", "text": " "}, {"type": "text", "text": 5},
                                 {"type": "text", "text": "x" * 301}, {"type": "name"},
                                 {"type": "date", "preset": "nix"}, {"type": "text", "text": "a", "size": "xl"},
                                 {"type": "wifi"}, {"type": "spice"}, {"type": "box"}, {"type": "cable"},
                                 {"type": "date", "days": -1}, {"type": "date", "days": "3"}])
def test_bad_jobs(job):
    with pytest.raises(LabelError):
        build_label(job, DEFAULT_PRESETS, today=DAY)


def test_render_stays_inside():
    image = render({"lines": [["Donaudampfschifffahrtsgesellschaftskapitän", "large"], ["kurz", "small"]]})
    left, _, right, _ = image.point(lambda v: 255 - v).getbbox()
    assert image.width == WIDTH and left >= 20 and right <= WIDTH - 20
    with pytest.raises(LabelError):
        render({"lines": [["x", "large"]] * 50})


def test_raster_pages():
    data = raster(render({"lines": [["Test", "large"]]}), 2)
    assert data.count(b"\x1biz") == 2 and data.endswith(b"\x1a")


def fake_printer(replies):
    """Pseudo-Terminal als Drucker: erste Antwort auf die Abfrage, der Rest nach dem Druck."""
    master, slave = pty.openpty()
    tty.setraw(slave)
    received = bytearray()

    def work():
        asked = False
        while True:
            try:
                received.extend(os.read(master, 4096))
            except OSError:
                return
            if not asked and received.endswith(b"\x1biS"):
                asked = True
                os.write(master, replies[0])
            elif received.endswith(b"\x1a"):
                for reply in replies[1:]:
                    os.write(master, reply)
                return
    threading.Thread(target=work, daemon=True).start()
    return Printer(os.ttyname(slave)), received


def test_print_protocol():
    image = render({"lines": [["Test", "large"]]})
    printer, received = fake_printer([status(), status(6), status(1), status(6)])
    assert printer.print(lambda media: image) is True
    assert received.endswith(raster(image))


@pytest.mark.parametrize("reply,text", [(status(err1=2), "leer"), (status(err2=16), "offen"),
                                        (status(width=29), "schmal"), (status(width=99), "nicht unterstützt")])
def test_printer_refuses(reply, text):
    printer, received = fake_printer([reply])
    with pytest.raises(UserError, match=text):
        printer.print(lambda media: render({"lines": [["Test", "large"]]}))
    assert not received.endswith(b"\x1a")


def test_error_while_printing():
    printer, _ = fake_printer([status(), status(2, err1=2)])
    with pytest.raises(PrinterError, match="leer"):
        printer.print(lambda media: render({"lines": [["Test", "large"]]}))


def test_printer_missing():
    with pytest.raises(PrinterError, match="nicht gefunden"):
        Printer("/dev/gibt-es-nicht").check()


def test_kitchen(client, store):
    assert "Eingefroren" in client.get("/").text
    assert client.post("/print", json={"type": "date", "preset": "heute"}).json["ok"]
    assert store.get("history")[0]["source"] == "Küche"
    assert client.post("/print", json={"type": "text", "text": "a", "copies": 99}).status_code == 400
    assert client.post("/print", data='{"type":"date"}', content_type="text/plain").status_code == 415
    assert client.get("/print").status_code == 405


def test_api_token(client, store):
    job = {"type": "text", "text": "Hallo"}
    assert client.post("/api/print", json=job).status_code == 401
    assert client.post("/api/print", json=job, headers={"Authorization": "Bearer ä"}).status_code == 401
    good = {"Authorization": "Bearer " + store.get("token")}
    assert client.post("/api/print", json=job, headers=good).status_code == 200
    assert client.get("/api/options", headers=good).json["max_copies"] == 10


def test_admin(client, store):
    assert store.get("token") not in client.get("/admin").text
    for path in ("language", "printer", "stock", "setup-done", "foods", "wifi", "mqtt", "presets", "names", "reprint", "token", "password"):
        assert client.post(f"/admin/{path}", json={}).status_code == 401
    login(client)
    assert store.get("token") in client.get("/admin").text
    saved = client.post("/admin/presets", json={"presets": [
        {"id": "", "button": "Geöffnet", "title": "x", "days": 3}] * 2}).json["presets"]
    assert [p["id"] for p in saved] == ["geoeffnet", "geoeffnet-2"]
    assert saved[0]["color"] == "green"
    assert client.post("/admin/presets", json={"presets": [
        {"button": "x", "days": 0, "color": "rot\"><b>"}]}).status_code == 400
    assert client.post("/admin/names", json={"names": ["A", " A ", ""]}).json["names"] == ["A"]
    client.post("/print", json={"type": "name", "name": "A"})
    assert client.post("/admin/reprint", json={"id": 1}).status_code == 200
    assert client.get("/admin/status").status_code == 200


def test_password_change_ends_other_sessions(client, store):
    login(client)
    set_password(store, "neues-passwort")
    assert client.get("/admin/status").status_code == 401


def test_login_lockout(client):
    for _ in range(5):
        assert client.post("/admin/login", data={"password": "x"}).status_code == 401
    assert client.post("/admin/login", data={"password": "geheim123"}).status_code == 429


def test_unsynced_clock_blocks_dates(store, tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TIMESYNC_FILE", str(tmp_path / "fehlt"))
    client = create_app(Desk(store, SimulatedPrinter(tmp_path / "x.png"), True)).test_client()
    assert client.post("/print", json={"type": "date"}).status_code == 503
    assert client.post("/print", json={"type": "text", "text": "a"}).status_code == 200


def test_store_survives_restart(store, tmp_path):
    store.set(names=["Ä"])
    assert Store(tmp_path).get("names") == ["Ä"]
    assert (tmp_path / "frostikett.json").stat().st_mode & 0o077 == 0


def cups_raster(images, space=18):
    data = b"3SaR"
    for image in images:
        header = bytearray(1796)
        struct.pack_into("<8I", header, 372, image.width, image.height, 0, 8, 8, image.width, 0, space)
        data += bytes(header) + image.tobytes()
    return io.BytesIO(data)


def page(height, box=(100, 400, 300, 500)):
    image = Image.new("L", (696, height), 255)
    if box:
        ImageDraw.Draw(image).rectangle(box, fill=0)
    return image


def test_cups_pages():
    fixed, auto, empty = cups_backend.pages(cups_raster([page(1000), page(2883), page(1000, None)]))
    assert cups_backend.prepare(fixed).size == (696, 1000)
    assert cups_backend.prepare(auto).size == (696, 200)
    assert cups_backend.prepare(empty) is None
    inverted = next(cups_backend.pages(cups_raster([page(300, None)], space=3)))
    assert inverted.getextrema() == (0, 0)
    for broken in (b"", b"abcd", cups_raster([page(300)]).read()[:-5]):
        with pytest.raises(ValueError):
            list(cups_backend.pages(io.BytesIO(broken)))


def test_print_image(client, store):
    def post(image, **kw):
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        return client.post("/internal/print-image?title=Logo", data=buffer.getvalue(),
                           content_type=kw.pop("content_type", "image/png"), **kw)
    assert post(page(600)).json["ok"]
    assert store.get("history")[0]["lines"] == [["Logo", "small"]]
    assert post(page(600), environ_base={"REMOTE_ADDR": "192.168.1.20"}).status_code == 403
    assert post(page(600), content_type="text/plain").status_code == 400
    assert post(page(5000)).status_code == 400
    assert client.post("/internal/print-image", data=b"x", content_type="image/png").status_code == 400
    login(client)
    assert client.post("/admin/reprint", json={"id": 1}).status_code == 400


@pytest.mark.parametrize("text,item,preset", [
    ("Bolognese, eingefroren", "Bolognese", "eingefroren"), ("milch geöffnet", "Milch", "geoeffnet"),
    ("Eingefroren: Suppe.", "Suppe", "eingefroren"), ("Hackfleisch", "Hackfleisch", None),
    ("eingefroren", "", "eingefroren"), ("Uneingefrorenes", "Uneingefrorenes", None)])
def test_spoken(text, item, preset):
    job = parse_spoken(text, DEFAULT_PRESETS)
    assert (job["item"], job.get("preset")) == (item, preset)
    with pytest.raises(LabelError):
        parse_spoken(" , ", DEFAULT_PRESETS)


def test_food_days_win():
    foods = [{"name": "Hackfleisch", "preset": "eingefroren", "days": 90}]
    def texts(**job):
        return " ".join(l[0] for l in build_label({"type": "date", **job}, DEFAULT_PRESETS, foods, today=DAY)["lines"])
    assert "Eingefroren" in texts(item="hackfleisch") and "01.05.2027" in texts(item="hackfleisch")
    assert "Haltbar" not in texts(item="Hackfleisch", preset="geoeffnet")
    assert "02.02.2027" in texts(item="Hackfleisch", days=2)


def read_qr(image):
    cv2 = pytest.importorskip("cv2")
    import numpy
    return cv2.QRCodeDetector().detectAndDecode(numpy.array(image))[0]


def test_more_labels():
    wifi = {"ssid": 'Gast;"1"', "password": "a\\b:c,d12"}
    label = build_label({"type": "wifi"}, DEFAULT_PRESETS, wifi=wifi)
    assert label["qr"] == 'WIFI:T:WPA;S:Gast\\;\\"1\\";P:a\\\\b\\:c\\,d12;;'
    assert read_qr(render(label)) == label["qr"]
    for job in ({"type": "spice", "name": "Paprika", "with_date": True}, {"type": "cable", "text": "Router"},
                {"type": "box", "room": "Küche", "number": "4", "content": "Töpfe\nPfannen"}, {"type": "box", "room": "Bad"}):
        image = render(build_label(job, DEFAULT_PRESETS))
        assert image.width == WIDTH and image.height >= 200 and image.getextrema() == (0, 255)


def test_stock(client, store, tmp_path):
    made = client.post("/print", json={"type": "date", "item": "Hackfleisch", "copies": 2}).json
    assert made["stock"] == 1
    assert read_qr(Image.open(tmp_path / "x.png")) == "http://pi/v/1"
    assert "Hackfleisch" in client.get("/vorrat").text and "2 von 2" in client.get("/v/1").text
    assert client.get("/v/99").status_code == 404
    assert client.get("/stock/use").status_code == 405
    for count in (1, 0, 0):
        assert client.post("/stock/use", json={"id": 1}).json["count"] == count
    assert "Hackfleisch" not in client.get("/vorrat").text and client.get("/v/1").status_code == 200
    for count in (1, 2, 2):
        assert client.post("/stock/undo", json={"id": 1}).json["count"] == count
    for bad in ({"id": 99}, {"id": True}, {"id": 1, "count": -5}, {}):
        assert client.post("/stock/use", json=bad).status_code == 400
    # ohne Inhalt oder auf Wunsch nicht im Vorrat
    assert "stock" not in client.post("/print", json={"type": "date"}).json
    assert "stock" not in client.post("/print", json={"type": "date", "item": "x", "track": False}).json
    client.post("/preview", json={"type": "date", "item": "x"})
    assert len(store.get("stock")) == 1 and store.get("stock_number") == 1
    login(client)
    client.post("/admin/reprint", json={"id": 1})
    assert read_qr(Image.open(tmp_path / "x.png")) == "http://pi/v/1" and len(store.get("stock")) == 1


def test_stock_groups(store):
    desk = Desk(store, None)
    for number, days in enumerate((-1, 0, 3, 4, None), 1):
        until = (date.today() + timedelta(days=days)).isoformat() if days is not None else None
        store.add_stock({"id": number, "item": str(number), "title": "", "printed": date.today().isoformat(),
                         "until": until, "count": 1, "copies": 1})
    assert {k: [e["id"] for e in v] for k, v in desk.stock_groups().items()} == {
        "Abgelaufen": [1], "Bald verbrauchen": [2, 3], "Noch haltbar": [4], "Ohne Ablaufdatum": [5]}
    assert [e["left"] for e in desk.expiring()] == ["Seit gestern abgelaufen", "Läuft heute ab", "Läuft in 3 Tagen ab"]


def test_failed_print_stays_out_of_stock(store):
    class Broken:
        def print(self, *args, **kwargs):
            raise PrinterError("leer")
    client = create_app(Desk(store, Broken())).test_client()
    assert client.post("/print", json={"type": "date", "item": "x"}).status_code == 503
    assert store.get("stock") == [] and store.get("history") == []


def test_old_file_gets_new_settings(tmp_path):
    (tmp_path / "frostikett.json").write_text(json.dumps({"secret": "s", "token": "t", "password": "", "names": ["A"],
                                                       "presets": DEFAULT_PRESETS, "history": []}))
    s = Store(tmp_path)
    assert s.get("setup") is False and s.get("names") == ["A"] and s.get("soon") == 3 and s.get("stock") == []


def test_admin_foods_wifi_mqtt(client, store):
    login(client)
    good = {"name": "Brot", "preset": "eingefroren", "days": 60}
    assert client.post("/admin/foods", json={"foods": [good], "soon": 5}).status_code == 200
    assert store.get("foods") == [good] and store.get("soon") == 5
    for bad in ([good, good], [{**good, "preset": "nix"}], [{**good, "name": ""}], [{**good, "days": -1}], ["x"], None):
        assert client.post("/admin/foods", json={"foods": bad}).status_code == 400
    client.post("/admin/presets", json={"presets": [{"button": "Neu", "title": "", "days": 0}]})
    assert store.get("foods")[0]["preset"] == "neu"
    assert client.post("/admin/wifi", json={"ssid": "G", "password": "kurz"}).status_code == 400
    client.post("/admin/wifi", json={"ssid": "G", "password": "gastgeheim"})
    client.post("/print", json={"type": "wifi"})
    assert "gastgeheim" not in json.dumps(store.get("history"))
    client.post("/admin/mqtt", json={"host": "h", "user": "u", "password": "mqttgeheim"})
    client.post("/admin/mqtt", json={"host": "h", "user": "u", "password": ""})
    assert store.get("mqtt")["password"] == "mqttgeheim" and "mqttgeheim" not in client.get("/admin").text
    client.post("/admin/mqtt", json={"host": "fremd", "user": "u", "password": ""})
    assert store.get("mqtt")["password"] == ""      # Passwort geht nicht an einen anderen Server


class FakeClient:
    def __init__(self):
        self.sent = []

    def publish(self, topic, text, retain=False):
        self.sent.append((topic, json.loads(text)))


def test_mqtt_report_and_command(store, tmp_path):
    printer = SimulatedPrinter(tmp_path / "x.png")
    bridge = mqtt.Bridge(Desk(store, printer, url="http://pi"))
    bridge.desk.on_change = lambda: None
    bridge._client = client = FakeClient()
    bridge._print(json.dumps({"type": "voice", "text": "Suppe", "request": "7"}))
    bridge._print(b"kein json")
    assert client.sent[0][1]["ok"] and client.sent[0][1]["request"] == "7" and not client.sent[1][1]["ok"]
    client.sent.clear()
    def report():
        client.sent.clear()
        bridge._report()
        return dict(client.sent)
    first = report()
    assert first[mqtt.STOCK]["count"] == 1 and first[mqtt.SOON]["count"] == 0
    assert first[mqtt.PRINTER] == {"problem": "OFF", "text": "Bereit"}
    assert report() == {}                            # nur Änderungen melden
    for error, expected in ((PrinterMissing("x"), ("OFF", "Ausgeschaltet")), (PrinterError("Rolle leer."), ("ON", "Rolle leer"))):
        def check(error=error):
            raise error
        printer.check = check
        assert tuple(report()[mqtt.PRINTER].values()) == expected


def test_stock_can_be_switched_off(client, store):
    login(client)
    job = {"type": "date", "item": "Hackfleisch", "preset": "eingefroren"}
    client.post("/print", json=job)
    page = client.get("/").text
    assert 'id="days"' in page and "Suppe" in page and "/stock" in page
    assert client.post("/admin/stock", json={"enabled": "nein"}).status_code == 400
    assert client.post("/admin/stock", json={"enabled": False}).status_code == 200
    page = client.get("/").text
    assert 'id="days"' not in page and "Suppe" not in page and 'href="/stock"' not in page
    assert client.get("/vorrat").status_code == 302
    assert "ausgeschaltet" in client.get("/v/1").text
    assert "stock" not in client.post("/print", json=job).json
    assert [l[0] for l in store.get("history")[0]["lines"]][:2] == ["Hackfleisch", "Eingefroren"]
    assert not any("Haltbar" in l[0] for l in store.get("history")[0]["lines"])
    client.post("/admin/stock", json={"enabled": True, "soon": 7})
    assert "Hackfleisch" in client.get("/vorrat").text and store.get("soon") == 7


def test_back_button(client):
    assert 'class="back" href="/"' in client.get("/vorrat").text
    assert 'class="back" href="/admin"' in client.get("/vorrat?from=admin").text


def test_first_setup(tmp_path):
    store = Store(tmp_path)
    app = create_app(Desk(store, SimulatedPrinter(tmp_path / "x.png")))
    client, stranger = app.test_client(), app.test_client()
    for path in ("/", "/admin"):
        assert client.get(path).headers["Location"] == "/setup"
    assert client.get("/setup").status_code == 200
    assert client.post("/setup/password", json={"password": "kurz"}).status_code == 400
    assert client.post("/setup/password", data="password=geheim123").status_code == 415
    assert client.post("/setup/password", json={"password": "geheim123"}).status_code == 200
    # Danach kann niemand sonst die Einrichtung übernehmen.
    assert stranger.post("/setup/password", json={"password": "fremd12345"}).status_code == 403
    assert stranger.get("/setup").headers["Location"] == "/admin"
    assert stranger.post("/admin/setup-done", json={}).status_code == 401
    assert stranger.get("/").status_code == 200
    assert client.get("/admin").headers["Location"] == "/setup"      # noch nicht fertig
    assert client.post("/admin/setup-done", json={}).status_code == 200
    assert client.get("/admin").status_code == 200
    assert client.get("/setup").status_code == 200                   # jederzeit erneut


# Sprachen

def source_texts():
    """Alle deutschen Texte, die irgendwo übersetzt werden."""
    found = set(printer_module.ERRORS_1.values()) | set(printer_module.ERRORS_2.values())
    for path in glob.glob("frostikett/templates/*.html"):
        found |= set(re.findall(r"_\('([^']+)'", open(path).read()))
    for path in glob.glob("frostikett/static/*.js"):
        found |= set(re.findall(r"\bt\('([^']+)'", open(path).read()))
    names = {"LabelError", "PrinterError", "PrinterMissing", "MediaError", "UserError", "Text", "t", "tr", "_note"}
    for path in glob.glob("frostikett/*.py"):
        for node in ast.walk(ast.parse(open(path).read())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in names:
                found |= {c.value for arg in node.args[:2] for c in ast.walk(arg)
                          if isinstance(c, ast.Constant) and isinstance(c.value, str) and len(c.value) > 2}
    return found - {"expiring", "problem", "status", "stock", "errors"}


def test_everything_is_translated():
    found = source_texts()
    assert len(found) > 200
    assert sorted(found - set(EN)) == []
    for german, english in EN.items():
        assert set(re.findall(r"{\w+}", german)) == set(re.findall(r"{\w+}", english)), german


def test_english_from_setup_to_label(tmp_path):
    store = Store(tmp_path)
    client = create_app(Desk(store, SimulatedPrinter(tmp_path / "x.png"), url="http://pi")).test_client()
    assert "Willkommen" in client.get("/setup", headers={"Accept-Language": "de-AT,en;q=0.5"}).text
    assert "Welcome" in client.get("/setup", headers={"Accept-Language": "fr"}).text
    assert "Willkommen" in client.get("/setup?language=de", headers={"Accept-Language": "en"}).text
    assert client.post("/setup/password", json={"password": "secret123", "language": "xx"}).status_code == 400
    client.post("/setup/password", json={"password": "secret123", "language": "en"})
    client.post("/admin/setup-done", json={})
    assert store.get("presets") == ENGLISH["presets"]
    client.post("/print", json={"type": "date", "item": "Minced beef"})
    texts = [l[0] for l in store.get("history")[0]["lines"] + store.get("history")[0]["beside"]]
    assert texts[:2] == ["Minced beef", "Frozen"] and texts[2] == date.today().isoformat()
    assert texts[3].startswith("Best before 20") and texts[4] == "No. 1"
    pages = "".join(client.get(p).text for p in ("/", "/stock", "/v/1", "/v/9", "/admin", "/setup"))
    pages = re.sub(r'<script type="application/json" id="i18n">.*?</script>', "", pages).replace("Deutsch", "")
    assert not re.search("[äöüßÄÖÜ„]", pages) and "Verwaltung" not in pages and "Vorrat" not in pages
    error = client.post("/print", json={"type": "name"}).json["error"]
    assert error == "Please enter a name."
    assert parse_spoken("bolognese frozen", ENGLISH["presets"]) == {"type": "date", "item": "Bolognese", "preset": "frozen"}
    assert mqtt.discovery("en", "QL-800")["components"]["expiring"]["name"] == "Expiring soon"
    client.post("/admin/language", json={"language": "de"})
    assert "Verwaltung" in client.get("/admin").text and "Eingefroren" not in client.get("/").text


# Andere Drucker und Etiketten

ROLLS = [(54, 0), (50, 0), (62, 0), (102, 0), (62, 29), (62, 100), (29, 90), (54, 29), (102, 51), (102, 153)]


@pytest.mark.parametrize("width,length", ROLLS)
def test_all_sizes(width, length):
    model = "QL-1100" if width > 100 else "QL-700"
    media = brother_media(width, length, model)
    foods = [{"name": "Hackfleisch", "preset": "eingefroren", "days": 90}]
    plan = {"item": "Hackfleisch", "title": "Eingefroren", "printed": DAY, "until": DAY}
    label = date_label(plan, 123, "http://192.168.1.20/v/123")
    image = render(label, media)
    assert image.width == media.width and (media.height is None or image.height == media.height)
    assert read_qr(image) == label["qr"]
    for job in ({"type": "box", "room": "Küche", "number": "4"}, {"type": "cable", "text": "Router"}, {"type": "date"},
                {"type": "text", "text": "Hallo Welt"}):
        drawn = render(build_label(job, DEFAULT_PRESETS, foods), media)
        assert raster(drawn, media=media, model=model)
    if media.height and media.height < 500:
        with pytest.raises(LabelError, match="passt nicht"):
            render(build_label({"type": "text", "text": "Viel zu viel Text. " * 15, "size": "large"}, DEFAULT_PRESETS), media)


@pytest.mark.parametrize("model", sorted(MODELS))
def test_all_models(model):
    for red in (False, MODELS[model].two_color):
        media = brother_media(62, 0, model, red)
        assert media.red == red
        assert raster(render({"lines": [["Test", "large"]]}, media), 2, media=media, model=model)


def test_model_and_roll_are_detected(monkeypatch):
    printer, _ = fake_printer([status(width=62, length=29)])
    image_sizes = []
    def draw(media):
        image_sizes.append((media.width, media.height))
        raise LabelError("Stopp")
    with pytest.raises(LabelError):
        printer.print(draw)
    assert image_sizes == [(696, 271)] and printer.media.height == 271
    names = {"/dev/usb/lp0": {"MFG": "DYMO", "MDL": "LW450"}, "/dev/usb/lp1": {"MFG": "Brother", "MDL": "QL-820NWB"}}
    monkeypatch.setattr(printer_module.glob, "glob", lambda pattern: list(names))
    monkeypatch.setattr(Printer, "_identity", staticmethod(lambda device: names[device]))
    found = Printer()
    assert found._find() == "/dev/usb/lp1" and found.title == "Brother QL-820NWB"
    names["/dev/usb/lp1"]["MDL"] = "PT-P700"
    with pytest.raises(PrinterError, match="PT-P700"):
        Printer()._find()


PPD = """*DefaultResolution: 300dpi
*DefaultPageSize: w102h252
*PageSize w102h252/36 x 89 mm: "<<>>setpagedevice"
*PageSize A4/A4: "<<>>setpagedevice"
*PaperDimension w102h252/36 x 89 mm: "102 252"
*PaperDimension A4/A4: "595 842"
"""


def test_cups_printer(tmp_path, monkeypatch, client, store):
    (tmp_path / "DYMO.ppd").write_text(PPD)
    monkeypatch.setattr(printer_module, "PPD_FOLDER", str(tmp_path))
    sizes, default = read_ppd(tmp_path / "DYMO.ppd")
    assert list(sizes) == ["w102h252"] == [default]
    media = sizes[default]
    assert (media.width, media.height, media.rotate, media.mm) == (1050, 425, True, (89, 36))
    calls, answers = [], {"lp": b"request id is DYMO-7 (1 file(s))", "state": b"printer DYMO is idle."}
    def run(*command, data=None):
        calls.append((command, data))
        out = answers["lp"] if command[0] == "lp" else answers["state"] if "-p" in command else answers.get("jobs", b"")
        return subprocess.CompletedProcess(command, 0, out, b"")
    monkeypatch.setattr(printer_module, "_run", run)
    printer = CupsPrinter("DYMO", "w102h252")
    assert printer.print(lambda m: render({"lines": [["Test", "large"]]}, m), 2) is True
    command, data = next(c for c in calls if c[0][0] == "lp")
    assert command[1:5] == ("-d", "DYMO", "-n", "2") and "PageSize=w102h252" in command and data.startswith(b"%PDF")
    box = re.search(rb"/MediaBox \[ ?0 0 ([\d.]+) ([\d.]+)", data)
    assert abs(float(box[1]) - 102) < 1 and abs(float(box[2]) - 252) < 1
    answers["jobs"], answers["state"] = b"DYMO-7 pi 1024", b"printer DYMO disabled since today -\n\tUnplugged"
    with pytest.raises(PrinterError, match="Unplugged"):
        printer.print(lambda m: render({"lines": [["Test", "large"]]}, m))
    login(client)
    assert client.get("/admin/printer").json["queues"][0]["sizes"] == [{"id": "w102h252", "text": "89 × 36 mm"}]
    assert client.post("/admin/printer", json={"type": "cups", "queue": "../x", "size": "a"}).status_code == 400
    assert client.post("/admin/printer", json={"type": "cups", "queue": "DYMO", "size": "w102h252"}).status_code == 200
    assert store.get("printer") == {"type": "cups", "queue": "DYMO", "size": "w102h252"}
    assert isinstance(Desk(store).printer, CupsPrinter)


def test_same_label_as_before():
    """Auf der 62-mm-Rolle bleibt das Aussehen unverändert."""
    image = render(build_label({"type": "date", "item": "Hackfleisch", "preset": "eingefroren"}, DEFAULT_PRESETS, today=DAY), ROLL_62)
    assert image.size == (696, 322)


# Lagerort, Statistik, Sicherung

def test_places(client, store):
    job = {"type": "date", "preset": "eingefroren", "item": "Hack"}
    assert "Gefrierschrank" in client.post("/preview", json=job).json["text"]
    assert "Gefrierschrank" not in client.post("/preview", json={**job, "item": ""}).json["text"]
    assert client.post("/print", json={**job, "place": "keller"}).status_code == 200
    assert store.get("stock")[0]["place"] == "Keller"
    assert client.post("/print", json={**job, "place": "Garage"}).status_code == 400
    assert client.post("/print", json={**job, "place": ["Keller"]}).status_code == 400
    assert client.post("/stock/place", json={"id": 1, "place": "Kühlschrank"}).status_code == 200
    assert client.post("/stock/place", json={"id": 9, "place": ""}).status_code == 400
    assert "Kühlschrank" in client.get("/stock").text and "selected>Kühlschrank" in client.get("/v/1").text
    assert client.post("/admin/places", json={"places": []}).status_code == 401
    login(client)
    saved = client.post("/admin/places", json={"places": [" Garage ", "garage", "Keller", ""]}).json
    assert saved["places"] == ["garage", "Keller"]
    assert all(p["place"] == "" for p in saved["presets"])      # gelöschte Orte verschwinden aus den Vorlagen
    assert store.get("stock")[0]["place"] == "Kühlschrank"      # aber nicht aus dem Vorrat
    assert client.get("/v/1").status_code == 200


@pytest.mark.parametrize("text, item, place", [
    ("Bolognese, eingefroren, im Keller", "Bolognese", "Keller"), ("Suppe Kühlschrank", "Suppe", "Kühlschrank"),
    ("Hack in den Gefrierschrank", "Hack", "Gefrierschrank"), ("Kellerbier", "Kellerbier", None), ("Keller", "Keller", None)])
def test_spoken_place(text, item, place):
    job = parse_spoken(text, DEFAULT_PRESETS, ["Gefrierschrank", "Kühlschrank", "Keller"])
    assert (job["item"], job.get("place")) == (item, place)


def test_stats(client, store):
    assert client.get("/stats").status_code == 200
    desk = Desk(store, None)
    store.add_stock({"id": 1, "item": "Hack", "title": "", "printed": "2020-01-01", "until": "2020-02-01", "count": 2, "copies": 2})
    store.add_stock({"id": 2, "item": "Brot", "title": "", "printed": "2020-01-01", "until": None, "count": 3, "copies": 3})
    for number in (1, 2, 2, 2, 2):       # einmal öfter als vorhanden zählt nicht
        store.change_stock(number, -1)
    store.change_stock(2, 1)
    total = desk.stats()
    assert (total["added"], total["used"], total["late"], total["percent"]) == (5, 2, 1, 67)
    store.change_stock(1, 1)
    store.change_stock(1, 1)
    assert desk.stats()["late"] == 0
    assert "100 %" in client.get("/stats").text


def test_backup(client, store, tmp_path):
    client.post("/print", json={"type": "date", "preset": "eingefroren", "item": "Hack", "copies": 2})
    client.post("/print", json={"type": "text", "text": "Hallo"})
    client.post("/print", json={"type": "box", "room": "Küche"})
    client.post("/stock/use", json={"id": 1})
    assert client.get("/admin/backup").status_code == 401
    assert client.post("/admin/restore", json={}).status_code == 401
    login(client)
    answer = client.get("/admin/backup")
    assert "attachment" in answer.headers["Content-Disposition"]
    saved = json.loads(answer.data)
    assert store.get("secret") not in answer.text and store.get("password") not in answer.text

    (tmp_path / "neu").mkdir()
    fresh = Store(tmp_path / "neu")
    other = create_app(Desk(fresh, SimulatedPrinter(tmp_path / "y.png"))).test_client()
    other.post("/setup/password", json={"password": "anderes123"})
    password = fresh.get("password")
    assert other.post("/admin/restore", json=saved).status_code == 200
    assert fresh.get("password") == password and fresh.get("setup")
    for key in saved["data"]:
        assert fresh.get(key) == store.get(key), key
    assert other.get("/admin").status_code == 200 and "Hack" in other.get("/stock").text
    # Eine ältere Sicherung darf keine Nummer zurückholen, die schon auf einem Etikett steht.
    store.set(stock_number=50)
    assert client.post("/admin/restore", json=saved).status_code == 200
    assert store.get("stock_number") == 50


@pytest.mark.parametrize("change", [
    {"presets": []}, {"presets": None}, {"stock": [{"id": 1}]}, {"stock": "x"}, {"history": [{"id": 1}]},
    {"soon": "3"}, {"stats": {"x": {}}}, {"printer": {}}, {"printer": {"type": "cups", "queue": "-x", "size": "a"}},
    {"foods": [{"name": "a", "preset": "fehlt", "days": 1}]}, {"language": "xx"}, {"token": "kurz"}, {"mqtt": []}])
def test_bad_backup_changes_nothing(client, store, change):
    login(client)
    before, saved = json.dumps(store._data), json.loads(client.get("/admin/backup").data)
    saved["data"].update(change)
    assert client.post("/admin/restore", json=saved).status_code == 400
    assert client.post("/admin/restore", json={"frostikett": 99, "data": {}}).status_code == 400
    assert json.dumps(store._data) == before


def test_old_file_gets_places(tmp_path):
    for language, wanted in (("de", "Gefrierschrank"), ("en", "Freezer")):
        presets = [{k: v for k, v in p.items() if k != "place"} for p in
                   (ENGLISH["presets"] if language == "en" else DEFAULT_PRESETS)]
        folder = tmp_path / language
        folder.mkdir()
        (folder / "frostikett.json").write_text(json.dumps({"language": language, "presets": presets}))
        store = Store(folder)
        assert wanted in store.get("places") and store.get("presets")[1]["place"] == wanted


def test_backup_with_oldest_entries(client, store):
    """Einträge aus den ersten Versionen haben noch nicht alle Felder."""
    old = {"id": 1, "time": "01.01.2027 10:00", "lines": [["Hack", "medium"]], "copies": 1, "source": "Küche"}
    stock = {"id": 1, "item": "Hack", "title": "", "printed": "2027-01-01", "until": None, "count": 1, "copies": 1}
    store.set(history=[old], stock=[stock])
    login(client)
    assert client.post("/admin/restore", json=json.loads(client.get("/admin/backup").data)).status_code == 200
    assert store.get("history")[0]["lines"] == old["lines"] and "Hack" in client.get("/stock").text
    assert client.get("/admin").status_code == 200
