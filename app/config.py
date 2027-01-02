"""Settings, read from environment variables or a .env file next to the project root."""
import os
import shutil
from pathlib import Path

from . import loose
from .subtitles import decode

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    try:  # (Notepad may save it in the old Windows way, and PowerShell's > as UTF-16)
        text = decode(env.read_bytes())
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip().replace("\0", "")  # (a NUL in one can't be put in the environment)
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.environ.get("DATA_DIR") or ROOT / "data")
CACHE_DIR = DATA_DIR / "cache"

PORT = loose.whole(os.environ.get("PORT"), 0)
PORT = PORT if 0 < PORT < 65536 else 8000

# OpenSubtitles.com REST API. The key is required for any search; username and
# password are optional but raise the daily download quota.
OPENSUBTITLES_API_KEY = os.environ.get("OPENSUBTITLES_API_KEY", "")
OPENSUBTITLES_USERNAME = os.environ.get("OPENSUBTITLES_USERNAME", "")
OPENSUBTITLES_PASSWORD = os.environ.get("OPENSUBTITLES_PASSWORD", "")
OPENSUBTITLES_USER_AGENT = "undertext v1.0"
# SubDL.com: a second source; a free key from the account panel on subdl.com.
SUBDL_API_KEY = os.environ.get("SUBDL_API_KEY", "")

# SubSource (subsource.net): a third source; a free key from your account's API page.
SUBSOURCE_API_KEY = os.environ.get("SUBSOURCE_API_KEY", "")

# TMDB (themoviedb.org), for ratings and themed rows: a free "API Key" or "API Read Access Token".
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
# YouTube Data API (free, from a Google Cloud project), for searching YouTube. Without it a pasted link still plays.
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
# Translating SVT's Swedish subtitles (optional; the local opus-mt model works without either)

# Whisper. large-v3 supports the sv->en "translate" task well; the turbo
# variants were not trained for translation, so avoid them here.
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "large-v3")
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cuda")
WHISPER_COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE_TYPE", "int8_float16")


def is_light(setting: str, nvidia: bool) -> bool:
    """LIGHT=1 or 0 decides; anything else (auto): light without an NVIDIA card."""
    s = setting.strip().lower()
    return True if s in ("1", "on", "yes", "true") else False if s in ("0", "off", "no", "false") else not nvidia


# Light settings, for a weak computer: the small Whisper model on the processor, loaded when first needed and
# leaving a core free, and films converted at 720p with the quickest preset. A model chosen by hand is kept.
LIGHT = is_light(os.environ.get("LIGHT", "auto"), shutil.which("nvidia-smi") is not None)
if LIGHT:
    WHISPER_DEVICE, WHISPER_COMPUTE_TYPE = "cpu", "int8"
    if WHISPER_MODEL == "large-v3":  # (what .env.example says: 3 GB, and far slower than speech on a processor)
        WHISPER_MODEL = "small"
WHISPER_THREADS = max(1, (os.cpu_count() or 2) - 1) if LIGHT else 0  # (0: its own choice)

# TinyASR writes down Swedish speech in Whisper's place (tiny_ear.py): 1 always, 0 never, auto with light settings.
TINYASR = os.environ.get("TINYASR", "auto").strip().lower()

CACHE_DIR.mkdir(parents=True, exist_ok=True)


def behind_launcher(ffmpeg: str | None) -> Path | None:
    """The folder of the real ffmpeg when the one found is Chocolatey's or Scoop's launcher. Stopping a launcher leaves
    the ffmpeg it started running, and whoever reads from it waits for ever."""
    if not ffmpeg:
        return None
    d = Path(ffmpeg).parent
    if d.name.lower() == "bin" and d.parent.name.lower() == "chocolatey":
        real = sorted((d.parent / "lib").glob("ffmpeg*/tools/**/ffmpeg.exe"))
    elif d.name.lower() == "shims" and d.parent.name.lower() == "scoop":
        real = sorted((d.parent / "apps").glob("ffmpeg*/current/**/ffmpeg.exe"))
    else:
        return None
    return real[0].parent if real else None


if os.name == "nt" and (_real := behind_launcher(shutil.which("ffmpeg"))):
    os.environ["PATH"] = str(_real) + os.pathsep + os.environ.get("PATH", "")
