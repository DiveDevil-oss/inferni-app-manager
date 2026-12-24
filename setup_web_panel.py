"""Sets up the web panel: its password and, if you use AMP, the AMP login. Run it again to change them.

Only the AMP login: setup_web_panel.py --amp http://127.0.0.1:8080 --control "Server01,Server02"
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

from manager.amp import LOGIN_FILE, api_url
from manager.web_panel import CONFIG_FILE, DEFAULT_PORT, HOST, MIN_PASSWORD, hash_password, save_private

ROOT = Path(__file__).resolve().parent


def ask_password() -> str:
    while True:
        first = getpass.getpass(f"New password for the web panel (at least {MIN_PASSWORD} characters): ")
        if len(first) < MIN_PASSWORD:
            print("Too short.")
        elif first != getpass.getpass("The same again: "):
            print("Not the same.")
        else:
            return first


def save_amp(url: str, names: str) -> None:
    user = input("AMP user: ").strip()
    password = getpass.getpass("AMP password: ")
    save_private(ROOT / LOGIN_FILE, {"url": url, "user": user, "password": password,
                                     "control": [n.strip() for n in names.split(",") if n.strip()]})
    print("Saved.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Sets up the web panel")
    parser.add_argument("--amp", metavar="ADDRESS", help="only set the AMP login, for this address")
    parser.add_argument("--control", default="", help="with --amp: instance names to control, with commas")
    args = parser.parse_args()
    if args.amp:
        try:
            api_url(args.amp)
        except ValueError as e:
            parser.error(str(e))
        save_amp(args.amp, args.control)
        return 0
    config = ROOT / CONFIG_FILE
    port = DEFAULT_PORT
    try:
        port = int(json.loads(config.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if not config.exists() or input("Change the web panel password? (y/n) ").strip().lower() == "y":
        save_private(config, {"port": port, "password": hash_password(ask_password())})
        print("Saved.")
    if input("Set up AMP? (y/n) ").strip().lower() == "y":
        print("Tip: use an AMP user that may only see, start and stop instances.")
        while True:
            url = input("AMP address (https://...): ").strip()
            try:
                api_url(url)
                break
            except ValueError as e:
                print(e)
        save_amp(url, input("Instance names you want to control, with commas (empty = view only): "))
    print(f"With App Manager open, go to http://{HOST}:{port}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")
    except OSError as error:
        sys.exit(str(error))
