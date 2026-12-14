"""Trailers from TMDB (YouTube keys), for the hover preview when SVT has no playable clip of its own
(a copy-protected film, a programme not out yet) and for films and series from an IPTV list.

Looked up once per title and kept on disk for a week, misses included, so a hover costs at most one
TMDB request the first time and nothing after that."""
from __future__ import annotations

import json
import logging
import threading
import time

from . import config
from .tmdb import TmdbError, client as tmdb

log = logging.getLogger(__name__)

FILE = config.DATA_DIR / "trailers.json"
TTL = 7 * 86400
_lock = threading.Lock()
_cache: dict[str, list] = {}   # "movie:123" -> [time looked up, YouTube key or ""]
_loaded = False
_dirty = 0


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        _cache.update(json.loads(FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass


def _save() -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_cache), encoding="utf-8")
        tmp.replace(FILE)
    except OSError as e:
        log.info("trailers: could not save: %s", e)


def best(videos: list[dict]) -> str:
    """The YouTube key of the best trailer: a Swedish one first, then an official trailer, then a teaser."""
    def score(v: dict) -> tuple:
        kind = {"Trailer": 0, "Teaser": 1}.get(v.get("type"), 9)
        return (kind, 0 if v.get("iso_639_1") == "sv" else 1, 0 if v.get("official") else 1, -(v.get("size") or 0))
    yt = [v for v in videos if v.get("site") == "YouTube" and v.get("key") and v.get("type") in ("Trailer", "Teaser")]
    return min(yt, key=score)["key"] if yt else ""


def youtube(kind: str, tmdb_id) -> str:
    """kind "movie" or "tv". "" when there is no trailer (or TMDB can't be asked right now: tried again later)."""
    global _dirty
    if kind not in ("movie", "tv") or not str(tmdb_id or "").isdigit() or not tmdb.enabled:
        return ""
    k = f"{kind}:{tmdb_id}"
    with _lock:
        _load()
        hit = _cache.get(k)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    try:
        d = tmdb.get(f"/{kind}/{tmdb_id}/videos", include_video_language="sv,en,null")
    except TmdbError as e:  # not asked again for five minutes, so a hover never waits on a TMDB that is down
        log.info("trailers: %s: %s", k, e)
        with _lock:
            _cache[k] = [time.time() - TTL + 300, hit[1] if hit else ""]
        return hit[1] if hit else ""
    key = best(d.get("results") or [])
    with _lock:
        _cache[k] = [time.time(), key]
        _dirty += 1
        if _dirty >= 10 or not FILE.exists():
            _dirty = 0
            _save()
    return key


def flush() -> None:
    with _lock:
        if _loaded:
            _save()
