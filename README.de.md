<img src="assets/icon.svg" width="64" height="64" alt="">

# Frostikett

[![Tests](https://github.com/Sentouka008/frostikett/actions/workflows/test.yml/badge.svg)](https://github.com/Sentouka008/frostikett/actions/workflows/test.yml)

<img src="docs/box.svg" align="right" width="200" alt="">

*[English](README.md)*

Etiketten für die Küche: NFC-Sticker mit dem Handy scannen, Etikett in der Vorschau sehen, drucken.
Was gedruckt wurde, steht im Vorrat und lässt sich per QR-Code abhaken. Home Assistant erinnert, bevor etwas abläuft.
Läuft eigenständig auf einem Raspberry Pi, auf Deutsch oder Englisch.

[![Video ansehen (42 Sekunden)](docs/video.de.jpg)](https://github.com/Sentouka008/frostikett/releases/download/v1.0.1/frostikett-video-de.mp4)

*[Video ansehen (42 Sekunden)](https://github.com/Sentouka008/frostikett/releases/download/v1.0.1/frostikett-video-de.mp4)*

![Druckseite mit Schnellauswahl, Umzugskarton, Vorratsliste und Einrichtung](docs/preview.de.png)

Gebraucht werden ein Etikettendrucker und ein Raspberry Pi mit WLAN (getestet mit einem Pi 3 A+
und Raspberry Pi OS Lite, 64 Bit). NFC-Sticker und Home Assistant sind optional.

## Drucker

| Drucker | Anschluss | Stand |
|---|---|---|
| Brother QL-700 mit 62-mm-Endlosrolle | USB | **täglich im Einsatz** |
| Andere Brother QL (QL-500 bis QL-1115NWB) und andere Rollen | USB | ungetestet |
| Andere Marken mit CUPS-Treiber, z. B. DYMO LabelWriter oder Zebra | CUPS | an keinem echten Gerät getestet |

Etiketten müssen mindestens 50 mm breit sein, bei Einzeletiketten zählt die längere Seite. Der Text wird passend verkleinert.

- **Brother QL**: Modell und Rolle werden erkannt. Leere Rolle, offene Abdeckung und andere Fehler erscheinen auf der Seite
  und in Home Assistant. Für die schwarz-rote Rolle DK-22251 (QL-800, QL-810W, QL-820NWB) gibt es einen Schalter in der
  Verwaltung, gedruckt wird trotzdem nur schwarz.
- **Andere**: den Drucker auf dem Pi in CUPS einrichten, dann in der Verwaltung mit Etikettengröße auswählen. Für einen DYMO:
  ```bash
  sudo apt install -y printer-driver-dymo
  sudo lpinfo -v                     # zeigt die Adresse, z. B. usb://DYMO/LabelWriter%20450?serial=…
  sudo lpinfo -m | grep -i dymo      # zeigt den Treiber, z. B. dymo:0/cups/model/lw450.ppd
  sudo lpadmin -p DYMO -v 'ADRESSE' -m 'TREIBER' -E
  ```
  Der Treiber muss eine PPD-Datei mitbringen. CUPS verrät nicht, welche Etiketten eingelegt sind, und meldet Fehler nur grob.

Läuft dein Drucker, oder nicht? Dann bitte ein Issue mit Modell und Etikettengröße anlegen.

## Einrichten

1. Mit dem Raspberry Pi Imager **ab Version 2** (1.8.5 aus Ubuntu lässt WLAN, Benutzer und SSH ohne Warnung weg) **Raspberry Pi OS Lite (64-bit)** auf die microSD schreiben. Dabei Hostname `frostikett`,
   WLAN, Zeitzone, Benutzer und SSH einstellen.
2. Drucker per USB anschließen und einschalten. Beim QL-700 muss die Lampe **Editor Lite** aus sein (Taste gedrückt halten).
3. Auf dem Pi installieren (dauert ein paar Minuten):
   ```bash
   sudo apt install -y git
   git clone https://github.com/Sentouka008/frostikett.git
   sudo frostikett/deploy/install.sh
   ```
4. Im Browser `http://frostikett.local/` öffnen. Die Seite führt Schritt für Schritt durch Passwort, Probedruck, Vorrat,
   Namen, Gäste-WLAN und Home Assistant. Was du nicht brauchst, lässt du aus.

Am besten gleich nach der Installation einrichten: Bis ein Passwort festgelegt ist, kann das jeder im Heimnetz tun.
Später lässt sich alles in der Verwaltung (`/admin`) ändern oder die Einrichtung dort erneut öffnen.

Update: `cd frostikett && git pull && sudo deploy/install.sh`. Einstellungen und Vorrat bleiben erhalten.
Passwort vergessen: `sudo frostikett-password`. Protokoll: `journalctl -u frostikett`.

## NFC-Sticker

Mit einer App wie „NFC Tools“ einen Eintrag vom Typ **URL** schreiben. Am zuverlässigsten mit der IP des Pi,
die dafür im Router fest vergeben sein muss:

| Adresse | öffnet |
|---|---|
| `http://IP/` | Datum |
| `http://IP/?preset=eingefroren` | Datum, „Eingefroren“ schon ausgewählt |
| `http://IP/?tab=name` | Name |
| `http://IP/?tab=text` | Freitext |
| `http://IP/?tab=more&kind=box` | Umzugskarton (`spice`, `cable`, `wifi` für Gewürz, Kabel, Gäste-WLAN) |
| `http://IP/stock` | Vorratsliste |

Das Scannen dieser Sticker druckt nie von selbst, erst der Knopf „Drucken“. Drucken direkt beim Scannen: siehe [Home Assistant](#home-assistant).

## Vorrat

Jedes Datumsetikett mit Inhalt kommt in die Liste unter `/stock` und bekommt einen QR-Code. Scannen öffnet das Etikett,
erst „Verbraucht“ hakt es ab, „Rückgängig“ holt es zurück. Mehrere gleiche Etiketten zählen als ein Eintrag mit Stückzahl.
Der Schalter „In den Vorrat“ auf der Druckseite schaltet beides für ein Etikett aus.

In der Verwaltung lässt sich der Vorrat ganz ausschalten. Dann fehlen auch „Haltbar“, Schnellauswahl und QR-Code;
die vorhandene Liste bleibt gespeichert.

Die Haltbarkeit kommt aus dem Feld „Haltbar“, sonst vom Lebensmittel, sonst von der Vorlage. Lebensmittel (Schnellauswahl)
und die Zahl der Tage für die Erinnerung stehen in der Verwaltung.

Die QR-Codes enthalten die IP des Pi zum Zeitpunkt des Drucks. Ändert sie sich, führen alte Codes ins Leere,
deshalb im Router fest vergeben. Für eine andere Adresse mit
`sudo systemctl edit --full frostikett` bei `ExecStart` `--url http://…` anhängen.

Jede Packung kann einen **Lagerort** haben, zum Beispiel Gefrierschrank oder Keller. Er steht auf dem Etikett und filtert die
Liste. Die Orte und den üblichen Ort jeder Vorlage legst du in der Verwaltung fest.

Die **Statistik** unter `/stats` zählt pro Monat, wie viel eingelagert, rechtzeitig verbraucht und erst nach Ablauf abgehakt wurde.

## Sicherung

In der Verwaltung lässt sich alles als eine Datei herunterladen und wieder einspielen, auch auf einer neuen SD-Karte
gleich in der Einrichtung beim Schritt „Drucker“. Die Datei enthält die Zugangsdaten für Gäste-WLAN, MQTT und Webhook
im Klartext, also sicher aufbewahren. Das Passwort der Verwaltung ist nicht dabei.

## Netzwerkdrucker

Mit einer 62-mm-Endlosrolle im Brother QL können auch Computer drucken: Der Drucker erscheint als „Frostikett“ im Netz
(CUPS auf dem Pi, `ipp://frostikett.local/printers/Frostikett`).
Formate: 62 mm breit, 29 bis 150 mm lang, dazu 62 × 250 mm als Endlosformat: Leerraum oben und unten wird abgeschnitten.
Die Aufträge laufen über die App, damit sich PC- und Küchendruck nicht stören. Ist der Drucker aus oder die Rolle leer,
wird der Auftrag abgebrochen und nicht später nachgeholt. Protokoll: `/var/log/cups/error_log`.

## Webhook

`POST /api/print` mit `Authorization: Bearer TOKEN` (Token steht in der Verwaltung) und JSON:

| Auftrag | JSON |
|---|---|
| Datum | `{"type":"date","preset":"eingefroren","item":"Hackfleisch"}` |
| Name | `{"type":"name","name":"Anna","with_date":true}` |
| Freitext | `{"type":"text","text":"Nicht essen!","size":"large"}` |
| Gesprochen | `{"type":"voice","text":"Bolognese, eingefroren, im Keller"}` |
| Gewürz | `{"type":"spice","name":"Paprika","with_date":true}` |
| Umzugskarton | `{"type":"box","room":"Küche","number":"4","content":"Töpfe"}` |
| Kabel | `{"type":"cable","text":"Router"}` |
| Gäste-WLAN | `{"type":"wifi"}` (Zugang aus der Verwaltung) |

Optional überall: `"copies": 1` bis `10`. Bei `date`: `days` (Haltbarkeit), `place` (Lagerort) und `"track": false` (nicht in den Vorrat). `size`: `small`, `medium`, `large`.
`GET /api/options` (gleiches Token) liefert Vorlagen, Lebensmittel, Lagerorte und Namen, praktisch für eine KI.
`GET /api/stock` liefert den Vorrat.
Fehler kommen als `{"error": "..."}` mit Status 400, 401 oder 503 (Drucker).
`confirmed: false` heißt: gesendet, aber nicht bestätigt. Dann nicht automatisch wiederholen.

## Home Assistant

1. In Home Assistant einen eigenen Benutzer anlegen (Einstellungen → Personen → Benutzer, nur lokaler Zugriff, kein Administrator).
2. In der Verwaltung unter „Home Assistant“ dessen IP, Benutzer und Passwort eintragen. Nötig sind Mosquitto und die MQTT-Integration.

Das Gerät „Etikettendrucker“ erscheint von selbst:

| Entität | Inhalt |
|---|---|
| `binary_sensor.frostikett_problem` | Rolle leer, Abdeckung offen usw.; `unavailable`, wenn der Pi offline ist |
| `sensor.frostikett_status` | Klartext, z. B. „Bereit“, „Ausgeschaltet“ |
| `sensor.frostikett_stock` | Anzahl, Liste als Attribut |
| `sensor.frostikett_expiring` | Anzahl bald ablaufender und abgelaufener Packungen, fertiger Text als Attribut `text` |

Drucken: Auftrag wie beim Webhook als JSON an `frostikett/print`, ein eigenes Feld `request` kommt in der Antwort auf
`frostikett/result` zurück. Ein Skript und vier Automationen als Vorlage stehen in
[`home-assistant/frostikett.de.yaml`](home-assistant/frostikett.de.yaml): Sprachbefehl „Druck ein Etikett: Bolognese, eingefroren“,
tägliche Erinnerung, Meldung bei Problemen und Drucken per NFC-Tag.

**Scannen, drucken, fertig:** Wer weder Inhalt noch Vorratsliste braucht, nimmt vier NFC-Tags für 30, 60, 90 und 180 Tage.
Beim Scannen kommt sofort ein Etikett „Eingefroren“ mit heutigem Datum und „Haltbar bis“. Das sind Tags von Home Assistant,
nicht die URL-Sticker von oben:

1. In Home Assistant unter Einstellungen → Tags vier Tags anlegen und mit der Home-Assistant-App auf die Sticker schreiben.
2. Die Automation `etikett_nfc` aus der Datei übernehmen und `TAG_30` bis `TAG_180` durch die Tag-IDs ersetzen.

Auf den Handys muss dafür die Home-Assistant-App installiert sein.

Die Dashboard-Karte „Was muss weg?“ steht in [`home-assistant/karte.de.yaml`](home-assistant/karte.de.yaml).

## Sicherheit

Nur fürs Heimnetz. Druckseite, Vorrat und Netzwerkdrucker brauchen keine Anmeldung, jeder im WLAN kann drucken, abhaken und das Gäste-WLAN-Etikett ansehen. Verwaltung und Webhook
sind geschützt, die Verbindung ist aber unverschlüsselt. Nicht per Portfreigabe oder Tunnel ins Internet stellen.

## Gestaltung

Glas (`.glass`) liegt nur auf der schwebenden Bedienebene: Leiste, Meldungen, Dialog. Etikett und Listen bleiben deckend.
Bei „Kontrast erhöhen“ werden die Flächen deckend, „Transparenz reduzieren“ melden nur Chromium-Browser an die Seite.

## Entwickeln

```bash
uv venv .venv && uv pip install -p .venv -r requirements.txt pytest
.venv/bin/python -m pytest
.venv/bin/python -m frostikett serve --simulate   # http://localhost:8080, ohne Drucker
```

## Lizenz

[GPL 3](LICENSE) oder neuer. Dies ist ein privates Projekt ohne Verbindung zu Brother, DYMO oder Zebra.
