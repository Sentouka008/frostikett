"""Weboberfläche und Schnittstelle."""
import base64
import io
import json
import re
import secrets
import threading
import time
from datetime import date
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from PIL import Image
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from . import __version__, backup
from .i18n import EN, LANGUAGES, UserError, tr
from .labels import MAX_COPIES, MAX_HEIGHT, WIDTH, LabelError, parse_days
from .printer import PrinterError, cups_printers
from .store import COLORS, ENGLISH

MIN_PASSWORD = 8
MAX_FOODS = 60


def _script_texts():
    """Alle Texte, die die Skripte mit t('…') nachschlagen."""
    folder = Path(__file__).parent / "static"
    dynamic = {"Küche", "Nachdruck", "Netzwerkdrucker"}      # Herkunft im Verlauf
    return dynamic | {text for path in folder.glob("*.js") for text in re.findall(r"\bt\('([^']+)'", path.read_text("utf-8"))}


def create_app(desk, bridge=None):
    store = desk.store
    app = Flask(__name__)
    app.secret_key = store.get("secret")
    app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                      MAX_CONTENT_LENGTH=4 * 1024 * 1024)
    script_texts = _script_texts()
    login_lock = threading.Lock()
    login_state = {"fails": 0, "until": 0.0}

    def language():
        """Vor der Ersteinrichtung gilt die Sprache des Browsers."""
        if store.get("language"):
            return store.get("language")
        wanted = [request.args.get("language", ""), *(tag for tag, _ in request.accept_languages)]
        known = (tag.split("-")[0].lower() for tag in wanted)      # de-AT zählt als de
        return next((tag for tag in known if tag in LANGUAGES), "en")

    def t(text, **values):
        return tr(language(), text, **values)

    @app.context_processor
    def translations():
        texts = {k: EN[k] for k in script_texts if k in EN} if language() == "en" else {}
        return {"_": t, "language": language(), "languages": LANGUAGES, "script_texts": texts}

    def body():
        # get_json verlangt application/json; fremde Webseiten können so nichts auslösen.
        data = request.get_json()
        if not isinstance(data, dict):
            raise LabelError("Es wird ein JSON-Objekt erwartet.")
        return data

    def password_mark():
        return store.get("password")[-16:]

    def logged_in():
        mark = password_mark()
        return bool(mark) and session.get("admin") == mark

    def admin_only(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not logged_in():
                return jsonify(error=t("Bitte neu anmelden.")), 401
            return view(*args, **kwargs)
        return wrapper

    def token_only(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            sent = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            if not secrets.compare_digest(sent.encode(), store.get("token").encode()):
                return jsonify(error=t("Token fehlt oder ist falsch.")), 401
            return view(*args, **kwargs)
        return wrapper

    @app.errorhandler(UserError)
    def user_error(exc):
        return jsonify(error=exc.translate(language())), 400 if isinstance(exc, LabelError) else 503

    @app.errorhandler(HTTPException)
    def http_error(exc):
        if request.method == "GET":
            return exc
        return jsonify(error=exc.description), exc.code

    def stock_on():
        return store.get("stock_on")

    def number_from(data):
        number, count = data.get("id"), data.get("count", 1)
        for value in (number, count):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise LabelError("„id“ und „count“ müssen positive ganze Zahlen sein.")
        return number, count

    # Küche: ohne Anmeldung, gedacht fürs Heimnetz
    @app.get("/")
    def index():
        if not store.get("password"):
            return redirect(url_for("setup"))
        return render_template("index.html", presets=store.get("presets"), stock_on=stock_on(),
                               foods=store.get("foods") if stock_on() else [], places=store.get("places"), names=store.get("names"), max_copies=MAX_COPIES,
                               wifi=store.get("wifi")["ssid"], stock=len(desk.stock()))

    @app.post("/print")
    def kitchen_print():
        return jsonify(desk.print_job(body(), "Küche"))

    @app.post("/preview")
    def preview():
        buffer = io.BytesIO()
        text, image = desk.preview(body())
        image.save(buffer, "PNG")
        return jsonify(text=text, image="data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode())

    @app.get("/vorrat")      # alte Adresse, steht auf NFC-Stickern
    @app.get("/stock")
    def stock_page():
        if not stock_on():
            return redirect(url_for("index"))
        back = url_for("admin") if request.args.get("from") == "admin" else url_for("index")
        groups = desk.stock_groups()
        used = {e["place"] for rows in groups.values() for e in rows}
        order = store.get("places")
        places = sorted(used - {""}, key=lambda p: (order.index(p) if p in order else len(order), p))
        return render_template("stock.html", groups=groups, back=back, places=places if len(used) > 1 else [])

    @app.get("/stats")
    def stats_page():
        return render_template("stats.html", stats=desk.stats()) if stock_on() else redirect(url_for("index"))

    @app.get("/v/<int:number>")
    def stock_item(number):
        # Das Scannen allein ändert nichts, erst der Knopf.
        entry = desk.find_stock(number)
        places = store.get("places")
        if entry and entry["place"] and entry["place"] not in places:
            places.append(entry["place"])
        return render_template("item.html", entry=entry, number=number, places=places,
                               stock_on=stock_on()), 200 if entry else 404

    @app.post("/stock/use")
    def stock_use():
        number, count = number_from(body())
        return jsonify(desk.change_stock(number, -count))

    @app.post("/stock/undo")
    def stock_undo():
        number, count = number_from(body())
        return jsonify(desk.change_stock(number, count))

    @app.post("/stock/place")
    def stock_place():
        data = body()
        return jsonify(desk.move_stock(number_from(data)[0], data.get("place")))

    # Schnittstelle für Home Assistant, lokale KI usw.
    @app.post("/api/print")
    @token_only
    def api_print():
        return jsonify(desk.print_job(body(), "Webhook"))

    @app.get("/api/options")
    @token_only
    def api_options():
        return jsonify(types=["date", "name", "text", "wifi", "spice", "box", "cable", "voice"],
                       presets=store.get("presets"), foods=store.get("foods"), places=store.get("places"),
                       names=store.get("names"), sizes=["small", "medium", "large"],
                       max_copies=MAX_COPIES)

    @app.get("/api/stock")
    @token_only
    def api_stock():
        return jsonify(stock=desk.stock(), soon=store.get("soon"))

    @app.post("/internal/print-image")
    def print_image():
        """Seiten aus CUPS; nur vom Pi selbst erreichbar."""
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(error=t("Nur lokal erlaubt.")), 403
        if request.mimetype != "image/png":
            raise LabelError("Es wird ein PNG erwartet.")
        try:
            image = Image.open(io.BytesIO(request.get_data()), formats=["PNG"])
            if image.width != WIDTH or not 1 <= image.height <= MAX_HEIGHT:
                raise LabelError("Das Bild hat die falsche Größe.")
            image = image.convert("L")
        except (OSError, SyntaxError) as exc:
            raise LabelError("Das Bild ist beschädigt.") from exc
        title = "".join(c for c in request.args.get("title", "") if c.isprintable()).strip()[:80]
        return jsonify(desk.print_image(image, title or t("Druckauftrag")))

    def mqtt_settings():
        return {**store.get("mqtt"), "password": bool(store.get("mqtt")["password"])}

    # Ersteinrichtung
    @app.get("/setup")
    def setup():
        fresh = not store.get("password")
        if not fresh and not logged_in():
            return redirect(url_for("admin"))
        return render_template("setup.html", fresh=fresh, can_restore=not store.get("setup"), data={} if fresh else {
            "stock_on": stock_on(), "soon": store.get("soon"), "names": store.get("names"),
            "wifi": store.get("wifi"), "mqtt": mqtt_settings()})

    @app.post("/setup/password")
    def setup_password():
        """Nur solange es noch kein Passwort gibt; danach geht es über die Verwaltung."""
        data = body()
        password, chosen = str(data.get("password", "")), data.get("language", language())
        if chosen not in LANGUAGES:
            raise LabelError("Unbekannte Sprache.")
        with login_lock:
            if store.get("password"):
                return jsonify(error=t("Es gibt schon ein Passwort. Bitte neu laden und anmelden.")), 403
            set_password(store, password)
            store.set(language=chosen, **(ENGLISH if chosen == "en" else {}))
        session["admin"] = password_mark()
        return jsonify(ok=True)

    @app.post("/admin/setup-done")
    @admin_only
    def setup_done():
        body()
        store.set(setup=True, language=language())
        return jsonify(ok=True)

    # Verwaltung
    @app.get("/admin")
    def admin():
        if not store.get("password"):
            return redirect(url_for("setup"))
        if not logged_in():
            return render_template("login.html")
        if not store.get("setup"):
            return redirect(url_for("setup"))
        return render_template("admin.html", version=__version__, data={
            "places": store.get("places"),
            "stock_on": stock_on(),
            "presets": store.get("presets"), "names": store.get("names"), "foods": store.get("foods"),
            "soon": store.get("soon"), "wifi": store.get("wifi"),
            "mqtt": mqtt_settings(),
            "history": store.get("history"), "token": store.get("token")})

    @app.post("/admin/login")
    def login():
        with login_lock:
            if time.monotonic() < login_state["until"]:
                return render_template("login.html",
                                       error=t("Zu viele Versuche. Bitte eine Minute warten.")), 429
            stored = store.get("password")
            if stored and check_password_hash(stored, request.form.get("password", "")):
                login_state["fails"] = 0
                session["admin"] = password_mark()
                return redirect(url_for("admin"))
            login_state["fails"] += 1
            if login_state["fails"] >= 5:
                login_state.update(fails=0, until=time.monotonic() + 60)
        return render_template("login.html", error=t("Passwort ist falsch.")), 401

    @app.post("/admin/logout")
    def logout():
        session.clear()
        return redirect(url_for("admin"))

    @app.get("/admin/status")
    @admin_only
    def status():
        return jsonify(ok=True, message=desk.printer_state())

    def known_place(name):
        if name and name not in store.get("places"):
            raise LabelError("Unbekannter Lagerort „{name}“. Möglich: {known}", name=str(name)[:40],
                             known=", ".join(store.get("places")))
        return name or ""

    @app.get("/admin/backup")
    @admin_only
    def save_backup():
        text = json.dumps(backup.dump(store), ensure_ascii=False, indent=1)
        return app.response_class(text, mimetype="application/json", headers={
            "Content-Disposition": f'attachment; filename="frostikett-{date.today().isoformat()}.json"',
            "Cache-Control": "no-store"})

    @app.post("/admin/restore")
    @admin_only
    def restore_backup():
        """Ersetzt alles außer dem Passwort der Verwaltung."""
        store.set(**backup.load(body(), store), setup=True)
        desk.use_printer(store.get("printer"))
        if bridge:
            bridge.restart()
        return jsonify(ok=True)

    @app.post("/admin/places")
    @admin_only
    def save_places():
        places = body().get("places")
        if not isinstance(places, list) or not all(isinstance(p, str) for p in places):
            raise LabelError("Ungültige Liste der Lagerorte.")
        places = list({p.strip().casefold(): p.strip() for p in places if p.strip()}.values())
        if len(places) > 30 or any(len(p) > 40 for p in places):
            raise LabelError("Höchstens 30 Lagerorte mit je 40 Zeichen.")
        presets = store.get("presets")
        for preset in presets:
            if preset.get("place") not in places:
                preset["place"] = ""
        store.set(places=places, presets=presets)
        return jsonify(ok=True, places=places, presets=presets)

    @app.post("/admin/presets")
    @admin_only
    def save_presets():
        rows, result, used = body().get("presets"), [], set()
        if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
            raise LabelError("Es werden 1 bis 20 Vorlagen benötigt.")
        for row in rows:
            if not isinstance(row, dict):
                raise LabelError("Ungültige Vorlage.")
            button, title = str(row.get("button", "")).strip(), str(row.get("title", "")).strip()
            days = row.get("days")
            if not 1 <= len(button) <= 40 or len(title) > 40:
                raise LabelError("Jede Vorlage braucht einen Knopftext (höchstens 40 Zeichen).")
            if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 3650:
                raise LabelError("„{field}“ muss eine ganze Zahl von {low} bis {high} sein.",
                                 field=t("Haltbar (Tage)"), low=0, high=3650)
            color = row.get("color", COLORS[0])
            if color not in COLORS:
                raise LabelError("Unbekannte Farbe.")
            key = str(row.get("id", ""))
            if not re.fullmatch(r"[a-z0-9-]{1,50}", key):
                key = button.lower()
                for old, new in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
                    key = key.replace(old, new)
                key = re.sub(r"[^a-z0-9]+", "-", key).strip("-") or "vorlage"
            base, number = key, 2
            while key in used:
                key, number = f"{base}-{number}", number + 1
            used.add(key)
            result.append({"id": key, "title": title, "button": button, "days": days,
                           "color": color, "place": known_place(row.get("place", ""))})
        # Lebensmittel ohne Vorlage auf die erste umhängen, sonst ließen sie sich nicht drucken.
        foods = store.get("foods")
        for food in foods:
            if food["preset"] not in used:
                food["preset"] = result[0]["id"]
        store.set(presets=result, foods=foods)
        return jsonify(ok=True, presets=result, foods=foods)

    @app.post("/admin/language")
    @admin_only
    def save_language():
        chosen = body().get("language")
        if chosen not in LANGUAGES:
            raise LabelError("Unbekannte Sprache.")
        store.set(language=chosen)
        desk.changed()
        return jsonify(ok=True)

    @app.get("/admin/printer")
    @admin_only
    def printer_choices():
        try:
            queues = cups_printers()
        except PrinterError:
            queues = {}
        return jsonify(ok=True, current=store.get("printer"), queues=[
            {"queue": queue, "default": default,
             "sizes": [{"id": key, "text": media.title.translate(language())} for key, media in sizes.items()]}
            for queue, (sizes, default) in queues.items()])

    @app.post("/admin/printer")
    @admin_only
    def save_printer():
        data = body()
        if data.get("type") == "brother":
            settings = {"type": "brother", "red": data.get("red") is True}
        else:
            queue, size = data.get("queue"), data.get("size")
            queues = cups_printers()
            if data.get("type") != "cups" or queue not in queues or size not in queues[queue][0]:
                raise LabelError("Unbekannter Drucker oder unbekannte Etikettengröße.")
            settings = {"type": "cups", "queue": queue, "size": size}
        desk.use_printer(settings)
        return jsonify(ok=True)

    @app.post("/admin/stock")
    @admin_only
    def save_stock():
        data = body()
        if not isinstance(data.get("enabled"), bool):
            raise LabelError("„{field}“ muss true oder false sein.", field="enabled")
        store.set(stock_on=data["enabled"],
                  soon=parse_days(data.get("soon", store.get("soon")), t("Erinnern (Tage)")))
        desk.changed()
        return jsonify(ok=True)

    @app.post("/admin/foods")
    @admin_only
    def save_foods():
        data = body()
        rows, known, result = data.get("foods"), {p["id"] for p in store.get("presets")}, []
        if not isinstance(rows, list) or len(rows) > MAX_FOODS:
            raise LabelError("Höchstens {limit} Lebensmittel.", limit=MAX_FOODS)
        for row in rows:
            name = str(row.get("name", "")).strip() if isinstance(row, dict) else ""
            if not 1 <= len(name) <= 40:
                raise LabelError("Jedes Lebensmittel braucht einen Namen (höchstens 40 Zeichen).")
            if row.get("preset") not in known:
                raise LabelError("„{name}“ braucht eine vorhandene Datumsvorlage.", name=name)
            if any(f["name"].casefold() == name.casefold() and f["preset"] == row["preset"] for f in result):
                raise LabelError("„{name}“ gibt es mit dieser Vorlage doppelt.", name=name)
            result.append({"name": name, "preset": row["preset"],
                           "days": parse_days(row.get("days"), t("Haltbar (Tage)"))})
        store.set(foods=result, soon=parse_days(data.get("soon", store.get("soon")), t("Erinnern (Tage)")))
        desk.changed()
        return jsonify(ok=True, foods=result)

    @app.post("/admin/wifi")
    @admin_only
    def save_wifi():
        data = body()
        ssid, password = str(data.get("ssid", "")).strip(), str(data.get("password", ""))
        if len(ssid.encode()) > 32:
            raise LabelError("Der WLAN-Name ist zu lang.")
        if password and not 8 <= len(password) <= 63:
            raise LabelError("Ein WLAN-Passwort hat 8 bis 63 Zeichen.")
        store.set(wifi={"ssid": ssid, "password": password})
        return jsonify(ok=True)

    @app.post("/admin/mqtt")
    @admin_only
    def save_mqtt():
        data, old = body(), store.get("mqtt")
        port = data.get("port", 1883)
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise LabelError("Der Port muss zwischen 1 und 65535 liegen.")
        host, user = str(data.get("host", "")).strip(), str(data.get("user", "")).strip()
        password = str(data.get("password", ""))
        if not password and (host, user) == (old["host"], old["user"]):
            password = old["password"]      # leer heißt: unverändert
        store.set(mqtt={"host": host, "port": port, "user": user, "password": password})
        if bridge:
            bridge.restart()
        return jsonify(ok=True)

    @app.get("/admin/mqtt")
    @admin_only
    def mqtt_state():
        return jsonify(ok=True, message=bridge.state.translate(language()) if bridge else t("Nicht eingerichtet."),
                       bad=bool(bridge and bridge.bad),
                       connected=bool(bridge and bridge.connected))

    @app.post("/admin/names")
    @admin_only
    def save_names():
        names = body().get("names")
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise LabelError("Ungültige Namensliste.")
        names = list(dict.fromkeys(n.strip() for n in names if n.strip()))
        if len(names) > 30 or any(len(n) > 80 for n in names):
            raise LabelError("Höchstens 30 Namen mit je 80 Zeichen.")
        store.set(names=names)
        return jsonify(ok=True, names=names)

    @app.post("/admin/reprint")
    @admin_only
    def reprint():
        wanted = body().get("id")
        return jsonify(desk.reprint(wanted))

    @app.post("/admin/token")
    @admin_only
    def new_token():
        body()
        token = secrets.token_urlsafe(32)
        store.set(token=token)
        return jsonify(ok=True, token=token)

    @app.post("/admin/password")
    @admin_only
    def change_password():
        data = body()
        if not check_password_hash(store.get("password"), str(data.get("old", ""))):
            raise LabelError("Das bisherige Passwort ist falsch.")
        set_password(store, str(data.get("new", "")))
        session["admin"] = password_mark()
        return jsonify(ok=True, message=t("Passwort geändert."))

    return app


def set_password(store, password):
    if len(password) < MIN_PASSWORD:
        raise LabelError("Das Passwort braucht mindestens {minimum} Zeichen.", minimum=MIN_PASSWORD)
    store.set(password=generate_password_hash(password))
