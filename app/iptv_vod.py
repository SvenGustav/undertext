"""Films and series from an Xtream account (its VOD), for the start page and the player.

- Catalogue: the account's film and series categories, read with the live channels (every 12 h)
  and kept in data/iptv/{source}.vod.json. Which categories show as rows on the start page is the
  user's choice (prefs.json, "vod"); Swedish ones to begin with.
- Ids: a film is "vod-{source}-m{stream}", an episode "vod-{source}-e{episode}-s{series}", a series
  "ser-{source}-{series}". A film or episode id is also its job id for subtitles (main.py), so
  English subtitles come from the subtitle sites (by the film's TMDB id) or from Whisper.
- Playback: films are mostly MKV or MP4 with AC-3 sound, which browsers don't play, and a plain
  repackaging can only be watched from the start. So, as media servers do, the film is offered as
  an HLS playlist of fixed 6-second pieces covering the whole length (seeking and resuming work at
  once), made by ffmpeg on the GPU (NVENC) from wherever the player asks, running ahead of it.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse

from . import catalog, config, iptv, trailers
from .tmdb import TmdbError, client as tmdb

log = logging.getLogger("iptv.vod")

SEG = 6.0  # seconds in each piece of the playlist
VID_RE = re.compile(r"^vod-([0-9a-f]{8})-(?:m(\d+)|e(\d+)-s(\d+))$")
SER_RE = re.compile(r"^ser-([0-9a-f]{8})-(\d+)$")
DEFAULT_CATS = ["m:Movies: Swedish", "s:Series: Swedish", "s:Series: Julkalender (SE)", "m:Movies: Swedish Kids"]

_lock = threading.RLock()
movies: dict[str, dict] = {}   # film id -> film
series: dict[str, dict] = {}   # series id -> series
cats: dict[str, dict] = {}     # "m:Movies: Swedish" -> {"key", "name", "kind", "count"}
by_tmdb: dict[tuple, str] = {} # ("m" or "s", TMDB id) -> film or series id, for "more like this"
by_name: dict[tuple, str] = {} # ("m" or "s", name in lower case) -> TMDB id of the copies that have one ("" if they differ)
_info: dict[str, tuple[float, dict]] = {}  # film / series id -> (when, details from the account)


def is_vod(vid: str | None) -> bool:
    return bool(vid and VID_RE.match(vid))


# ---------------------------------------------------------------- names

_YEAR = re.compile(r"\s*(?:[\(\[](\d{4})[\)\]]|\s-\s(\d{4}))\s*$")
_TAG = re.compile(r"\s*[\(\[](?:SE|NO|DK|FI|SV|NOR|SWE|MULTI[- ]?SUB|4K|UHD)[\)\]]\s*$", re.I)
_EP = re.compile(r"(?i)\bS(\d{1,2})\s*E(\d{1,3})\b")


def clean(name: str) -> tuple[str, int | None]:
    """"SE:Trespasses (2025)" -> ("Trespasses", 2025)."""
    n = iptv.clean_name(name or "")
    n = re.sub(r"^\s*[A-Z]{2,3}\s*-\s+", "", n)
    n = re.sub(r"^\s*(?:4K|UHD|HD|FHD|NF|MULTI|NC)(?:-[A-Z0-9]{1,4})*\s*[:|]\s*", "", n)  # "4K-NC:Gremlins"
    n = _TAG.sub("", n)
    m = _YEAR.search(n)
    year = int(m.group(1) or m.group(2)) if m else None
    n = _TAG.sub("", _YEAR.sub("", n)).strip() or n.strip()
    return n, year


ADJ = {"Swedish": "Svenska", "Norwegian": "Norska", "Norway": "Norska", "Danish": "Danska", "Finland": "Finska",
       "Nordic": "Nordiska", "German": "Tyska", "Germany": "Tyska", "Spanish": "Spanska", "Turkish": "Turkiska",
       "Arabic": "Arabiska", "Polskie": "Polska", "Polish": "Polska", "Français": "Franska", "Portugal": "Portugisiska",
       "Português": "Portugisiska", "Netherlands": "Nederländska"}
GENRE = {"Action": "Action", "Adventure": "Äventyr", "Comedy": "Komedi", "Crime": "Kriminal", "Drama": "Drama",
         "Documentary": "Dokumentär", "Family": "Familj", "Fantasy": "Fantasy", "Horror": "Skräck", "Kids": "Barn",
         "Science-Fiction": "Science fiction", "Thriller": "Thriller", "War": "Krig", "Western": "Western", "Music": "Musik"}


SPECIAL = {"Julkalender (SE)": "Julkalendrar", "Nordic Kids (Multi-Audio)": "Nordiska barnserier"}


def label(cat_name: str, kind: str) -> str:
    """"Movies: Swedish" -> "Svenska filmer", "Series: Nordic HBO" -> "Nordiska serier: HBO"."""
    noun = "filmer" if kind == "m" else "serier"
    rest = re.sub(r"^(Movies|Series)\s*:\s*", "", cat_name).strip()
    if rest in SPECIAL:
        return SPECIAL[rest]
    words = rest.split()
    if words and words[0] in ADJ:
        adj, more = ADJ[words[0]], " ".join(words[1:])
        if more.lower() == "kids":
            return f"{adj} barn{noun}"
        return f"{adj} {noun}" + (f": {more}" if more else "")
    if rest in GENRE:
        return f"{GENRE[rest]} – {noun}"
    return f"{rest} – {noun}"


# ---------------------------------------------------------------- catalogue

def _api(src: dict, action: str, timeout: float = 180, **kw):
    base = iptv._xtream_base(src)
    r = iptv._get(f"{base}/player_api.php", params={"username": src["username"], "password": src["password"],
                                                     "action": action, **kw}, timeout=timeout)
    return r.json()


def _file(sid: str) -> Path:
    return iptv.DIR / f"{sid}.vod.json"


def refresh(src: dict) -> None:
    """Read an Xtream account's films and series (after its channels)."""
    if src.get("kind") != "xtream":
        return
    t = time.time()
    mc = {str(c.get("category_id")): c.get("category_name") or "Övrigt" for c in _api(src, "get_vod_categories") or []}
    sc = {str(c.get("category_id")): c.get("category_name") or "Övrigt" for c in _api(src, "get_series_categories") or []}
    ms = []
    for v in _api(src, "get_vod_streams", timeout=300) or []:
        if v.get("stream_id") is None or v.get("is_adult") in (1, "1"):
            continue
        name, year = clean(v.get("name") or "")
        ms.append({"s": v["stream_id"], "n": name, "y": year, "i": v.get("stream_icon") or "",
                   "c": mc.get(str(v.get("category_id")), "Övrigt"), "t": str(v.get("tmdb") or ""),
                   "x": v.get("container_extension") or "mp4", "a": int(v.get("added") or 0), "r": _num(v.get("rating"))})
    ss = []
    for v in _api(src, "get_series", timeout=300) or []:
        if v.get("series_id") is None:
            continue
        name, year = clean(v.get("name") or "")
        year = year or _year(v.get("releaseDate") or v.get("release_date"))
        ss.append({"s": v["series_id"], "n": name, "y": year, "i": v.get("cover") or "",
                   "c": sc.get(str(v.get("category_id")), "Övrigt"), "t": str(v.get("tmdb") or ""),
                   "a": int(v.get("last_modified") or 0), "r": _num(v.get("rating")),
                   "p": (v.get("plot") or "")[:400], "g": v.get("genre") or ""})
    data = {"movies": ms, "series": ss}
    tmp = _file(src["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_file(src["id"]))
    _load(src["id"], data)
    log.info("%s: %d films, %d series (%.0f s)", src.get("name"), len(ms), len(ss), time.time() - t)


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _year(s) -> int | None:
    m = re.match(r"(\d{4})", str(s or ""))
    return int(m.group(1)) if m else None


def _load(sid: str, data: dict) -> None:
    with _lock:
        for d in (movies, series):
            for k in [k for k, v in d.items() if v["src"] == sid]:
                del d[k]
        for m in data.get("movies", []) + data.get("series", []):
            n, y = clean(m["n"])  # names kept from an older version of the clean-up
            m["n"], m["y"] = n, m.get("y") or y
        for m in data.get("movies", []):
            m["src"] = sid
            movies[f"vod-{sid}-m{m['s']}"] = m
        for v in data.get("series", []):
            v["src"] = sid
            series[f"ser-{sid}-{v['s']}"] = v
        cats.clear()
        by_tmdb.clear()
        by_name.clear()
        for kind, d in (("m", movies), ("s", series)):
            for k, v in d.items():
                if v.get("t") and v["t"].isdigit() and int(v["t"]):  # (0: none)
                    by_tmdb.setdefault((kind, int(v["t"])), k)
                    name = (kind, v["n"].casefold())
                    by_name[name] = v["t"] if by_name.get(name, v["t"]) == v["t"] else ""  # "": the name is two titles
        for kind, d in (("m", movies), ("s", series)):
            for v in d.values():
                k = f"{kind}:{v['c']}"
                c = cats.get(k)
                if not c:
                    c = cats[k] = {"key": k, "name": v["c"], "kind": kind, "label": label(v["c"], kind), "count": 0}
                c["count"] += 1


def start() -> None:
    iptv.after_refresh.append(refresh)
    iptv.after_refresh.append(lambda src: fill_posters_later())
    _posters_load()
    try:  # what reading each film found (start() of a film relies on it)
        _probe_cache.update(json.loads(PROBES_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    for d in Path(tempfile.gettempdir()).glob("svt-vod-*"):  # left by a server that was stopped abruptly
        try:
            if time.time() - d.stat().st_mtime > 2 * 3600:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
    for s in iptv.sources:
        f = _file(s["id"])
        if f.exists():
            try:
                _load(s["id"], json.loads(f.read_text(encoding="utf-8")))
            except Exception as e:
                log.warning("%s: %s", f.name, e)
        elif s.get("kind") == "xtream":  # added before films and series were read
            threading.Thread(target=_safe_refresh, args=(s,), daemon=True).start()
    threading.Thread(target=_upkeep, daemon=True, name="vod-upkeep").start()
    _shelf_start()
    fill_posters_later()


def _safe_refresh(src: dict) -> None:
    try:
        refresh(src)
    except Exception as e:
        log.warning("films and series of %s: %s", src.get("name"), iptv._scrub(str(e), src))


def all_cats() -> list[dict]:
    return sorted(cats.values(), key=lambda c: (c["kind"], c["name"]))


def chosen_cats() -> list[str]:
    v = iptv.prefs.get("vod")
    return [k for k in (DEFAULT_CATS if v is None else v) if k in cats or v is not None]


# ---------------------------------------------------------------- cards and pages

def img(url: str, size: str = "w342") -> str:
    """A TMDB picture at the size it's shown at (lists give 600×900 posters: heavy in a row of 30);
    "" for an address without a picture in it."""
    url = (url or "").strip()
    if not url.startswith("http"):
        return ""
    if "image.tmdb.org/t/p/" in url:
        if not re.search(r"\.(jpe?g|png|webp)$", url, re.I):
            return ""
        return re.sub(r"/t/p/[^/]+/", f"/t/p/{size}/", url, count=1)
    return url


def _rating(r: float) -> float | None:
    return r if 5 <= r <= 9.2 else None  # very low or very high scores here mean a handful of votes: no badge


def _poster(key: str, v: dict) -> tuple[str, str]:
    """(poster to show, where to look when it doesn't load). A film without a usable poster in the list gets
    the server's lookup (TMDB), which answers from its cache once found."""
    own = img(v["i"])
    if key in _posters:
        found = _posters[key][1]
        return (own or found or "", f"/api/iptv/poster/{key}?skip=1" if own else "") if found or own else ("", "")
    look = f"/api/iptv/poster/{key}"
    return (own, look + "?skip=1") if own else (look, "")


def tmdb_id(kind: str, v: dict) -> str:
    """The title's TMDB id: its own, else that of another copy in the list with the same name (a category's copy
    can come without one), when the name is only ever that one title."""
    return v["t"] if v["t"].isdigit() and int(v["t"]) else by_name.get((kind, v["n"].casefold())) or ""


def _card_movie(vid: str, m: dict) -> dict:
    pic, alt = _poster(vid, m)
    t = tmdb_id("m", m)
    return _svt_first({"id": vid, "title": m["n"], "sub": str(m["y"] or ""), "year": m["y"], "portrait": pic, "alt": alt,
                       "img": pic, "href": f"#/iptv/film/{vid}", "rating": _rating(m["r"]), "kind": "film", "src": "iptv",
                       "k": f"movie:{int(t)}" if t else f"iptv:{m['n'].casefold()}:{m['y']}",
                       "preview": f"/api/iptv/preview/{vid}" if m["t"].isdigit() else ""})


def _card_series(serid: str, v: dict) -> dict:
    pic, alt = _poster(serid, v)
    t = tmdb_id("s", v)
    return _svt_first({"id": serid, "title": v["n"], "sub": str(v["y"] or ""), "year": v["y"], "portrait": pic, "alt": alt,
                       "img": pic, "href": f"#/iptv/serie/{serid}", "rating": _rating(v["r"]), "kind": "serie", "src": "iptv",
                       "k": f"tv:{int(t)}" if t else f"iptv:{v['n'].casefold()}:{v['y']}",
                       "preview": f"/api/iptv/preview/{serid}" if v["t"].isdigit() else ""})


def _svt_first(c: dict) -> dict:
    """A title SVT Play has too is shown as SVT's (with the list's poster for portrait rows): SVT's copy has the
    better picture, and Swedish subtitles to translate."""
    kind, _, tid = c["k"].partition(":")
    svt = catalog.svt_twin(kind, tid) if kind in ("movie", "tv") else None
    return {**svt, "portrait": c["portrait"], "alt": c["alt"], "kind": c["kind"], "year": c["year"], "iptv": c["id"]} if svt else c


def _card(key: str) -> dict | None:
    if key in movies:
        return _card_movie(key, movies[key])
    if key in series:
        return _card_series(key, series[key])
    return None


_sv_cache: dict[tuple, tuple[float, dict]] = {}


def _sv(path: str, **params) -> dict:
    """TMDB in Swedish (plots, genres, episode names), kept for a day; {} when TMDB can't be asked."""
    key = (path, tuple(sorted(params.items())))
    hit = _sv_cache.get(key)
    if hit and time.time() < hit[0]:
        return hit[1]
    try:
        d = tmdb.get(path, language="sv-SE", **params) if tmdb.enabled else {}
        until = time.time() + 86400
    except TmdbError as e:  # asked again in five minutes; meanwhile what was known before, if anything
        log.info("TMDB %s: %s", path, e)
        d, until = (hit[1] if hit else {}), time.time() + 300
    if len(_sv_cache) > 3000:  # a day of browsing is a few hundred titles: drop the oldest half
        for k in sorted(_sv_cache, key=lambda k: _sv_cache[k][0])[:1500]:
            _sv_cache.pop(k, None)
    _sv_cache[key] = (until, d)
    return d


def _more(kind: str, own: str, t: dict, cat: str) -> list[dict]:
    """"More like this": TMDB's recommendations that are in the same category of the list, then the newest
    of that category (recommendations from elsewhere in the list are too often far off: a thriller for a children's film)."""
    out, seen = [], {own}
    d = movies if kind == "m" else series
    for r in ((t.get("recommendations") or {}).get("results") or []) + ((t.get("similar") or {}).get("results") or []):
        k = by_tmdb.get((kind, r.get("id")))
        if k and k not in seen and d[k]["c"] == cat:
            seen.add(k)
            out.append(_card(k))
    for c in _items(f"{kind}:{cat}"):
        if len(out) >= 24:
            break
        if c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    return [c for c in out if c][:24]


def _details(kind: str, tid: str) -> dict:
    """Everything shown about a title in one TMDB request (kept a day): text, pictures, related, trailer."""
    return _sv(f"/{kind}/{tid}", append_to_response="recommendations,similar,videos",
               include_video_language="sv,en,null") if str(tid).isdigit() else {}


def _tmdb_poster(t: dict) -> str:
    return f"https://image.tmdb.org/t/p/w500{t['poster_path']}" if t.get("poster_path") else ""


def _trailer(t: dict) -> str:
    return trailers.best((t.get("videos") or {}).get("results") or [])


def _genres(t: dict, fallback: str) -> str:
    g = [x.get("name") for x in t.get("genres") or [] if x.get("name")]
    return ", ".join(g[:3]) if g else fallback


def _generic(name: str) -> bool:
    return not name or bool(re.fullmatch(r"(?i)(avsnitt|episode|afsnit|episodi?o?)\s*\d+", name.strip()))


_NAMED = re.compile(r"[^\W\d_]{2}")


def _items(key: str) -> list[dict]:
    kind, name = key.split(":", 1)
    d = movies if kind == "m" else series
    with _lock:
        rows = [(k, v) for k, v in d.items() if v["c"] == name and _NAMED.search(v["n"])]  # not "?" (a name lost in the list)
    rows.sort(key=lambda kv: -kv[1]["a"])  # newest first
    if kind == "m":  # a film the list has twice (two copies of the same TMDB film): shown once, the newest copy
        seen, keep = set(), []
        for k, v in rows:
            same = ("t", v["t"]) if str(v.get("t") or "").isdigit() else ("n", v["n"].casefold(), v.get("y"))
            if same not in seen:
                seen.add(same)
                keep.append((k, v))
        rows = keep
    make = _card_movie if kind == "m" else _card_series
    return [make(k, v) for k, v in rows]


def _src(sid: str) -> dict:
    s = next((x for x in iptv.sources if x["id"] == sid), None)
    if not s or s.get("kind") != "xtream":
        raise HTTPException(404, "The list is gone.")
    return s


def film_info(vid: str) -> dict:
    m = movies.get(vid)
    if not m:
        raise HTTPException(404, "No such film.")
    hit = _info.get(vid)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    early = _leaf.submit(_details, "movie", m["t"]) if m["t"] else None  # TMDB while the list is asked
    try:
        i = (_api(_src(m["src"]), "get_vod_info", timeout=30, vod_id=m["s"]) or {}).get("info") or {}
    except Exception as e:  # the details are a nicety: the film plays without them
        log.info("film details %s: %s", vid, e)
        i = {}
    back = i.get("backdrop_path")
    if isinstance(back, str) and back.startswith("["):
        back = re.findall(r"https?://[^'\"\]]+", back)
    tid = m["t"] or str(i.get("tmdb_id") or "") or tmdb_id("m", m)
    t = early.result() if early and tid == m["t"] else _details("movie", tid)
    back = (back[0] if isinstance(back, list) and back else back) or ""
    if t.get("backdrop_path"):
        back = f"https://image.tmdb.org/t/p/w1280{t['backdrop_path']}"
    out = {"id": vid, "title": m["n"], "year": m["y"] or _year(i.get("releasedate")),
           "poster": img(i.get("cover_big") or m["i"], "w500") or img(m["i"], "w500") or _tmdb_poster(t) or img(find_poster(vid), "w500"),
           "backdrop": img(back, "w1280"),
           "plot": t.get("overview") or i.get("plot") or i.get("description") or "", "tagline": t.get("tagline") or "",
           "genre": _genres(t, i.get("genre") or ""), "cast": i.get("cast") or i.get("actors") or "", "director": i.get("director") or "",
           "duration": _num(i.get("duration_secs")) or (t.get("runtime") or 0) * 60 or None,
           "exact": _num(i.get("duration_secs")) or None,
           "rating": _rating(_num(i.get("rating")) or m["r"]), "tmdb": tid, "svt": (catalog.svt_twin("movie", tid) or {}).get("path"), "category": m["c"], "category_label": label(m["c"], "m"),
           "trailer": _trailer(t) or i.get("youtube_trailer") or "", "more": _more("m", vid, t, m["c"])}
    _info[vid] = (time.time(), out)
    return out


_SE = re.compile(r"(?i)\bS(\d+)\s*E(\d+)\b\s*-?\s*(.*)$")


def _place(loose: list[dict], numbered: dict[tuple, dict], runtimes: dict[int, dict]) -> int | None:
    """Which season the episodes without a number are. Lists sometimes drop a new season's files into season 1 as
    "Klovn S1EP00", "Klovn S1EP00 (2)"…: their lengths tell which season it is. Each is compared with the same
    episode of every season: the list's own (to the second) or TMDB's (to the minute). None unless just one fits."""
    fits = []
    for sn in {s for s, _ in numbered} | set(runtimes):
        exact = known = 0
        for e in loose:
            own = (numbered.get((sn, e["en"])) or {}).get("exact")
            about = (runtimes.get(sn) or {}).get(e["en"])
            if own:
                off, exact = abs(own - (e["exact"] or 0)) / 2, exact + 1
            elif about:
                off = abs(about * 60 - (e["exact"] or 0)) / 60
            else:
                continue
            known += 1
            if off > 1:
                break
        else:
            if known == len(loose) and (known >= 3 or exact == known):
                fits.append(sn)
    return fits[0] if len(fits) == 1 else None


def _sort_out(seasons: list[dict], tid: str, t: dict) -> tuple[list[dict], list[dict]]:
    """(the seasons with every episode where it belongs, the copies left out). An episode the list has no number
    for never gets a made-up one beside the season's real episodes: it moves to the season its length says, is
    left out where that season has it already, or else goes last, under its own name."""
    also, rest = [], []
    numbered = {(e["sn"], e["en"]): e for s in seasons for e in s["episodes"] if not e.get("loose")}
    for s in seasons:
        loose = [e for e in s["episodes"] if e.get("loose")]
        if not loose:
            continue
        runtimes = {x["season_number"]: {e.get("episode_number"): e.get("runtime") for e in
                                         _sv(f"/tv/{tid}/season/{x['season_number']}").get("episodes") or []}
                    for x in (t.get("seasons") or []) if x.get("season_number") and x.get("episode_count")} if tid else {}
        sn = _place(loose, numbered, runtimes)
        if sn is None and len(loose) == len(s["episodes"]):  # nothing to mix them up with: they are the season
            for e in loose:
                e.pop("loose")
            continue
        s["episodes"] = [e for e in s["episodes"] if not e.get("loose")]
        if sn is None:
            rest += loose
            continue
        home = next((x for x in seasons if x["n"] == sn), None)
        if not home:
            home = {"n": sn, "name": f"Säsong {sn}", "episodes": []}
            seasons = seasons + [home]
        for e in loose:
            e.pop("loose")
            e.update(sn=sn, title=f"Avsnitt {e['en']}")
            twin = numbered.get((sn, e["en"]))
            if twin:
                also.append(e | {"as": twin["video"]})
            else:
                home["episodes"].append(e)
                numbered[(sn, e["en"])] = e
        home["episodes"].sort(key=lambda x: x["en"])
    seasons = sorted((s for s in seasons if s["episodes"]), key=lambda s: s["n"])
    if rest:
        seasons.append({"n": 0, "name": "Övriga avsnitt", "episodes": rest})
    return seasons, also


def series_info(serid: str) -> dict:
    v = series.get(serid)
    if not v:
        raise HTTPException(404, "No such series.")
    hit = _info.get(serid)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    if v.get("t"):
        _leaf.submit(_details, "tv", v["t"])  # TMDB while the list is asked (kept, so asked once)
    d = _api(_src(v["src"]), "get_series_info", timeout=60, series_id=v["s"]) or {}
    i = d.get("info") or {}
    back = i.get("backdrop_path")
    if isinstance(back, list):
        back = back[0] if back else ""
    seasons = []
    eps = d.get("episodes") or {}
    for sn in sorted(eps, key=lambda x: int(x) if str(x).isdigit() else 999):
        items = []
        for e in eps[sn] or []:
            ei = e.get("info") or {}
            title = str(e.get("title") or "")
            m = _SE.search(title)
            n = int(_num(e.get("episode_num"))) or (int(m.group(2)) if m else 0)
            loose = not n  # no number: the copy number in "Klovn S1EP00 (2)", else its place in the list (see _sort_out)
            if loose:
                k = re.search(r"\((\d{1,2})\)\s*$", title)
                copies = any(re.search(r"\(\d{1,2}\)\s*$", str(x.get("title") or "")) for x in eps[sn] if not int(_num(x.get("episode_num"))))
                n = int(k.group(1)) if k else 1 if copies else len(items) + 1
            title = (m.group(3).strip() if m else clean(title)[0]) or f"Avsnitt {n}"
            if title.lower() == v["n"].lower():
                title = f"Avsnitt {n}"
            if re.fullmatch(r"(?i)episode\s*\d+", title):
                title = f"Avsnitt {n}"
            items.append({"video": f"vod-{v['src']}-e{e['id']}-s{v['s']}", "title": title, "sn": int(e.get("season") or sn), "en": n,
                          "img": ei.get("movie_image") or "", "plot": ei.get("plot") or "", "duration": _num(ei.get("duration_secs")) or None,
                          "exact": _num(ei.get("duration_secs")) or None, "x": e.get("container_extension") or "mkv"} | ({"loose": True} if loose else {}))
        items.sort(key=lambda x: x["en"])
        if items:
            seasons.append({"n": items[0]["sn"], "name": f"Säsong {items[0]['sn']}", "episodes": items})
    tid = v["t"] or str(i.get("tmdb") or "") or tmdb_id("s", v)
    t = _details("tv", tid)
    if t.get("backdrop_path"):
        back = f"https://image.tmdb.org/t/p/w1280{t['backdrop_path']}"
    seasons, also = _sort_out(seasons, tid, t)
    for s in seasons if t else []:  # episode names, plots and pictures in Swedish where TMDB has them
        tv = {e.get("episode_number"): e for e in (_sv(f"/tv/{tid}/season/{s['n']}").get("episodes") or [])}
        for e in s["episodes"]:
            te = tv.get(e["en"])
            if not te or e.get("loose"):
                continue
            if te.get("name") and not _generic(te["name"]):
                e["title"] = te["name"]
            e["plot"] = te.get("overview") or e["plot"]
            if te.get("still_path"):
                e["img"] = f"https://image.tmdb.org/t/p/w400{te['still_path']}"
            e["duration"] = e["duration"] or (te.get("runtime") or 0) * 60 or None
    out = {"id": serid, "title": v["n"], "year": v["y"] or _year(t.get("first_air_date")),
           "poster": img(i.get("cover") or v["i"], "w500") or _tmdb_poster(t) or img(find_poster(serid), "w500"),
           "backdrop": img(back or "", "w1280"),
           "plot": t.get("overview") or i.get("plot") or v["p"], "tagline": t.get("tagline") or "",
           "genre": _genres(t, i.get("genre") or v["g"]), "cast": i.get("cast") or "",
           "rating": _rating(_num(i.get("rating")) or v["r"]), "tmdb": tid, "svt": (catalog.svt_twin("tv", tid) or {}).get("path"), "category": v["c"],
           "category_label": label(v["c"], "s"), "seasons": seasons, "also": also, "more": _more("s", serid, t, v["c"]),
           "trailer": _trailer(t) or i.get("youtube_trailer") or ""}
    _info[serid] = (time.time(), out)
    return out


def _episode(vid: str) -> tuple[dict, dict]:
    """(the series' details, the episode) for an episode id."""
    m = VID_RE.match(vid)
    serid = f"ser-{m.group(1)}-{m.group(4)}"
    d = series_info(serid)
    for s in d["seasons"]:
        for e in s["episodes"]:
            if e["video"] == vid:
                return d, e
    for e in d["also"]:  # a copy that isn't shown (begun before, or a saved link)
        if e["video"] == vid:
            return d, e
    raise HTTPException(404, "No such episode.")


def upstream(vid: str) -> tuple[str, dict]:
    """The account's own address for a film or episode (with the password: never sent to the browser)."""
    m = VID_RE.match(vid or "")
    if not m:
        raise HTTPException(404)
    src = _src(m.group(1))
    base, u, p = iptv._xtream_base(src), src["username"], src["password"]
    if m.group(2):
        f = movies.get(vid)
        if not f:
            raise HTTPException(404, "No such film.")
        return f"{base}/movie/{u}/{p}/{m.group(2)}.{f['x']}", src
    _, e = _episode(vid)
    return f"{base}/series/{u}/{p}/{m.group(3)}.{e['x']}", src


# ---------------------------------------------------------------- reads of a film, through this PC
# ffmpeg reads a film's index before anything plays: MP4 keeps it at the end (the moov), MKV its cues, and
# the list's server sends it at ~1 MB/s, so 4-9 s for a long film, at every start, jump and resume. Reads
# go through here, and the start and the end of each film read are kept: after the first time (a pointer
# resting on it is enough) only the picture itself comes from the list.
IDX_DIR = Path(tempfile.gettempdir()) / "svt-filmindex"  # (not svt-vod-*: start() clears those)
IDX_MAX = 2_000_000_000      # bytes kept in all; the least lately used go first
HEAD_MAX = 16 << 20          # (an MP4 with its index first has it here)
TAIL_MAX = 32 << 20
_idx_lock = threading.Lock()
_raw_gen: dict[str, int] = {}  # film -> number of its latest read (an older one never opens the list again)


def local_url(vid: str) -> str:
    return f"http://127.0.0.1:{config.PORT}/iptv/raw/{vid}"


def _idx_meta(vid: str) -> dict:
    try:
        return json.loads((IDX_DIR / f"{vid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _idx_part(vid: str, start: int) -> Path:
    return IDX_DIR / f"{vid}.{start}.bin"


def _idx_keep(vid: str, size: int, start: int, data: bytes, head: bool) -> None:
    with _idx_lock:
        IDX_DIR.mkdir(exist_ok=True)
        meta = _idx_meta(vid)
        if meta.get("size") not in (None, size):
            meta = {}  # the file changed on the list's side
        parts = [p for p in meta.get("parts", []) if (p[0] == 0) != head]  # one head, one tail
        old = [p for p in meta.get("parts", []) if (p[0] == 0) == head]
        if old and old[0][1] - old[0][0] >= len(data) and (head or old[0][0] <= start):
            return  # what is kept already covers it
        for p in old:
            _idx_part(vid, p[0]).unlink(missing_ok=True)
        _idx_part(vid, start).write_bytes(data)
        parts.append([start, start + len(data)])
        (IDX_DIR / f"{vid}.json").write_text(json.dumps({"size": size, "parts": sorted(parts)}), encoding="utf-8")
        files = sorted(IDX_DIR.glob("*.bin"), key=lambda f: f.stat().st_atime)
        total = sum(f.stat().st_size for f in files)
        for f in files:  # over the limit: forget the least lately used films (both parts)
            if total <= IDX_MAX:
                break
            other = f.name.split(".")[0]
            if other == vid:
                continue
            for g in IDX_DIR.glob(f"{other}.*"):
                total -= g.stat().st_size if g.suffix == ".bin" else 0
                g.unlink(missing_ok=True)


def _ranges(h: str | None) -> tuple[int, int | None]:
    m = re.match(r"bytes=(\d+)-(\d*)", h or "")
    return (int(m.group(1)), int(m.group(2)) if m and m.group(2) else None) if m else (0, None)


def vod_raw(vid: str, request: Request):
    """A film's bytes for ffmpeg and ffprobe on this PC (never for browsers: the list's own address is behind it)."""
    if request.client is None or request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403)
    url, src = upstream(vid)
    ranged = "range" in request.headers
    start, end = _ranges(request.headers.get("range"))
    with _idx_lock:
        gen = _raw_gen[vid] = _raw_gen.get(vid, 0) + 1
    meta = _idx_meta(vid)
    size = meta.get("size")
    part = next((p for p in meta.get("parts", []) if p[0] <= start < p[1]), None) if size else None

    def upstream_from(at: int):
        if _raw_gen.get(vid) != gen:
            return None  # a newer read of this film has begun: this one is over
        c = httpx.Client(headers={"User-Agent": iptv.UA}, follow_redirects=True, timeout=30)
        try:
            r = c.send(c.build_request("GET", url, headers={"Range": f"bytes={at}-" + (str(end) if end is not None else "")}), stream=True)
        except httpx.HTTPError:
            c.close()
            raise
        return c, r

    if part:  # kept: from here, then the list only if more is read
        last = size - 1 if end is None else min(end, size - 1)
        f = _idx_part(vid, part[0])
        os_ok = True
        try:
            os.utime(f)  # (least lately used)
        except OSError:
            os_ok = False

        def body():
            with open(f, "rb") as fh:
                fh.seek(start - part[0])
                left = min(part[1], last + 1) - start
                while left > 0:
                    b = fh.read(min(1 << 16, left))
                    if not b:
                        break
                    left -= len(b)
                    yield b
            if part[1] <= last:
                got = upstream_from(part[1])
                if got:
                    c, r = got
                    try:
                        yield from r.iter_bytes(1 << 16)
                    except httpx.HTTPError:
                        pass  # cut off by the list: ffmpeg asks again (-reconnect)
                    finally:
                        r.close()
                        c.close()
        if os_ok:
            whole = part[1] > last  # all of it is kept (else the rest may stop short: a newer read ends it)
            return StreamingResponse(body(), status_code=206 if ranged else 200, media_type="application/octet-stream",
                                     headers={"Accept-Ranges": "bytes", **({"Content-Length": str(last + 1 - start)} if whole else {}),
                                              **({"Content-Range": f"bytes {start}-{last}/{size}"} if ranged else {})})
    try:
        c, r = upstream_from(start) or (None, None)
    except httpx.HTTPError as e:
        raise HTTPException(502, iptv._scrub(str(e)[:200], src))
    if r is None:
        raise HTTPException(409, "A newer read began.")
    if r.status_code >= 400:
        r.close()
        c.close()
        raise HTTPException(r.status_code, "The list's server refused it.")
    cr = re.match(r"bytes (\d+)-(\d+)/(\d+)", r.headers.get("content-range", ""))
    size = int(cr.group(3)) if cr else (int(r.headers["content-length"]) if r.status_code == 200 and r.headers.get("content-length") else None)
    head = start == 0
    keep = bool(size) and (head or start >= size // 2)

    def body():
        got, n = [], 0
        try:
            for b in r.iter_bytes(1 << 16):
                if keep and n < (HEAD_MAX if head else TAIL_MAX):
                    got.append(b)
                n += len(b)
                yield b
        except httpx.HTTPError:
            pass  # cut off by the list (another connection began): ffmpeg asks again (-reconnect)
        finally:
            r.close()
            c.close()
            data = b"".join(got)
            if keep and data and (head or start + len(data) >= size):  # a tail is kept only when it reaches the end
                try:
                    _idx_keep(vid, size, start, data[:HEAD_MAX] if head else data, head)
                except OSError as e:
                    log.info("%s: couldn't keep its index: %s", vid, e)
    # (no length beside a range: when ffmpeg jumps, the list cuts this read off before its end)
    hdr = {k: v for k, v in r.headers.items() if k.lower() in ("content-range", "accept-ranges")
           or (k.lower() == "content-length" and "content-range" not in r.headers)}
    hdr.setdefault("Accept-Ranges", "bytes")
    return StreamingResponse(body(), status_code=r.status_code, media_type="application/octet-stream", headers=hdr)


LANG3 = {"swe": "sv", "sv": "sv", "nor": "no", "nob": "no", "nno": "no", "no": "no", "dan": "da", "da": "da",
         "eng": "en", "en": "en", "fin": "fi", "fi": "fi", "ger": "de", "deu": "de"}


_probing: dict[str, threading.Lock] = {}


def probe(vid: str) -> dict:
    """Length, sound tracks and text tracks of a film. One read at a time per film: a read ahead and
    pressing play at once share it (two would also count twice against the list's connections)."""
    hit = _probe_cache.get(vid)
    if hit:
        return hit
    r = _runs.get(vid)
    if r and (r.running() or time.time() - r.started < 5):
        # Being made: ffmpeg reports the tracks as it starts. A read of our own would cut it off (one connection).
        if r.known.wait(30) and _probe_cache.get(vid):
            return _probe_cache[vid]
    with _probe_lock:
        lock = _probing.setdefault(vid, threading.Lock())
    with lock:
        return _probe(vid)


def _probe(vid: str, again: bool = False) -> dict:
    """Length, sound tracks and text tracks of a film (ffprobe reads only its start). Remembered on disk:
    the list's server takes 2-7 s to answer it. again: read it anyway (its index wasn't kept then)."""
    hit = _probe_cache.get(vid)
    if hit and not again:
        return hit
    shelf_yield()  # (made while idle: this needs the connection now)
    url, src = local_url(vid), _src(VID_RE.match(vid).group(1))
    cmd = ["ffprobe", "-v", "error", "-user_agent", iptv.UA, "-show_entries",
           "format=duration:stream=index,codec_type,codec_name,height:stream_disposition=default:stream_tags=language,title",
           "-of", "json", url]
    for attempt in (1,) if again else (1, 2):  # the list's server sometimes cuts the first read short
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        t0 = time.time()
        while p.poll() is None and time.time() - t0 < 60:
            if again and (iptv.busy(but=vid) or iptv.channel_ahead() or any(r.running() for r in list(_runs.values()))):
                p.kill()  # a read ahead gives way at once (the account has one connection), and isn't tried again
                p.communicate()
                raise HTTPException(409, "Something began playing.")
            time.sleep(0.1)
        if p.poll() is None:
            p.kill()
        out, err = p.communicate()
        if not p.returncode:
            break
        time.sleep(0.5)
    if p.returncode:
        raise HTTPException(502, "The film couldn't be opened: " + iptv._scrub(err.strip()[-200:], src))
    j = json.loads(out or "{}")
    st = [{"index": s["index"], "type": s.get("codec_type"), "codec": s.get("codec_name"), "height": s.get("height") or 0,
           "default": bool((s.get("disposition") or {}).get("default")), "lang": ((s.get("tags") or {}).get("language") or "").lower(),
           "title": (s.get("tags") or {}).get("title") or ""} for s in j.get("streams") or []]
    return _keep(vid, _shape(_num((j.get("format") or {}).get("duration")) or None, st))


def _shape(duration: float | None, st: list[dict]) -> dict:
    """What the player and the encoder need from a film's streams (from ffprobe, or ffmpeg's own report)."""
    audio = [s for s in st if s["type"] == "audio"]
    pick = next((i for i, s in enumerate(audio) if s["default"]), 0)
    video = next((s for s in st if s["type"] == "video"), {})
    return {"duration": duration, "audio": pick, "language": LANG3.get(audio[pick]["lang"]) if audio else None,
            "height": video.get("height") or 0,
            "texts": [{"index": s["index"], "codec": s["codec"], "lang": LANG3.get(s["lang"]), "title": s["title"]}
                      for s in st if s["type"] == "subtitle"]}


def _keep(vid: str, out: dict) -> dict:
    with _probe_lock:  # (reads ahead run in several threads)
        _probe_cache[vid] = out
        try:
            PROBES_FILE.write_text(json.dumps(_probe_cache), encoding="utf-8")
        except OSError:
            pass
    return out


_STREAM = re.compile(r"\s*Stream #0:(\d+)(?:\[0x[0-9a-f]+\])?(?:\((\w+)\))?[^:]*: (Video|Audio|Subtitle): ([\w-]+)")


def _from_dump(lines: list[str]) -> dict | None:
    """The same, from the input part of what ffmpeg prints as it starts (-loglevel info)."""
    d = re.search(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)", "\n".join(lines))
    st, cur = [], None
    for l in lines:
        m = _STREAM.match(l)
        if m:
            h = re.search(r", (\d{2,5})x(\d{2,5})", l)
            cur = {"index": int(m.group(1)), "lang": (m.group(2) or "").lower(), "type": m.group(3).lower(), "codec": m.group(4),
                   "default": "(default)" in l, "height": int(h.group(2)) if h else 0, "title": ""}
            st.append(cur)
            continue
        t = re.match(r"\s+title\s*:\s*(.*)", l)
        if t and cur is not None:
            cur["title"] = t.group(1).strip()
    if not st:
        return None
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else None
    return _shape(dur, st)


def warm_up_later(vid: str) -> None:
    """warm_up in the reader's queue (one read at a time); asked-for reads that waited over 20 s are dropped."""
    _reader.submit(warm_up, vid, time.time())


def warm_up(vid: str, asked: float | None = None) -> None:
    """A film or episode is likely to be played soon (its page is open, or the pointer rests on it): read its
    start now, so pressing play doesn't wait for the list's server. Not while anything plays: the account
    has one connection, and a read would cut off what is playing (or this film's own making)."""
    def free() -> bool:
        return not iptv.busy(but=vid) and not iptv.channel_ahead() and not any(r.running() for r in list(_runs.values()))
    if asked and time.time() - asked > 20:
        return  # the pointer has long moved on
    if not free() or not _warm_lock.acquire(timeout=30):  # one at a time: each would cut off the one before
        return
    try:
        if free() and not (vid in _probe_cache and _idx_meta(vid)):  # read, and its index kept (reads go through here)
            _probe(vid, again=True)
    except Exception as e:
        log.info("%s: couldn't read it ahead: %s", vid, e)
    finally:
        _warm_lock.release()


_warm_lock = threading.Lock()
_reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vod-read")


_probe_cache: dict[str, dict] = {}
PROBES_FILE = config.DATA_DIR / "iptv" / "probes.json"
_probe_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="vod")       # work done ahead (pages, first pieces)
_leaf = ThreadPoolExecutor(max_workers=8, thread_name_prefix="vod-leaf")  # single lookups those wait on; never wait themselves


def play_info(vid: str, wait: bool = False) -> dict:
    """What the player shows, and the length (for the playlist). The list's own length is to the second, so
    the film isn't read first unless it has none (or wait: the subtitles need its language)."""
    m = VID_RE.match(vid or "")
    if not m:
        raise HTTPException(404)
    pr = _probe_cache.get(vid)
    if m.group(2):
        f = film_info(vid)
        out = {"show": f["title"], "title": f"{f['title']}" + (f" ({f['year']})" if f["year"] else ""), "img": f["backdrop"] or f["poster"],
               "poster": f["poster"],
               "year": f["year"], "plot": f["plot"], "tmdb": f["tmdb"], "is_series": False, "season": None, "episode": None,
               "duration": f["duration"], "episode_name": None}
        exact = f.get("exact")
    else:
        d, e = _episode(vid)
        known = not e.get("loose")  # (else subtitles can't be searched by episode)
        out = {"show": d["title"], "title": f"S{e['sn']} E{e['en']} · {e['title']}" if known else e["title"], "img": e["img"] or d["backdrop"] or d["poster"],
               "poster": d["poster"],
               "year": d["year"], "plot": e["plot"] or d["plot"], "tmdb": d["tmdb"], "is_series": True, "season": e["sn"] if known else None,
               "episode": e["en"] if known else None, "duration": e["duration"], "episode_name": e["title"]}
        exact = e.get("exact")
    if not pr and wait:
        pr = probe(vid)
    elif not pr and not exact:  # the list doesn't say how long it is: it has to be read
        pr = _length_later(vid)
    out["duration"] = (pr or {}).get("duration") or exact or out["duration"]
    out["language"] = (pr or {}).get("language")
    out["stream"] = f"/iptv/v/{vid}/index.m3u8"
    return out


def _length_later(vid: str) -> dict | None:
    """Only needed when the list doesn't give the length: wait a moment for the encoder (started just before)
    to report it, else read the film."""
    time.sleep(0.3)
    return probe(vid)


def job_info(vid: str) -> dict:
    """The `info` of a subtitle job (main.py) for a film or episode, shaped like svt.resolve's."""
    i = play_info(vid, wait=True)
    url, _ = upstream(vid)
    return {"svt_id": vid, "url": "", "title": i["show"], "episode_name": i["episode_name"], "is_series": i["is_series"],
            "season": i["season"], "episode": i["episode"], "year": i["year"], "duration": i["duration"], "drm": False,
            "hls_url": i["stream"], "audio_url": f"http://127.0.0.1:{config.PORT}/iptv/v/{vid}/audio.m3u8", "sv_subtitle_urls": [], "sv_open_urls": [], "thumbnail": i["img"],
            "description": i["plot"], "tmdb": i["tmdb"], "language": i["language"] or "sv"}


# ---------------------------------------------------------------- playback: 6-second pieces made on the GPU

def _ffmpeg(vid: str, n: int, pr: dict, encoder: str, out: Path, playlist: str, seconds: float = 0) -> list[str]:
    """ffmpeg making pieces n, n+1, … (named s%05d.ts in `out`) of a film, read through this PC
    (local_url: its index is kept). seconds: stop after that much."""
    at = n * SEG
    vf = ["-vf", "scale=-2:1080"] if (pr["height"] or 0) > 1080 else []
    if encoder == "h264_nvenc":
        enc = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-forced-idr", "1"]
        hw = ["-hwaccel", "cuda"] if (pr["height"] or 0) > 1080 else []  # setting CUDA up costs ~1.6 s; the CPU decodes 1080p fast
    else:
        enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"]
        hw = []
    return ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info"] + hw + [
        "-user_agent", iptv.UA, "-reconnect", "1", "-reconnect_delay_max", "5",
        "-analyzeduration", "2000000", "-probesize", "4000000", "-ss", f"{at:.3f}", "-i", local_url(vid),
        "-map", "0:v:0", "-map", f"0:a:{pr['audio']}?"] + vf + enc + (["-t", f"{seconds:g}"] if seconds else []) + [
        "-pix_fmt", "yuv420p", "-g", "600", "-force_key_frames", f"expr:gte(t,n_forced*{SEG:g})",
        "-c:a", "aac", "-ac", "2", "-b:a", "160k", "-output_ts_offset", f"{at:.3f}",
        "-f", "hls", "-hls_time", f"{SEG:g}", "-hls_list_size", "0", "-start_number", str(n),
        "-hls_flags", "independent_segments+temp_file", "-hls_segment_type", "mpegts",
        "-hls_segment_filename", str(out / "s%05d.ts"), str(out / playlist)]


class _Run:
    def __init__(self, vid: str):
        self.vid = vid
        self.dir = Path(tempfile.mkdtemp(prefix=f"svt-{vid}-"))
        self.proc: subprocess.Popen | None = None
        self.first = 0          # first piece of the running ffmpeg
        self.seen = time.time()
        self.asked = 0.0        # when the player last asked for a piece (not a read ahead)
        self.made = time.time()  # (the transcriber may ask before the player's first piece)
        self.at: int | None = None  # the piece the player last asked for
        self.stolen = False     # stopped because another film started
        self.lock = threading.Lock()
        self.encoder = "h264_nvenc"
        self.started = 0.0
        self.known = threading.Event()  # ffmpeg has reported the film's tracks
        self.err: deque = deque(maxlen=40)
        self.reader: threading.Thread | None = None

    def path(self, n: int) -> Path:
        return self.dir / f"s{n:05d}.ts"

    def stretch(self) -> int:
        """The first piece of the unbroken stretch the player is in (made before, ahead or now)."""
        k = self.at if self.at is not None else self.first
        while k > 0 and self.path(k - 1).exists():
            k -= 1
        return k

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def edge(self) -> int:
        """The last piece the running ffmpeg has finished (or first - 1)."""
        n = self.first - 1
        while self.path(n + 1).exists():
            n += 1
        return n

    def start(self, n: int) -> None:
        shelf_yield()  # (made while idle: this needs the connection now)
        if self.running():
            self.proc.kill()
            self.proc.wait(5)
        src = _src(VID_RE.match(self.vid).group(1))
        upstream(self.vid)  # (a film or episode the list still has)
        pr = _probe_cache.get(self.vid)
        guessed = pr is None
        if guessed:
            self.known.clear()
        if guessed:  # not read yet: start on the usual case (first sound track, at most 1080p) while it is read
            pr = {"audio": 0, "height": 0}
        at = n * SEG
        cmd = _ffmpeg(self.vid, n, pr, self.encoder, self.dir, f"run{n}.m3u8")
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.err = deque(maxlen=40)
        self.reader = threading.Thread(target=self._read, args=(self.proc, n, guessed, self.err), daemon=True)
        self.reader.start()
        self.stolen = False
        self.first = n
        self.started = time.time()
        self.src = src
        log.info("%s: making pieces from %d s (%s%s)", self.vid, at, self.encoder, ", guessing its tracks" if guessed else "")

    def _read(self, proc: subprocess.Popen, n: int, guessed: bool, err: deque) -> None:
        """ffmpeg's messages: the film's tracks as it starts (kept like a read of its own), then any errors."""
        dump, state = [], 0
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if state == 0 and line.startswith("Input #0"):
                state = 1
                continue
            if state == 1:
                if line.startswith(" "):
                    dump.append(line)
                    continue
                state = 2
                pr = _from_dump(dump)
                if pr and self.vid not in _probe_cache:
                    _keep(self.vid, pr)
                self.known.set()
                if pr and guessed:
                    _leaf.submit(self._recheck, n, proc, pr)
            if not line.startswith("[hls @"):
                err.append(line)
        self.known.set()

    def _recheck(self, n: int, proc: subprocess.Popen, pr: dict) -> None:
        """Started on a guess: start again if the film has another default sound track or is bigger than 1080p."""
        if pr["audio"] == 0 and (pr["height"] or 0) <= 1080:
            return
        with self.lock:
            if self.proc is not proc or not self.running():
                return
            log.info("%s: the guess was wrong (sound track %d, %dp): starting again", self.vid, pr["audio"], pr["height"])
            self.proc.kill()
            self.proc.wait(5)
            for f in self.dir.glob("s*.ts"):  # made with the wrong track
                try:
                    if int(f.stem[1:]) >= n:
                        f.unlink()
                except (ValueError, OSError):
                    pass
            self.start(n)

    def failed(self) -> str:
        if self.reader:
            self.reader.join(2)
        err = "\n".join(l for l in self.err if not l.startswith(("Stream mapping", "  Stream", "Output #", "  Metadata", "    ")))
        return iptv._scrub(err.strip()[-300:], getattr(self, "src", {}))


_runs: dict[str, _Run] = {}
_runs_lock = threading.Lock()


def stop_others(vid: str) -> None:
    """A new film is starting: stop making pieces of any other, so the list's server lets it in."""
    with _runs_lock:
        for other in list(_runs.values()):
            if other.vid != vid and other.running():
                other.stolen = True
                other.proc.kill()


def warm(vid: str, at: float) -> None:
    """Start making pieces from `at` seconds before the player asks for them (it is still reading the playlist)."""
    try:
        piece(vid, max(0, int(at // SEG)), wait=False)
    except Exception as e:
        log.info("%s: couldn't start early: %s", vid, e)


def follow_piece(vid: str, n: int) -> Path:
    """Piece n for the English transcriber, which reads ahead of the player: waits for the encoder to get
    there rather than moving it (that would make the player wait)."""
    deadline = time.time() + 120
    while time.time() < deadline:
        r = _runs.get(vid)
        f = r.path(n) if r else None
        if f and f.exists():
            r.seen = time.time()
            return f
        if not r or r.stolen or time.time() - max(r.asked, r.made) > 30:
            raise HTTPException(503, "Nobody is watching it.")  # (never made for the transcriber alone)
        if (r.running() and n < r.first) or n < r.stretch():
            raise HTTPException(404, "Behind where the film is being made.")  # (its reader skips it at once)
        time.sleep(0.3)  # (stopped meanwhile: the player's next ask starts it again)
    raise HTTPException(504, "The film is slow.")


def piece(vid: str, n: int, wait: bool = True) -> Path | None:
    """Piece n of a film, made if need be. wait=False: only begin making it (read ahead), and not at all
    while anything else is being watched, so that keeps the provider's one connection."""
    if wait:
        iptv.using(vid)
    with _runs_lock:
        r = _runs.get(vid)
        if not wait and iptv.busy(but=vid):
            return None
        if not r:
            r = _runs[vid] = _Run(vid)
        for other in list(_runs.values()):  # one film at a time: the GPU and the connection are shared
            if other is not r and other.running():
                other.stolen = True
                other.proc.kill()
    r.seen = time.time()
    if wait:
        r.asked, r.at = time.time(), n
        r.stolen = False  # (the player is back, e.g. to pieces made before)
    f = r.path(n)
    if f.exists():
        return f
    last = from_shelf(r, n)  # made while idle: those play at once, and the encoder starts after them
    with r.lock:
        if last is not None:
            if not (r.running() and r.first <= last + 1 <= r.edge() + 4):
                r.start(last + 1)
        elif not f.exists() and not (r.running() and r.first <= n <= r.edge() + 4):
            r.start(n)  # not made and not about to be: start ffmpeg there
    if not wait:
        return None
    deadline = time.time() + 45
    while time.time() < deadline:
        if f.exists():
            return f
        if not r.running() and not f.exists():
            with r.lock:
                if r.running() or f.exists():
                    continue
                if r.stolen:  # another film took the connection: that's no fault of the encoder
                    raise HTTPException(503, "Another film is playing.")
                err = r.failed()
                if r.encoder == "h264_nvenc" and time.time() - r.started < 20:
                    log.warning("%s: NVENC failed (%s); trying the CPU", vid, err[-120:])
                    r.encoder = "libx264"
                    r.start(n)
                    continue
                raise HTTPException(502, "The film stopped: " + err)
        time.sleep(0.15)
    raise HTTPException(504, "The film is slow to start.")


# ---------------------------------------------------------------- ready to play: first pieces made while idle
# What is played most is "Fortsätt titta" (and the episode after one just finished). While nothing has used
# the list's connection for a few minutes and the list says no connection is open (another app on the
# account), the first 30 s from where each of those would start are made and kept. Spela then plays at
# once, the English transcriber starts at once, and the encoder starts after them with 30 s to catch up.
SHELF_DIR = IDX_DIR / "ready"
SHELF_FILE = config.DATA_DIR / "iptv" / "ready.json"
SHELF_N = 5                 # pieces made from each start
SHELF_IDLE = 120            # seconds the connection must have been unused
SHELF_MAX = 1_500_000_000   # bytes kept in all
_wishes: list[list] = []    # [film or episode, piece], or [episode, -1] for the one after it; most wanted first
_shelf: dict = {"proc": None}
_shelf_lock = threading.Lock()


def _shelf_has(vid: str) -> tuple[int, int] | None:
    """(first piece, how many) made ahead for a film or episode."""
    try:
        m = json.loads((SHELF_DIR / vid / "ready.json").read_text(encoding="utf-8"))
        return int(m["n"]), int(m["count"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def from_shelf(r: _Run, n: int) -> int | None:
    """Put the pieces made ahead from n on into the run's folder; the last of them, or None if n isn't there."""
    got = _shelf_has(r.vid)
    if not got or not got[0] <= n < got[0] + got[1]:
        return None
    last = None
    for k in range(n, got[0] + got[1]):
        src, dst = SHELF_DIR / r.vid / f"s{k:05d}.ts", r.path(k)
        if not dst.exists():
            try:
                os.link(src, dst)  # (same disk: no copy)
            except OSError:
                try:
                    shutil.copyfile(src, dst)
                except OSError:
                    break
        last = k
    if last is not None:
        try:
            os.utime(SHELF_DIR / r.vid / "ready.json")  # (kept longest: lately used)
        except OSError:
            pass
        log.info("%s: pieces %d-%d were made ahead", r.vid, n, last)
    return last


def shelf_yield(_what: str = "") -> None:
    """Something needs the connection: stop making pieces ahead at once."""
    with _shelf_lock:
        p = _shelf["proc"]
        if p is not None and p.poll() is None:
            p.kill()


def wish(items: list[dict]) -> None:
    """The app's "Fortsätt titta" (most recent first): {id, at (where Spela starts), done}."""
    out, seen = [], set()
    for it in items[:8]:
        vid = str(it.get("id") or "")
        m = VID_RE.match(vid)
        if not m or vid in seen:
            continue
        seen.add(vid)
        if it.get("done"):
            if m.group(3):  # an episode watched to the end: the next one, from the start
                out.append([vid, -1])
            continue
        out.append([vid, int(max(0.0, float(it.get("at") or 0)) // SEG)])
    _wishes[:] = out
    try:
        SHELF_FILE.write_text(json.dumps(out), encoding="utf-8")
    except OSError:
        pass


def _next_episode(vid: str) -> str | None:
    d, e = _episode(vid)
    eps = [x for s in d["seasons"] for x in s["episodes"]]
    i = next((i for i, x in enumerate(eps) if x["video"] == e.get("as", vid)), len(eps))
    return eps[i + 1]["video"] if i + 1 < len(eps) else None


def _idle() -> bool:
    return (iptv.idle_for() > SHELF_IDLE and not _warm_lock.locked()
            and not any(r.running() for r in list(_runs.values())))


def _nobody_on_account(vid: str) -> bool:
    """The list's own count of open connections (another app on the same account would be cut off)."""
    try:
        u = _api(_src(VID_RE.match(vid).group(1)), "", timeout=15).get("user_info") or {}
        return str(u.get("active_cons", "1")) == "0"
    except Exception:
        return False


def _shelf_loop() -> None:
    while not _stop.wait(20):
        try:
            if _idle():
                _shelf_round()
        except Exception as e:
            log.info("making pieces ahead: %s", e)


def _shelf_round() -> None:
    want = []
    for vid, n in list(_wishes):
        if n < 0:
            try:
                vid, n = _next_episode(vid), 0
            except HTTPException:
                continue
            if not vid:
                continue
        want.append((vid, n))
    for vid, n in want:
        got = _shelf_has(vid)
        if got and got[0] == n:
            continue
        if not _idle() or not _nobody_on_account(vid):
            return
        _make_ahead(vid, n)
    _shelf_trim({v for v, _ in want})


def _make_ahead(vid: str, n: int) -> None:
    if vid not in _probe_cache:
        _probe(vid, again=True)  # (its index is kept too)
    pr = _probe_cache.get(vid)
    d, tmp = SHELF_DIR / vid, SHELF_DIR / f"{vid}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    t = time.time()
    with _shelf_lock:
        if not _idle():
            return
        p = _shelf["proc"] = subprocess.Popen(_ffmpeg(vid, n, pr, "h264_nvenc", tmp, "x.m3u8", SHELF_N * SEG),
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        while p.poll() is None:
            if time.time() - t > 120 or iptv.idle_for() < 5 or any(r.running() for r in list(_runs.values())):
                p.kill()
            time.sleep(0.3)
    finally:
        with _shelf_lock:
            _shelf["proc"] = None
    count = 0
    while (tmp / f"s{n + count:05d}.ts").exists():
        count += 1
    if p.returncode != 0 or count < SHELF_N:
        shutil.rmtree(tmp, ignore_errors=True)
        log.info("%s: making its first pieces ahead stopped (it gave way)", vid)
        return
    (tmp / "ready.json").write_text(json.dumps({"n": n, "count": count}), encoding="utf-8")
    shutil.rmtree(d, ignore_errors=True)
    os.replace(tmp, d)
    log.info("%s: %d pieces from %d s made ahead in %.1f s", vid, count, n * SEG, time.time() - t)


def _shelf_trim(keep: set) -> None:
    """Over the limit: what is no longer in "Fortsätt titta" goes first, then the least lately used."""
    try:
        dirs = [x for x in SHELF_DIR.iterdir() if x.is_dir()]
    except OSError:
        return
    size = {x: sum(f.stat().st_size for f in x.glob("*")) for x in dirs}
    total = sum(size.values())
    def used(x: Path) -> float:
        try:
            return (x / "ready.json").stat().st_mtime
        except OSError:
            return 0.0
    for x in sorted(dirs, key=lambda x: (x.name in keep, used(x))):
        if total <= SHELF_MAX:
            break
        shutil.rmtree(x, ignore_errors=True)
        total -= size[x]


def _shelf_start() -> None:
    try:
        _wishes[:] = json.loads(SHELF_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    for x in SHELF_DIR.glob("*.part"):  # left by a server that was stopped meanwhile
        shutil.rmtree(x, ignore_errors=True)
    iptv.claims.append(shelf_yield)
    threading.Thread(target=_shelf_loop, daemon=True, name="vod-ahead").start()


def _upkeep() -> None:
    while True:
        time.sleep(30)
        with _runs_lock:
            for vid, r in list(_runs.items()):
                idle = time.time() - r.seen
                if r.running() and idle > 60:  # the player stopped asking: stop making pieces
                    r.proc.kill()
                if idle > 30 * 60:
                    shutil.rmtree(r.dir, ignore_errors=True)
                    del _runs[vid]


def stop_all() -> None:
    _stop.set()
    shelf_yield()
    with _posters_lock:
        _posters_save()
    with _runs_lock:
        for r in _runs.values():
            if r.running():
                r.proc.kill()
            shutil.rmtree(r.dir, ignore_errors=True)
        _runs.clear()


# ---------------------------------------------------------------- API

# ---------------------------------------------------------------- posters for titles the list has none for

POSTERS_FILE = config.DATA_DIR / "iptv" / "posters.json"
_posters: dict[str, list] = {}   # film / series id -> [when looked up, poster address or ""]
_posters_lock = threading.Lock()
_posters_dirty = 0


def _posters_load() -> None:
    try:
        _posters.update(json.loads(POSTERS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass


def _posters_save() -> None:
    try:
        tmp = POSTERS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_posters), encoding="utf-8")
        tmp.replace(POSTERS_FILE)
    except OSError as e:
        log.info("posters: could not save: %s", e)


def find_poster(key: str) -> str:
    """A poster from TMDB for a film or series: by its TMDB id when the list gives one, else by title and year.
    Found and not-found are both kept (not-found is asked again after a week)."""
    global _posters_dirty
    hit = _posters.get(key)
    if hit and (hit[1] or (len(hit) > 2 and time.time() - hit[0] < 7 * 86400)):  # [when, "", 2]: the wider search found nothing
        return hit[1]
    with _lock:
        v = movies.get(key) or series.get(key)
    if not v or not tmdb.enabled:
        return ""
    kind = "movie" if key in movies else "tv"
    url = ""
    try:
        if str(v.get("t") or "").isdigit():
            p = _details(kind, v["t"]).get("poster_path")
            url = f"https://image.tmdb.org/t/p/w342{p}" if p else ""
        if not url:
            url = _search_poster(kind, v["n"], v.get("y"))
    except TmdbError as e:  # asked again later, not kept
        log.info("posters: %s: %s", key, e)
        return ""
    with _posters_lock:
        _posters[key] = [time.time(), url] if url else [time.time(), "", 2]
        _posters_dirty += 1
        if _posters_dirty >= 20:
            _posters_dirty = 0
            _posters_save()
    return url


_JUNK = re.compile(r"\s*[\(\[](?:swedish|svenska?|svenskt tal|norsk|norwegian|danish|dansk|multi.*?|sub.*?|dub.*?|\d{4})[\)\]]\s*", re.I)


def _search_poster(kind: str, name: str, year: int | None) -> str:
    """Asks TMDB by title: first as the list writes it, then without tags such as "(Swedish)" or a
    "Best of" prefix, and as the other kind (lists file some films as series and the other way)."""
    def yr(r):
        d = (r.get("release_date") or r.get("first_air_date") or "")[:4]
        return int(d) if d.isdigit() else None
    names = [name]
    bare = re.sub(r"\s{2,}", " ", _JUNK.sub(" ", name)).strip(" -:")
    bare = re.sub(r"^(?:Skavlan )?Best of\s+", "", bare, flags=re.I)
    if bare and bare not in names:
        names.append(bare)
    if not re.search(r"[A-Za-zÅÄÖåäöÆØæø]{2}", name):
        return ""  # "?", numbers: nothing to search for
    for k in (kind, "tv" if kind == "movie" else "movie"):
        for n in names:
            res = [r for r in tmdb.search(k, n) if r.get("poster_path")]
            near = [r for r in res if year and yr(r) and abs(yr(r) - year) <= 1]
            same = [] if year else [r for r in res if (r.get("title") or r.get("name") or "").casefold() == n.casefold()
                    or (r.get("original_title") or r.get("original_name") or "").casefold() == n.casefold()]
            pick = near or same or ([] if year or k != kind else res[:1])
            if pick:
                return f"https://image.tmdb.org/t/p/w342{pick[0]['poster_path']}"
    return ""


def _fill_posters() -> None:
    """In the background: find the missing posters of the chosen rows first, then of the Nordic categories."""
    try:
        featured()  # the start page's banner, ready before anyone asks
        keys = list(chosen_cats()) + [k for k in cats if re.search(r"Swedish|Nordic|Norw|Danish|Julkalender", k) and k not in chosen_cats()]
        n = 0
        for ck in keys:
            kind, name = ck.split(":", 1)
            with _lock:
                d = movies if kind == "m" else series
                todo = [k for k, v in d.items() if v["c"] == name and not img(v["i"])
                        and (k not in _posters or (not _posters[k][1] and len(_posters[k]) < 3))]
            for k in todo:
                if _stop.is_set():
                    return
                if find_poster(k):
                    n += 1
        with _posters_lock:
            _posters_save()
        if n:
            log.info("posters: found %d missing posters on TMDB", n)
    except Exception:
        log.exception("posters: background fill failed")


_stop = threading.Event()


def fill_posters_later() -> None:
    threading.Thread(target=_fill_posters, name="iptv-posters", daemon=True).start()


router = APIRouter()


router.add_api_route("/iptv/raw/{vid}", vod_raw, methods=["GET"])


@router.get("/api/iptv/vod/rows")
def api_rows(per: int = 30):
    """The chosen categories as start-page rows, newest first."""
    out = []
    for k in chosen_cats():
        c = cats.get(k)
        if not c:
            continue
        items = _items(k)
        if items:
            out.append({"key": k, "title": c["label"], "style": "portrait", "items": items[:per], "count": len(items), "badge": "IPTV"})
    return out


@router.get("/api/iptv/vod/ao")
def api_ao():
    """The chosen categories' films and series that SVT Play doesn't have, once each, for the A–Ö list."""
    out, seen = [], set()
    for k in chosen_cats():
        if k in cats:
            for c in _items(k):
                if c.get("src") == "iptv" and c["k"] not in seen:
                    seen.add(c["k"])
                    out.append({**c, "type": "Series" if c["kind"] == "serie" else "Single"})
    return out


@router.get("/api/iptv/vod/cat")
def api_cat(key: str):
    c = cats.get(key)
    if not c:
        raise HTTPException(404, "No such category.")
    return {"key": key, "title": c["label"], "items": _items(key)}


@router.get("/api/iptv/vod/search")
def api_search(q: str, limit: int = 60):
    words = [w for w in q.lower().split() if w]
    if not words:
        return []
    chosen = {k.split(":", 1)[1] for k in chosen_cats()}
    hits = []
    with _lock:
        for d, make in ((movies, _card_movie), (series, _card_series)):
            for k, v in d.items():
                if all(w in v["n"].lower() for w in words):
                    hits.append((v["c"] not in chosen, -(v["a"] or 0), make(k, v)))
    hits.sort(key=lambda x: (x[0], x[1]))  # the chosen categories first
    out, seen = [], set()
    for h in hits:  # the same title can be in several categories
        key = (h[2]["kind"], h[2]["title"].lower(), h[2]["sub"])
        if key not in seen:
            seen.add(key)
            out.append(h[2])
    return out[:limit]


@router.get("/api/iptv/film/{vid}")
def api_film(vid: str):
    if not VID_RE.match(vid) or "-m" not in vid:
        raise HTTPException(404)
    return film_info(vid)


@router.get("/api/iptv/serie/{serid}")
def api_series(serid: str):
    if not SER_RE.match(serid):
        raise HTTPException(404)
    try:
        return series_info(serid)
    except httpx.HTTPError as e:
        raise HTTPException(502, "The list didn't answer.") from e


@router.get("/api/iptv/vod/featured")
def api_featured():
    return featured()


@router.get("/api/iptv/vod/{vid}")
def api_play(vid: str, at: float = -1):
    """What the player needs to start a film or episode. at >= 0 (where it starts, in seconds): the pieces from
    there are begun at once, so the first is nearly ready when the player asks for it."""
    stop_others(vid)
    if at >= 0:
        _pool.submit(warm, vid, at)  # pieces from there begin while the details are gathered
    return play_info(vid)


@router.post("/api/iptv/vod/{vid}/stop")
def api_stop(vid: str):
    """The player closed: stop making pieces now, so the next film or channel has the list's connection
    (otherwise it is held for up to a minute and a half). The pieces made are kept."""
    with _runs_lock:
        r = _runs.get(vid)
        if r and r.running():
            r.stolen = True
            r.proc.kill()
    iptv.released(vid)
    return {"ok": True}


@router.post("/api/iptv/warm/{vid}")
def api_warm(vid: str, at: float = -1):
    """The page of a film or series is open: read the film (or the episode to go on with) ahead, and with
    at >= 0 begin its first pieces from there, so Spela starts at once. Unasked-for pieces stop within a
    minute or so (_upkeep)."""
    if not is_vod(vid):
        raise HTTPException(404)

    def go():
        if at >= 0:
            warm(vid, at)  # it starts on a guess, and ffmpeg reports the tracks (not while anything else plays)
        else:
            warm_up_later(vid)
    _pool.submit(go)
    return {"ok": True}


@router.post("/api/iptv/ready")
def api_ready(items: list[dict]):
    """The app's "Fortsätt titta" ({id, at, done}, most recent first): their first pieces are made while idle."""
    wish(items)
    return {"ok": True}


@router.get("/iptv/v/{vid}/index.m3u8")
def vod_playlist(vid: str):
    d = play_info(vid)["duration"]
    if not d:
        raise HTTPException(502, "The film's length is unknown.")
    n = math.ceil(d / SEG)
    lines = ["#EXTM3U", "#EXT-X-VERSION:6", f"#EXT-X-TARGETDURATION:{math.ceil(SEG)}", "#EXT-X-PLAYLIST-TYPE:VOD",
             "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-INDEPENDENT-SEGMENTS"]
    for k in range(n):
        lines += [f"#EXTINF:{min(SEG, d - k * SEG):.3f},", f"{k}.ts"]
    lines.append("#EXT-X-ENDLIST")
    return PlainTextResponse("\n".join(lines) + "\n", media_type="application/vnd.apple.mpegurl",
                             headers={"Cache-Control": "no-store"})


@router.get("/iptv/v/{vid}/audio.m3u8")
def vod_audio_playlist(vid: str):
    """For the English transcriber: the same pieces, read without moving the encoder (the account has one
    connection, so it can't read the film from the list beside the player)."""
    text = vod_playlist(vid).body.decode()
    r = _runs.get(vid)
    k = r.stretch() if r else 0
    if k:  # from the stretch the player is in: ffmpeg would try each piece before it, ~6 s for a film's middle
        head, _, body = text.partition("#EXT-X-INDEPENDENT-SEGMENTS\n")
        items = body.split("\n")
        head = head.replace("#EXT-X-MEDIA-SEQUENCE:0", f"#EXT-X-MEDIA-SEQUENCE:{k}")
        text = head + "#EXT-X-INDEPENDENT-SEGMENTS\n" + "\n".join(items[2 * k:])
    return PlainTextResponse(re.sub(r"^(\d+)\.ts$", r"\1.ts?follow=1", text, flags=re.M), media_type="application/vnd.apple.mpegurl",
                             headers={"Cache-Control": "no-store"})


@router.get("/iptv/v/{vid}/{n}.ts")
def vod_piece(vid: str, n: int, follow: int = 0):
    if not is_vod(vid) or n < 0:
        raise HTTPException(404)
    f = follow_piece(vid, n) if follow else piece(vid, n)
    return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "no-store"})


_featured: list = [0.0, []]


def featured(n: int = 4) -> list[dict]:
    """A few of the newest titles in the chosen rows that have a wide picture and a trailer, for the start
    page's big banner. Worked out at most every six hours (TMDB answers are kept a day anyway)."""
    if time.time() - _featured[0] < 6 * 3600 and _featured[1]:
        return _featured[1]
    out = []
    for ck in chosen_cats():
        got = 0
        for c in _items(ck)[:12]:
            with _lock:
                v = movies.get(c["id"]) or series.get(c["id"])
            if not v or not str(v.get("t") or "").isdigit():
                continue
            t = _details("movie" if c["id"] in movies else "tv", v["t"])
            if not t.get("backdrop_path") or not (t.get("overview") or "").strip():
                continue
            genres = [g["name"] for g in t.get("genres") or [] if g.get("name")][:3]
            out.append({"id": c["id"], "title": c["title"], "href": c["href"], "iptv": True, "k": c["k"],
                        "img": f"https://image.tmdb.org/t/p/w1280{t['backdrop_path']}",
                        "byline": cats.get(ck, {}).get("label", ""), "description": t["overview"],
                        "year": c["sub"], "genres": genres, "rating": c.get("rating"),
                        "preview": c.get("preview")})
            got += 1
            if got >= 2:
                break
        if len(out) >= n:
            break
    _featured[:] = [time.time(), out[:n]]
    return out[:n]


@router.get("/api/iptv/poster/{key}")
def api_poster(key: str, skip: int = 0):
    """Sends the browser on to a poster for a film or series: the list's own unless it is missing or (skip=1)
    didn't load, else one found on TMDB."""
    with _lock:
        v = movies.get(key) or series.get(key)
    if not v:
        raise HTTPException(404)
    url = "" if skip else img(v["i"])
    url = url or find_poster(key)
    if not url:
        raise HTTPException(404, "No poster.")
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/api/iptv/preview/{key}")
def api_preview(key: str):
    """The trailer to play, muted, when the pointer rests on a film or a series (from TMDB)."""
    with _lock:
        m, v = movies.get(key), series.get(key)
    hit = ("movie", m["t"]) if m else ("tv", v["t"]) if v else None
    if not hit:
        raise HTTPException(404, "No such film or series.")
    _pool.submit(film_info if m else series_info, key)  # the page is likely next: have it ready
    if m:
        warm_up_later(key)  # and so is playing it
    t = _details(*hit)
    yt = _trailer(t)
    back = f"https://image.tmdb.org/t/p/w780{t['backdrop_path']}" if t.get("backdrop_path") else ""
    if not yt and not back:
        raise HTTPException(404, "No trailer.")
    from . import genres  # (genres imports this module)
    words = genres.about(*hit) or {"tags": [g["name"] for g in (t.get("genres") or [])][:3],
                                   "runtime": t.get("runtime"), "seasons": t.get("number_of_seasons")}
    return {"video": "", "start": 0, "kind": "youtube" if yt else "picture", "youtube": yt, "img": back, **words}
