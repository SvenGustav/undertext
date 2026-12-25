"""The last part of the Windows setup (undertext-setup.exe runs it with undertext's own Python, in a
window that shows what it does):

    python tools/postinstall.py [--keys FILE] [--whisper] [--hymt]

  1. .env from .env.example (Whisper on the processor when there is no NVIDIA card)
  2. the keys typed in the setup wizard, checked with their sites (tools/settings.py)
  3. ffmpeg, if this PC has none: the GPL build from github.com/BtbN/FFmpeg-Builds, into ffmpeg/
  4. with an NVIDIA card: the CUDA libraries Whisper needs (pip, about 1 GB)
  5. the models asked for (tools/setup_models.py; opus-mt comes with the setup)

Anything that fails is reported and can be done again later; it never stops the setup.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
problems: list[str] = []


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def has_nvidia() -> bool:
    return shutil.which("nvidia-smi") is not None


def make_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        print("Kept your settings.")
        return
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    if not has_nvidia():
        text = text.replace("WHISPER_DEVICE=cuda", "WHISPER_DEVICE=cpu").replace(
            "WHISPER_COMPUTE_TYPE=int8_float16", "WHISPER_COMPUTE_TYPE=int8")
    env.write_text(text, encoding="utf-8")
    print("Created the settings.")


def keys(path: Path) -> None:
    import settings
    if settings.from_file(path):
        problems.append("a key wasn't accepted: fix it with \"undertext settings\" in the Start menu")


def ffmpeg() -> None:
    own = ROOT / "ffmpeg" / "bin" / "ffmpeg.exe"
    found = shutil.which("ffmpeg")
    if own.exists() or found:
        print(f"Found {own if own.exists() else found}")
        return
    print("Downloading ffmpeg (about 200 MB)...")
    from setup_models import download
    with tempfile.TemporaryDirectory(dir=ROOT / "data") as tmp:
        z = Path(tmp) / "ffmpeg.zip"
        download(FFMPEG_URL, z)
        own.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(z) as zf:
            for name in zf.namelist():
                if name.endswith(("/bin/ffmpeg.exe", "/bin/ffprobe.exe")):
                    (own.parent / Path(name).name).write_bytes(zf.read(name))
    print(f"ffmpeg ready ({own.parent})")


def cuda() -> None:
    if not has_nvidia():
        print("No NVIDIA card: light settings are on (a small Whisper model on the processor). Real subtitles and SVT's own work as usual.")
        return
    import importlib.util

    def have(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except ModuleNotFoundError:  # no nvidia package at all yet
            return False

    if have("nvidia.cublas") and have("nvidia.cudnn"):
        print("NVIDIA card found; the CUDA libraries for Whisper are already there.")
        return
    print("NVIDIA card found: getting the CUDA libraries for Whisper (about 1 GB, a few minutes)...")
    pkgs = [ln.strip() for ln in (ROOT / "requirements-gpu.txt").read_text().splitlines() if ln.strip().startswith("nvidia-")]
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
                        "--progress-bar", "off", *pkgs])
    if r.returncode:
        problems.append("the CUDA libraries didn't install: run the setup again to retry")


def models(names: list[str]) -> None:
    import setup_models
    if setup_models.main(names):
        problems.append("a model didn't download: it is fetched again when needed")


def address() -> None:
    """The address to open on other devices, for the setup's last page."""
    import socket
    from app import config
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        ip = "127.0.0.1"
    url = f"http://{ip}:{config.PORT}/"
    (ROOT / "data" / "address.txt").write_text(url, encoding="utf-8")
    print(f"Open undertext in any browser on your home network: {url}")


def main(argv: list[str]) -> int:
    (ROOT / "data").mkdir(exist_ok=True)
    os.chdir(ROOT)
    want = [n for n in ("hymt", "whisper") if f"--{n}" in argv]
    key_file = Path(argv[argv.index("--keys") + 1]) if "--keys" in argv else None
    for title, job in (("Settings", make_env),
                       ("Subtitle sites and TMDB", (lambda: keys(key_file)) if key_file else None),
                       ("ffmpeg", ffmpeg),
                       ("Graphics card", cuda),
                       ("Models", (lambda: models(want)) if want else None),
                       ("Address", address)):
        if job is None:
            continue
        step(title)
        try:
            job()
        except Exception as e:  # never stop the setup over one part
            print(f"Failed: {e}")
            problems.append(f"{title.lower()}: {e}")
    print()
    if problems:
        print("Done, but:")
        for p in problems:
            print("  - " + p)
        input("\nPress Enter to finish the setup.")
    else:
        print("Done.")
        time.sleep(2)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
