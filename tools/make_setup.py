"""Build the Windows setup, dist/undertext-setup.exe (run on Windows, with Python 3.13 and Inno Setup 6):

    python tools/make_setup.py --version 1.0.1 [--opus-from DIR] [--no-compile]

It puts together dist/setup/undertext:
  - undertext's files (those git tracks, without the tests and the installers for other systems)
  - its own Python (python.org's embeddable build) with the packages from requirements.txt and pip
    (pip fetches the CUDA libraries at install time, only where there is an NVIDIA card)
  - ffmpeg and ffprobe (GPL shared build from github.com/BtbN/FFmpeg-Builds)
  - the opus-mt translation model, converted here (or copied from --opus-from)
  - the icon
then compiles tools/undertext.iss with Inno Setup. Downloads are kept in dist/cache.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
DIST = ROOT / "dist"
CACHE = DIST / "cache"
OUT = DIST / "setup" / "undertext"
PY_VERSION = "3.13.14"  # the newest 3.13 with an embeddable build; wheels are fetched for 3.13 to match
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl-shared.zip"  # the libraries once, as DLLs
KEEP = ("app/", "static/", "tools/", "scripts/")
KEEP_FILES = {"requirements.txt", "requirements-gpu.txt", ".env.example", "LICENSE", "README.md"}
SKIP = {"scripts/start.sh", "tools/make_release.py", "tools/make_setup.py", "tools/undertext.iss"}


def run(*cmd, **kw) -> None:
    print(">", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def fetch(url: str) -> Path:
    from setup_models import download
    dest = CACHE / url.rsplit("/", 1)[1]
    if not dest.exists():
        print(f"Downloading {url}")
        download(url, dest)
    return dest


def app_files() -> None:
    # tracked files, and new ones git doesn't ignore
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.split("\n")
    n = 0
    for name in names:
        if not name or name in SKIP or not (name.startswith(KEEP) or name in KEEP_FILES) or not (ROOT / name).is_file():
            continue
        if name.startswith((".env", "data/", "dist/", ".venv/")) and name != ".env.example":
            sys.exit(f"refusing to package {name}")
        dest = OUT / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, dest)
        n += 1
    print(f"{n} files of undertext")


def python() -> None:
    py = OUT / "python"
    with zipfile.ZipFile(fetch(PY_URL)) as z:
        z.extractall(py)
    # The embeddable build ignores PYTHONPATH and the current folder: list undertext's folder (..) and
    # turn on site-packages, where the packages below and the CUDA libraries go.
    pth = next(py.glob("python3*._pth"))
    zipname = next(py.glob("python3*.zip")).name
    pth.write_text(f"{zipname}\n.\n..\nimport site\n", encoding="ascii")
    reqs = [ln for ln in (ROOT / "requirements.txt").read_text().splitlines()
            if ln.strip() and not ln.startswith("#") and not ln.startswith("pytest")]
    run(sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
        "--target", py / "Lib" / "site-packages", "--only-binary=:all:", "--platform", "win_amd64",
        "--python-version", "3.13", "--implementation", "cp", "pip", *reqs)
    print(f"Python {PY_VERSION} with {', '.join(reqs)}")


def ffmpeg() -> None:
    bin_ = OUT / "ffmpeg" / "bin"
    bin_.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(fetch(FFMPEG_URL)) as z:
        for name in z.namelist():
            base = name.rsplit("/", 1)[-1]
            if name.endswith(("/bin/ffmpeg.exe", "/bin/ffprobe.exe")) or ("/bin/" in name and name.endswith(".dll")):
                (bin_ / base).write_bytes(z.read(name))
            elif base == "LICENSE.txt":
                (OUT / "ffmpeg" / "LICENSE.txt").write_bytes(z.read(name))
    (OUT / "ffmpeg" / "README.txt").write_text(
        "FFmpeg (https://ffmpeg.org), GPL build from https://github.com/BtbN/FFmpeg-Builds, unchanged.\n"
        "Its source code: https://github.com/FFmpeg/FFmpeg and the build scripts at the address above.\n",
        encoding="utf-8")
    print("ffmpeg")


def opus(src: Path | None) -> None:
    dest = OUT / "data" / "models" / "opus-mt-sv-en"
    if src:
        shutil.copytree(src, dest)
    else:
        work = DIST / "setup" / "work"
        run(sys.executable, ROOT / "tools" / "setup_models.py", "opus", env={**os.environ, "DATA_DIR": str(work)})
        shutil.copytree(work / "models" / "opus-mt-sv-en", dest)
    if not (dest / "model.bin").exists():
        sys.exit("opus-mt: no model.bin")
    print("opus-mt")


def icon() -> None:
    """undertext.ico: the app's icon at 16-256 px, as PNGs inside an ICO (Windows Vista and later)."""
    from make_lg_ipk import icon as png_icon
    sizes = (16, 24, 32, 48, 64, 256)
    images = [png_icon(s) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for s, data in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    (OUT / "undertext.ico").write_bytes(head + entries + b"".join(images))
    print("icon")


def iscc() -> Path:
    for p in (shutil.which("iscc"), r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe")):
        if p and Path(p).exists():
            return Path(p)
    sys.exit("Inno Setup 6 not found (https://jrsoftware.org/isinfo.php, or: winget install JRSoftware.InnoSetup)")


def main(argv: list[str]) -> None:
    version = (argv[argv.index("--version") + 1] if "--version" in argv else "0.0.0").lstrip("v")
    opus_from = Path(argv[argv.index("--opus-from") + 1]) if "--opus-from" in argv else None
    if os.name != "nt":
        sys.exit("Build the Windows setup on Windows.")
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    app_files()
    python()
    ffmpeg()
    opus(opus_from)
    icon()
    if "--no-compile" in argv:
        return
    run(iscc(), f"/DVersion={version}", f"/DSource={OUT}", f"/DOutDir={DIST}", ROOT / "tools" / "undertext.iss")
    exe = DIST / "undertext-setup.exe"
    print(f"\n{exe} ({exe.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main(sys.argv[1:])
