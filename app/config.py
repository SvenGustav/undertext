"""Settings, read from environment variables or a .env file next to the project root."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.environ.get("DATA_DIR") or ROOT / "data")
CACHE_DIR = DATA_DIR / "cache"

PORT = int(os.environ.get("PORT", "8000"))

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

CACHE_DIR.mkdir(parents=True, exist_ok=True)
