"""The second server (see tools/sim.py): the copy's code on the copy's data, on 127.0.0.1:8001, for the simulated
TV (tools/sim_tv.py) to use while the real server serves the home.

    .venv\\Scripts\\python.exe data\\sim\\code\\tools\\sim_server.py

It does everything a page asks for that needs only the data, and SVT Play's own pages and streams. What would take
from the real server or the home is not run in it, whatever a page asks for:
  - no Whisper and no translation model (the graphics card is the real server's), no ffmpeg, no llama-server;
  - no IPTV list: its copy of the lists has no account and no address (each list has one connection);
  - no outside service with a key (subtitles, TMDB, YouTube): it is given no keys, and they are refused anyway;
  - no saved subtitle jobs taken up again, no keeping the PC awake, no changing priorities.
Its log is data/sim/server.log."""
import logging
import os
import subprocess
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
SIM = CODE.parent
sys.path.insert(0, str(CODE))
os.chdir(CODE)
PORT = int(os.environ.get("SIM_PORT") or 8001)  # (8002: the twin with the real code, tools/sim.py twin)
os.environ.update(DATA_DIR=str(SIM / "data"), PORT=str(PORT), WHISPER_DEVICE="cpu",
                  OPENSUBTITLES_API_KEY="", OPENSUBTITLES_USERNAME="", OPENSUBTITLES_PASSWORD="",
                  SUBDL_API_KEY="", SUBSOURCE_API_KEY="", TMDB_API_KEY="", YOUTUBE_API_KEY="")
logging.basicConfig(filename=SIM / "server.log", level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("sim")

# Programs it may not start.
_NOT_RUN = ("ffmpeg", "ffprobe", "llama", "whisper", "nvidia-smi")
_Popen = subprocess.Popen


class _Guarded(_Popen):
    def __init__(self, args, *a, **kw):
        first = (args[0] if isinstance(args, (list, tuple)) and args else str(args)).lower()
        if any(n in Path(first).name for n in _NOT_RUN):
            log.info("sim: not run: %s", Path(first).name)
            raise FileNotFoundError(f"sim: {Path(first).name} is not run here")
        super().__init__(args, *a, **kw)


subprocess.Popen = _Guarded

# Places it may not ask (besides the lists, which its copy has no address for).
import httpx  # noqa: E402

# Only SVT's own places are asked (its pages, pictures and streams): saved lists of channels and films carry
# their list's address in each stream's address, so everything else is refused, whatever the copy finds on disk.
_ALLOWED = ("svt.se", "svtstatic.se", "akamaized.net", "svtplay.se", "image.tmdb.org")
_refused_n = [0]


def _lists_on() -> bool:
    try:
        import json
        return any(s.get("username") for s in json.loads((SIM / "data" / "iptv" / "sources.json").read_text(encoding="utf-8")))
    except Exception:
        return False


LISTS = _lists_on()  # (tools/sim.py lists): then the lists, and ffmpeg for their streams, are used too
_KEYED = {"api.opensubtitles.com", "api.subdl.com", "dl.subdl.com", "subdl.com", "api.subsource.net", "subsource.net",
          "api.themoviedb.org", "www.googleapis.com"}
if LISTS:
    _NOT_RUN = ("llama", "whisper", "nvidia-smi")


def _check(request) -> None:
    host = (request.url.host or "").lower()
    if host in ("127.0.0.1", "localhost") and request.url.port == PORT:
        return
    if host in _KEYED or (host in ("127.0.0.1", "localhost") and request.url.port in (8000, 9)):
        _refused_n[0] += 1
        raise httpx.ConnectError("sim: not asked from here", request=request)
    if LISTS:
        return
    if not any(host == a or host.endswith("." + a) for a in _ALLOWED):
        _refused_n[0] += 1
        raise httpx.ConnectError("sim: only SVT is asked from here", request=request)


_send, _asend = httpx.Client.send, httpx.AsyncClient.send


def _guarded_send(self, request, *a, **kw):
    _check(request)
    return _send(self, request, *a, **kw)


async def _guarded_asend(self, request, *a, **kw):
    _check(request)
    return await _asend(self, request, *a, **kw)


httpx.Client.send, httpx.AsyncClient.send = _guarded_send, _guarded_asend


def _no_model(*a, **kw):
    raise RuntimeError("sim: no models here")


try:
    import faster_whisper
    faster_whisper.WhisperModel = _no_model
except Exception:
    pass
try:
    import ctranslate2
    ctranslate2.Translator = _no_model
except Exception:
    pass

from app import iptv, iptv_vod, main, sport_pics, whisper_live  # noqa: E402

_nothing = lambda *a, **kw: None  # noqa: E731
whisper_live.preload = _nothing
iptv._upkeep = _nothing                 # (refreshing the lists and their guides)
iptv_vod._upkeep = _nothing

def _shelf_hooks() -> None:
    """No films read ahead while idle (that takes a list's connection), but what makes a film give way is kept as on the
    real server: without it, a film went on being read after another screen had taken its list."""
    iptv.claims += [iptv_vod.shelf_yield, iptv_vod.film_yield]
    iptv.taken_hooks.append(iptv_vod.stop_others)


iptv_vod._shelf_start = _shelf_hooks
iptv_vod._adult_keep_up = _nothing
main.check_opensubs = _nothing
main.keep_awake_loop = _nothing
main.first_in_line_loop = _nothing
sport_pics.small_ahead = _nothing
if hasattr(main, "JOBS_FILE"):
    main.JOBS_FILE = SIM / "data" / "no-jobs.json"

if __name__ == "__main__":
    import uvicorn
    log.info("sim: the second server starts on 127.0.0.1:%s%s", PORT, " (with the lists)" if LISTS else "")
    uvicorn.run(main.app, host="127.0.0.1", port=PORT, log_level="warning")
