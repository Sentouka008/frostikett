import argparse
import getpass
import os
import sys

from .core import Desk
from .i18n import UserError
from .mqtt import Bridge
from .printer import SimulatedPrinter
from .store import Store
from .web import create_app, set_password


def main():
    parser = argparse.ArgumentParser(prog="frostikett")
    parser.add_argument("command", choices=["serve", "set-password"])
    parser.add_argument("--data", default=os.environ.get("STATE_DIRECTORY", "data"))
    parser.add_argument("--device", help="e.g. /dev/usb/lp0, detected by default")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--simulate", action="store_true", help="try it without a printer")
    parser.add_argument("--require-timesync", action="store_true")
    parser.add_argument("--url", help="address used in QR codes, default http://<own IP>")
    args = parser.parse_args()
    store = Store(args.data)

    if args.command == "set-password":
        first = getpass.getpass("New admin password: ")
        if first != getpass.getpass("Repeat: "):
            sys.exit("The passwords do not match.")
        try:
            set_password(store, first)
        except UserError as exc:
            sys.exit(exc.translate("en"))
        print("Saved.")
        return

    from waitress import serve
    printer = SimulatedPrinter(store.folder / "label.png") if args.simulate else None
    print(f"Running on port {args.port}", flush=True)
    desk = Desk(store, printer, args.require_timesync, args.url, args.port, args.device)
    bridge = Bridge(desk)
    bridge.restart()
    serve(create_app(desk, bridge), host=args.host, port=args.port, threads=6)


main()
