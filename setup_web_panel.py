"""Sets up the web panel: its password and, if you use AMP, the AMP login. Run it again to change them."""
from __future__ import annotations

import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

from manager.amp import LOGIN_FILE, api_url
from manager.web_panel import CONFIG_FILE, DEFAULT_PORT, HOST, MIN_PASSWORD, hash_password

ROOT = Path(__file__).resolve().parent


def save_private(path: Path, data: dict) -> None:
    """Write a file only this Windows user and the system can read."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("", encoding="utf-8")
    if os.name == "nt":
        user = f"{os.environ.get('USERDOMAIN', '.')}\\{getpass.getuser()}"
        done = subprocess.run(["icacls", str(tmp), "/inheritance:r", "/grant:r", f"{user}:F", "*S-1-5-18:F"],
                              capture_output=True)
        if done.returncode:
            tmp.unlink()
            raise OSError(f"Could not protect {path.name}")
    else:
        tmp.chmod(0o600)
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def ask_password() -> str:
    while True:
        first = getpass.getpass(f"New password for the web panel (at least {MIN_PASSWORD} characters): ")
        if len(first) < MIN_PASSWORD:
            print("Too short.")
        elif first != getpass.getpass("The same again: "):
            print("Not the same.")
        else:
            return first


def main() -> int:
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
        user = input("AMP user: ").strip()
        password = getpass.getpass("AMP password: ")
        names = input("Instance names you want to control, with commas (empty = view only): ")
        save_private(ROOT / LOGIN_FILE, {"url": url, "user": user, "password": password,
                                         "control": [n.strip() for n in names.split(",") if n.strip()]})
        print("Saved.")
    print(f"With App Manager open, go to http://{HOST}:{port}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")
    except OSError as error:
        sys.exit(str(error))
