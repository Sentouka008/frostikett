<img src="assets/icon.svg" width="64" height="64" alt="">

# Frostikett

[![Tests](https://github.com/Sentouka008/frostikett/actions/workflows/test.yml/badge.svg)](https://github.com/Sentouka008/frostikett/actions/workflows/test.yml)

<img src="docs/box.svg" align="right" width="200" alt="">

*[Deutsch](README.de.md)*

Kitchen labels from your phone: tap an NFC sticker, see the label, print it. Printed food goes onto a stock list and is
checked off by QR code. Home Assistant reminds you before something expires. Runs on its own on a Raspberry Pi,
in English or German.

[![Watch the video (42 seconds)](docs/video.jpg)](https://github.com/Sentouka008/frostikett/releases/download/v1.0.1/frostikett-video-en.mp4)

*[Watch the video (42 seconds)](https://github.com/Sentouka008/frostikett/releases/download/v1.0.1/frostikett-video-en.mp4)*

![Print page with quick picks, moving box, stock list and setup](docs/preview.png)

You need a label printer and a Raspberry Pi with Wi-Fi (tested with a Pi 3 A+ and Raspberry Pi OS Lite, 64-bit).
NFC stickers and Home Assistant are optional.

## Printers

| Printer | Connection | Status |
|---|---|---|
| Brother QL-700 with 62 mm continuous roll | USB | **in daily use** |
| Other Brother QL models (QL-500 to QL-1115NWB) and rolls | USB | untested |
| Other brands with a CUPS driver, e.g. DYMO LabelWriter or Zebra | CUPS | untested on a real device |

Labels must be at least 50 mm wide; on die-cut labels the longer side counts. The text shrinks to fit.

- **Brother QL**: model and roll are detected. Empty roll, open cover and other faults show up on the page and in Home Assistant.
  The black/red roll DK-22251 (QL-800, QL-810W, QL-820NWB) has a switch in the settings; labels are still printed in black.
- **Others**: set the printer up in CUPS on the Pi, then pick it and its label size in the settings. For a DYMO:
  ```bash
  sudo apt install -y printer-driver-dymo
  sudo lpinfo -v                     # shows the address, e.g. usb://DYMO/LabelWriter%20450?serial=…
  sudo lpinfo -m | grep -i dymo      # shows the driver, e.g. dymo:0/cups/model/lw450.ppd
  sudo lpadmin -p DYMO -v 'ADDRESS' -m 'DRIVER' -E
  ```
  The driver must come with a PPD file. CUPS does not say which labels are loaded, and reports faults only roughly.

Did yours work, or not? Please open an issue with the model and label size.

## Setup

1. Write **Raspberry Pi OS Lite (64-bit)** to the microSD card with Raspberry Pi Imager **2 or newer** (version 1.8.5
   silently drops Wi-Fi, user and SSH). Set hostname `frostikett`, Wi-Fi, time zone, user and SSH there.
2. Connect the printer by USB and switch it on. On the QL-700 the **Editor Lite** light must be off (hold the button).
3. Install on the Pi (takes a few minutes):
   ```bash
   sudo apt install -y git
   git clone https://github.com/Sentouka008/frostikett.git
   sudo frostikett/deploy/install.sh
   ```
4. Open `http://frostikett.local/` in a browser. The page guides you through password, test print, stock, names, guest Wi-Fi
   and Home Assistant. Skip what you don't need.

Do step 4 right away: until a password is set, anyone on your network can do it.
Everything can be changed later in the settings (`/admin`).

Update: `cd frostikett && git pull && sudo deploy/install.sh`. Settings and stock are kept.
Forgot the password: `sudo frostikett-password`. Log: `journalctl -u frostikett`.

## NFC stickers

Write a **URL** record with an app such as NFC Tools. The Pi's IP address is the most reliable; reserve it in your router.

| Address | opens |
|---|---|
| `http://IP/` | Date |
| `http://IP/?preset=frozen` | Date with “Frozen” selected (copy the link in the settings) |
| `http://IP/?tab=name` | Name |
| `http://IP/?tab=text` | Free text |
| `http://IP/?tab=more&kind=box` | Moving box (`spice`, `cable`, `wifi` for spice, cable, guest Wi-Fi) |
| `http://IP/stock` | Stock list |

Scanning these never prints by itself; the Print button does. To print on scan, see [Home Assistant](#home-assistant).

## Stock

Every date label with contents goes onto the list at `/stock` and gets a QR code. Scanning it opens the label; only “Used up”
checks it off, and “Undo” brings it back. Identical labels are counted as one entry. A switch on the print page leaves out
a single label, one in the settings turns the whole stock feature off.

Shelf life comes from the field on the print page, otherwise from the food, otherwise from the template.

QR codes contain the Pi's IP at the time of printing. If it changes, old codes lead nowhere. To use a different address,
add `--url http://…` to `ExecStart` with `sudo systemctl edit --full frostikett`.

Each pack can have a **location** such as freezer or cellar. It is printed on the label and filters the list.
Set the locations, and the usual one for each date preset, in the settings.

**Statistics** at `/stats` count per month how much was stored, used in time, or checked off only after it had expired.

## Backup

The settings page downloads everything as one file and restores it, also on a new SD card right in the setup at the
“Printer” step. The file contains the credentials for guest Wi-Fi, MQTT and webhook as plain text, so keep it safe.
The admin password is not included.

## Network printer

With a 62 mm continuous roll in a Brother QL, computers can print too: the Pi shares the printer as “Frostikett”
(`ipp://frostikett.local/printers/Frostikett`). Sizes are 62 mm wide and 29 to 150 mm long, plus an endless format that is
trimmed to its content. If the printer is off or empty, the job is cancelled, not printed later.

## Webhook

`POST /api/print` with `Authorization: Bearer TOKEN` (see settings) and JSON:

| Label | JSON |
|---|---|
| Date | `{"type":"date","preset":"frozen","item":"Minced beef"}` |
| Name | `{"type":"name","name":"Anna","with_date":true}` |
| Free text | `{"type":"text","text":"Do not eat!","size":"large"}` |
| Spoken | `{"type":"voice","text":"Bolognese, frozen, in the cellar"}` |
| Spice | `{"type":"spice","name":"Paprika","with_date":true}` |
| Moving box | `{"type":"box","room":"Kitchen","number":"4","content":"Pots"}` |
| Cable | `{"type":"cable","text":"Router"}` |
| Guest Wi-Fi | `{"type":"wifi"}` (details from the settings) |

Optional for all: `"copies"` from 1 to 10. For `date`: `days` (shelf life), `place` (location) and `"track": false` (keep off the stock list).
`size` is `small`, `medium` or `large`. `GET /api/options` lists templates, foods, locations and names, handy for an AI assistant;
`GET /api/stock` returns the stock. Both need the same token.

Errors come as `{"error": "..."}` with status 400, 401 or 503 (printer). `confirmed: false` means sent but not confirmed:
don't repeat it automatically.

## Home Assistant

1. Create a separate user in Home Assistant (local access only, no administrator). Mosquitto and the MQTT integration are required.
2. Enter Home Assistant's IP, that user and the password in the settings.

The device appears by itself:

| Entity | Content |
|---|---|
| `binary_sensor.frostikett_problem` | Empty roll, open cover etc.; `unavailable` when the Pi is offline |
| `sensor.frostikett_status` | Plain text such as “Ready” |
| `sensor.frostikett_stock` | Count, with the list as attribute |
| `sensor.frostikett_expiring` | Count of expiring and expired packs, ready-made message in the attribute `text` |

To print, send the webhook JSON to `frostikett/print`. A field `request` of your own comes back in the answer on `frostikett/result`.
[`home-assistant/frostikett.yaml`](home-assistant/frostikett.yaml) has a script and four automations to start from:
voice command “Print a label for bolognese, frozen”, daily reminder, problem messages and printing by NFC tag.

**Scan, print, done:** if you don't need contents or a stock list, use four NFC tags for 30, 60, 90 and 180 days. Scanning one
prints a “Frozen” label with today's date and the best-before date straight away. These are Home Assistant tags, not the URL stickers from above:

1. In Home Assistant, create four tags under Settings → Tags and write them to the stickers with the Home Assistant app.
2. Copy the automation `label_by_tag` from the file and replace `TAG_30` to `TAG_180` with the tag IDs.

Phones need the Home Assistant app for this.

The dashboard card “What needs to go?” is in [`home-assistant/card.yaml`](home-assistant/card.yaml).

## Security

For your home network only. Print page, stock and network printer need no login: anyone on your Wi-Fi can print, check off and
see the guest Wi-Fi label. Settings and webhook are protected, but the connection is not encrypted.
Don't expose Frostikett to the internet.

## Development

```bash
uv venv .venv && uv pip install -p .venv -r requirements.txt pytest
.venv/bin/python -m pytest
.venv/bin/python -m frostikett serve --simulate   # http://localhost:8080, no printer needed
```

Code comments are in German. To add a language, see `frostikett/i18n.py`.

## License

[GPL 3](LICENSE) or later. A private project, not affiliated with Brother, DYMO or Zebra.
