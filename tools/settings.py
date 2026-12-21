"""undertext's settings: the free keys for the subtitle sites and TMDB. Asks, checks each key with its
site, saves it and restarts undertext, so nobody has to edit a file.

    python tools/settings.py                 ask in this window (Enter keeps what is there)
    python tools/settings.py --install       the same, from an installer (no restart, no pause)
    python tools/settings.py --from FILE     take KEY=VALUE lines from FILE (the Windows setup), check and
                                             save them, then delete FILE

Run with undertext's own Python (the Start menu's "undertext settings" does that on Windows).
"""
from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
ENV = ROOT / ".env"

# (name in .env, question, secret, help shown before the question)
FIELDS = [
    ("OPENSUBTITLES_API_KEY", "OpenSubtitles API key", False,
     "OpenSubtitles (free): sign up at opensubtitles.com, then \"New consumer\" at\n"
     "https://www.opensubtitles.com/en/consumers gives a key. With your username and password too you\n"
     "get 20 downloads a day instead of 5."),
    ("OPENSUBTITLES_USERNAME", "OpenSubtitles username", False, ""),
    ("OPENSUBTITLES_PASSWORD", "OpenSubtitles password", True, ""),
    ("SUBDL_API_KEY", "SubDL API key", False,
     "SubDL (free): sign up at subdl.com and copy the key from https://subdl.com/panel/api"),
    ("SUBSOURCE_API_KEY", "SubSource API key", False,
     "SubSource (free): sign up at subsource.net and copy the key from your account's API page."),
    ("TMDB_API_KEY", "TMDB key", False,
     "TMDB (free), for ratings, themed rows and better subtitle searches: sign up at themoviedb.org,\n"
     "then https://www.themoviedb.org/settings/api (either the API Key or the Read Access Token)."),
    ("YOUTUBE_API_KEY", "YouTube API key", False,
     "YouTube (free), for searching YouTube: at https://console.cloud.google.com make a project, turn on\n"
     "\"YouTube Data API v3\", then Credentials -> Create credentials -> API key."),
]
NAMES = [f[0] for f in FIELDS]


def read_env() -> list[str]:
    if not ENV.exists():
        example = ROOT / ".env.example"
        ENV.write_text(example.read_text(encoding="utf-8") if example.exists() else "", encoding="utf-8")
    return ENV.read_text(encoding="utf-8-sig").splitlines()


def get(lines: list[str], name: str) -> str:
    for line in lines:
        k, sep, v = line.partition("=")
        if sep and k.strip() == name:
            return v.strip().strip('"').strip("'")
    return ""


def put(lines: list[str], name: str, value: str) -> None:
    for i, line in enumerate(lines):
        k, sep, _ = line.partition("=")
        if sep and k.strip() == name:
            lines[i] = f"{name}={value}"
            return
    lines.append(f"{name}={value}")


def save(lines: list[str]) -> None:
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check(values: dict[str, str]) -> list[tuple[str, bool | None, str]]:
    """Each site with its key from `values`: (site, works? (None: not set up), what it said)."""
    from app import config
    for name, value in values.items():
        setattr(config, name, value)
    from app import opensubs, subdl, subsource, tmdb

    out = []
    for site, client in (("OpenSubtitles", opensubs.client), ("SubDL", subdl.client), ("SubSource", subsource.client)):
        if site == "OpenSubtitles":
            client._token = None  # log in again with these details
        st = client.check()
        if not st["enabled"]:
            out.append((site, None, "not set up"))
        elif st["ok"]:
            more = ""
            if site == "OpenSubtitles":
                more = (f", logged in, {st.get('remaining_downloads')} downloads left today" if st.get("logged_in")
                        else ", not logged in (5 downloads a day)")
            out.append((site, True, "works" + more))
        else:
            out.append((site, False, st["error"] or "didn't accept the key"))
    t = tmdb.Tmdb()
    if not t.enabled:
        out.append(("TMDB", None, "not set up"))
    else:
        try:
            t.get("/configuration")
            out.append(("TMDB", True, "works"))
        except Exception as e:
            out.append(("TMDB", False, f"didn't accept the key ({str(e)[:80]})"))
    if not getattr(config, "YOUTUBE_API_KEY", ""):
        out.append(("YouTube", None, "not set up"))
    else:
        from app import youtube
        try:
            youtube._get("videos", part="id", id="jNQXAC9IVRw")
            out.append(("YouTube", True, "works"))
        except Exception as e:
            out.append(("YouTube", False, f"didn't accept the key ({str(e)[:80]})"))
    return out


def show(results: list[tuple[str, bool | None, str]]) -> None:
    color = sys.stdout.isatty() and os.name != "nt" or os.environ.get("WT_SESSION")
    for site, ok, text in results:
        mark = "  -  " if ok is None else ("  OK " if ok else "  !! ")
        line = f"{mark}{site}: {text}"
        if color and ok is not None:
            line = ("\033[32m" if ok else "\033[31m") + line + "\033[0m"
        print(line)
    if not any(ok for _, ok, _ in results[:3]):
        print("\nWithout a subtitle site, English comes from SVT's own subtitles and Whisper. That works too;")
        print("a site finds real English subtitles for many films and series.")


def restart() -> None:
    """Restart a running undertext so it uses the new keys."""
    if os.name == "nt":
        for task in ("undertext server", "SVT Sven Gustav server"):
            q = subprocess.run(["schtasks", "/Query", "/TN", task], capture_output=True)
            if q.returncode == 0:
                subprocess.run(["schtasks", "/End", "/TN", task], capture_output=True)
                subprocess.run(["schtasks", "/Run", "/TN", task], capture_output=True)
                print("undertext restarted with the new keys.")
                return
    elif shutil.which("systemctl"):
        r = subprocess.run(["systemctl", "--user", "is-active", "--quiet", "undertext"])
        if r.returncode == 0:
            subprocess.run(["systemctl", "--user", "restart", "undertext"])
            print("undertext restarted with the new keys.")
            return
    print("If undertext is running, restart it to use the new keys.")


def ask(installing: bool = False) -> None:
    lines = read_env()
    if installing:
        print("undertext finds real English subtitles on three free sites, and ratings on TMDB. Each needs a")
        print("free key; all are optional (without them the English comes from SVT and Whisper).")
        print("Paste a key and press Enter, or just press Enter to skip. Change them later with \"undertext settings\".")
    else:
        print("undertext settings. All of these are free and optional; press Enter to keep what is there,")
        print("or type - to remove a key.")
    for name, question, secret, help_text in FIELDS:
        old = get(lines, name)
        if help_text:
            print("\n" + help_text)
        shown = "not set" if not old else ("set" if secret or "KEY" in name else old)
        prompt = f"{question} [{shown}]: "
        try:
            value = (getpass.getpass(prompt) if secret else input(prompt)).strip()
        except EOFError:
            value = ""
        if value == "-":
            put(lines, name, "")
        elif value:
            put(lines, name, value)
    save(lines)
    values = {n: get(lines, n) for n in NAMES}
    if not any(values.values()):
        return
    print("\nChecking the keys...")
    show(check(values))
    if not installing:
        restart()


def from_file(path: Path) -> int:
    lines = read_env()
    try:
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = raw.partition("=")
            if sep and name.strip() in NAMES and value.strip():
                put(lines, name.strip(), value.strip())
    finally:
        path.unlink(missing_ok=True)  # it held the keys in plain text
    save(lines)
    results = check({n: get(lines, n) for n in NAMES})
    show(results)
    return 1 if any(ok is False for _, ok, _ in results) else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--from":
        sys.exit(from_file(Path(sys.argv[2])))
    installing = "--install" in sys.argv
    try:
        ask(installing)
    except KeyboardInterrupt:
        print("\nNothing changed.")
    if os.name == "nt" and not installing:
        input("\nPress Enter to close.")
