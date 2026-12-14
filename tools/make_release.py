"""Build the downloads for a GitHub release into dist/release/ (run by .github/workflows/release.yml):

    python tools/make_release.py

  undertext-windows.zip         the app, for install.cmd / install.ps1 (unpack, double-click install.cmd)
  undertext-linux-macos.tar.gz  the same files for install.sh (scripts kept executable)
  undertext-lg-tv.ipk           the old-LG-TV launcher; it asks for the PC's address at the first start

Only files git tracks go in, so .env, data/ and .venv can never end up in a download.
"""
from __future__ import annotations

import io
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import make_lg_ipk  # noqa: E402

OUT = ROOT / "dist" / "release"
TOP = "undertext"


def tracked() -> list[str]:
    r = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    files = [f for f in r.stdout.decode("utf-8").split("\0") if f]
    return sorted(f for f in files if (ROOT / f).is_file())


def windows_zip(files: list[str], path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files:
            data = (ROOT / f).read_bytes()
            if f.endswith((".cmd", ".ps1")):  # cmd.exe misreads batch files with LF line ends
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            z.writestr(zipfile.ZipInfo(f"{TOP}/{f}", time.localtime()[:6]), data, zipfile.ZIP_DEFLATED)


def unix_tar(files: list[str], path: Path) -> None:
    now = int(time.time())
    with tarfile.open(path, "w:gz", compresslevel=9) as t:
        for f in files:
            data = (ROOT / f).read_bytes()
            if f.endswith((".sh", ".py")) and b"\r\n" in data:
                data = data.replace(b"\r\n", b"\n")  # a Windows checkout: scripts must have LF to run
            info = tarfile.TarInfo(f"{TOP}/{f}")
            info.size, info.mtime = len(data), now
            info.mode = 0o755 if f.endswith(".sh") else 0o644
            t.addfile(info, io.BytesIO(data))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = tracked()
    for f in files:
        if (f.startswith((".env", "data/", "dist/", ".venv/")) and f != ".env.example") or "sources.json" in f:
            raise SystemExit(f"{f} is tracked by git: it must never be released")
    windows_zip(files, OUT / "undertext-windows.zip")
    unix_tar(files, OUT / "undertext-linux-macos.tar.gz")
    ipk = make_lg_ipk.build("", OUT / "lg")
    (OUT / "undertext-lg-tv.ipk").write_bytes(ipk.read_bytes())
    for p in sorted(OUT.glob("undertext-*")):
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size // 1024} KB")
    print(f"{len(files)} files")


if __name__ == "__main__":
    main()
