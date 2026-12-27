"""YouTube: search, a video's details, and English subtitles for full films.

Videos play in YouTube's own embedded player, the only way YouTube allows: this server never fetches their
video or audio, so Whisper can't listen to them. A full film gets a real subtitle file, found through TMDB as
for any film; any other video gets YouTube's own captions, which YouTube's player translates to English.

Searching uses the YouTube Data API with a free key (YOUTUBE_API_KEY in .env). A key has 10,000 units a day and
a search costs 100 of them, so answers are kept on disk for a day and the day's searches are capped. Without
a key, a pasted YouTube link still works (YouTube's oEmbed needs none).
"""
from __future__ import annotations

import logging
import re
import threading
import time

import httpx
from . import net
from fastapi import APIRouter, HTTPException

from . import config, disk, kept, loose

log = logging.getLogger(__name__)
router = APIRouter()

API = "https://www.googleapis.com/youtube/v3"
FILE = config.DATA_DIR / "youtube.json"
SEARCH_TTL = 86400          # a search's answer is kept a day
VIDEO_TTL = 7 * 86400       # a video's details a week
SEARCHES_PER_DAY = 70       # 7,000 of the key's 10,000 daily units; the rest is for video details
FILM_MIN = 60 * 60          # a video at least this long can be a full film
FILM_QUERIES = ("full movie", "hela filmen", "free full movie english")  # the "Hela filmer" row

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_URL = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:[^#]*&)?v=|embed/|shorts/|live/|v/)|youtu\.be/)([A-Za-z0-9_-]{11})")
_lock = threading.Lock()
_cache: dict = {"search": {}, "videos": {}, "day": "", "searches": 0}
_loaded = False


class YoutubeError(Exception):
    pass


def enabled() -> bool:
    return bool(config.YOUTUBE_API_KEY)


def is_video(vid: str | None) -> bool:
    return bool(vid) and vid.startswith("yt-") and bool(_ID.match(vid[3:]))


def video_id(text: str) -> str:
    """The 11-character id in a YouTube link (watch, youtu.be, shorts, embed, live), or ""."""
    m = _URL.search(text or "")
    return m[1] if m else ""


# ---------------------------------------------------------------- the cache on disk

def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    got = disk.read(FILE) or {}
    for part in ("videos", "search"):
        if isinstance(got.get(part), dict):
            _cache[part] = {k: v for k, v in got[part].items() if isinstance(v, list) and len(v) == 2}


def _save() -> None:
    with _lock:
        disk.keep(FILE, _cache)


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 3600))  # the key's day starts at midnight Pacific


def searches_left() -> int:
    _load()
    if _cache.get("day") != _today():
        return SEARCHES_PER_DAY
    return max(0, SEARCHES_PER_DAY - int(_cache.get("searches") or 0))


_PICS = {k: {"url": str} for k in ("maxres", "standard", "high", "medium", "default")}
ANSWER = {"items": [{"snippet": {"title": str, "channelTitle": str, "channelId": str, "description": str, "publishedAt": str, "thumbnails": _PICS,
                                 "liveBroadcastContent": str, "defaultAudioLanguage": str, "defaultLanguage": str},
                     "contentDetails": {"duration": str, "caption": str}, "statistics": {"viewCount": int}, "status": {"embeddable": bool}}]}


def _get(path: str, **params) -> dict:
    if not enabled():
        raise YoutubeError("No YOUTUBE_API_KEY in .env")
    try:
        r = net.get(f"{API}/{path}", params={**params, "key": config.YOUTUBE_API_KEY}, timeout=15)
    except httpx.HTTPError as e:
        raise YoutubeError(f"YouTube can't be reached ({e.__class__.__name__})")
    if r.status_code == 403 and "quota" in r.text.lower():
        raise YoutubeError("The YouTube key has used up today's searches")
    if r.status_code in (400, 403):
        raise YoutubeError("YouTube refused the key (check YOUTUBE_API_KEY in .env)")
    if r.status_code != 200:
        raise YoutubeError(f"YouTube answered {r.status_code}")
    try:
        return loose.read(r.content, ANSWER)
    except ValueError:
        raise YoutubeError("YouTube's answer couldn't be read")


# ---------------------------------------------------------------- videos

def _seconds(iso: str) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + s


def _brief(v: dict) -> dict:
    """What is kept of a video (videos.list with snippet, contentDetails and statistics)."""
    sn, cd = v.get("snippet") or {}, v.get("contentDetails") or {}
    th = sn.get("thumbnails") or {}
    img = (th.get("maxres") or th.get("standard") or th.get("high") or th.get("medium") or {}).get("url", "")
    return {"vid": v["id"], "title": sn.get("title") or "", "channel": sn.get("channelTitle") or "",
            "channel_id": sn.get("channelId") or "", "description": (sn.get("description") or "")[:600],
            "published": (sn.get("publishedAt") or "")[:10], "img": img,
            "duration": _seconds(cd.get("duration", "")), "captions": cd.get("caption") == "true",
            "licensed": bool(cd.get("licensedContent")), "live": sn.get("liveBroadcastContent") == "live",
            "language": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "",
            "views": int((v.get("statistics") or {}).get("viewCount") or 0),
            "embeddable": (v.get("status") or {}).get("embeddable", True)}


def videos(ids: list[str]) -> dict[str, dict]:
    """Details of videos (1 unit per 50), from the cache when it has them."""
    _load()
    now, out, ask = time.time(), {}, []
    for i in ids:
        hit = _cache["videos"].get(i)
        if hit and now - hit[0] < VIDEO_TTL and not hit[1].get("stub"):  # (a stub: what was known without a key, asked properly now)
            out[i] = hit[1]
        elif now - _missing.get(i, 0) > 86400:
            ask.append(i)
    new = False
    for n in range(0, len(ask), 50):
        got = _get("videos", part="snippet,contentDetails,statistics,status", id=",".join(ask[n:n + 50]), maxResults=50)
        with _lock:
            for v in got.get("items") or []:
                if v.get("id") not in ask:
                    continue
                b = _brief(v)
                _cache["videos"][v["id"]] = [now, b]
                out[v["id"]] = b
                new = True
            for i in ask[n:n + 50]:
                if i not in out:
                    _missing[i] = now  # taken down: not asked about again today (it was, at every visit)
    if new:
        _trim()
        _save()
    return out


_missing: dict[str, float] = {}  # video id -> when YouTube last had nothing to say of it


def _oembed(vid: str) -> dict | None:
    """Title, channel and picture without a key."""
    try:
        r = net.get("https://www.youtube.com/oembed", params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"},
                      timeout=10)
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    try:
        d = loose.read(r.content, {"title": str, "author_name": str})
    except ValueError:
        return None
    return {"vid": vid, "title": d.get("title") or "", "channel": d.get("author_name") or "", "channel_id": "",
            "description": "", "published": "", "img": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "duration": 0,
            "captions": False, "licensed": False, "live": False, "language": "", "views": 0, "embeddable": True, "stub": True}


def video(vid: str) -> dict | None:
    if enabled():
        try:
            return videos([vid]).get(vid)
        except YoutubeError as e:
            log.info("YouTube video %s: %s", vid, e)
    _load()
    hit = _cache["videos"].get(vid)
    if hit:
        return hit[1]
    b = _oembed(vid)
    if b:
        with _lock:
            _cache["videos"][vid] = [time.time(), b]
        _save()
    return b


def _trim() -> None:
    """Keep the cache small: a week's videos, a day's searches."""
    now = time.time()
    with _lock:
        for k in [k for k, v in _cache["videos"].items() if now - v[0] > VIDEO_TTL]:
            del _cache["videos"][k]
        for k in [k for k, v in _cache["search"].items() if now - v[0] > SEARCH_TTL]:
            del _cache["search"][k]


# ---------------------------------------------------------------- full films

_NOISE = re.compile(r"\b(?:full\s*(?:hd\s*)?movie|hela\s*filmen|free\s*(?:full\s*)?movie|official|full\s*film|hd|4k|1080p|"
                    r"english|subtitles?|subs|eng\s*sub|movie|film)\b", re.I)


def film_title(title: str) -> tuple[str, int | None]:
    """"The Kid (1921) | Full Movie | Charlie Chaplin" -> ("The Kid", 1921)."""
    year = None
    m = re.search(r"[(\[]\s*(19[0-9]\d|20[0-4]\d)\s*[)\]]", title)
    if m:
        year = int(m[1])
    t = re.split(r"\s[|｜•]\s|\s[-–—]\s(?=.*(?:full|movie|film|hela))", title, maxsplit=1, flags=re.I)[0]
    if year is None and (m := re.search(r"(?:^|[\s|｜•,])(19[0-9]\d|20[0-4]\d)(?=$|[\s|｜•,])", title[len(t):])):
        year = int(m[1])
    t = re.sub(r"[(\[][^)\]]*[)\]]", " ", t)
    t = _NOISE.sub(" ", t)
    t = re.sub(r"\s+", " ", re.sub(r"[|｜•:\-–—]+\s*$", "", t.strip())).strip(" -–—:|")
    return t, year


def film_of(b: dict) -> dict | None:
    """The film a video is, when it's a full film put up by its rights holder: long enough, marked by YouTube
    as a content partner's upload (licensedContent), and a title TMDB knows. {"tmdb", "imdb", "title", "year"} or None."""
    if b.get("duration", 0) < FILM_MIN or not b.get("licensed") or b.get("live"):
        return None
    title, year = film_title(b["title"])
    if len(title) < 2:
        return None
    # Kept on disk (a film a month, "no film" a week): after a restart the start page asked TMDB three times for
    # every long video again, a hundred questions inside one visit.
    key, now = "ytfilm:" + str(b.get("vid") or title), time.time()
    had = kept.get(key)
    if had and now - had[0] < (30 if had[1] else 7) * 86400:
        return had[1] or None
    if now - _film_failed.get(key, 0) < 600:
        return None
    from . import catalog
    try:
        ids = catalog.ids_for(title, False, year)
    except Exception as e:
        log.info("TMDB for %r: %s", title, e)
        _film_failed[key] = now  # (asked again in ten minutes, not at every visit)
        return None
    out = {"tmdb": ids["tmdb"], "imdb": ids.get("imdb") or "", "title": title, "year": year} if ids and ids.get("kind") == "movie" else None
    kept.put(key, out or 0)
    return out


_film_failed: dict[str, float] = {}


def card(b: dict, film: dict | None = None) -> dict:
    d = b.get("duration") or 0
    clock = (f"{d // 3600}:{d % 3600 // 60:02d}:{d % 60:02d}" if d >= 3600 else f"{d // 60}:{d % 60:02d}") if d else ""
    out = {"id": f"yt-{b['vid']}", "href": f"#/youtube/{b['vid']}", "title": b["title"], "sub": b["channel"],
           "img": b["img"], "src": "youtube", "k": f"yt:{b['vid']}", "duration": clock, "secs": d,
           "captions": b.get("captions", False)}
    if film:
        out.update({"k": f"movie:{film['tmdb']}", "film": film, "badge": "Hela filmen"})
    if b.get("live"):
        out["badge"] = "Direkt"
    return out


# ---------------------------------------------------------------- search

def search(q: str, long: bool = False) -> list[dict]:
    """Videos for a query, as cards. A full film says so, and SVT Play's copy is shown instead when it has one."""
    _load()
    key = f"{'long:' if long else ''}{q.strip().casefold()}"
    hit = _cache["search"].get(key)
    if hit and time.time() - hit[0] < SEARCH_TTL:
        ids = hit[1]
    else:
        if searches_left() <= 0:
            raise YoutubeError("Today's YouTube searches are used up (the key allows about 100 a day)")
        params = {"part": "id", "q": q, "type": "video", "maxResults": 24, "videoEmbeddable": "true", "safeSearch": "moderate"}
        if long:
            params["videoDuration"] = "long"
        got = _get("search", **params)
        ids = [i["id"]["videoId"] for i in got.get("items") or [] if (i.get("id") or {}).get("videoId")]
        with _lock:
            if _cache.get("day") != _today():
                _cache["day"], _cache["searches"] = _today(), 0
            _cache["searches"] = int(_cache.get("searches") or 0) + 1
            _cache["search"][key] = [time.time(), ids]
        _save()
    found = videos(ids)
    return [card(found[i], film_of(found[i])) for i in ids if i in found and found[i].get("embeddable", True)]


def films() -> list[dict]:
    """Full films their rights holders put on YouTube, for a row: SVT Play's copy instead when it has one."""
    from . import catalog
    out, seen = [], set()
    for q in FILM_QUERIES:
        try:
            cards = search(q, long=True)
        except YoutubeError as e:
            log.info("YouTube films (%s): %s", q, e)
            continue
        for c in cards:
            if c.get("film") and c["k"] not in seen:
                seen.add(c["k"])
                svt = catalog.svt_twin("movie", c["film"]["tmdb"])
                out.append(svt or c)
    return out


# ---------------------------------------------------------------- subtitle jobs

def job_info(svt_id: str, hints: dict) -> dict:
    """The `info` of a subtitle job (main.py) for a YouTube video: only a full film has a subtitle file to find."""
    from . import svt
    b = video(svt_id[3:])
    if not b:
        raise svt.SvtError("YouTube has no video with that id (removed?).")
    film = film_of(b)
    if not film:
        raise svt.SvtError("Not a full film: YouTube's own captions are used.")
    return {"svt_id": svt_id, "url": "", "title": film["title"], "episode_name": "", "is_series": False,
            "season": None, "episode": None, "year": film["year"], "duration": b.get("duration") or None, "drm": False,
            "hls_url": "", "audio_url": "", "sv_subtitle_urls": [], "sv_open_urls": [], "thumbnail": b["img"],
            "description": b.get("description", ""), "tmdb": film["tmdb"], "language": b.get("language") or "",
            "no_audio": True}


# ---------------------------------------------------------------- the web app's questions

@router.get("/api/youtube/status")
def api_status():
    return {"search": enabled(), "left": searches_left() if enabled() else 0}


@router.get("/api/youtube/search")
def api_search(q: str, long: bool = False):
    vid = video_id(q)
    if vid:  # a pasted link: that video
        b = video(vid)
        return [card(b, film_of(b))] if b else []
    if len(q.strip()) < 2:
        return []
    try:
        return search(q, long)
    except YoutubeError as e:
        raise HTTPException(503, str(e))


@router.get("/api/youtube/films")
def api_films():
    return films() if enabled() else []


@router.get("/api/youtube/video/{vid}")
def api_video(vid: str):
    if not _ID.match(vid):
        raise HTTPException(404, "Not a YouTube video id.")
    b = video(vid)
    if not b:
        raise HTTPException(404, "YouTube has no video with that id.")
    film = film_of(b)
    out = {**card(b, film), "description": b.get("description", ""), "channel": b["channel"],
           "published": b.get("published", ""), "licensed": b.get("licensed", False), "language": b.get("language", "")}
    if film:
        from . import catalog
        out["svt"] = (catalog.svt_twin("movie", film["tmdb"]) or {}).get("path")
    return out
