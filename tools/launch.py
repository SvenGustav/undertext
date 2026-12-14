"""Open undertext: start the server if it isn't running, then open it in the browser. The Start menu's
"undertext" runs this with pythonw (no window).

    python tools/launch.py [--no-browser]
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK = "undertext server"


def port() -> int:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == "PORT" and v.strip().isdigit():
                return int(v.strip())
    return 8000


def running(p: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{p}/api/info", timeout=3):
            return True
    except OSError:
        return False


def start() -> None:
    if os.name == "nt":
        if subprocess.run(["schtasks", "/Query", "/TN", TASK], capture_output=True).returncode == 0:
            subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True)
            return
        pyw = Path(sys.executable).with_name("pythonw.exe")
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([str(pyw if pyw.exists() else sys.executable), "-m", "app.serve"], cwd=ROOT,
                         creationflags=flags, close_fds=True)
    else:
        subprocess.Popen([sys.executable, "-m", "app.serve"], cwd=ROOT, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main(argv: list[str]) -> int:
    p = port()
    if not running(p):
        start()
        for _ in range(90):
            time.sleep(1)
            if running(p):
                break
        else:
            return 1
    if "--no-browser" not in argv:
        webbrowser.open(f"http://localhost:{p}/")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
