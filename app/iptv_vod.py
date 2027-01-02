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

import functools
import gzip
import itertools
import json
import logging
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import httpx
from . import net
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse

from . import catalog, config, disk, film_holes, iptv, kept, lock, loose, quick, subtitles, trailers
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
id_year: dict[tuple, int] = {} # ("m" or "s", TMDB id) -> the year its copies give, to borrow an id only for the same film
_info: dict[str, tuple[float, dict]] = {}  # film / series id -> (when, details from the account)


def is_vod(vid: str | None) -> bool:
    return bool(vid and VID_RE.match(vid))


# ---------------------------------------------------------------- names

_YEAR = re.compile(r"\s*(?:[\(\[](\d{4})[\)\]]|\s-\s(\d{4}))\s*$")
_TAG = re.compile(r"\s*[\(\[](?:SE|NO|DK|FI|SV|NOR|SWE|MULTI[- ]?SUB|4K|UHD)[\)\]]\s*$", re.I)
_EP = re.compile(r"(?i)\bS(\d{1,2})\s*E(\d{1,3})\b")


_LAND = re.compile(r"^\s*[A-Z]{2,3}\s*-\s+")
_QUAL = re.compile(r"^\s*(?:4K|UHD|HD|FHD|NF|MULTI|NC)(?:-[A-Z0-9]{1,4})*\s*[:|]\s*")  # "4K-NC:Gremlins"
# A name with nothing to take away: no mark of a prefix (: | -) anywhere, no space at its ends, and no year or tag
# closing it. Most names are such once they have been cleaned and kept, and 300 000 of them are read at each start:
# asking this one question of each, and not the seven below, takes five seconds off the start.
_PLAIN = re.compile(r"[^\s:|\-][^:|\-]*[^\s:|\-)\]\d]")


def clean(name: str) -> tuple[str, int | None]:
    """"SE:Trespasses (2025)" -> ("Trespasses", 2025)."""
    if name and _PLAIN.fullmatch(name):
        return name, None
    n = iptv.clean_name(name or "")
    n = _LAND.sub("", n)
    n = _QUAL.sub("", n)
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


_SAYS = {"LATINO": "Latinamerikansk", "AFRICA": "Afrikansk", "NOLLYWOOD": "Nigeriansk", "SOMALI": "Somalisk"}  # (a list's word over its code: "[LT] LATINO", "[AF] NOLLYWOOD")
_SAME_AGAIN = re.compile(r"(?i)\b(?:polish|romanian|iranian|china|chinese|philippine|hebrew|turkish|greek|german|french|spanish|italian|"
                         r"arabic|indian|korean|japanese|dutch|english|swedish|danish|norwegian|finnish|latino|africa|somali|astro)\b")
_NEW = re.compile(r"(?i)^(?:new releases?|nieuw|nuevos lanzamientos|novos lançamentos|recement ajouter|νεες ταινιες|new)$")


def _coded(cat_name: str):
    """(code, the rest) of a category a list marks with its country or language: "[NL] FILMS", "|EN| ACTION",
    "Movies: NL - Films" (the code as _CODES knows it), else None."""
    m = (re.match(r"\s*[\[|(]\s*([A-Za-z-]{2,10})\s*[\]|)]\s*(.*)$", cat_name)
         or re.match(r"(?:Movies|Series)\s*:\s*([A-Z]{2})\s+-\s+(.*)$", cat_name))
    if not m:
        return None
    code, rest = m.group(1).upper().replace("-", ""), m.group(2)
    said = next((w for w in _SAYS if re.search(rf"(?i)\b{w}\b", rest)), None)
    return (said, rest) if said else (code, rest) if code in _CODES or code.startswith("MULTI") else None


def _adj_of(code: str) -> str:
    return _SAYS.get(code) or _CODES.get(code) or code


def label(cat_name: str, kind: str) -> str:
    """"Movies: Swedish" -> "Svenska filmer", "Series: Nordic HBO" -> "Nordiska serier: HBO", "[NL] FILMS" ->
    "Nederländska filmer", "[IT] DRAMMA" -> "Italienska filmer: Dramma"."""
    noun = "filmer" if kind == "m" else "serier"
    coded = _coded(cat_name)
    if coded:
        code, rest = coded
        more = re.sub(r"(?i)\b(?:films?|filmer|filme|filmes|filmet|filmovi|movies?|cinema|peliculas|películas|series|serier|serie|tv shows?)\b", " ", rest)
        more = re.sub(r"\s{2,}", " ", _SAME_AGAIN.sub(" ", more)).strip(" -:/|")
        if code.startswith("MULTI"):
            head = f"{noun.capitalize()} på flera språk"
        else:
            adj = _adj_of(code)
            adj = adj if adj.endswith("a") else adj + "a"
            if more[:4].casefold() == adj[:4].casefold():
                more = ""  # ("[MT] MALTA MOVIES": the country once is enough)
            if re.fullmatch(r"(?i)kids?|kinder|barn|enfants", more):
                return f"{adj} barn{noun}"
            head = f"{adj} {noun}"
        if re.fullmatch(r"(?i)sub|subs|subbed|vostfr", more):
            return f"{head}, textade"
        if _NEW.match(more):
            return f"Nya {head[0].lower()}{head[1:]}"
        return head + (f": {more.title() if more.isupper() else more}" if more else "")
    rest = re.sub(r"^(Movies|Series)\s*:\s*", "", cat_name).strip()
    rest = re.sub(r"\s*\[Multi[- ]?Sub\]", " (flera textspråk)", rest, flags=re.I)
    if rest in SPECIAL:
        return SPECIAL[rest]
    words = rest.split()
    if words and words[0] in ADJ:
        adj, more = ADJ[words[0]], " ".join(words[1:])
        if more.lower() == "kids":
            return f"{adj} barn{noun}"
        return f"{adj} {noun}" + ((f" {more}" if more.startswith("(") else f": {more}") if more else "")
    if rest == "Kids":
        return f"Barn{noun}"
    if rest in GENRE:
        return f"{GENRE[rest]} – {noun}"
    if rest.split() and rest.split()[0] in _OTHER_WORDS:  # ("Movies: Kids", "Movies: Bollywood", "Movies: Ex-Yu")
        w = _OTHER_WORDS[rest.split()[0]]
        return "Barnfilmer" if w == "Barnfilm" else f"{w}a {noun}"
    return f"{rest} – {noun}"


# ---------------------------------------------------------------- catalogue

def _api(src: dict, action: str, timeout: float = 180, **kw):
    base = iptv._xtream_base(src)
    try:
        r = iptv._get(f"{base}/player_api.php", params={"username": src["username"], "password": src["password"],
                                                         "action": action, **kw}, timeout=timeout)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        iptv.note_list(src["id"], "catalogue", False, hard=True)  # no connection at all, twice: iptv.down (a stream answering ends it)
        raise
    try:
        return loose.read(r.content)
    except ValueError as e:
        raise httpx.DecodingError(f"The list's answer couldn't be read ({str(e)[:60]}).") from None


def _entries(got, shape: dict, what: str, had: bool) -> list[dict]:
    """The titles in a list's answer. One that is empty, or something else, when there were titles before is an
    account that has lost its head for an hour: ValueError, and what was there stays."""
    out = loose.fit(got, [shape])
    if had and not out:
        raise ValueError(f"The list came without {what}: the ones from before are kept.")
    return out or []


_FILM = {"stream_id": loose.ID, "name": str, "stream_icon": str, "tmdb": str, "container_extension": str, "added": int}
_SAYS = {k: str for k in ("plot", "description", "director", "actors", "cast", "genre", "country", "age", "mpaa_rating", "cover_big", "movie_image", "cover",
                          "releasedate", "releaseDate", "release_date", "tmdb_id", "tmdb", "youtube_trailer", "name", "o_name", "duration", "tagline")}
_EPISODE = {"id": loose.ID, "title": str, "episode_num": int, "season": int, "container_extension": str,
            "info": {"movie_image": str, "plot": str, "duration_secs": float}}
_SHOW = {"series_id": loose.ID, "name": str, "cover": str, "tmdb": str, "last_modified": int, "plot": str, "genre": str}


def _file(sid: str) -> Path:
    return iptv.DIR / f"{sid}.vod.json"


def refresh(src: dict) -> None:
    """Read an Xtream account's films and series (after its channels)."""
    if src.get("kind") != "xtream":
        return
    t = time.time()
    with _lock:
        old = {"m": any(v["src"] == src["id"] for v in movies.values()), "s": any(v["src"] == src["id"] for v in series.values())}
    mc = iptv._names(_entries(_api(src, "get_vod_categories"), {}, "its kinds of films", old["m"]))
    sc = iptv._names(_entries(_api(src, "get_series_categories"), {}, "its kinds of series", old["s"]))
    ms = []
    for v in _entries(_api(src, "get_vod_streams", timeout=300), _FILM, "films", old["m"]):
        if v.get("stream_id") is None or v.get("is_adult") in (1, "1"):
            continue
        name, year = clean(v.get("name") or "")
        ms.append({"s": v["stream_id"], "n": name, "y": year, "i": v.get("stream_icon") or "",
                   "c": mc.get(str(v.get("category_id")), "Övrigt"), "t": str(v.get("tmdb") or ""),
                   "x": v.get("container_extension") or "mp4", "a": v.get("added") or 0, "r": _num(v.get("rating"))})
    ss = []
    for v in _entries(_api(src, "get_series", timeout=300), _SHOW, "series", old["s"]):
        if v.get("series_id") is None:
            continue
        name, year = clean(v.get("name") or "")
        year = year or _year(v.get("releaseDate") or v.get("release_date"))
        ss.append({"s": v["series_id"], "n": name, "y": year, "i": v.get("cover") or "",
                   "c": sc.get(str(v.get("category_id")), "Övrigt"), "t": str(v.get("tmdb") or ""),
                   "a": v.get("last_modified") or 0, "r": _num(v.get("rating")),
                   "p": (v.get("plot") or "")[:400], "g": v.get("genre") or ""})
    data = {"movies": ms, "series": ss}
    _load(src["id"], data)
    _save_cleaned(src["id"], data)  # (with its names as _load left them, so the next start needn't clean them)
    log.info("%s: %d films, %d series (%.0f s)", src.get("name"), len(ms), len(ss), time.time() - t)


def _num(v) -> float:
    return float(loose.number(v, 0.0))


def _year(s) -> int | None:
    m = re.match(r"(\d{4})", str(s or ""))
    return int(m.group(1)) if m else None


# A list that names its categories "[SW] SWEDISH MOVIES" gets the Nordic ones as "Movies: Swedish": they are
# then the same rows another list fills ("Svenska filmer"), each title once.
_CAT_FORM = re.compile(r"^\s*\[([A-Z]{2,3})\]\s*(.*?)\s*$")
_CAT_CODE = {"SW": "Swedish", "SE": "Swedish", "SC": "Nordic", "DK": "Danish", "NO": "Norwegian", "FI": "Finnish"}
_CAT_DROP = {"MOVIES", "MOVIE", "FILMS", "FILM", "SERIES", "SERIE", "SWEDISH", "SWEED", "NORDIC", "DANISH", "NORWEGIAN", "FINNISH"}


def tidy_cat(name: str, kind: str) -> str:
    """"[SW] SWEDISH MOVIES" -> "Movies: Swedish", "[SW] NETFLIX" (series) -> "Series: Swedish Netflix"."""
    m = _CAT_FORM.match(name or "")
    if not m or m.group(1) not in _CAT_CODE:
        return name
    rest = [w.capitalize() if w.isupper() else w for w in m.group(2).split() if w.upper() not in _CAT_DROP]
    return f"{'Movies' if kind == 'm' else 'Series'}: {_CAT_CODE[m.group(1)]}" + (" " + " ".join(rest) if rest else "")


def _clean_mark() -> str:
    """Which clean-up a file's names went through: this one, as long as its patterns are these."""
    import hashlib
    pats = (_YEAR, _TAG, _LAND, _QUAL, _PLAIN, iptv._PREFIX)
    return hashlib.md5("|".join(p.pattern + str(p.flags) for p in pats).encode()).hexdigest()[:10]


_saving = threading.Lock()


def _save_cleaned(sid: str, data: dict) -> None:
    """Write a list's file with its names as they are after the clean-up, and say so in it (see _load)."""
    try:
        # only what the file holds: not where it is from, nor what the lock hides. (No lock held: 300 000 entries
        # take half a second, nothing adds to an entry once it is loaded, and every page would wait meanwhile.)
        out = {part: [{k: v for k, v in m.items() if k not in ("src", "x18")} for m in data.get(part, [])]
               for part in ("movies", "series")}
        out["clean"] = _clean_mark()
        with _saving:
            disk.write(_file(sid), out)
    except Exception as e:  # (the file stays as it was: its names are cleaned again at the next start)
        log.info("%s: not kept with its names cleaned (%s)", _file(sid).name, type(e).__name__)


_PROBE = {"duration": float, "audio": int, "language": str, "height": int, "rate": str, "texts": [{"index": int, "codec": str, "lang": str, "title": str}]}


def _is_title(m) -> bool:
    """Whether a kept film or series has what every page reads of it. (By hand: there are 300 000 of them at a start.)"""
    try:
        return (type(m["n"]) is type(m["c"]) is type(m["t"]) is type(m["i"]) is str and type(m["a"]) is int and type(m["s"]) in (int, str)
                and type(m["r"]) in (float, int) and (m["y"] is None or type(m["y"]) is int) and type(m.get("p", "")) is type(m.get("g", "")) is type(m.get("x", "")) is str)
    except (KeyError, TypeError):
        return False


def _load(sid: str, data: dict) -> bool:
    """Whether the names came cleaned already. A file written by _save_cleaned holds them as the clean-up left
    them: the 300 000 of them aren't put through it again at each start (a third of the eight seconds the film
    lists take)."""
    cleaned = data.get("clean") == _clean_mark()
    for part in ("movies", "series"):
        if not isinstance(data.get(part), list):
            raise ValueError(f"no {part} in what was kept")
        good = [m for m in data[part] if _is_title(m)]
        if len(good) < .9 * len(data[part]):  # (written otherwise, by another version: the list is asked again)
            raise ValueError(f"{len(data[part]) - len(good)} of {len(data[part])} {part} can't be read")
        data[part] = good
    with _lock:
        for d in (movies, series):
            for k in [k for k, v in d.items() if v["src"] == sid]:
                del d[k]
        for kind, part in (("m", "movies"), ("s", "series")):
            tidy: dict[str, tuple[str, bool]] = {}  # a category as the list names it -> (tidied, for adults): a few hundred, asked of each title
            marked = _adult["movie" if kind == "m" else "tv"]
            for m in data.get(part, []):
                n, y = (m["n"], None) if cleaned else clean(m["n"])  # (names kept from an older version of the clean-up)
                c = tidy.get(m["c"])
                if c is None:
                    c = tidy_cat(m["c"], kind)
                    c = tidy[m["c"]] = (c, lock.adult_group(c))
                m["n"], m["y"], m["c"] = n, m.get("y") or y, c[0]
                # a category for adults, or a title TMDB lists as for adults: behind the parental lock
                m["x18"] = c[1] or str(m.get("t") or "-") in marked
        for m in data.get("movies", []):
            m["src"] = sid
            movies[f"vod-{sid}-m{m['s']}"] = m
        for v in data.get("series", []):
            v["src"] = sid
            series[f"ser-{sid}-{v['s']}"] = v
        cats.clear()
        by_tmdb.clear()
        by_name.clear()
        id_year.clear()
        for kind, d in (("m", movies), ("s", series)):
            for k, v in d.items():
                if v.get("t") and v["t"].isdecimal() and int(v["t"]) and not v["x18"]:  # (0: none)
                    by_tmdb.setdefault((kind, int(v["t"])), k)
                    if v["y"]:
                        id_year.setdefault((kind, int(v["t"])), v["y"])
                    for name in ((kind, v["n"].casefold()), (kind, "~" + _core(v["n"]))):
                        by_name[name] = v["t"] if by_name.get(name, v["t"]) == v["t"] else ""  # "": the name is two titles
        for kind, d in (("m", movies), ("s", series)):
            for v in d.values():
                k = f"{kind}:{v['c']}"
                c = cats.get(k)
                if not c:
                    c = cats[k] = {"key": k, "name": v["c"], "kind": kind, "label": label(v["c"], kind), "count": 0, "x18": lock.adult_group(v["c"])}
                c["count"] += 1
        _gen[0] += 1
    return cleaned


# ---------------------------------------------------------------- what TMDB lists as for adults
# A list puts most of its adult titles in a category that says so, but not all. TMDB publishes, each morning, the
# numbers of every film and series it marks as for adults (one file each, a few MB; nothing is sent to get them).
# They are fetched once a week and kept; a title of the lists with such a number is behind the parental lock.

_ADULT = {"movie": ("adult_movie_ids", config.DATA_DIR / "iptv" / "tmdb_adult_movie.json.gz"),
          "tv": ("adult_tv_series_ids", config.DATA_DIR / "iptv" / "tmdb_adult_tv.json.gz")}
_adult: dict[str, set] = {"movie": set(), "tv": set()}


def _adult_load() -> None:
    for kind, (_, f) in _ADULT.items():
        try:
            with gzip.open(f, "rb") as z:
                _adult[kind] = {m.decode("ascii") for m in re.findall(rb'"id":\s*(\d+)', z.read())}
        except Exception:  # (a damaged file, zlib's own error too: fetched again, and never a reason not to start)
            pass


def _adult_fetch() -> bool:
    """Whether a newer list was fetched (the ones kept are a week old, or missing)."""
    got = False
    for kind, (name, f) in _ADULT.items():
        if f.exists() and time.time() - f.stat().st_mtime < 7 * 86400:
            continue
        for back in (0, 1, 2):  # (today's is made in the morning)
            day = time.strftime("%m_%d_%Y", time.gmtime(time.time() - back * 86400))
            try:
                r = net.get(f"https://files.tmdb.org/p/exports/{name}_{day}.json.gz", timeout=60, follow_redirects=True)
                r.raise_for_status()
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_suffix(".tmp")
                tmp.write_bytes(r.content)
                tmp.replace(f)
                got = True
                break
            except (httpx.HTTPError, OSError) as e:
                log.info("TMDB's list of adult titles (%s, %s): %s", kind, day, type(e).__name__)
    return got


def _adult_mark() -> int:
    n = 0
    with _lock:
        for kind, d in (("movie", movies), ("tv", series)):
            ids = _adult[kind]
            for v in d.values() if ids else ():
                if not v.get("x18") and str(v.get("t") or "-") in ids:
                    v["x18"] = True
                    n += 1
        if n:
            _gen[0] += 1
    return n


def _adult_keep_up() -> None:
    while True:
        try:
            if tmdb.enabled and _adult_fetch():
                _adult_load()
                n = _adult_mark()
                if n:
                    quick.forget()
                log.info("TMDB's list of titles for adults read: %d films, %d series; %d more of the lists' titles are behind the lock",
                         len(_adult["movie"]), len(_adult["tv"]), n)
        except Exception:
            log.exception("TMDB's list of adult titles")
        time.sleep(86400)


_gen = [0]  # how many times a list's films and series were read: what is kept ready is made from one reading


def _ver() -> tuple:
    """What the rows are made from: the lists as read, their order, what is chosen, the titles found by name."""
    return (_gen[0], tuple(s["id"] for s in iptv.sources), json.dumps(iptv.prefs.get("vod")), len(_found) // 50,
            (lock.age_limit(), len(_ages) // 200) if lock.age_limit() and not lock.is_open() else 0)


def _stamp() -> tuple:
    """Which reading of the lists the catalogue is."""
    return (_gen[0], id(movies), id(series), len(movies), len(series))


def _other_catalogue(stamp) -> bool:
    """Not the same catalogue read again (a list's twelve-hourly reading) but another one altogether."""
    return not isinstance(stamp, tuple) or stamp[1:3] != _stamp()[1:3]


_names = {"gen": -1, "rows": [], "index": None}


def _names_make() -> None:
    with _lock:
        gen = _stamp()
        rows = [("m", k, v) for k, v in movies.items()] + [("s", k, v) for k, v in series.items()]
    rows.sort(key=lambda r: -(r[2]["a"] or 0))  # the newest first: a search for one letter is then the newest of them
    lines = [quick.fold(v["n"]) for _, _, v in rows]
    index = quick.Index(lines)
    _names.update(gen=gen, rows=rows, index=index, lines=lines, making=False)


def _name_index() -> tuple[quick.Index, list]:
    """Every film's and series' name, folded, to search in. Made for each reading of the lists; while a new
    reading's is being made, the one before answers."""
    if _names["gen"] != _stamp():
        if _names["index"] is None or _other_catalogue(_names["gen"]):
            _names_make()
        elif not _names.get("making"):
            _names["making"] = True
            quick.later(_names_make)
    return _names["index"], _names["rows"]


_by_choice: dict = {}  # the chosen categories -> (the name index it was made from, those names with the chosen first, their rows)


def _chosen_first_make(index: quick.Index, chosen: frozenset) -> None:
    rows, lines = _names["rows"], _names["lines"]
    if _names["index"] is not index:
        _by_choice.pop(chosen, None)
        return  # (the lists were read again meanwhile)
    order = sorted(range(len(rows)), key=lambda i: rows[i][2]["c"] not in chosen)  # (each part stays newest first)
    made = (index, quick.Index([lines[i] for i in order]), order)
    for k in [k for k, v in list(_by_choice.items()) if v and v[0] is not index] + list(_by_choice)[:max(0, len(_by_choice) - 4)]:
        _by_choice.pop(k, None)
    _by_choice[chosen] = made


def _chosen_first(index: quick.Index, chosen: frozenset):
    """The names with the chosen categories' first, so a search can stop at the first sixty that fit instead of
    finding all 20,000 with "a" and "b" in them and sorting those (0.09 s). None while it is being made (0.2 s,
    behind): the search then does it the long way."""
    hit = _by_choice.get(chosen, 0)
    if hit == 0 or (hit and hit[0] is not index):
        _by_choice[chosen] = hit = None
        quick.later(lambda: _chosen_first_make(index, chosen))
    return hit


def _ready_ahead() -> None:
    """After a start: what the first search, film page, start page and A–Ö would wait for."""
    try:
        _chosen_first(_name_index()[0], frozenset(k.split(":", 1)[1] for k in chosen_cats(shown=True)))
        _copies_make()
        quick.prime(("rows", 30, False, iptv.all_away()), _ver(), lambda: api_rows(30))
        quick.prime(("ao", False), _ver(), api_ao)
    except Exception:
        log.exception("could not make the lists ready ahead")


def start() -> None:
    iptv.after_refresh.append(refresh)
    iptv.after_refresh.append(lambda src: fill_posters_later())
    _posters_load()
    _found_load()
    _ages_load()
    _adult_load()  # (before the lists are read: they are marked as they are)
    threading.Thread(target=_adult_keep_up, daemon=True, name="vod-adult").start()
    lock.age_changed.append(lambda: threading.Thread(target=fill_ages, daemon=True, name="vod-ages").start())
    lock.age_changed.append(_age_changed)
    _probe_cache.update(loose.entries(disk.read(PROBES_FILE), _PROBE, "duration", "audio", "height", "texts"))  # what reading each film found (start() of a film relies on it)
    for d in Path(tempfile.gettempdir()).glob("svt-vod-*"):  # left by a server that was stopped abruptly
        try:
            if time.time() - d.stat().st_mtime > 2 * 3600:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
    for s in iptv.sources:
        data, good = disk.read(_file(s["id"])), False
        if data is not None:
            try:
                if not _load(s["id"], data):  # written before files said so: this once, behind the start
                    threading.Thread(target=_save_cleaned, args=(s["id"], data), daemon=True, name="vod-save").start()
                good = True
            except Exception as e:
                log.warning("%s: %s: %s", _file(s["id"]).name, type(e).__name__, e)
        if not good and s.get("kind") == "xtream":  # added before films and series were read, or what was kept is damaged
            threading.Thread(target=_safe_refresh, args=(s,), daemon=True).start()
    threading.Thread(target=_upkeep, daemon=True, name="vod-upkeep").start()
    _shelf_start()
    fill_posters_later()
    _pool.submit(_ready_ahead)


def _safe_refresh(src: dict) -> None:
    try:
        refresh(src)
    except Exception as e:
        log.warning("films and series of %s: %s", src.get("name"), iptv._scrub(str(e), src))


def all_cats() -> list[dict]:
    """The categories there are to choose from (those for adults only for a device that entered the code)."""
    return sorted((c for c in cats.values() if not lock.hidden(c["x18"])), key=lambda c: (c["kind"], c["name"]))


def chosen_cats(shown: bool = False) -> list[str]:
    """The chosen categories. One for adults is among them only where rows are drawn for a device that entered
    the code (shown): never in what runs by itself or is kept for everyone (the banner, Kategorier, posters)."""
    v = iptv.prefs.get("vod")
    return [k for k in (DEFAULT_CATS if v is None else v)
            if (k in cats or v is not None) and (not lock.adult_group(k) or (shown and lock.is_open()))]


def _x18(key: str) -> bool:
    """Whether a film, series or episode is in a category for adults."""
    m = VID_RE.match(key or "")
    with _lock:
        v = (movies.get(key) if m.group(2) else series.get(f"ser-{m.group(1)}-{m.group(4)}")) if m else series.get(key)
    return bool(v and v.get("x18"))


def _guard(request: Request) -> None:
    """What is for adults, or for older viewers than the age limit, isn't there for a device that hasn't entered
    the code: not its page, not its video. (/iptv/raw/ is the PC's own ffmpeg reading a film, and answers no
    other machine.)"""
    if lock.is_open() or request.url.path.startswith("/iptv/raw/"):
        return
    for name in ("vid", "serid", "key"):
        key = request.path_params.get(name) or ""
        if _x18(key) or (lock.age_limit() and _too_old(key)):
            raise HTTPException(404, "No such title.")


# ---------------------------------------------------------------- age ratings
# With an age limit chosen (the parental lock), a locked device is not shown a film or series rated for older
# viewers. The rating is TMDB's: Sweden's where it has one, else a neighbour's, else Germany's, Britain's or
# the USA's, as an age in years. Fetched in the background once a limit is chosen (only TMDB ids are sent),
# kept in data/iptv/ages.json. A title whose rating isn't known is shown.
AGES_FILE = config.DATA_DIR / "iptv" / "ages.json"
_ages: dict[str, list] = {}          # "movie:123" / "tv:123" -> [when asked, age in years or None]
_ages_lock = threading.Lock()
_AGE_WORDS = {"btl": 0, "barntillåten": 0, "a": 0, "al": 0, "s": 0, "t": 0, "u": 0, "g": 0, "tv-y": 0, "tv-g": 0, "f": 0,
              "pg": 8, "tv-pg": 8, "tv-y7": 7, "pg-13": 13, "tv-14": 14, "r": 17, "tv-ma": 17, "nc-17": 18, "r18": 18, "x": 18}
_AGE_FROM = ("SE", "NO", "DK", "FI", "DE", "GB", "US")


def _age_in_years(mark: str) -> int | None:
    m = (mark or "").strip().lower()
    if m in _AGE_WORDS:
        return _AGE_WORDS[m]
    d = re.search(r"\d{1,2}", m)
    return int(d.group(0)) if d else None


def _age_from(kind: str, d: dict) -> int | None:
    """The age in years from TMDB's answer (a film's release_dates, a series' content_ratings)."""
    by = {}
    for r in d.get("results") or []:
        marks = [x.get("certification") for x in r.get("release_dates") or []] if kind == "movie" else [r.get("rating")]
        age = next((a for a in (_age_in_years(x) for x in marks if x) if a is not None), None)
        if age is not None:
            by.setdefault(r.get("iso_3166_1"), age)
    return next((by[c] for c in _AGE_FROM if c in by), None)


def age_of(kind: str, v: dict) -> int | None:
    t = tmdb_id(kind, v)
    hit = _ages.get(f"{'movie' if kind == 'm' else 'tv'}:{int(t)}") if t else None
    return hit[1] if hit else None


def _too_old(key: str) -> bool:
    """Whether a film, series or episode is rated for older viewers than a locked device is shown."""
    m = VID_RE.match(key or "")
    with _lock:
        v = (movies.get(key) if m.group(2) else series.get(f"ser-{m.group(1)}-{m.group(4)}")) if m else series.get(key)
    return bool(v) and lock.too_old(age_of("m" if m and m.group(2) else "s", v))


def _ages_load() -> None:
    _ages.update({k: v for k, v in loose.rows(disk.read(AGES_FILE), float).items() if len(v) > 1 and (v[1] is None or type(v[1]) is int)})


def _ages_save() -> None:
    with _ages_lock:
        disk.keep(AGES_FILE, dict(_ages))


_ages_busy = threading.Lock()


def fill_ages() -> None:
    """In the background, unhurried: the age rating of every title in the chosen and the Nordic categories
    (and the titles found by a search are few). Nothing while no age limit is chosen."""
    if not lock.age_limit() or not tmdb.enabled or not _ages_busy.acquire(blocking=False):
        return
    try:
        keys = list(chosen_cats()) + [k for k in cats if re.search(r"Swedish|Nordic|Norw|Danish|Julkalender", k) and k not in chosen_cats()]
        n = 0
        for ck in keys:
            kind, name = ck.split(":", 1)
            with _lock:
                todo = sorted((v for v in (movies if kind == "m" else series).values() if v["c"] == name and not v.get("x18")), key=lambda v: -(v["a"] or 0))
            for v in todo:  # (newest first: what the rows show first)
                t = tmdb_id(kind, v)
                k = f"{'movie' if kind == 'm' else 'tv'}:{int(t)}" if t else ""
                if not k or (k in _ages and time.time() - _ages[k][0] < 180 * 86400):
                    continue
                if _stop.wait(0.3) or not lock.age_limit():
                    return
                try:
                    d = tmdb.get(f"/movie/{int(t)}/release_dates") if kind == "m" else tmdb.get(f"/tv/{int(t)}/content_ratings")
                except TmdbError as e:
                    log.info("age ratings: %s", e)
                    return
                _ages[k] = [int(time.time()), _age_from("movie" if kind == "m" else "tv", d or {})]
                n += 1
                if n % 100 == 0:
                    _ages_save()
        if n:
            _ages_save()
            log.info("age ratings: %d titles asked, %d of all %d have one", n, sum(1 for a in _ages.values() if a[1] is not None), len(_ages))
    except Exception:
        log.exception("age ratings: background fill failed")
    finally:
        _ages_busy.release()


def name_of(key: str) -> str:
    """A film's name, or "series – episode" as far as it is known, for telling what plays on another screen."""
    m = VID_RE.match(key or "")
    if not m:
        return ""
    with _lock:
        v = movies.get(key) if m.group(2) else series.get(f"ser-{m.group(1)}-{m.group(4)}")
    return v["n"] if v else ""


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
    can come without one), when the name is only ever that one title, else the one found by its title (find_id)."""
    if v["t"].isdecimal() and int(v["t"]):
        return v["t"]
    y = v.get("y")
    for tid in (by_name.get((kind, v["n"].casefold())), (_found.get(_found_key(kind, v["n"], y)) or (0, ""))[1],
                by_name.get((kind, "~" + _core(v["n"]))), _found_core(kind, v["n"], y)):
        if tid and not (y and abs(id_year.get((kind, int(tid)), y) - y) > 1):  # ("Mortal Kombat" 1995 isn't the one of 2021)
            return tid
    return ""


_TAIL = re.compile(r"(?:\s+(?:4k|uhd|fhd|hdr|hd|multi|multisub|sub|subs|dub|dubbed|extended|remastered))+$")
# A language a copy is dubbed into, after its title: "Breaking Bad (ES)" is Breaking Bad. (A country's own version,
# "The Office (US)" and "(UK)", is another show: those codes stay.)
_DUBBED = re.compile(r"\s*[\(\[{](?:es|fr|ar|de|it|pt|br|tr|nl|pl|se|sv|no|dk|fi|gr|ru|al|alb|bg|ro|hu|lat|exyu|ku|ir|hi|cz|hr|rs|vf|vostfr)[\)\]}]\s*$", re.I)


def shown(name: str) -> str:
    """A list's name as it is shown: without the tags the version row says instead ("About A Boy  (SUB)" ->
    "About A Boy"), and with spaces in a name that has dots for them ("Olafs_Frozen_Adventure_Multi_2017")."""
    n = name or ""
    if " " not in n.strip() and re.search(r"[._]", n):
        n = re.sub(r"[._]+", " ", n).strip()
        n = re.sub(r"(?i)(?:\s+(?:4k|uhd|fhd|hdr|hd|multi|sub|dub|(?:19|20)\d\d))+$", "", n)
    n = _DUBBED.sub("", n)  # (the version row says the language)
    n = re.sub(r"\s*[\[{](?:[^\]}]*?(?:cam|ts|hd|4k|1080|720|multi|sub|dub|vost|vf|vo)[^\]}]*)(?:[\]}]|$)", " ", n, flags=re.I)  # ("[HDCAM]", "{4K]")
    n = re.sub(r"\s{2,}", " ", _JUNK.sub(" ", n)).strip(" -:[")
    n = re.sub(r"\s+-\s+(?:19|20)\d\d$", "", n)  # ("Dune: Part Three - 2026": the year is shown beside it)
    return n or name


@functools.lru_cache(maxsize=400_000)
def _core(name: str) -> str:
    """A title without what a list adds to it, to know two copies are the same film: "About A Boy  (SUB)",
    "About a Boy" -> "about a boy"; "Olafs_Frozen_Adventure_Multi_2017", "Olaf's Frozen Adventure" -> "olafs frozen
    adventure"; "The Matrix Revolutions 4K" -> "the matrix revolutions". (A year at the end is the title's own,
    "Blade Runner 2049", but in a name without spaces: "Titanic.En.Couleur.2024".)"""
    n = shown(name)  # (its tags, a dubbed language, dots for spaces, "- 2026" in a name that has its year apart)
    n = re.sub(r"['’`´]", "", n).casefold()
    n = re.sub(r"[\W_]+", " ", n).strip()
    return _TAIL.sub("", n).strip() or n


_fcore: dict = {"n": -1, "by": {}}


def _found_core(kind: str, name: str, year) -> str:
    """The id found by title for another copy with the same title (without its tags), of the same year or of none:
    found when one copy's page was opened, it counts for the copies that look the same."""
    if _fcore["n"] != len(_found):
        by: dict = {}
        for key, hit in list(_found.items()):
            if hit and len(hit) > 1 and hit[1]:
                k, _, rest = key.partition("|")
                n, _, y = rest.rpartition("|")
                by.setdefault((k, _core(n)), set()).add((y, str(hit[1])))
        _fcore.update(n=len(_found), by=by)
    y = str(year or "")
    ids = {t for yy, t in _fcore["by"].get((kind, _core(name)), ()) if not y or not yy or yy == y}
    return ids.pop() if len(ids) == 1 else ""


def remember_id(kind: str, v: dict, tid: str, key: str = "") -> None:
    """An id found for a copy the list gives none for (its page asked the list or TMDB): kept, so the copy is
    the same film as its others in search and rows, and not only on its own page. (With its key it joins its
    others at once: all the copies are grouped again only every ten minutes or so.)"""
    tid = str(tid or "")
    if not tid.isdecimal() or not int(tid) or (v["t"].isdecimal() and int(v["t"])) or tmdb_id(kind, v) == tid:
        return
    with _found_lock:
        _found[_found_key(kind, v["n"], v.get("y"))] = [int(time.time()), str(tid)]
    if key:  # (it joins its film's copies now: grouping them all again takes seconds, and waits for a new reading)
        group = _same["by"].get((kind, "t", int(tid)))
        other = by_tmdb.get((kind, int(tid)))
        if group is None and other and other != key:
            _same["by"][(kind, "t", int(tid))] = [other, key]
        elif group is not None and key not in group:
            group.append(key)
    quick.later(_found_save)


# ---------------------------------------------------------------- titles a list gives no TMDB number

FOUND_FILE = config.DATA_DIR / "iptv" / "found.json"
_found: dict[str, list] = {}   # "m|i rymden finns inga känslor|" -> [when asked, TMDB id or ""]
_found_lock = threading.Lock()
_LANG_OF = (("Swedish", {"sv"}), ("Danish", {"da"}), ("Norw", {"no", "nb", "nn"}), ("Finnish", {"fi"}), ("Nordic", {"sv", "da", "no", "nb", "fi", "is"}),
            ("Julkalender", {"sv"}))


def _found_key(kind: str, name: str, year) -> str:
    return f"{kind}|{name.casefold()}|{year or ''}"


def _found_load() -> None:
    _found.update({k: v for k, v in loose.rows(disk.read(FOUND_FILE), float, str).items() if not v[1] or v[1].isdecimal()})


def _found_save() -> None:
    with _found_lock:  # (one save at a time: a page and the background can both have found something)
        disk.keep(FOUND_FILE, dict(_found))


def _plain_title(s: str) -> str:
    return re.sub(r"[\W_]+", " ", (s or "").casefold()).strip()


def find_id(kind: str, name: str, year, cat: str = "", save: bool = True) -> str:
    """The TMDB id of a title its list gives none for, asked for by title (only the title is sent) and kept:
    found for good, not found for a month. Only a title TMDB has under exactly this name counts; of several,
    the one of that year, else the one in the category's language, else the best known."""
    key = _found_key(kind, name, year)
    hit = _found.get(key)
    if hit and (hit[1] or time.time() - hit[0] < 30 * 86400):
        return hit[1]
    if not tmdb.enabled or not re.search(r"[A-Za-zÅÄÖåäöÆØæø]{2}", name):
        return ""
    names = [name]
    bare = re.sub(r"\s{2,}", " ", _JUNK.sub(" ", name)).strip(" -:")
    if bare and bare not in names:
        names.append(bare)
    langs = next((l for word, l in _LANG_OF if word in cat), set())
    tid = ""
    try:
        for n in names:
            res = tmdb.search("movie" if kind == "m" else "tv", n)
            same = [r for r in res if _plain_title(n) in (_plain_title(r.get("title") or r.get("name")), _plain_title(r.get("original_title") or r.get("original_name")))]
            if year:
                same = [r for r in same if abs((_year(r.get("release_date") or r.get("first_air_date")) or year) - year) <= 1]
            pick = [r for r in same if r.get("original_language") in langs] or same
            if pick:
                tid = str(pick[0]["id"])
                break
    except TmdbError as e:
        log.info("find id %s: %s", name, e)
        return ""  # (asked again next time)
    with _found_lock:
        _found[key] = [int(time.time()), tid]
    if save:
        _found_save()
    return tid


_FOR_KIDS = {16, 10751, 10762}  # TMDB's genres: animation, family, kids
# ...and many a children's film TMDB calls neither ("Scooby-Doo": mystery, adventure, comedy; a Disney Channel film:
# comedy, music, TV movie). Adventure, fantasy, music or a TV movie, with nothing dark in it, is left with the
# children's films too: of 55 films moved out of them, half were children's films.
_SOFT = {12, 14, 10402, 10770, 10759, 10765}   # adventure, fantasy, music, TV movie (and TV's two of the kind)
_DARK = {27, 53, 80, 10752, 10768}             # horror, thriller, crime, war
_KIDS = re.compile(r"\s*\bKids\b")


def shown_cat(kind: str, v: dict, genre_ids: list | None = None) -> str:
    """The category a title is shown in: its list's own, but a film the list files under "… Kids" that TMDB
    knows as neither family nor animation is shown with the others ("Movies: Swedish")."""
    c = v["c"]
    if "Kids" not in c:
        return c
    if genre_ids is None:
        tid = tmdb_id(kind, v)
        if not tid:
            return c
        from . import genres  # noqa: it reads this module's catalogue
        genre_ids = (genres._facts.get(f"{'movie' if kind == 'm' else 'tv'}:{tid}") or {}).get("g")
    if not genre_ids or _FOR_KIDS & set(genre_ids) or (_SOFT & set(genre_ids) and not _DARK & set(genre_ids)):
        return c
    plain = _KIDS.sub("", c).strip()
    return plain if f"{kind}:{plain}" in cats else c


def _card_movie(vid: str, m: dict) -> dict:
    pic, alt = _poster(vid, m)
    t = tmdb_id("m", m)
    return _svt_first({"id": vid, "title": shown(m["n"]), "sub": str(m["y"] or ""), "year": m["y"], "portrait": pic, "alt": alt,
                       "img": pic, "href": f"#/iptv/film/{vid}", "rating": _rating(m["r"]), "kind": "film", "src": "iptv",
                       "k": f"movie:{int(t)}" if t else f"iptv:{_core(m['n'])}:{m['y']}",
                       "preview": f"/api/iptv/preview/{vid}" if m["t"].isdecimal() else ""})


def _card_series(serid: str, v: dict) -> dict:
    pic, alt = _poster(serid, v)
    t = tmdb_id("s", v)
    return _svt_first({"id": serid, "title": shown(v["n"]), "sub": str(v["y"] or ""), "year": v["y"], "portrait": pic, "alt": alt,
                       "img": pic, "href": f"#/iptv/serie/{serid}", "rating": _rating(v["r"]), "kind": "serie", "src": "iptv",
                       "k": f"tv:{int(t)}" if t else f"iptv:{_core(v['n'])}:{v['y']}",
                       "preview": f"/api/iptv/preview/{serid}" if v["t"].isdecimal() else ""})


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
    now = time.time()
    if hit and now < hit[0]:
        return hit[1]
    name = "tmdb:" + path + "?" + "&".join(f"{k}={v}" for k, v in key[1])
    disk = None if hit else kept.get(name)  # from before a restart: a title's facts hardly change
    if disk and disk[1] and now - disk[0] < 30 * 86400:
        old = now - disk[0] > 86400
        _sv_cache[key] = (now + (600 if old else 86400 - (now - disk[0])), disk[1])
        if old and tmdb.enabled:  # (shown as it was, and asked again behind that)
            quick.later(_sv_ask, path, params, key, name, _sv_cache[key])
        return disk[1]
    return _sv_ask(path, params, key, name, hit)


def _sv_ask(path: str, params: dict, key: tuple, name: str, hit) -> dict:
    try:
        d = tmdb.get(path, language="sv-SE", **params) if tmdb.enabled else {}
        until = time.time() + 86400
        if d:
            kept.put(name, d)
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
        if k and k not in seen and shown_cat(kind, d[k]) == cat and not lock.hidden(d[k].get("x18")) and not lock.too_old(age_of(kind, d[k])):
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
               include_video_language="sv,en,null") if str(tid).isdecimal() else {}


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
    if lock.hidden(lock.adult_group(name)):
        return []
    with _lock:
        own = {name} | {c["name"] for c in cats.values() if c["kind"] == kind and "Kids" in c["name"] and _KIDS.sub("", c["name"]).strip() == name}
        rows = [(k, v) for k, v in d.items() if v["c"] in own and _NAMED.search(v["n"])  # not "?" (a name lost in the list)
                and shown_cat(kind, v) == name and not lock.hidden(v.get("x18"))]  # (one for adults in an ordinary category)
    if lock.age_limit() and not lock.is_open():
        rows = [(k, v) for k, v in rows if not lock.too_old(age_of(kind, v))]
    rows.sort(key=lambda kv: -kv[1]["a"])  # newest first
    # A title once: a film its list has twice is its newest copy, and one that two lists have is the first list's
    # copy (where the newest stands): what was begun on it is still begun. A list's own two entries of a series
    # stay two (they can be two halves of it).
    order = {s["id"]: i for i, s in enumerate(iptv.sources)}
    seen, keep = {}, []
    for k, v in rows:
        t = tmdb_id(kind, v)
        same = ("t", int(t)) if t else ("n", v["n"].casefold(), v.get("y"))
        at = seen.get(same)
        if at is None or (kind == "s" and all(x[1]["src"] == v["src"] for x in at)):
            seen.setdefault(same, []).append([k, v])
            keep.append(seen[same][-1])
        else:
            other = next((x for x in at if x[1]["src"] != v["src"]), at[0])
            if order.get(v["src"], 99) < order.get(other[1]["src"], 99):
                other[:] = [k, v]
    rows = [(k, v) for k, v in keep]
    make = _card_movie if kind == "m" else _card_series
    return [make(k, v) for k, v in rows]


def twin(key: str) -> str | None:
    """The same film, series or episode in another list that is answering, for when this one's list isn't
    (iptv.down). A film or series is the same by its TMDB id, else by name and year; an episode by its number."""
    m = VID_RE.match(key or "")
    if m and not m.group(2):  # an episode: the same series there, then the same number
        own = f"ser-{m.group(1)}-{m.group(4)}"
        hit = _info.get(own)  # (only what is known already: its list is the one not answering)
        e = next((x for x in [x for s in hit[1]["seasons"] for x in s["episodes"]] + hit[1]["also"] if x["video"] == key), None) if hit else None
        other = twin(own) if e and not e.get("loose") else None
        if not other:
            return None
        try:
            d = series_info(other)
        except (HTTPException, httpx.HTTPError):
            return None
        return next((x["video"] for s in d["seasons"] for x in s["episodes"]
                     if (x["sn"], x["en"]) == (e["sn"], e["en"]) and not x.get("loose")), None)
    kind, d = ("m", movies) if m else ("s", series)
    v = d.get(key)
    if not v:
        return None
    hits = [(k, d[k]) for k in _copies(kind, v) if k in d and d[k]["src"] != v["src"]]
    hits = [(k, o) for k, o in hits if not iptv.away(o["src"])]
    return max(hits, key=lambda ko: ko[1]["a"])[0] if hits else None  # (the newest copy, as in the rows)


_same = {"gen": -1, "by": {}}
_same_lock = threading.Lock()


def _same_key(kind: str, v: dict) -> tuple:
    t = tmdb_id(kind, v)
    return (kind, "t", int(t)) if t else (kind, "n", _core(v["n"]), v["y"])


def _copies_make() -> None:
    """Which films and series are the same title (looked up for every film page: not a search through them all)."""
    with _lock:
        gen = _stamp()
        items = [("m", k, v) for k, v in movies.items()] + [("s", k, v) for k, v in series.items()]
    found = len(_found)
    by: dict = {}
    for kind, k, v in items:
        by.setdefault(_same_key(kind, v), []).append(k)
    with _same_lock:  # (never held together with the catalogue's own lock)
        _same.update(gen=gen, by={k: x for k, x in by.items() if len(x) > 1}, making=False, found=found, at=time.time(),
                     tm={(k[0], k[2]): x for k, x in by.items() if k[1] == "t"})


def _copies_fresh() -> None:
    if _same["gen"] != _stamp():  # (while a new reading's is being made, the one before answers)
        if _same["gen"] == -1 or _other_catalogue(_same["gen"]):
            _copies_make()
        elif not _same.get("making"):
            _same["making"] = True
            quick.later(_copies_make)
    elif _same.get("found") != len(_found) and not _same.get("making") and time.time() - _same.get("at", 0) > 600:  # (ids found since: more copies are one title)
        _same["making"] = True
        quick.later(_copies_make)


def _copies(kind: str, v: dict) -> list[str]:
    _copies_fresh()
    return _same["by"].get(_same_key(kind, v), [])


def copy_of(kind: str, tid) -> dict | None:
    """A film in the lists that is the TMDB title `kind:tid` ("movie:245"), from a list that is answering, the
    nearest copy (Swedish, Nordic, as it was made: the newest was a French one): what plays when SVT Play has the film on its pages but no stream for it (not out yet, or gone)."""
    if kind != "movie":
        return None
    try:
        tid = int(tid)
    except (TypeError, ValueError):
        return None
    _copies_fresh()
    keys = [k for k in (_same.get("tm") or {}).get(("m", tid), []) if k in movies and not iptv.away(movies[k]["src"])]
    if not keys:
        return None
    k = best_copy(max(keys, key=lambda k: movies[k]["a"]))
    m = movies[k]
    return {"id": k, "title": shown(m["n"]), "year": m["y"], "poster": _poster(k, m)[0]}


_CODES = {"SE": "Svensk", "SV": "Svensk", "NO": "Norsk", "DK": "Dansk", "DA": "Dansk", "FI": "Finsk", "IS": "Isländsk",
          "NORDIC": "Nordisk", "EN": "Engelsk", "UK": "Engelsk", "GB": "Engelsk", "US": "Amerikansk", "IE": "Irländsk",
          "CA": "Kanadensisk", "AU": "Australisk", "NL": "Nederländsk", "BE": "Belgisk", "DE": "Tysk", "AT": "Österrikisk",
          "CH": "Kinesisk", "FR": "Fransk", "IT": "Italiensk", "ES": "Spansk", "PT": "Portugisisk", "BR": "Brasiliansk",
          "MX": "Mexikansk", "LAT": "Latinamerikansk", "LA": "Latinamerikansk", "PL": "Polsk", "TR": "Turkisk",
          "AR": "Arabisk", "ARAB": "Arabisk", "MT": "Maltesisk", "GR": "Grekisk", "CY": "Cypriotisk", "RU": "Rysk",
          "UA": "Ukrainsk", "IN": "Indisk", "PK": "Pakistansk", "BD": "Bangladeshisk", "HU": "Ungersk", "RO": "Rumänsk",
          "BG": "Bulgarisk", "CZ": "Tjeckisk", "SK": "Slovakisk", "SI": "Slovensk", "HR": "Kroatisk", "RS": "Serbisk",
          "BA": "Bosnisk", "MK": "Makedonsk", "EXYU": "Ex-jugoslavisk", "AL": "Albansk", "ALB": "Albansk",
          "LT": "Litauisk", "LV": "Lettisk", "EE": "Estnisk", "IR": "Persisk", "AF": "Afghansk", "KU": "Kurdisk",
          "KURD": "Kurdisk", "IL": "Israelisk", "JP": "Japansk", "KR": "Koreansk", "CN": "Kinesisk", "TH": "Thailändsk",
          "VN": "Vietnamesisk", "PH": "Filippinsk", "ID": "Indonesisk", "SO": "Somalisk", "AFR": "Afrikansk",
          "KO": "Koreansk", "MY": "Malaysisk", "MULTILANG": "Flera ljudspår", "MULTI": "Flera ljudspår", "LT": "Litauisk", "AF": "Afrikansk"}
_OTHER_WORDS = {"Bollywood": "Indisk", "Ex-Yu": "Ex-jugoslavisk", "Czeck": "Tjeckisk", "Czech": "Tjeckisk", "Kids": "Barnfilm"}
_SING = {"Svenska": "Svensk", "Norska": "Norsk", "Danska": "Dansk", "Finska": "Finsk", "Nordiska": "Nordisk", "Tyska": "Tysk",
         "Spanska": "Spansk", "Turkiska": "Turkisk", "Arabiska": "Arabisk", "Polska": "Polsk", "Franska": "Fransk",
         "Portugisiska": "Portugisisk", "Nederländska": "Nederländsk"}
_SPOKEN = re.compile(r"\b(Hindi|Telugu|Tamil|Malayalam|Kannada|Punjabi|Bengali|Marathi|Gujarati|Urdu|Flamand|Vlaams|Quebec|Québec|Catalan)\b", re.I)
_TAGS = ((re.compile(r"\b(?:hd)?cam\b|\bhdts\b|\[ts\]|telesync", re.I), "filmad på bio"),
         (re.compile(r"svenskt tal|\bswe(?:dish)?[ -]?dub", re.I), "svenskt tal"), (re.compile(r"\b(?:sub|subs|subbed|textad|vostfr|vost)\b", re.I), "textad"), (re.compile(r"\b(?:dub|dubbed|dubbad)\b", re.I), "dubbad"),
         (re.compile(r"multi[- ]?sub", re.I), "flera textspråk"), (re.compile(r"multi[- ]?audio|\bmulti\b(?![- ]?sub)", re.I), "flera ljudspår"))


def _version_where(kind: str, c: str) -> tuple[str, int]:
    """(the copy's country or language as its category gives it, how near it is to us: 0 Swedish, 1 Nordic,
    2 English or no country (the film as it was made, most often), 3 any other)."""
    rest = re.sub(r"\s*\[[^\]]*\]", "", re.sub(r"^(Movies|Series)\s*:\s*", "", c)).strip()
    coded = _coded(c)
    if coded:
        code = coded[0]
        where = _adj_of(code)
        spoken = _SPOKEN.search(coded[1])
        if spoken:
            where += " (" + spoken.group(1).title() + ")"
        near = 0 if code in ("SE", "SV") else 1 if code in ("NO", "DK", "DA", "FI", "IS", "NORDIC") else 2 if code in ("EN", "UK", "GB", "US", "MULTILANG", "MULTI") else 3
        return where, near
    word = rest.split()[0] if rest.split() else ""
    if word in ADJ:
        adj = _SING.get(ADJ[word], ADJ[word])
        return adj, 0 if adj == "Svensk" else 1 if adj in ("Norsk", "Dansk", "Finsk", "Nordisk") else 3
    if word in ("English", "British", "American"):
        return "Engelsk", 2
    if word in _OTHER_WORDS:
        return _OTHER_WORDS[word], 2 if word == "Kids" else 3
    return "Originalspråk", 2  # (a genre's or a studio's category: the film as it was made, most often)


def _version_label(kind: str, v: dict, title: str) -> tuple[str, int]:
    """What sets this copy apart from the others of the same title: where the list files it (its country or
    language), what its name or category says (subtitled, dubbed), and its own title when that is another one."""
    c = (v["c"] or "").strip()
    where, near = _version_where(kind, c)
    tags = [t for rx, t in _TAGS if rx.search(v["n"]) or rx.search(c)]
    if "flera textspråk" in tags and "textad" in tags:
        tags.remove("textad")
    if where == "Flera ljudspår" and "flera ljudspår" in tags:
        tags.remove("flera ljudspår")
    if "svenskt tal" in tags:
        near = 0
    if re.search(r"\b(?:4k|uhd)\b", v["n"] + " " + c, re.I):
        tags.append("4K")
    if "textad" in tags and near == 3:
        near = 2  # (with the film's own sound)
    own, title = shown(v["n"]), shown(title)
    bare = lambda t: _core(re.sub(r"\s*[\[(][A-Za-z]{2,3}[\])]\s*$", "", t))  # ("… (AR)": the same title)
    parts = [where] + tags + ([own] if bare(own) != bare(title) else [])
    return " · ".join(p for p in parts if p), near


def versions(vid: str, every: bool = False) -> list[dict]:
    """The copies of a film in the lists (the same TMDB title, or the same title once its tags are taken off):
    {"id", "label", "list", "down", "refused"}, Swedish first, then the Nordic ones, then the film as it was made,
    then the rest; within each, the chosen categories' first and then the newest. One of each kind in a list
    (every: all of them, to pass a refused copy over for the next). The film's page offers them."""
    kind, d = ("m", movies) if vid in movies else ("s", series)
    m = d.get(vid)
    if not m:
        return []
    keys = [k for k in dict.fromkeys([vid] + _copies(kind, m)) if k in d]
    if not lock.is_open():
        keys = [k for k in keys if not d[k].get("x18") or k == vid]
    chosen = {c.split(":", 1)[1] for c in chosen_cats()}
    names = {x["id"]: f"lista {i + 1}" for i, x in enumerate(iptv.sources)}  # (as Inställningar counts them)
    now = time.time()
    rows = []
    for k in keys:
        v = d[k]
        lab, near = _version_label(kind, v, m["n"])
        rows.append(((near, v["c"] not in chosen, -(v["a"] or 0)), {"id": k, "label": lab, "list": names.get(v["src"], ""),
                     "down": iptv.away(v["src"]), "refused": _refused.get(k, 0) > now - REFUSED_FOR,
                     "full": iptv.away(v["src"]) and not iptv.down(v["src"])}))  # (full: in use somewhere else)
    rows.sort(key=lambda r: r[0])
    out = [r[1] for r in rows]
    if every:
        return out
    seen: dict = {}
    for x in out:  # one of each: the working one, else this page's own
        same = seen.get((x["label"], x["list"]))
        bad = lambda y: y["down"] or y["refused"]
        if same is None or (bad(same) and not bad(x)) or (x["id"] == vid and bad(same) == bad(x)):
            seen[(x["label"], x["list"])] = x
    out = [x for x in out if seen.get((x["label"], x["list"])) is x]
    twice = {lab for lab in (x["label"] for x in out) if sum(y["label"] == lab for y in out) > 1}
    for x in out:  # the list is named only where two of them would look the same
        if x["label"] not in twice:
            x["list"] = ""
    return out


def best_copy(vid: str) -> str:
    """The copy of a film or series a card opens: the first of its versions whose list answers (and that wasn't
    refused)."""
    if not _copies("m" if vid in movies else "s", movies.get(vid) or series[vid]):
        return vid
    return next((x["id"] for x in versions(vid, every=True) if not x["down"] and not x["refused"]), vid)


_WONT = re.compile(r"\b(?:400|403|404|410)\b|Bad Request|Forbidden|Not Found")  # the list's server won't give the file
_strikes: dict[str, list[tuple[float, int]]] = {}  # film -> when its file was refused, and what each counts


def _strike(vid: str, err: str) -> None:
    # ("not there" counts double: 403 is also what a list says that is busy for a moment)
    n = 2 if re.search(r"\b(?:400|404|410)\b|Bad Request|Not Found", err) else 1
    _strikes[vid] = [x for x in _strikes.get(vid, []) if time.time() - x[0] < 60] + [(time.time(), n)]


def _struck_out(vid: str) -> bool:
    """Said three times in a minute not to be there, or refused six times: it isn't asked for again until the minute is over (the player went on
    asking, twelve times in half a minute, with nothing said on the screen)."""
    return sum(n for t, n in _strikes.get(vid, []) if time.time() - t < 60) >= 6


# "One screen at a time": 458 is what a list answers when its connection is in use, which can be somewhere this server
# doesn't see (the same list in another home). ffmpeg only says that it was none of the usual refusals.
_TAKEN_AWAY = re.compile(r"\b(?:429|456|458)\b|but not one of 40\{")
_full: dict[str, float] = {}  # film -> when its list last said so, time after time
FULL_FOR = 20


def _is_full(vid: str) -> bool:
    return _full.get(vid, 0) > time.time() - FULL_FOR


_refused: dict[str, float] = {}  # film -> when its list last wouldn't give it (403 and the like)
REFUSED_FOR = 15 * 60


_stubs: dict[str, float] = {}  # film -> when its file was seen to be only a scrap of the film


def _is_stub(vid: str, listed: bool = False) -> bool:
    """Whether the list's file can't hold the film: an hour and a half in some 50 MB is a file cut off or spoilt on its
    server, which comes in drips and never gives a picture. listed: go by the length the list tells, when the file is
    too broken to tell its own (that can be wrong, so only once a picture has been waited for)."""
    if _stubs.get(vid, 0) > time.time() - 86400:
        return True
    size, secs = _raw_size.get(vid), (_probe_cache.get(vid) or {}).get("duration") or 0
    if listed and not size:
        size = _idx_meta(vid).get("size")  # (its index is kept: its size wasn't asked for again)
    if size and not secs and listed and size < 200_000_000:
        try:
            secs = play_info(vid, length=False)["duration"] or 0
        except Exception:
            secs = 0
    if not size or secs < 600 or size * 8 / secs > 150_000:
        return False
    _stubs[vid] = _refused[vid] = time.time()
    log.warning("%s: its file is %.0f MB for %.0f minutes: broken at the list", vid, size / 1e6, secs / 60)
    return True


def _other_version(vid: str) -> str | None:
    """Another copy of a film its list just wouldn't give: one whose list answers, and not refused itself."""
    if _refused.get(vid, 0) < time.time() - REFUSED_FOR and not _is_stub(vid):
        return None
    return next((x["id"] for x in versions(vid, every=True) if x["id"] != vid and not x["down"] and not x["refused"]), None)


def _instead(key: str) -> str | None:
    """The copy to use in place of `key` while its list is down, or in use somewhere else."""
    m = VID_RE.match(key) or SER_RE.match(key)
    return twin(key) if m and iptv.away(m.group(1)) else None


def _src(sid: str) -> dict:
    s = next((x for x in iptv.sources if x["id"] == sid), None)
    if not s or s.get("kind") != "xtream":
        raise HTTPException(404, "The list is gone.")
    return s


_LIST_SAYS = ("backdrop_path", "tmdb_id", "releasedate", "cover_big", "plot", "description", "genre", "cast", "actors",
              "director", "duration_secs", "rating", "youtube_trailer")


def _ser_key(serid: str) -> str:
    return f"ser2:{lock.age_limit()}:{serid}"  # (its "more like this" is the one for that age limit)


def _mine(out: dict) -> dict:
    """A title's page for the device asking. The page is kept for every device with the "more like this" a locked
    one may see; a device that entered the code gets its own (put together once, kept beside it)."""
    if out.get("brief") or "more" not in out:
        return out
    if not lock.is_open():
        return {k: v for k, v in out.items() if k != "more_open"} if "more_open" in out else out
    if "more_open" not in out:
        kind = "m" if out["id"] in movies else "s"
        try:
            out["more_open"] = _more(kind, out["id"], _details("movie" if kind == "m" else "tv", out.get("tmdb") or ""), out["category"])
        except Exception:
            out["more_open"] = out["more"]
    return {**{k: v for k, v in out.items() if k != "more_open"}, "more": out["more_open"]}


def _age_changed() -> None:
    """Another age limit: what was kept for locked devices was chosen by the old one."""
    _info.clear()
    _featured[:] = [0.0, []]
    quick.forget()


def film_info(vid: str) -> dict:
    m = movies.get(vid)
    if not m:
        raise HTTPException(404, "No such film.")
    hit = _info.get(vid)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    early = _leaf.submit(_details, "movie", m["t"]) if m["t"] else None  # TMDB while the list is asked
    had = kept.get("vod:" + vid)  # what its list said, kept a month: a film's facts don't change, and it opens at once
    asked = bool(had and time.time() - had[0] < 30 * 86400) or not iptv.down(m["src"])
    try:
        if had and time.time() - had[0] < 30 * 86400:
            i = had[1]
        elif not asked:
            raise RuntimeError("its list isn't answering")  # (not half a minute's wait for it)
        else:
            i = (loose.fit(_api(_src(m["src"]), "get_vod_info", timeout=30, vod_id=m["s"]), {"info": _SAYS}) or {}).get("info") or {}
            kept.put("vod:" + vid, {k: i[k] for k in _LIST_SAYS if i.get(k)})
    except Exception as e:  # the details are a nicety: the film plays without them
        log.info("film details %s: %s", vid, e)
        i = {}
    back = i.get("backdrop_path")
    if isinstance(back, str) and back.startswith("["):
        back = re.findall(r"https?://[^'\"\]]+", back)
    tid = m["t"] or str(i.get("tmdb_id") or "") or tmdb_id("m", m) or find_id("m", m["n"], m["y"] or _year(i.get("releasedate")), m["c"])
    remember_id("m", m, tid, vid)
    t = early.result() if early and tid == m["t"] else _details("movie", tid)
    cat = shown_cat("m", m, [g["id"] for g in t.get("genres") or [] if g.get("id")] or None)
    back = back[0] if isinstance(back, list) and back else back
    back = back if isinstance(back, str) else ""
    if t.get("backdrop_path"):
        back = f"https://image.tmdb.org/t/p/w1280{t['backdrop_path']}"
    out = {"id": vid, "title": shown(m["n"]), "year": m["y"] or _year(i.get("releasedate")) or _year(t.get("release_date")),
           "poster": img(i.get("cover_big") or m["i"], "w500") or img(m["i"], "w500") or _tmdb_poster(t) or img(find_poster(vid), "w500"),
           "backdrop": img(back, "w1280"),
           "plot": t.get("overview") or i.get("plot") or i.get("description") or "", "tagline": t.get("tagline") or "",
           "genre": _genres(t, i.get("genre") or ""), "cast": i.get("cast") or i.get("actors") or "", "director": i.get("director") or "",
           "duration": _num(i.get("duration_secs")) or (t.get("runtime") or 0) * 60 or None,
           "exact": _num(i.get("duration_secs")) or None,
           "rating": _rating(_num(i.get("rating")) or m["r"]), "tmdb": tid, "svt": (catalog.svt_twin("movie", tid) or {}).get("path"), "category": cat, "category_label": label(cat, "m"),
           "trailer": _trailer(t) or i.get("youtube_trailer") or "", "more": lock.as_locked(_more, "m", vid, t, cat), "twin": twin(vid) or ""}
    if asked:  # (else asked again once its list answers)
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


def _same_episode(a: dict, b: dict) -> bool:
    """Two with the same number: one episode in two copies, unless each has a name of its own and their lengths differ too."""
    names = [e["title"].casefold() for e in (a, b)]
    if names[0] == names[1] or any(_generic(e["title"]) for e in (a, b)):
        return True
    x, y = a.get("exact"), b.get("exact")
    return bool(x and y and abs(x - y) <= 0.05 * max(x, y))


def _one_of_each(seasons: list[dict]) -> list[dict]:
    """Some lists have every episode of a series twice: the first copy stays, the others are taken out and given back.
    (Shown both, the episode "after" the first one was the first one again.)"""
    also = []
    for s in seasons:
        shown_: list[dict] = []
        for e in s["episodes"]:
            first = None if e.get("loose") else next((x for x in shown_ if not x.get("loose") and (x["sn"], x["en"]) == (e["sn"], e["en"])
                                                      and _same_episode(x, e)), None)
            if first:
                also.append(e | {"as": first["video"]})
            else:
                shown_.append(e)
        s["episodes"] = shown_
    return also


def _sort_out(seasons: list[dict], tid: str, t: dict) -> tuple[list[dict], list[dict]]:
    """(the seasons with every episode where it belongs, the copies left out). An episode the list has no number
    for never gets a made-up one beside the season's real episodes: it moves to the season its length says, is
    left out where that season has it already, or else goes last, under its own name."""
    also, rest = _one_of_each(seasons), []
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
    had = kept.get(_ser_key(serid))  # (an hour, as above, but through a restart)
    if had and time.time() - had[0] < 3600 and (had[1] or {}).get("id") == serid:
        _info[serid] = (had[0], had[1])
        return had[1]
    if v.get("t"):
        _leaf.submit(_details, "tv", v["t"])  # TMDB while the list is asked (kept, so asked once)
    d = _api(_src(v["src"]), "get_series_info", timeout=60, series_id=v["s"])
    if isinstance(d, dict) and isinstance(d.get("episodes"), list):  # (some lists: a list of seasons, each a list, or of all episodes)
        rows = d["episodes"]
        by: dict[str, list] = {}
        for n, x in enumerate(rows):
            for e in x if isinstance(x, list) else [x]:
                by.setdefault(str((loose.whole(e.get("season")) if isinstance(e, dict) else None) or (n if isinstance(x, list) else 1)), []).append(e)
        d["episodes"] = by
    d = loose.fit(d, {"info": _SAYS, "episodes": {}}) or {}
    i = d.get("info") or {}
    back = i.get("backdrop_path")
    if isinstance(back, list):
        back = back[0] if back else ""
    back = back if isinstance(back, str) else ""
    seasons = []
    eps = {sn: loose.fit(x, [_EPISODE]) or [] for sn, x in (d.get("episodes") or {}).items()}
    for sn in sorted(eps, key=lambda x: int(x) if str(x).isdecimal() else 999):
        items = []
        for e in eps[sn]:
            if not e.get("id"):
                continue
            ei = e.get("info") or {}
            title = str(e.get("title") or "")
            m = _SE.search(title)
            n = int(_num(e.get("episode_num"))) or (int(m.group(2)) if m else 0)
            unnumbered = not n  # no number: the copy number in "Klovn S1EP00 (2)", else its place in the list (see _sort_out)
            if unnumbered:
                k = re.search(r"\((\d{1,2})\)\s*$", title)
                copies = any(re.search(r"\(\d{1,2}\)\s*$", str(x.get("title") or "")) for x in eps[sn] if not int(_num(x.get("episode_num"))))
                n = int(k.group(1)) if k else 1 if copies else len(items) + 1
            title = (m.group(3).strip() if m else clean(title)[0]) or f"Avsnitt {n}"
            if title.lower() == v["n"].lower():
                title = f"Avsnitt {n}"
            if re.fullmatch(r"(?i)episode\s*\d+", title):
                title = f"Avsnitt {n}"
            items.append({"video": f"vod-{v['src']}-e{e['id']}-s{v['s']}", "title": title, "sn": e.get("season") or loose.whole(sn, 1), "en": n,
                          "img": ei.get("movie_image") or "", "plot": ei.get("plot") or "", "duration": _num(ei.get("duration_secs")) or None,
                          "exact": _num(ei.get("duration_secs")) or None, "x": e.get("container_extension") or "mkv"} | ({"loose": True} if unnumbered else {}))
        items.sort(key=lambda x: x["en"])
        if items:
            seasons.append({"n": items[0]["sn"], "name": f"Säsong {items[0]['sn']}", "episodes": items})
    tid = v["t"] or str(i.get("tmdb") or "") or tmdb_id("s", v) or find_id("s", v["n"], v["y"], v["c"])
    remember_id("s", v, tid, serid)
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
    out = {"id": serid, "title": shown(v["n"]), "year": v["y"] or _year(t.get("first_air_date")),
           "poster": img(i.get("cover") or v["i"], "w500") or _tmdb_poster(t) or img(find_poster(serid), "w500"),
           "backdrop": img(back or "", "w1280"),
           "plot": t.get("overview") or i.get("plot") or v["p"], "tagline": t.get("tagline") or "",
           "genre": _genres(t, i.get("genre") or v["g"]), "cast": i.get("cast") or "",
           "rating": _rating(_num(i.get("rating")) or v["r"]), "tmdb": tid, "svt": (catalog.svt_twin("tv", tid) or {}).get("path"), "category": v["c"],
           "category_label": label(v["c"], "s"), "seasons": seasons, "also": also, "more": lock.as_locked(_more, "s", serid, t, v["c"]), "twin": twin(serid) or "",
           "trailer": _trailer(t) or i.get("youtube_trailer") or ""}
    _info[serid] = (time.time(), out)
    kept.put(_ser_key(serid), out)
    return out


def _episode(vid: str) -> tuple[dict, dict]:
    """(the series' details, the episode) for an episode id."""
    m = VID_RE.match(vid)
    serid = f"ser-{m.group(1)}-{m.group(4)}"

    def find(d: dict) -> tuple[dict, dict] | None:
        # (the last: a copy that isn't shown, begun before, or a saved link)
        e = next((e for e in [e for s in d["seasons"] for e in s["episodes"]] + d["also"] if e["video"] == vid), None)
        return (d, e) if e else None
    # What was read before does, however old, for an episode that is in it: it is played while the list and TMDB are
    # asked again (1-3 s, which "Fortsätt titta" waited for every time an hour had gone).
    hit = _info.get(serid)
    if not hit:
        had = kept.get(_ser_key(serid))
        hit = had if had and (had[1] or {}).get("id") == serid else None
    got = find(hit[1]) if hit and serid in series else None
    if got:
        if time.time() - hit[0] > 3600 and time.time() - _again.get(serid, 0) > 600:
            _again[serid] = time.time()
            _pool.submit(_quietly, series_info, serid)
        return got
    got = find(series_info(serid))
    if not got:
        raise HTTPException(404, "No such episode.")
    return got


_again: dict[str, float] = {}  # series -> when it was last read again behind what is playing


def _quietly(fn, *args) -> None:
    try:
        fn(*args)
    except Exception as e:
        log.info("read again behind: %s", type(e).__name__)


def _film_soon(vid: str, length: bool = True) -> dict:
    """A film's page for its player, which waits for no list and no TMDB (0.3-2 s the first time): what is known, with
    how long it is from its list, or from its own file, which the encoder is opening just now (whichever is first)."""
    m = movies.get(vid)
    if not m:
        raise HTTPException(404, "No such film.")
    hit = _info.get(vid)
    if hit:  # (however old: a film's facts don't change)
        return hit[1]
    asked = _soon.get(vid)
    if not asked or asked.done():
        asked = _soon[vid] = _leaf_films.submit(film_info, vid)
        asked.add_done_callback(lambda f: _soon.pop(vid, None) if _soon.get(vid) is f else None)
    had = kept.get("vod:" + vid)
    known = _num(((had or [0, {}])[1] or {}).get("duration_secs")) or None
    until = time.time() + (0.05 if known or _probe_cache.get(vid) or not length else 60)
    while time.time() < until:
        if asked.done():
            if not asked.exception():
                return asked.result()
            break
        if not known and (_probe_cache.get(vid) or {}).get("duration"):  # (its encoder has opened it)
            break
        time.sleep(0.01)
    return {"title": shown(m["n"]), "year": m["y"], "backdrop": "", "poster": img(m["i"], "w500"), "plot": "", "tmdb": m["t"],
            "duration": known, "exact": known}


_soon: dict[str, Future] = {}
_leaf_films = ThreadPoolExecutor(max_workers=4, thread_name_prefix="vod-film")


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
HEAD_MIN = 384 << 10         # read of a film's start whatever becomes of the read
# An MP4's index at its end, 3-7 MB, read in pieces of this many bytes, one after the other over one connection (0: with one
# request). One list sends the first half a megabyte of each answer at once and the rest at 0.3-1 MB/s: 3 MB took 4.3 and 6.8 s
# with one request and 2.0 and 1.7 s in pieces of 512 kB (22 Dec 2026). The other list limits them all together, 5.4 s against
# 6.6 s: as soon as a piece is slow the rest is asked for with one request. It asks that list six to twelve times for one, the
# first time such a film is opened.
IDX_PIECE = int(os.environ.get("SVT_IDX_PIECE", "0"))
IDX_SLOW = 0.7  # s for a piece
_idx_lock = threading.Lock()
_led_to: dict[str, tuple[float, str]] = {}  # film -> (when, the address its own one led on to: kept in memory only)
_raw_size: dict[str, int] = {}  # film -> its length in bytes, as its list said when it was last opened
_head_busy: dict[str, threading.Event] = {}  # film -> set once its first bytes are here
_raw_at: dict[str, float] = {}  # film -> when that was
_raw_gen: dict[str, int] = {}  # film -> number of its latest read (an older one never opens the list again)


def local_url(vid: str) -> str:
    return f"http://127.0.0.1:{config.PORT}/iptv/raw/{vid}"


def _idx_meta(vid: str) -> dict:
    got = disk.read(IDX_DIR / f"{vid}.json") or {}
    parts = got.get("parts")
    if isinstance(got.get("size"), int) and isinstance(parts, list) and all(isinstance(p, list) and len(p) == 2 and all(isinstance(x, int) for x in p) for p in parts):
        return got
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
        disk.write(IDX_DIR / f"{vid}.json", {"size": size, "parts": sorted(parts)})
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


# What a read leaves behind is stored by a thread of its own. A read that ffmpeg has left is sometimes closed by Python's
# own clearing up, at any moment in any thread: once in one that held _idx_lock itself, which then waited for itself, and
# no film could be opened until the server was started again. (Putting something in a SimpleQueue is safe even there.)
_to_keep: queue.SimpleQueue = queue.SimpleQueue()


def _keeper() -> None:
    while True:
        what = _to_keep.get()
        try:
            _idx_keep(*what)
        except Exception as e:
            log.info("%s: couldn't keep its index: %s", what[0], e)


threading.Thread(target=_keeper, daemon=True, name="vod-keep").start()


def _ranges(h: str | None) -> tuple[int, int | None]:
    m = re.match(r"bytes=(\d+)-(\d*)", h or "")
    return (int(m.group(1)), int(m.group(2)) if m and m.group(2) else None) if m else (0, None)


def _index_last(vid: str) -> int:
    """Where an MP4's index begins, when that is behind the pictures (from the film's first bytes, kept); 0 otherwise."""
    try:
        head = _idx_part(vid, 0).read_bytes()
    except OSError:
        return 0
    at = 0
    while at + 16 <= len(head):
        n, kind = int.from_bytes(head[at:at + 4], "big"), head[at + 4:at + 8]
        if n == 1:
            n = int.from_bytes(head[at + 8:at + 16], "big")
        if n < 8 or kind == b"moov" or (at == 0 and kind != b"ftyp"):
            return 0
        at += n
    return at if at > len(head) else 0


class _CutShort(Exception):
    """The list broke a read off. The answer to ffmpeg is broken off too: ended in good order, it would take that for
    the end of the film (1 in 6 MP4 films opened in the middle gave nothing at all), and now it asks again (-reconnect)."""


def _say(rec: logging.LogRecord) -> bool:
    e = rec.exc_info[1] if rec.exc_info else None
    return not (isinstance(e, (_CutShort, iptv.Left)) or "shorter than Content-Length" in str(e))


logging.getLogger("uvicorn.error").addFilter(_say)  # (at every jump in a film, and each time one is left: forty lines that say nothing)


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
    size = meta.get("size") or _raw_size.get(vid)
    part = next((p for p in meta.get("parts", []) if p[0] <= start < p[1]), None) if size else None

    def upstream_from(at: int, upto: int | None = end):
        if _raw_gen.get(vid) != gen:
            return None  # a newer read of this film has begun: this one is over
        c = net.client(headers={"User-Agent": iptv.UA}, follow_redirects=True, timeout=30)
        want = {"Range": f"bytes={at}-" + (str(upto) if upto is not None else "")}
        led = _led_to.get(vid)
        if led and time.time() - led[0] < 30:  # (a start reads a film two or three times: 0.15-0.45 s less for each after the first)
            try:
                r = c.send(c.build_request("GET", led[1], headers=want), stream=True)
                if r.status_code < 300 and not r.headers.get("content-type", "").startswith("text/"):
                    return c, r
                r.close()
            except httpx.HTTPError:
                pass  # (asked from the start, below)
            _led_to.pop(vid, None)
        try:
            r = c.send(c.build_request("GET", url, headers=want), stream=True)
            if r.history and r.status_code < 300:
                _led_to[vid] = (time.time(), str(r.url))
                for k in [k for k, x in list(_led_to.items()) if time.time() - x[0] > 60]:
                    _led_to.pop(k, None)
        except httpx.HTTPError as e:
            c.close()
            iptv.note_list(src["id"], vid, False, hard=isinstance(e, httpx.TransportError))
            raise
        if r.status_code < 400:
            iptv.note_list(src["id"], vid, True)
        elif r.status_code >= 500:
            iptv.note_list(src["id"], vid, False)
        elif r.status_code in (429, 456, 458) and not iptv.ours(src["id"]):
            iptv.note_full(src["id"])
        return c, r

    def passed(c, r, size, head: bool, tail: bool):
        """The bytes as they come, and the start or the end of the film kept."""
        if not (head and size):
            yield from passing(c, r, size, r.iter_bytes(1 << 16), [], tail)
            return
        # An MP4's index is mostly at its end: ffmpeg opens the film, leaves for the index, and comes back for the
        # first pictures, which cost a question more (0.3-0.6 s). So the first HEAD_MIN bytes are read to their end
        # whether it stays or not (0.1 s), and it finds them here.
        first, it, over, left, whole = iptv._Flow(), r.iter_bytes(1 << 16), threading.Event(), threading.Event(), []

        def begin() -> None:
            n = 0
            try:
                for b in it:
                    whole.append(b)
                    first.add(b)
                    n += len(b)
                    if n >= HEAD_MIN:
                        break
                got = list(whole)
                first.end(None)
                # (ffmpeg's next read waits for it: _head_busy. Kept also while this read is still open: ffmpeg asks for the
                # index before it lets go of it, and then came back for these bytes to the list)
                keep_part(size, got, True, now=True)
            except Exception as e:
                first.end(e)
            finally:
                over.set()
                if left.is_set():
                    r.close()
                    c.close()
        _head_busy[vid] = over
        threading.Thread(target=begin, daemon=True, name="vod-head").start()
        try:
            yield from first.read()
        except GeneratorExit:
            left.set()
            if over.is_set():  # (it had ended just before)
                keep_part(size, whole, True)
                r.close()
                c.close()
            raise
        except Exception:
            r.close()
            c.close()
            raise _CutShort() from None
        yield from passing(c, r, size, it, whole, False, True)

    def in_pieces(size: int, last: int):
        """The index at a film's end, in pieces for as long as they come fast (see IDX_PIECE)."""
        c, url, at, got, each = None, "", start, [], IDX_PIECE
        try:
            while at <= last:
                if _raw_gen.get(vid) != gen:
                    raise _CutShort()  # (a newer read has begun)
                upto, t, n = min(at + each - 1, last) if each else last, time.time(), 0
                if c is None:
                    c, r = upstream_from(at, upto) or (None, None)
                    if r is None:
                        raise _CutShort()
                    url = str(r.url)
                else:
                    r = c.send(c.build_request("GET", url, headers={"Range": f"bytes={at}-{upto}"}), stream=True)
                try:
                    if r.status_code != 206:
                        raise _CutShort()
                    for b in r.iter_bytes(1 << 16):
                        n += len(b)
                        got.append(b)
                        yield b
                finally:
                    r.close()
                if n != upto - at + 1:
                    raise _CutShort()
                at = upto + 1
                if time.time() - t > IDX_SLOW:
                    each = 0
            keep_part(size, got, False)
        except httpx.HTTPError:
            raise _CutShort() from None
        finally:
            if c is not None:
                c.close()

    def keep_part(size, got: list, head: bool, now: bool = False) -> None:
        data = b"".join(got)
        if data and (head or start + len(data) >= size):  # a tail is kept only when it reaches the end
            what = (vid, size, start, data[:HEAD_MAX] if head else data, head)
            if not now:
                _to_keep.put(what)
                return
            try:
                _idx_keep(*what)
            except OSError as e:
                log.info("%s: couldn't keep its index: %s", vid, e)

    def passing(c, r, size, it, got: list, tail: bool, head: bool = False):
        keep, n = bool(size) and (head or tail), sum(map(len, got))
        try:
            for b in it:
                if keep and n < (HEAD_MAX if head else TAIL_MAX):
                    got.append(b)
                n += len(b)
                yield b
            if size and start + n < (size if end is None else min(end + 1, size)):
                raise _CutShort()  # (closed without a word)
        except httpx.HTTPError:  # (another connection began)
            raise _CutShort() from None
        finally:
            r.close()
            c.close()
            if keep:
                keep_part(size, got, head)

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
                time.sleep(0.05)  # (ffmpeg may only have wanted this much: a read it has left must not cut off its next)
                got = upstream_from(part[1])
                if got and got[1].status_code != 206:  # (refused, or not from where it was asked for)
                    got[1].close()
                    got[0].close()
                    got = None
                if not got:
                    raise _CutShort()
                c, r = got
                at = part[1]
                try:
                    for b in r.iter_bytes(1 << 16):
                        at += len(b)
                        yield b
                    if at <= last:
                        raise _CutShort()
                except httpx.HTTPError:
                    raise _CutShort() from None
                finally:
                    r.close()
                    c.close()
        if os_ok:
            # (with its length: ffmpeg asks again for what is missing only when it knows that something is)
            return StreamingResponse(body(), status_code=206 if ranged else 200, media_type="application/octet-stream",
                                     headers={"Accept-Ranges": "bytes", "Content-Length": str(last + 1 - start),
                                              **({"Content-Range": f"bytes {start}-{last}/{size}"} if ranged else {})})
    if size and ranged and 0 < start < size and time.time() - _raw_at.get(vid, 0) < 20:
        # ffmpeg jumps about in a file it has just opened (to the index, back, to where it starts), and leaves some of
        # those reads at once. Each cost a question to the list (0.2-0.4 s) before it could jump on: now it is
        # answered here, and the list is asked only for a read that is still wanted a moment later.
        last = size - 1 if end is None else min(end, size - 1)

        def later():
            time.sleep(0.05)
            if vid in _head_busy:
                _head_busy[vid].wait(0.5)
            if IDX_PIECE and end is None and size - start <= TAIL_MAX and start == _index_last(vid):
                yield from in_pieces(size, last)
                return
            try:
                got = upstream_from(start)
            except httpx.HTTPError:
                raise _CutShort() from None
            if not got:
                raise _CutShort()
            c, r = got
            if r.status_code != 206:  # (refused, or not from where it was asked for)
                r.close()
                c.close()
                raise _CutShort()
            yield from passed(c, r, size, False, start >= size // 2)
        return StreamingResponse(later(), status_code=206, media_type="application/octet-stream",
                                 headers={"Accept-Ranges": "bytes", "Content-Length": str(last + 1 - start),
                                          "Content-Range": f"bytes {start}-{last}/{size}"})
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
    if size:
        _raw_size[vid] = size
        _raw_at[vid] = time.time()
        for k in [k for k, t in list(_raw_at.items()) if time.time() - t > 600]:
            _head_busy.pop(k, None)
            _raw_at.pop(k, None)
            _raw_size.pop(k, None)
    hdr = {k: v for k, v in r.headers.items() if k.lower() in ("content-range", "accept-ranges", "content-length")}
    hdr.setdefault("Accept-Ranges", "bytes")
    return StreamingResponse(passed(c, r, size, start == 0, bool(size) and start >= size // 2), status_code=r.status_code,
                             media_type="application/octet-stream", headers=hdr)


LANG3 = {"swe": "sv", "sv": "sv", "nor": "no", "nob": "no", "nno": "no", "no": "no", "dan": "da", "da": "da",
         "eng": "en", "en": "en", "fin": "fi", "fi": "fi", "ger": "de", "deu": "de"}


_probing: dict[str, threading.Lock] = {}
_starting: dict[str, float] = {}  # film -> when its player asked to start it (its encoder opens it next)


def _list_wanted(vid: str) -> bool:
    """Whether a player uses this film's list just now (or a pointer rests on a channel): a read nobody waits for
    would take the list's one connection from it."""
    sid, now = iptv.list_of(vid), time.time()
    return iptv.channel_ahead() or any(now - t < 15 and k != vid and iptv.list_of(k) == sid for k, t in list(iptv._using.items())) \
        or any(r.running() and iptv.list_of(r.vid) == sid for r in list(_runs.values()))


def _read_behind(vid: str, wait: float = 600) -> None:
    """The film read for its subtitles, when nothing plays from its list. After a restart the last thirty jobs come
    back, and each read its film at once: a channel pressed then was refused up to eight times (3-16 s)."""
    until = time.time() + wait
    while vid not in _probe_cache and time.time() < until:
        r = _runs.get(vid)
        if (r and r.running()) or not _list_wanted(vid):
            try:
                probe(vid, behind=True)
                return
            except HTTPException as e:
                if e.status_code != 409:
                    raise
        time.sleep(0.3)


def probe(vid: str, behind: bool = False) -> dict:
    """Length, sound tracks and text tracks of a film. One read at a time per film: a read ahead and
    pressing play at once share it (two would also count twice against the list's connections)."""
    hit = _probe_cache.get(vid)
    if hit:
        return hit
    t0 = time.time()
    while time.time() - _starting.get(vid, 0) < 3 and time.time() - t0 < 3:
        # Its player asked for it this instant and its encoder is about to open it: two opens at once and the
        # list lets neither in (the encoder then started on the CPU, taking that for the graphics card's fault).
        r = _runs.get(vid)
        if r and (r.running() or time.time() - r.started < 5):
            break
        time.sleep(0.05)
    r = _runs.get(vid)
    if r and (r.running() or time.time() - r.started < 5):
        # Being made: ffmpeg reports the tracks as it starts. A read of our own would cut it off (one connection).
        if r.known.wait(30) and _probe_cache.get(vid):
            return _probe_cache[vid]
    with _probe_lock:
        lock = _probing.setdefault(vid, threading.Lock())
    with lock:
        return _probe(vid, behind=behind)


def _probe(vid: str, again: bool = False, behind: bool = False) -> dict:
    """Length, sound tracks and text tracks of a film (ffprobe reads only its start). Remembered on disk:
    the list's server takes 2-7 s to answer it. again: read it anyway (its index wasn't kept then). behind: nobody waits
    for it, so it gives way to whatever plays from the list."""
    hit = _probe_cache.get(vid)
    if hit and not again:
        return hit
    shelf_yield()  # (made while idle: this needs the connection now)
    url, src = local_url(vid), _src(VID_RE.match(vid).group(1))
    cmd = ["ffprobe", "-v", "error", "-user_agent", iptv.UA, "-show_entries",
           "format=duration:stream=index,codec_type,codec_name,height,r_frame_rate,avg_frame_rate:stream_disposition=default:stream_tags=language,title",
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
            if behind and _list_wanted(vid):
                p.kill()
                p.communicate()
                raise HTTPException(409, "Something began playing.")
            time.sleep(0.02)
        if p.poll() is None:
            p.kill()
        out, err = p.communicate()
        if not p.returncode:
            break
        time.sleep(0.5)
    if p.returncode:
        if _WONT.search(err):
            _refused[vid] = time.time()  # (its list won't give this copy: the player is given another, api_play)
        raise HTTPException(502, "The film couldn't be opened: " + iptv._scrub(err.strip()[-200:], src))
    j = json.loads(out or "{}")
    st = [{"index": s["index"], "type": s.get("codec_type"), "codec": s.get("codec_name"), "height": s.get("height") or 0,
           "rate": _rate(_ratio(s.get("r_frame_rate")), _ratio(s.get("avg_frame_rate"))), "default": bool((s.get("disposition") or {}).get("default")), "lang": ((s.get("tags") or {}).get("language") or "").lower(),
           "title": (s.get("tags") or {}).get("title") or ""} for s in j.get("streams") or []]
    return _keep(vid, _shape(_num((j.get("format") or {}).get("duration")) or None, st))


def _ratio(s: str | None) -> float:
    a, _, b = (s or "0").partition("/")
    try:
        return float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _rate(claimed: float, real: float) -> str:
    """The pictures a second to send of a film that claims more than a TV can show, as ffmpeg writes it ("" for all others).
    One claimed 100 and had 25: ffmpeg made up the other 75, and the TV stuttered with its buffer full."""
    if claimed <= 61 or not 5 < real <= 61:
        return ""
    near = min(("24000/1001", "24", "25", "30000/1001", "30", "50", "60000/1001", "60"), key=lambda x: abs(_ratio(x) - real))
    return near if abs(_ratio(near) - real) < 0.02 * real else f"{real:.3f}"


def _shape(duration: float | None, st: list[dict]) -> dict:
    """What the player and the encoder need from a film's streams (from ffprobe, or ffmpeg's own report)."""
    audio = [s for s in st if s["type"] == "audio"]
    pick = next((i for i, s in enumerate(audio) if s["default"]), 0)
    video = next((s for s in st if s["type"] == "video"), {})
    return {"duration": duration, "audio": pick, "language": LANG3.get(audio[pick]["lang"]) if audio else None,
            "height": video.get("height") or 0, "rate": video.get("rate") or "",
            "texts": [{"index": s["index"], "codec": s["codec"], "lang": LANG3.get(s["lang"]), "title": s["title"]}
                      for s in st if s["type"] == "subtitle"]}


def _keep(vid: str, out: dict) -> dict:
    with _probe_lock:  # (reads ahead run in several threads)
        _probe_cache[vid] = out
        disk.keep(PROBES_FILE, _probe_cache)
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
            f = re.search(r", ([\d.]+)(k?) fps, ([\d.]+)(k?) tbr", l)
            if f:
                cur["rate"] = _rate(float(f[3]) * (1000 if f[4] else 1), float(f[1]) * (1000 if f[2] else 1))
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


def play_info(vid: str, wait: bool = False, soon: bool = False, length: bool = True) -> dict:
    """What the player shows, and the length (for the playlist). The list's own length is to the second, so
    the film isn't read first unless it has none (or wait: the subtitles need its language). soon: the player is
    waiting (_film_soon). length=False: without the length, if that isn't known yet (the playlist waits for it)."""
    m = VID_RE.match(vid or "")
    if not m:
        raise HTTPException(404)
    pr = _probe_cache.get(vid)
    if m.group(2):
        f = _film_soon(vid, length) if soon else film_info(vid)
        pr = pr or _probe_cache.get(vid)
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
    elif not pr and not exact and length:  # the list doesn't say how long it is: it has to be read
        pr = _length_later(vid)
    out["duration"] = (pr or {}).get("duration") or exact or out["duration"]
    out["measured"] = bool((pr or {}).get("duration") or exact)  # (not what the list or TMDB says a film is about)
    out["language"] = (pr or {}).get("language")
    out["stream"] = f"/iptv/v/{vid}/index.m3u8"
    return out


def _length_later(vid: str) -> dict | None:
    """Only needed when the list doesn't give the length: wait a moment for the encoder (started just before)
    to report it, else read the film."""
    until = time.time() + 0.3
    while time.time() < until and not _probe_cache.get(vid):
        time.sleep(0.02)
    return probe(vid)


def job_info(vid: str) -> dict:
    """The `info` of a subtitle job (main.py) for a film or episode, shaped like svt.resolve's."""
    _read_behind(vid)
    i = play_info(vid, wait=vid in _probe_cache, length=vid in _probe_cache)
    url, _ = upstream(vid)
    return {"svt_id": vid, "url": "", "title": i["show"], "episode_name": i["episode_name"], "is_series": i["is_series"],
            "season": i["season"], "episode": i["episode"], "year": i["year"], "duration": i["duration"], "drm": False,
            "measured": bool(i.get("measured")), "hls_url": i["stream"], "audio_url": f"http://127.0.0.1:{config.PORT}/iptv/v/{vid}/audio.m3u8", "sv_subtitle_urls": [], "sv_open_urls": [], "thumbnail": i["img"],
            "description": i["plot"], "tmdb": i["tmdb"], "language": i["language"] or "sv"}


# ---------------------------------------------------------------- playback: 6-second pieces made on the GPU

# ---------------------------------------------------------------- the Swedish text in a film's own file
# Three of four films opened so far had one (160 of 219, 27 Dec 2026): made by people, and timed for this very file, so
# better than a subtitle site's or anything made here. The ffmpeg that makes the pieces writes it down as it goes along:
# the text comes with the picture, and the film isn't read once more for it (a list has one connection).

WORDS = {"subrip", "mov_text", "ass", "ssa", "webvtt", "text"}  # (hdmv_pgs and dvd_subtitle are pictures of words)
_FORCED = re.compile(r"forced|tvingad|signs|skyltar", re.I)
_FULL = re.compile(r"\bsdh\b|\[cc\]|hörsel|allt tal|hearing", re.I)
_SAYS_SV = re.compile(r"^\s*(?:sv|swe|swedish|svenska?|sweden)\b", re.I)
FAR = 4 << 20  # bytes between an MP4's text and its picture of the same moment: more, and ffmpeg would go back and forth


def text_tracks(vid: str, pr: dict) -> list[int]:
    """Which of a film's streams are its Swedish text: at most two (one can be only the signs, and seldom says so)."""
    got = [t for t in pr.get("texts") or [] if t.get("codec") in WORDS and not _FORCED.search(t.get("title") or "")
           and (t.get("lang") == "sv" or (not t.get("lang") and _SAYS_SV.search(t.get("title") or "")))]
    got.sort(key=lambda t: bool(_FULL.search(t.get("title") or "")))
    if any(t["codec"] == "mov_text" for t in got) and not _text_near(vid):
        return []
    return [t["index"] for t in got[:2]]


def _text_near(vid: str) -> bool:
    """Is an MP4's text beside its picture in the file? Known from its kept index; not known: no."""
    parts = _idx_meta(vid).get("parts") or []
    for a, _ in sorted(parts, key=lambda p: p[0] == 0):  # (the index is mostly at the end)
        try:
            far = film_holes.text_far(_idx_part(vid, a).read_bytes())
        except OSError:
            continue
        if far is not None:
            return far <= FAR
    return False


def spoken(vid: str) -> str | None:
    """The language a film's file says is spoken in it."""
    return (_probe_cache.get(vid) or {}).get("language")


def _text_file(vid: str) -> Path:
    return config.CACHE_DIR / vid / "own_text.json"


def _join(spans: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 0.5:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


class _Text:
    """The Swedish text of one film, as far as its file has been read: from this viewing and those before."""

    def __init__(self, vid: str) -> None:
        kept = disk.read(_text_file(vid)) or {}
        cues = loose.fit(kept.get("cues"), [{"s": float, "e": float, "t": str}])
        spans = loose.fit(kept.get("spans"), [[float]])
        ok = bool(cues) and bool(spans) and all(len(c) == 3 for c in cues) and all(len(x) == 2 for x in spans)
        self.vid = vid
        self.cues: list[dict] = cues if ok else []
        self.spans: list[list[float]] = [list(x) for x in spans] if ok else []
        self.version = 0
        self.saved = len(self.cues)
        self.bad = False  # not Swedish, or only the signs
        self.lock = threading.Lock()

    def take(self, files: list[Path], a: float, b: float) -> None:
        """What ffmpeg has written of it, from a to b seconds of the film."""
        found = []
        for f in files:
            try:
                with _open_shared(f) as fh:
                    found.append(subtitles.parse(fh.read().decode("utf-8", "replace")))
            except OSError:
                continue
        most = max((len(x) for x in found), default=0)
        best = next((x for x in found if len(x) >= most / 2), [])  # (the first that isn't only the signs: see text_tracks)
        if b <= a:
            return
        with self.lock:
            new = sorted([c for c in self.cues if not a - 0.05 <= c["s"] < b] + [{"s": round(c["s"], 2), "e": round(c["e"], 2), "t": c["t"]} for c in best if a - 0.05 <= c["s"] < b],
                         key=lambda c: c["s"])
            spans = _join(self.spans + [[a, b]])
            if new != self.cues or spans != self.spans:
                self.version += new != self.cues
                self.cues, self.spans = new, spans
            read = sum(y - x for x, y in spans)
            self.bad = (len(new) >= 40 and not subtitles.looks_swedish(new)) or (read > 600 and len(new) < read / 90)

    def keep(self) -> None:
        with self.lock:
            if self.cues and not self.bad and len(self.cues) != self.saved:
                self.saved = len(self.cues)
                f = _text_file(self.vid)
                f.parent.mkdir(parents=True, exist_ok=True)
                disk.keep(f, {"cues": self.cues, "spans": self.spans})


_texts: dict[str, _Text] = {}
_texts_lock = threading.Lock()


def _text(vid: str) -> _Text:
    with _texts_lock:
        if vid not in _texts:
            for old in list(_texts)[:-20]:
                del _texts[old]
            _texts[vid] = _Text(vid)
        return _texts[vid]


def own_text(vid: str, pos: float | None = None) -> dict | None:
    """The film's own Swedish lines, {"cues", "version", "spans": what of the film was read for them}, when they are known
    for where the player is, or on their way there. A film that was started before its tracks were known is read on with
    its text from the piece after those made: someone wants it."""
    r = _runs.get(vid)
    if r is None and not _text_file(vid).exists():
        return None
    t = _text(vid)
    if r is not None:
        r.read_text()
    if t.bad:
        return None
    if r is not None:
        r.want_text(pos)
    coming = r is not None and r.texts and r.running() and (pos or 0.0) >= r.first * SEG - 1
    if not coming and not (t.cues and any(a - 1 <= (pos or 0.0) <= b + SEG for a, b in t.spans)):
        return None  # (before where its reading began too: another source has those lines)
    return {"cues": t.cues, "version": t.version, "spans": t.spans}


def _ffmpeg(vid: str, n: int, pr: dict, encoder: str, out: Path, playlist: str = "", seconds: float = 0,
            turn: int = 0, texts: tuple | list = ()) -> list[str]:
    """ffmpeg making pieces n, n+1, … (named s%05d.ts in `out`) of a film, read through this PC
    (local_url: its index is kept). seconds: stop after that much.
    Without a playlist each piece is written as it is made (s00012.ts.3.tmp, for the film's third encoder), and named on stdout when it is whole:
    the first moment is there after 0.4 s. (The hls writer keeps a piece in memory until it is whole: 0.8 s from a
    disk, 2-3 s from a list that sends no faster than the film needs.) The pieces are the same."""
    at = n * SEG
    top = 720 if config.LIGHT else 1080
    vf = ["-vf", f"scale=-2:{top}"] if (pr["height"] or 0) > top else []
    if encoder == "h264_nvenc":
        enc = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-forced-idr", "1"]
        hw = ["-hwaccel", "cuda"] if (pr["height"] or 0) > 1080 else []  # setting CUDA up costs ~1.6 s; the CPU decodes 1080p fast
    else:
        enc = ["-c:v", "libx264", "-preset", "ultrafast" if config.LIGHT else "veryfast", "-crf", "22"]
        hw = []
    enc += ["-r", pr["rate"]] if pr.get("rate") else ["-fpsmax", "60"]
    return ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info"] + hw + [
        "-user_agent", iptv.UA, "-reconnect", "1", "-reconnect_delay_max", "5",
        # (a film's own index names its streams: 1 MB is looked at, half a second's download, not 4 MB)
        "-analyzeduration", "500000", "-probesize", "1000000",
        # (one decoder thread for each processor core holds back as many pictures: 20 of them, 0.3-0.8 s of download)
        "-threads", "4",
        # (from the beginning nothing is looked up: MKV's index is at its end, and going there and back is 0.8 s)
        ] + (["-ss", f"{at:.3f}"] if n else []) + ["-i", local_url(vid),
        "-map", "0:v:0", "-map", f"0:a:{pr['audio']}?"] + vf + enc + (["-t", f"{seconds:g}"] if seconds else []) + [
        "-pix_fmt", "yuv420p", "-g", "600", "-force_key_frames", f"expr:gte(t,n_forced*{SEG:g})",
        "-c:a", "aac", "-ac", "2", "-b:a", "160k", "-output_ts_offset", f"{at:.3f}",
        ] + (["-f", "segment", "-segment_time", f"{SEG:g}", "-segment_start_number", str(n), "-segment_format", "mpegts",
              "-segment_list", "pipe:1", "-segment_list_type", "flat", "-flush_packets", "1", str(out / f"s%05d.ts.{turn}.tmp")]
             if not playlist else [
        "-f", "hls", "-hls_time", f"{SEG:g}", "-hls_list_size", "0", "-start_number", str(n),
        "-hls_flags", "independent_segments+temp_file", "-hls_segment_type", "mpegts",
        "-hls_segment_filename", str(out / "s%05d.ts"), str(out / playlist)]) + [x for i in texts for x in (
        # (its text, written beside the pieces a line at a time)
        ["-map", f"0:{i}", "-c:s", "webvtt"] + (["-t", f"{seconds:g}"] if seconds else [])
        + ["-output_ts_offset", f"{at:.3f}", "-flush_packets", "1", "-f", "webvtt", str(out / f"text{i}.{turn}.vtt")])]


def _open_shared(f: Path):
    """A file opened for reading that can still be renamed and deleted meanwhile (Windows refuses that otherwise, and
    ffmpeg renames each piece when it is whole)."""
    if os.name != "nt":
        return open(f, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes
    make = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    make.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    make.restype = wintypes.HANDLE
    h = make(str(f), 0x80000000, 1 | 2 | 4, None, 3, 0x80, None)  # read; others may read, write, delete; it exists
    if h in (None, wintypes.HANDLE(-1).value):
        raise OSError(ctypes.get_last_error(), "couldn't open it", str(f))
    return os.fdopen(msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY), "rb", buffering=0)


def _bad_guess(pr: dict, guessed: bool = True) -> bool:
    return bool(pr.get("rate")) or (guessed and (pr["audio"] != 0 or (pr["height"] or 0) > 1080))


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
        self.reopened = 0.0     # when it was last started again because the film could not be opened
        self.lock = threading.Lock()
        self.flows: dict[int, iptv._Flow] = {}  # pieces read while they are written
        self.flow_lock = threading.Lock()
        self.redone = 0         # how many times its pieces were thrown away (the wrong sound track)
        self.encoder = "libx264" if config.LIGHT else "h264_nvenc"
        self.started = 0.0
        self.known = threading.Event()  # ffmpeg has reported the film's tracks
        self.halted: subprocess.Popen | None = None  # the encoder last stopped on purpose
        self.turn = 0           # how many encoders it has had
        self.wrong = False      # what is being made is on a wrong guess, and is about to be thrown away (_recheck)
        self.err: deque = deque(maxlen=40)
        self.reader: threading.Thread | None = None
        self.sounds: dict = {}  # (piece, when made) -> from when to when it has sound
        self.quiet = threading.Lock()
        self.namer: threading.Thread | None = None  # gives each whole piece its name
        self.texts: list[int] = []  # the text tracks the running ffmpeg writes down
        self.no_text = False        # ffmpeg couldn't start with them
        self.made_with = ""         # the encoder it was started with
        self.text_from = 0.0        # when it was last started again for its text
        self.text_seen: tuple = ()
        self.text_lock = threading.Lock()

    def path(self, n: int) -> Path:
        return self.dir / f"s{n:05d}.ts"

    def unfinished(self, n: int) -> Path:
        return self.dir / f"s{n:05d}.ts.{self.turn}.tmp"

    def flow(self, n: int) -> "iptv._Flow | None":
        """Piece n while ffmpeg writes it (it has the name s00012.ts.3.tmp until it is whole): its bytes as they come,
        for any number of readers. None when nothing of it is there yet."""
        with self.flow_lock:
            f = self.flows.get(n)
            if f is not None and not (f.done and f.error is not None):
                return f
            tmp = self.unfinished(n)
            try:
                if not self.running() or self.wrong or not self.known.is_set() or tmp.stat().st_size == 0:
                    return None
                fh = _open_shared(tmp)
            except OSError:
                return None
            f = self.flows[n] = iptv._Flow()
            for k in [k for k, x in self.flows.items() if x.done and time.time() - x.made > 60]:
                del self.flows[k]
        threading.Thread(target=self._tail, args=(fh, f, self.path(n), self.proc), daemon=True, name="vod-tail").start()
        return f

    def _tail(self, fh, f: "iptv._Flow", whole: Path, proc: subprocess.Popen) -> None:
        try:
            with fh:
                quiet = time.time()
                while True:
                    over = whole.exists() or proc.poll() is not None  # (asked before the read: what was written last is read too)
                    b = fh.read(1 << 18)
                    if b:
                        f.add(b)
                        quiet = time.time()
                    elif over:
                        end = time.time() + 1  # (it may be about to get its name)
                        while not whole.exists() and time.time() < end:
                            time.sleep(0.01)
                        break
                    elif time.time() - quiet > 30:
                        raise TimeoutError("nothing more was written")
                    elif time.time() - quiet > 10 and _is_stub(self.vid, listed=True):
                        raise RuntimeError("its file is broken at the list")
                    else:
                        time.sleep(0.01)
            f.end(None if whole.exists() else iptv.Left("nobody wants it now") if self.halted is proc else RuntimeError("ffmpeg stopped"))
        except Exception as e:
            f.end(e)

    def stretch(self) -> int:
        """The first piece of the unbroken stretch the player is in (made before, ahead or now)."""
        k = self.at if self.at is not None else self.first
        while k > 0 and self.path(k - 1).exists():
            k -= 1
        return k

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def read_text(self) -> None:
        """What the running ffmpeg has written of the film's text so far."""
        with self.text_lock:
            texts, first, turn = self.texts, self.first, self.turn
            files = [self.dir / f"text{i}.{turn}.vtt" for i in texts]
            edge = self.edge()
            if not texts or edge < first:
                return
            try:
                seen = (turn, edge, *(f.stat().st_size for f in files))
            except OSError:
                return
            if seen != self.text_seen:
                self.text_seen = seen
                _text(self.vid).take(files, first * SEG, (edge + 1) * SEG)

    def want_text(self, pos: float | None) -> None:
        """Someone has chosen Swedish and the film has it, but it was begun before its tracks were known: go on from the
        piece after the last one made, now with the text. (Only while the player has pieces to go on with meanwhile.)"""
        if self.texts or self.no_text or not self.running() or pos is None or self.wrong or time.time() - self.text_from < 120:
            return
        pr, edge = _probe_cache.get(self.vid), self.edge()
        if not pr or edge < self.first or (edge + 1) * SEG - pos < 4 * SEG or not text_tracks(self.vid, pr):
            return
        self.text_from = time.time()

        def go() -> None:
            with self.lock:
                n = self.edge() + 1
                if self.running() and not self.texts and n > self.first and not self.path(n).exists():
                    log.info("%s: its Swedish text is wanted: read on with it from %d s", self.vid, n * SEG)
                    self.start(n)
        threading.Thread(target=go, daemon=True, name="vod-text").start()

    def halt(self) -> None:
        """Its encoder is stopped on purpose: the viewer left, went elsewhere in the film, or began something else."""
        self.halted = self.proc
        self.proc.kill()

    def edge(self) -> int:
        """The last piece the running ffmpeg has finished (or first - 1)."""
        n = self.first - 1
        while self.path(n + 1).exists():
            n += 1
        return n

    def start(self, n: int) -> None:
        shelf_yield()  # (made while idle: this needs the connection now)
        if self.running():
            self.halt()
            self.proc.wait(5)
        elif self.texts and self.proc is not None and self.proc.returncode and self.halted is not self.proc and self.edge() < self.first \
                and self.made_with == "libx264":  # (a graphics card that refuses is another matter)
            self.no_text = True  # (nothing came: perhaps because of its text. The film matters more)
        self.read_text()
        with self.flow_lock:
            self.turn += 1  # (half a piece of the one before isn't taken for this one's, and Windows may hold on to it for a moment yet)
            self.flows.clear()
        for f in self.dir.glob("s*.tmp"):
            try:
                f.unlink()
            except OSError:
                pass  # (the next time)
        src = _src(VID_RE.match(self.vid).group(1))
        upstream(self.vid)  # (a film or episode the list still has)
        pr = _probe_cache.get(self.vid)
        guessed = pr is None
        if guessed or "rate" not in pr:
            self.known.clear()
        if guessed:  # not read yet: start on the usual case (first sound track, at most 1080p) while it is read
            pr = {"audio": 0, "height": 0}
        at = n * SEG
        self.texts, self.made_with = [] if self.no_text else text_tracks(self.vid, pr), self.encoder
        cmd = _ffmpeg(self.vid, n, pr, self.encoder, self.dir, turn=self.turn, texts=self.texts)
        self.wrong = False
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.err = deque(maxlen=40)
        self.reader = threading.Thread(target=self._read, args=(self.proc, n, guessed, self.err), daemon=True)
        self.reader.start()
        self.namer = threading.Thread(target=self._name, args=(self.proc,), daemon=True)
        self.namer.start()
        self.stolen = False
        self.first = n
        self.started = time.time()
        self.src = src
        log.info("%s: making pieces from %d s (%s%s)", self.vid, at, self.encoder, ", guessing its tracks" if guessed else "")

    def _name(self, proc: subprocess.Popen) -> None:
        for raw in proc.stdout:
            f = self.dir / raw.decode("utf-8", "replace").strip()
            for _ in range(50):
                if not f.exists():
                    break  # (thrown away meanwhile)
                try:
                    if f.stat().st_size < 188:  # (ffmpeg that fails says its empty piece is ready all the same)
                        f.unlink()
                        break
                    f.replace(f.with_suffix("").with_suffix(""))
                    break
                except OSError:  # (a virus scanner has it open for a moment)
                    time.sleep(0.02)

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
                old_rate = "rate" not in _probe_cache.get(self.vid, {})
                if pr and old_rate:  # (not read before, or before the rate was looked at)
                    _keep(self.vid, pr)
                wrong = bool(pr) and (guessed or old_rate) and _bad_guess(pr, guessed)
                if wrong and self.proc is proc:
                    self.wrong = True
                self.known.set()
                if wrong:
                    _leaf.submit(self._recheck, n, proc, pr, guessed)
            if not line.startswith(("[hls @", "[segment @")):
                err.append(line)
        self.known.set()

    def _recheck(self, n: int, proc: subprocess.Popen, pr: dict, guessed: bool = True) -> None:
        """Started on a guess: start again if the film has another default sound track, is bigger than 1080p or
        claims more pictures a second than it has."""
        if not _bad_guess(pr, guessed):
            return
        with self.lock:
            if self.proc is not proc or not self.running():
                return
            log.info("%s: the guess was wrong (sound track %d, %dp%s): starting again", self.vid, pr["audio"], pr["height"],
                     f", {pr['rate']} pictures a second" if pr["rate"] else "")
            self.halt()
            self.proc.wait(5)
            self.redone += 1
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
_NOT_OPENED = re.compile(r"Error opening input|nothing was encoded|Server returned|HTTP error|Connection (?:refused|reset|timed out)|End of file|I/O error")


def stop_others(vid: str) -> None:
    """A new film is starting: stop making pieces of any other from the same list, so the list's server lets it
    in. A film from another list goes on: each list has a connection of its own, for a viewer of its own."""
    sid = iptv.list_of(vid)
    with _runs_lock:
        for other in list(_runs.values()):
            if other.vid != vid and other.running() and iptv.list_of(other.vid) == sid:
                other.stolen = True
                other.halt()


def _taken(vid: str) -> str | None:
    """The other list's copy of a film or episode, when another screen is playing something from its own list
    just now (a channel, another film) and the other list is free: two lists serve two viewers."""
    sid = iptv.list_of(vid)
    if not sid or not iptv.in_use(sid, but={vid}):
        return None
    other = twin(vid)
    return other if other and not iptv.in_use(iptv.list_of(other)) else None


MUX = 1.4  # ffmpeg's MPEG-TS clock runs this much ahead of the film's


def _sound(r: _Run, n: int) -> tuple[float, float] | None:
    """From when to when piece n has sound (the film's time), or None when it has none."""
    f = r.path(n)
    key = (n, f.stat().st_mtime_ns)
    if key in r.sounds:
        return r.sounds[key]
    data, pts = f.read_bytes(), []
    for i in range(0, len(data) - 187, 188):
        if data[i] != 0x47 or not data[i + 1] & 0x40 or not data[i + 3] & 0x10:
            continue  # (only where a new block of sound or picture begins)
        k = i + 4 + (data[i + 4] + 1 if data[i + 3] & 0x20 else 0)
        h = data[k:min(k + 14, i + 188)]
        if len(h) == 14 and h[:3] == b"\0\0\1" and 0xC0 <= h[3] <= 0xDF and h[7] & 0x80:
            pts.append(((h[9] >> 1 & 7) << 30 | h[10] << 22 | (h[11] >> 1) << 15 | h[12] << 7 | h[13] >> 1) / 90000 - MUX)
    # (On a slow computer the last sound before a missing stretch can be written into a piece long after it: not that piece's.)
    pts = [p for p in pts if n * SEG - 3 < p < (n + 1) * SEG + 3]
    r.sounds[key] = (pts[0], pts[-1]) if pts else None
    return r.sounds[key]


def gap(vid: str, t: float) -> dict:
    """The next stretch the film's file lacks, as far as it is made: {"from", "to"}, "to" None while it isn't known yet.
    ffmpeg fills such a stretch with the last picture standing still and no sound, and a player waited there for ever (one
    copy lacked ten minutes). It is found while it is still ahead, and the player jumps over it."""
    r = _runs.get(vid)
    n, start, heard = max(0, int(t // SEG) - 1), None, None
    try:
        while r and r.path(n).exists():
            s = _sound(r, n)
            if s and start is not None:
                return {"from": start, "to": round(s[0] + 0.05, 2)}
            if s:
                heard = s[1]
            elif start is None and heard is not None:  # (never heard anything: a film without sound)
                start = round(heard, 2)
            n += 1
    except OSError:
        pass  # (being cleared away)
    if start is None:
        return {}
    if not r.running() and not r.stolen and t > start - 60:
        with r.lock:
            if not r.running() and not r.path(n).exists():
                r.start(n)
    return {"from": start, "to": None}


def _silent(r: _Run, n: int) -> Path:
    """A piece within a gap, given silence: without a sound track it can't be made MP4, and stops the player."""
    f, out = r.path(n), r.dir / f"q{n:05d}.ts"
    if not out.exists():
        with r.quiet:
            if not out.exists():
                near = next((r.path(k) for k in range(n - 1, -1, -1) if r.path(k).exists() and _sound(r, k)), None)
                if near is None:
                    return f
                rate = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate", "-of", "csv=p=0", str(near)],
                                      capture_output=True, text=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.split()
                tmp = out.with_suffix(".tmp")
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-copyts", "-i", str(f), "-itsoffset", f"{n * SEG + MUX:.3f}", "-t", f"{SEG:g}",
                                "-f", "lavfi", "-i", f"anullsrc=r={(rate or ['48000'])[0].strip(',')}:cl=stereo", "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                                "-c:a", "aac", "-ac", "2", "-b:a", "160k", "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts", str(tmp)],
                               check=True, capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                tmp.replace(out)
    return out


def warm(vid: str, at: float, mp4: int = 0) -> None:
    """Start making pieces from `at` seconds before the player asks for them (it is still reading the playlist).
    mp4=2: a TV will ask, and the first piece is made MP4 for it too (made when asked for, that was 0.15 s)."""
    n = max(0, int(at // SEG))
    try:
        piece(vid, n, wait=False)
        if mp4 == 2 and iptv.mp4_wanted(vid):
            _parts_ahead(vid, n)
    except Exception as e:
        log.info("%s: couldn't start early: %s", vid, e)


def _parts_ahead(vid: str, n: int) -> None:
    r, until = _runs.get(vid), time.time() + 20
    while r and time.time() < until and _runs.get(vid) is r:
        f = r.path(n) if r.path(n).exists() else r.flow(n)
        if f is None:
            if not r.running():
                return
            time.sleep(0.02)
            continue
        if not isinstance(f, Path) and n and r.path(n - 1).exists():
            return  # (whether it has sound is looked at when it is asked for: _with_sound)
        f = _with_sound(vid, n, f)
        e = iptv._parts_of(_parts_key(r, vid, n), vid, f.read_bytes if isinstance(f, Path) else iptv._not_again, None if isinstance(f, Path) else f)
        e["t"] += 120  # (a film's page is read for longer than a channel is rested on)
        return


def _parts_key(r: "_Run | None", vid: str, n: int) -> str:
    return f"{r.dir if r else vid}|{n}|{r.redone if r else 0}"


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


def piece(vid: str, n: int, wait: bool = True, soon: bool = False) -> "Path | iptv._Flow | None":
    """Piece n of a film, made if need be. wait=False: only begin making it (read ahead), and not at all
    while anything else is being watched, so that keeps the provider's one connection.
    soon: as soon as the first of it is made, as a flow of what is still being written."""
    if wait:
        iptv.using(vid)  # (409 when another screen has its list's turn)
        if _other_version(vid):  # refused a moment ago, and there is another copy: the player opens that one
            raise HTTPException(502, "Its list won't give this copy.")
    if _struck_out(vid):
        raise HTTPException(410, "Its list won't give the file.")  # (the player says so, and stops asking)
    if _is_full(vid):
        r = _runs.get(vid)
        if not (r and (r.running() or r.path(n).exists())):
            raise HTTPException(429, "Its list is in use elsewhere.")
    with _runs_lock:
        r = _runs.get(vid)
        if not wait and (iptv.busy(but=vid) or iptv.lost(vid) or (r and time.time() - r.asked < 15)):
            return None  # (a read ahead never moves the encoder of a film that is being watched, here or elsewhere)
        if not r:
            r = _runs[vid] = _Run(vid)
        for other in list(_runs.values()):  # one film at a time from each list: its connection is one
            if other is not r and other.running() and iptv.list_of(other.vid) == iptv.list_of(vid):
                other.stolen = True
                other.halt()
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
    deadline, full = time.time() + 45, 0
    while time.time() < deadline:
        if f.exists():
            return f
        if soon:
            flow = r.flow(n)
            if flow is not None:
                return flow
        if _is_stub(vid, listed=time.time() > deadline - 35):  # (the player asks once more, and is given another copy or told)
            with r.lock:
                if r.running():
                    r.halt()
            raise HTTPException(502, "Its file is broken at the list.")
        if not r.running() and not f.exists():
            if r.namer:
                r.namer.join(1)  # (the last piece may be about to get its name)
            with r.lock:
                if r.running() or f.exists():
                    continue
                if r.stolen:  # another film took the connection: that's no fault of the encoder
                    raise HTTPException(503, "Another film is playing.")
                err = r.failed()
                if _NOT_OPENED.search(err) and _TAKEN_AWAY.search(err):
                    # (What this home played a moment ago can still be counted: three tries, in some five seconds.)
                    full += 1
                    if full > 2 or _is_full(vid):
                        _full[vid] = time.time()
                        iptv.note_full(iptv.list_of(vid))
                        log.warning("%s: its list is in use somewhere else", vid)
                        raise HTTPException(429, "Its list is in use elsewhere.")
                    time.sleep(2)
                    if r.stolen:
                        raise HTTPException(503, "Another film is playing.")
                    r.start(n)
                    continue
                if _NOT_OPENED.search(err) and _WONT.search(err):
                    _strike(vid, err)
                    _refused[vid] = time.time()  # (the next ask for it gets another copy: api_play)
                    if _other_version(vid):  # (at once: tried again, the same copy kept the player waiting 30 s)
                        log.warning("%s: its list won't give it (%s); another copy is played", vid, " / ".join(err.splitlines()[-2:])[-200:])
                        raise HTTPException(502, "Its list won't give this copy.")
                if _NOT_OPENED.search(err) and time.time() - r.reopened > 30:
                    r.reopened = time.time()  # the list didn't let the read in: that's no fault of the encoder either
                    log.warning("%s: could not be opened (%s); once more", vid, " / ".join(err.splitlines()[-3:])[-260:])
                    time.sleep(0.25)
                    r.start(n)
                    continue
                if r.encoder == "h264_nvenc" and time.time() - r.started < 20 and not _NOT_OPENED.search(err):  # (not opened: no fault of the encoder)
                    log.warning("%s: NVENC failed (%s); trying the CPU", vid, " / ".join(err.splitlines()[-3:])[-260:])
                    r.encoder = "libx264"
                    r.start(n)
                    continue
                raise HTTPException(502, "The film stopped: " + err)
        time.sleep(0.02)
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


def _shelve(r: _Run) -> None:
    """A film is left: the pieces made around there are kept as if made ahead, so going on with it plays at once, also
    before the PC has been idle long enough to make them, and after the run's own folder is gone. (Opened anew in the
    middle, a film took 3-4 s: its list sends it from the key picture before, up to 10 s of film that isn't shown.)"""
    r.read_text()
    if r.vid in _texts:
        _texts[r.vid].keep()
    if r.at is None:
        return
    a = b = next((k for k in range(r.at, max(-1, r.at - 8), -1) if r.path(k).exists()), None)
    if a is None:
        return
    while a > 0 and r.at - a < 8 and r.path(a - 1).exists():  # (the player asks up to 40 s ahead of the picture)
        a -= 1
    while b - r.at < SHELF_N and r.path(b + 1).exists():
        b += 1
    if b - a < 2:
        return
    d, tmp = SHELF_DIR / r.vid, SHELF_DIR / f"{r.vid}.left.part"
    try:
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        for k in range(a, b + 1):
            try:
                os.link(r.path(k), tmp / r.path(k).name)
            except OSError:
                shutil.copyfile(r.path(k), tmp / r.path(k).name)
        (tmp / "ready.json").write_text(json.dumps({"n": a, "count": b - a + 1}), encoding="utf-8")
        shutil.rmtree(d, ignore_errors=True)
        os.replace(tmp, d)
        _shelf_trim({v for v, _ in _wishes})
    except OSError as e:
        log.info("%s: its last pieces weren't kept: %s", r.vid, type(e).__name__)
        shutil.rmtree(tmp, ignore_errors=True)


def film_yield(what: str = "") -> None:
    """A channel is wanted from a list whose connection a film still holds, though no player has asked for that
    film for a while (paused, or left open on another tab): the film stops reading, or the list's server would
    go on cutting off one for the other. The film starts again where it is when its player asks.
    A film the very device that now opens the channel had on stops at once: it was left (while it was still starting, it
    began after the word that it was left)."""
    if what not in iptv.channels:
        return
    sid, now, me = iptv.channels[what]["source"], time.time(), iptv.lock.who.get()
    with _runs_lock:
        for r in list(_runs.values()):
            if r.running() and iptv.list_of(r.vid) == sid and (
                    now - iptv._using.get(r.vid, 0) > 15 or (me and iptv._users.get(r.vid) == me and not iptv.watched_by_others(r.vid))):
                r.halt()
                log.info("%s: stopped reading, a channel of its list is wanted", r.vid)


def shelf_yield(_what: str = "") -> None:
    """Something needs the connection: stop making pieces ahead at once."""
    with _shelf_lock:
        p = _shelf["proc"]
        if p is not None and p.poll() is None:
            p.kill()


_wish_by: dict[str, tuple[float, list]] = {}  # device -> (when it last said, its wishes)


def wish(items: list[dict]) -> None:
    """The app's "Fortsätt titta" (most recent first): {id, at (where Spela starts), done}."""
    out, seen = [], set()
    for it in items[:8]:
        vid = str(it.get("id") or "")
        m = VID_RE.match(vid)
        if not m or vid in seen or _x18(vid):
            continue
        seen.add(vid)
        if it.get("done"):
            if m.group(3):  # an episode watched to the end: the next one, from the start
                out.append([vid, -1])
            continue
        out.append([vid, int(max(0.0, float(it.get("at") or 0)) // SEG)])
    # Each device has a list of its own (one that keeps its watching to itself, a new one with nothing watched):
    # the newest word of each, taken in turn. Before, the last device to show its start page replaced the others'.
    now = time.time()
    _wish_by[lock.who.get()] = (now, out)
    for d in [d for d, (t, _) in _wish_by.items() if now - t > 3 * 86400]:
        del _wish_by[d]
    lists, out, seen = [w for _, w in sorted(_wish_by.values(), key=lambda x: -x[0])], [], set()
    for i in range(8):
        for w in lists:
            if i < len(w) and w[i][0] not in seen:
                seen.add(w[i][0])
                out.append(w[i])
    out = out[:8]
    _wishes[:] = out
    disk.keep(SHELF_FILE, out)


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
    # One place in each film: where someone stopped goes before "the next one, from the start". Both asked for, they
    # share a folder and each threw the other's pieces away: made anew every 35 s, all day, on the list's connection.
    want, seen = [], {vid for vid, n in _wishes if n >= 0}
    for vid, n in list(_wishes):
        if n < 0:
            try:
                vid, n = _next_episode(vid), 0
            except HTTPException:
                continue
            if not vid or vid in seen:
                continue
            seen.add(vid)
        want.append((vid, n))
    if config.LIGHT:  # (made on the graphics card only)
        return
    now = time.time()
    for k in [k for k, t in _shelf_failed.items() if now - t > 3600]:
        del _shelf_failed[k]
    for vid, n in want:
        got = _shelf_has(vid)
        # (made from there, or kept from where it was left with a good stretch after it)
        if (got and (got[0] == n or got[0] < n <= got[0] + got[1] - 3)) or (vid, n) in _shelf_failed:
            continue
        if not _idle() or not _nobody_on_account(vid):
            return
        try:
            if _make_ahead(vid, n) is False:
                _shelf_failed[(vid, n)] = time.time()
        except Exception as e:  # (its own failure: the wishes after it are still made)
            _shelf_failed[(vid, n)] = time.time()
            log.info("%s: its first pieces couldn't be made ahead (%s)", vid, str(e)[:120])
    _shelf_trim({v for v, _ in want})


# A wish that can't be made (too near the film's end, gone from the list, no NVENC): not tried again for an hour.
# Before, it was tried every 20 s all night, each try a question to the account and an opening of the film there.
_shelf_failed: dict[tuple[str, int], float] = {}


def _make_ahead(vid: str, n: int) -> bool | None:
    """False: it couldn't be made, and not because it gave way to something."""
    if vid not in _probe_cache:
        _probe(vid, again=True)  # (its index is kept too)
    pr = _probe_cache.get(vid)
    d, tmp = SHELF_DIR / vid, SHELF_DIR / f"{vid}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    t = time.time()
    gave_way = False
    with _shelf_lock:
        if not _idle():
            return None
        texts = text_tracks(vid, pr)
        p = _shelf["proc"] = subprocess.Popen(_ffmpeg(vid, n, pr, "h264_nvenc", tmp, "x.m3u8", SHELF_N * SEG, texts=texts),
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        while p.poll() is None:
            if time.time() - t > 120 or iptv.idle_for() < 5 or any(r.running() for r in list(_runs.values())):
                gave_way = gave_way or time.time() - t <= 120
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
        log.info("%s: making its first pieces ahead stopped (%s)", vid, "it gave way" if gave_way else "it couldn't be made; not tried again for an hour")
        return None if gave_way else False
    if texts:
        _text(vid).take([tmp / f"text{i}.0.vtt" for i in texts], n * SEG, (n + count) * SEG)
        _text(vid).keep()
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
    _wishes[:] = [w for w in disk.read(SHELF_FILE, list) or [] if isinstance(w, list) and len(w) == 2 and isinstance(w[0], str) and isinstance(w[1], int)]
    for x in SHELF_DIR.glob("*.part"):  # left by a server that was stopped meanwhile
        shutil.rmtree(x, ignore_errors=True)
    iptv.reading.append(lambda sid: any(r.running() and iptv.list_of(r.vid) == sid for r in list(_runs.values())))
    iptv.claims.append(shelf_yield)
    iptv.claims.append(film_yield)
    iptv.taken_hooks.append(stop_others)  # a screen took the list over: no film of it goes on being read
    threading.Thread(target=_shelf_loop, daemon=True, name="vod-ahead").start()


def _upkeep() -> None:
    while True:
        time.sleep(30)
        try:
            _stop_unwatched()
        except Exception:  # (and on with it: films nobody watches must not be made for ever)
            log.exception("films nobody watches")


def _stop_unwatched() -> None:
    with _runs_lock:
        for vid, r in list(_runs.items()):
            idle = time.time() - r.seen
            if r.running() and idle > 60:  # the player stopped asking: stop making pieces
                r.halt()
                _pool.submit(_shelve, r)  # (left without a word: the TV turned off)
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
                r.halt()
            shutil.rmtree(r.dir, ignore_errors=True)
        _runs.clear()


# ---------------------------------------------------------------- API

# ---------------------------------------------------------------- posters for titles the list has none for

POSTERS_FILE = config.DATA_DIR / "iptv" / "posters.json"
_posters: dict[str, list] = {}   # film / series id -> [when looked up, poster address or ""]
_posters_lock = threading.Lock()
_posters_dirty = 0


_posters_read: list = []  # (set once the posters kept on disk have been read)


def _posters_load() -> None:
    _posters.update(loose.rows(disk.read(POSTERS_FILE), float, str))
    _posters_read.append(True)


def _posters_save() -> None:
    if not _posters_read:
        return  # (a stop in the middle of a start: what is on disk was never read, and isn't written over)
    disk.keep(POSTERS_FILE, dict(_posters))


def find_poster(key: str) -> str:
    """A poster from TMDB for a film or series: by its TMDB id when the list gives one, else by title and year.
    Found and not-found are both kept (not-found is asked again after a week)."""
    global _posters_dirty
    hit = _posters.get(key)
    if hit and (hit[1] or (len(hit) > 2 and time.time() - hit[0] < 7 * 86400)):  # [when, "", 2]: the wider search found nothing
        return hit[1]
    with _lock:
        v = movies.get(key) or series.get(key)
    if not v or not tmdb.enabled or v.get("x18"):  # (titles for adults aren't asked about anywhere)
        return ""
    kind = "movie" if key in movies else "tv"
    url = ""
    try:
        if str(v.get("t") or "").isdecimal():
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
        return int(d) if d.isdecimal() else None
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
        _find_ids(keys)
        fill_ages()
    except Exception:
        log.exception("posters: background fill failed")


def _find_ids(keys: list[str]) -> None:
    """In the background, unhurried: the TMDB id of every title in these categories that its list gives none
    for, and what TMDB knows of it (its genres settle whether a "Kids" film is one)."""
    from . import genres  # noqa
    n = asked = 0
    for ck in keys:
        kind, name = ck.split(":", 1)
        with _lock:
            todo = [dict(v) for v in (movies if kind == "m" else series).values() if v["c"] == name and not v.get("x18") and not tmdb_id(kind, v)]
        for v in todo:
            hit = _found.get(_found_key(kind, v["n"], v.get("y")))
            if hit and time.time() - hit[0] < 30 * 86400:
                continue
            if _stop.wait(0.5):
                break
            tid = find_id(kind, v["n"], v.get("y"), v["c"], save=False)
            asked += 1
            if tid:
                n += 1
                genres.ensure("movie" if kind == "m" else "tv", int(tid))
            if asked % 50 == 0:
                _found_save()
    if asked:
        _found_save()
        _copies_make()  # (a title found by its name can now be the same as another list's)
        log.info("found ids: %d of %d titles without one found on TMDB by title", n, asked)


_stop = threading.Event()


def fill_posters_later() -> None:
    threading.Thread(target=_fill_posters, name="iptv-posters", daemon=True).start()


router = APIRouter(dependencies=[Depends(_guard)])


router.add_api_route("/iptv/raw/{vid}", vod_raw, methods=["GET"])


@router.get("/api/iptv/vod/rows")
def _rows(request: Request, per: int = 30):
    iptv.look()
    return quick.answer(request, ("rows", per, lock.is_open(), iptv.all_away()), _ver(), lambda: api_rows(per), keep=6 * 3600)


def playable(key: str) -> bool:
    """Whether a film or series can be played now: from its own list, or from another that has it."""
    return not iptv.away(iptv.list_of(key)) or bool(twin(key))


def api_rows(per: int = 30):
    """The chosen categories as start-page rows, newest first: only what can be played now."""
    out = []
    for k in chosen_cats(shown=True):
        c = cats.get(k)
        if not c:
            continue
        items = _items(k)
        if items:
            now = list(itertools.islice((x for x in items if playable(x["id"])), per))
            if not now:
                continue
            out.append({"key": k, "title": c["label"], "style": "portrait", "items": now, "count": len(items), "badge": "IPTV"})
    return out


@router.get("/api/iptv/vod/ao")
def _ao(request: Request):
    return quick.answer(request, ("ao", lock.is_open()), _ver(), api_ao, keep=6 * 3600)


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
def _cat(request: Request, key: str):
    return quick.answer(request, ("cat", key, lock.is_open()), _ver(), lambda: api_cat(key), keep=6 * 3600)


def api_cat(key: str):
    c = cats.get(key)
    if not c or lock.hidden(c["x18"]):
        raise HTTPException(404, "No such category.")
    return {"key": key, "title": c["label"], "items": _items(key)}


_looking: set = set()
_look_queue: deque = deque(maxlen=60)
_look_wake = threading.Event()


def _look_up_later(todo: list) -> None:
    """Films and series a search showed that no copy has an id for: looked up behind it, one a second, the way
    opening each one's page does (the list's own facts for a film, else TMDB by title; both kept), so the next
    search shows each film once with its versions. Each is looked up once while the server runs."""
    added = False
    for kind, k, v in todo:
        if k not in _looking:
            _looking.add(k)
            _look_queue.append((kind, k, v))
            added = True
    if added:
        if not _look_wake.is_set() and not any(t.name == "find-ids" for t in threading.enumerate()):
            threading.Thread(target=_look_up_loop, daemon=True, name="find-ids").start()
        _look_wake.set()


def _look_up_loop() -> None:
    while not _stop.is_set():
        try:
            kind, k, v = _look_queue.popleft()
        except IndexError:
            _look_wake.clear()
            if not _look_wake.wait(300):
                return
            continue
        try:
            if kind == "m" and not iptv.down(v["src"]):
                film_info(k)  # (asks its list and TMDB; the id it finds is kept: remember_id)
            elif tmdb.enabled:
                remember_id(kind, v, find_id(kind, v["n"], v.get("y"), v["c"]), k)
        except Exception as e:
            log.info("look up %s: %s", k, e)
        if _stop.wait(1.0):
            return


@router.get("/api/iptv/vod/search")
def api_search(q: str, limit: int = 60):
    words = quick.fold(q).split()  # ("jonssonligan" finds "Jönssonligan": a TV's keyboard has no ö)
    if not words:
        return []
    chosen = {k.split(":", 1)[1] for k in chosen_cats(shown=True)}
    closed, aged = not lock.is_open(), lock.age_limit()
    index, rows = _name_index()

    def cards(ids) -> list[dict]:
        out, seen, unknown = [], set(), []
        for i in ids:
            kind, k, v = rows[i]
            if closed and (v.get("x18") or (aged and lock.too_old(age_of(kind, v)))):
                continue
            key = (kind, _core(v["n"]), str(v["y"] or ""))  # the same title can be in several categories
            if key in seen:
                continue
            seen.add(key)
            k = best_copy(k)  # the nearest copy: Swedish, Nordic, as it was made (a list answering, not refused)
            v = (movies if kind == "m" else series)[k]
            c = (_card_movie if kind == "m" else _card_series)(k, v)  # (a card only for what is shown)
            if c["k"] in seen:  # the same film or series under another name ("… (SUB)", "… - Un Ragazzo"): its page has them all
                continue
            seen.add(c["k"])
            if c["k"].startswith("iptv:"):
                unknown.append((kind, k, v))
            out.append(c)
            if len(out) >= limit:
                break
        if len(q.strip()) >= 3:  # (not for every letter typed)
            _look_up_later(unknown[:8])
        return out

    first = _chosen_first(index, frozenset(chosen))
    if first:  # the chosen categories first, then the newest: it stops when it has enough
        for most in (limit * 8, limit * 64):
            ids = first[1].find(words, most=most)
            out = cards([first[2][i] for i in ids])
            if len(out) >= limit or len(ids) < most:
                return out
    ids = index.find(words, most=20000)  # (the lines are newest first)
    return cards(sorted(ids, key=lambda i: rows[i][2]["c"] not in chosen))


def _at_once(key: str) -> dict:
    """A film's or series' page from what is here already (name, year, poster, category): no list or TMDB is
    asked, so it is there in a few ms, and the page shows it while the rest is fetched (0.5 s the first time).
    The whole answer when that is here already."""
    film = key in movies
    v = movies.get(key) if film else series.get(key)
    if not v:
        raise HTTPException(404, "No such title.")
    hit = _info.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    cat = shown_cat("m" if film else "s", v)
    out = {"id": key, "title": shown(v["n"]), "year": v.get("y") or None, "poster": img(v.get("i"), "w500") or img((_posters.get(key) or [0, ""])[1], "w500"),
           "rating": _rating(v.get("r") or 0), "category": cat, "category_label": label(cat, "m" if film else "s"), "twin": twin(key) or "", "brief": True}
    if not film:
        out["seasons"] = []
    return out


@router.get("/api/iptv/film/{vid}")
def api_film(vid: str, brief: int = 0):
    """brief: what is known without asking anyone (see _at_once)."""
    if not VID_RE.match(vid) or "-m" not in vid:
        raise HTTPException(404)
    if brief:
        return _mine(_at_once(_instead(vid) or vid))
    out = _mine(film_info(_instead(vid) or vid))  # (its "id" says which copy it is)
    vs = versions(out["id"])
    return out | {"versions": vs} if len(vs) > 1 else out


@router.get("/api/iptv/serie/{serid}")
def api_series(serid: str, brief: int = 0):
    if not SER_RE.match(serid):
        raise HTTPException(404)
    first = _instead(serid) or serid
    if brief:
        return _mine(_at_once(first))
    try:
        out = _mine(series_info(first))  # (its "id" says which copy it is)
        vs = versions(out["id"])
        return out | {"versions": vs} if len(vs) > 1 else out
    except httpx.HTTPError as e:
        other = twin(serid)
        if other and other != first:
            try:
                return _mine(series_info(other))
            except httpx.HTTPError:
                pass
        raise HTTPException(502, "The list didn't answer.") from e


@router.get("/api/iptv/vod/featured")
def api_featured():
    iptv.look()
    return [f for f in featured() if playable(f["id"])]


@router.get("/api/iptv/vod/{vid}")
def api_play(vid: str, at: float = -1, force: int = 0):
    """What the player needs to start a film or episode. at >= 0 (where it starts, in seconds): the pieces from
    there are begun at once, so the first is nearly ready when the player asks for it."""
    other = _instead(vid) or _taken(vid) or _other_version(vid)
    if other:
        return {"instead": other}  # its list isn't answering, is taken, or won't give this copy: the player opens another
    if _is_stub(vid):
        raise HTTPException(502, "filen är trasig på listans server")
    if _struck_out(vid):
        raise HTTPException(502, "listans server lämnar inte ut filen")
    sid = iptv.list_of(vid)
    if force:
        _full.pop(vid, None)
        iptv._full.pop(sid, None)
    elif _is_full(vid) or iptv.full(sid):  # its list is in use in another home: the other list's copy, or said as it is
        free = lambda v: v and iptv.list_of(v) != sid and not iptv.in_use(iptv.list_of(v)) and not _is_full(v) and not iptv.away(iptv.list_of(v))
        other = next((x["id"] for x in versions(vid, every=True) if free(x["id"]) and not x["down"] and not x["refused"]), None) or twin(vid)
        return {"instead": other} if free(other) else {"full": True}
    if not force and iptv.in_use(sid, but={vid}):  # only this list has it: playing it here ends what plays there
        return {"busy": iptv.name_of(iptv.used_by(sid, but={vid})) or "något annat"}
    iptv.take(vid)  # this device's turn on the list from now (and stop_others, through its hook)
    stop_others(vid)
    if at >= 0:
        _starting[vid] = time.time()
        # pieces from there begin while the details are gathered (a thread of its own: the pool may be busy with pages)
        threading.Thread(target=warm, args=(vid, at), daemon=True, name="vod-warm").start()
    return play_info(vid, soon=True, length=False)


@router.get("/api/iptv/vod/{vid}/gap")
def vod_gap(vid: str, t: float = 0):
    return gap(vid, t)


_holes: dict[str, tuple[int, list]] = {}  # film -> (its size, its holes)


def holes_of(vid: str) -> list | None:
    """The stretches a film's file lacks, from its kept index; None until that has been read (its page has it read)."""
    meta = _idx_meta(vid)
    if not meta.get("parts"):
        return None
    had = _holes.get(vid)
    if had and had[0] == meta["size"]:
        return had[1]
    try:
        head, tail = (next((_idx_part(vid, a).read_bytes() for a, _ in meta["parts"] if (a == 0) == first), b"") for first in (True, False))
    except OSError:
        return None  # (just cleared away)
    if not head or not (tail or len(head) >= HEAD_MAX):
        return None  # (still being read)
    _holes[vid] = (meta["size"], film_holes.of(head, tail))
    return _holes[vid][1]


@router.get("/api/iptv/vod/{vid}/holes")
def api_holes(vid: str):
    if not is_vod(vid):
        raise HTTPException(404)
    h = holes_of(vid)
    return {"known": h is not None, "count": len(h or []), "missing": round(sum(b - a for a, b in h or [])),
            "duration": round((_probe_cache.get(vid) or {}).get("duration") or 0)}


@router.post("/api/iptv/vod/{vid}/stop")
def api_stop(vid: str):
    """The player closed: stop making pieces now, so the next film or channel has the list's connection
    (otherwise it is held for up to a minute and a half). The pieces made are kept."""
    iptv.released(vid)
    if iptv.watched_by_others(vid):
        return {"ok": True}  # (another screen is watching the same film: it goes on being made)
    with _runs_lock:
        r = _runs.get(vid)
        if r and r.running():
            r.stolen = True
            r.halt()
    if r:
        _pool.submit(_shelve, r)
    return {"ok": True}


@router.post("/api/iptv/warm/{vid}")
def api_warm(vid: str, at: float = -1, mp4: int = 0):
    """The page of a film or series is open: read the film (or the episode to go on with) ahead, and with
    at >= 0 begin its first pieces from there, so Spela starts at once. Unasked-for pieces stop within a
    minute or so (_upkeep)."""
    if not is_vod(vid):
        raise HTTPException(404)

    def go():
        if at >= 0:
            warm(vid, at, mp4)  # it starts on a guess, and ffmpeg reports the tracks (not while anything else plays)
        else:
            warm_up_later(vid)
    _pool.submit(go)
    # go: nothing stands in the way of playing it (as api_play finds), so the player begins at once when it is pressed
    return {"ok": True, "go": at >= 0 and not (_instead(vid) or _taken(vid) or _other_version(vid) or iptv.in_use(iptv.list_of(vid), but={vid}))}


@router.post("/api/iptv/ready")
def api_ready(items: list[dict]):
    """The app's "Fortsätt titta" ({id, at, done}, most recent first): their first pieces are made while idle."""
    wish(items)
    return {"ok": True}


@router.get("/iptv/v/{vid}/index.m3u8")
def vod_playlist(vid: str, mp4: int = 0, at: float = 0, soon: int = 0):
    """mp4=2: the first pieces from `at` (where the player starts, in seconds) in parts, as a channel's are ("MP4 pieces
    in parts", iptv.py), and the others whole: a film in parts from end to end is a list of 6 000 for a TV to read.
    soon: each piece is sent while it is being made (for a player that shows what it has of one)."""
    d = play_info(vid, soon=True)["duration"]
    if not d:
        raise HTTPException(502, "The film's length is unknown.")
    n = math.ceil(d / SEG)
    lines = ["#EXTM3U", "#EXT-X-VERSION:6", f"#EXT-X-TARGETDURATION:{math.ceil(SEG)}", "#EXT-X-PLAYLIST-TYPE:VOD",
             "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-INDEPENDENT-SEGMENTS"]
    q = ""
    if mp4 and iptv.mp4_wanted(vid):  # for a TV that unpacks MPEG-TS too slowly (iptv.py, "MP4 pieces")
        q = "?mp4=1"
        lines.append('#EXT-X-MAP:URI="init.mp4"')
    elif soon:
        q = "?soon=1"
    if q == "?mp4=1" and mp4 == 2:
        first, cut = max(0, min(n - 1, int(at // SEG))), [0.0, 0.25, 0.5, 1.0, 2.0, 4.0]
        lines[-1] = f'#EXT-X-MAP:URI="init.mp4?n={first}"'
        for k in range(n):
            long = min(SEG, d - k * SEG)
            ends = [c for c in cut if c < long - 0.3] if first <= k < first + 3 else [0.0]
            for j, a in enumerate(ends):
                b = ends[j + 1] if j + 1 < len(ends) else 0
                lines += [f"#EXTINF:{(b or long) - a:.3f},", f"{k}.ts?mp4=2&a={a:g}&b={b:g}"]
        n = 0
    for k in range(n):
        lines += [f"#EXTINF:{min(SEG, d - k * SEG):.3f},", f"{k}.ts{q}"]
    lines.append("#EXT-X-ENDLIST")
    return PlainTextResponse("\n".join(lines) + "\n", media_type="application/vnd.apple.mpegurl",
                             headers={"Cache-Control": "no-store"})


@router.get("/iptv/v/{vid}/audio.m3u8")
def vod_audio_playlist(vid: str):
    """For the English transcriber: the same pieces, read without moving the encoder (the account has one
    connection, so it can't read the film from the list beside the player)."""
    text = vod_playlist(vid, 0).body.decode()
    r = _runs.get(vid)
    k = r.stretch() if r else 0
    if k:  # from the stretch the player is in: ffmpeg would try each piece before it, ~6 s for a film's middle
        head, _, body = text.partition("#EXT-X-INDEPENDENT-SEGMENTS\n")
        items = body.split("\n")
        head = head.replace("#EXT-X-MEDIA-SEQUENCE:0", f"#EXT-X-MEDIA-SEQUENCE:{k}")
        text = head + "#EXT-X-INDEPENDENT-SEGMENTS\n" + "\n".join(items[2 * k:])
    return PlainTextResponse(re.sub(r"^(\d+)\.ts$", r"\1.ts?follow=1", text, flags=re.M), media_type="application/vnd.apple.mpegurl",
                             headers={"Cache-Control": "no-store"})


def _piece_key(f: Path) -> str:
    return f"{f}|{f.stat().st_mtime_ns}"  # (a piece is made again when another sound track is chosen)


def _heard(flow: "iptv._Flow") -> bool:
    """Whether a piece being made has sound: known from its first moments (or, without any, when it is whole)."""
    rest = b""
    try:
        for b in flow.read():
            b = rest + b
            for i in range(0, len(b) - 187, 188):
                if b[i] == 0x47 and b[i + 1] & 0x40 and b[i + 3] & 0x10:
                    k = i + 4 + (b[i + 4] + 1 if b[i + 3] & 0x20 else 0)
                    if b[k:k + 3] == b"\0\0\1" and 0xC0 <= b[k + 3] <= 0xDF:
                        return True
            rest = b[len(b) // 188 * 188:]
    except (RuntimeError, TimeoutError):
        return True  # (it broke off: whoever reads it is told)
    return False


def _with_sound(vid: str, n: int, f: "Path | iptv._Flow") -> "Path | iptv._Flow":
    """Piece n as it can be played: one within a stretch the film lacks is given silence, once it is whole."""
    r = _runs.get(vid)
    if not r:
        return f
    if not isinstance(f, Path):
        if n == 0 or not r.path(n - 1).exists() or _heard(f):
            return f
        f = piece(vid, n)
    if f == r.path(n):
        try:
            if _sound(r, n) is None:
                return _silent(r, n)
        except (OSError, subprocess.SubprocessError) as e:
            log.info("%s: piece %d stays without sound (%s)", vid, n, type(e).__name__)
    return f


def _in_parts(vid: str, n: int) -> dict:
    """Piece n being made MP4 in parts, from the first of it ffmpeg writes."""
    if n < 0:
        raise HTTPException(404)
    f = _with_sound(vid, n, piece(vid, n, soon=True))
    r = _runs.get(vid)
    key = _parts_key(r, vid, n)
    if isinstance(f, Path):
        return iptv._parts_of(key, vid, f.read_bytes)
    return iptv._parts_of(key, vid, lambda: piece(vid, n).read_bytes(), f)


@router.get("/iptv/v/{vid}/init.mp4")
def vod_init(vid: str, n: int | None = None):
    """The header the film's MP4 pieces share: that of a piece already made, else of the one being made first
    (asking for any other would move the encoder away from where the player starts)."""
    if not is_vod(vid):
        raise HTTPException(404)
    if n is not None:  # in parts: the header of the piece the player starts with, once its first moment is made
        try:
            return Response(iptv.parts_init(vid, "v", _in_parts(vid, n)), media_type="video/mp4", headers={"Cache-Control": "no-store"})
        except HTTPException:
            raise
        except Exception as e:
            raise iptv._mp4_failed(vid, e)
    r = _runs.get(vid)
    made = sorted(r.dir.glob("s*.ts")) if r else []
    f = made[0] if made else piece(vid, r.first if r else 0)
    iptv._mp4_state(vid, "v")["seed"] = (_piece_key(f), f.read_bytes)
    try:
        return Response(iptv.mp4_init(vid, "v"), media_type="video/mp4", headers={"Cache-Control": "no-store"})
    except HTTPException:
        raise
    except Exception as e:
        raise iptv._mp4_failed(vid, e)


@router.get("/iptv/v/{vid}/{n}.ts")
def vod_piece(vid: str, n: int, follow: int = 0, mp4: int = 0, a: float = 0, b: float = 0, soon: int = 0):
    if not is_vod(vid) or n < 0:
        raise HTTPException(404)
    if mp4 == 2:
        try:
            body = iptv.parts_piece(vid, "v", _in_parts(vid, n), a, b)
        except HTTPException:
            raise
        except Exception as e:
            raise iptv._mp4_failed(vid, e)
        return StreamingResponse(body, media_type="video/mp4", headers={"Cache-Control": "no-store"})
    if soon and not follow:
        f = _with_sound(vid, n, piece(vid, n, soon=True))
        if not isinstance(f, Path):
            return StreamingResponse(f.read(), media_type="video/mp2t", headers={"Cache-Control": "no-store"})
        return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "no-store"})
    f = follow_piece(vid, n) if follow else _with_sound(vid, n, piece(vid, n))
    if mp4:
        try:
            return Response(iptv.mp4_piece(vid, "v", _piece_key(f), f.read_bytes), media_type="video/mp4",
                            headers={"Cache-Control": "no-store"})
        except Exception as e:
            raise iptv._mp4_failed(vid, e)
    return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "no-store"})


_featured: list = [0.0, []]


def featured(n: int = 4) -> list[dict]:
    """A few of the newest titles in the chosen rows that have a wide picture and a trailer, for the start
    page's big banner. Worked out at most every six hours (TMDB answers are kept a day anyway)."""
    if not _featured[0]:
        return lock.as_locked(_featured_make, n)  # (kept for every device: nothing a locked one may not see)
    if time.time() - _featured[0] >= 6 * 3600 and not _featured_making[0]:
        _featured_making[0] = True  # the one there is, once more, while a new one is put together behind it

        def again() -> None:
            try:
                lock.as_locked(_featured_make, n)
            except Exception as e:
                log.info("the banner's films were not chosen anew: %s", e)
                _featured[0] = time.time() - 6 * 3600 + 600
            finally:
                _featured_making[0] = False
        quick.later(again)
    return _featured[1]


def _featured_make(n: int) -> list[dict]:
    out = []
    for ck in chosen_cats():
        got = 0
        for c in _items(ck)[:12]:
            with _lock:
                v = movies.get(c["id"]) or series.get(c["id"])
            if not v or not str(v.get("t") or "").isdecimal():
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
    _featured[:] = [time.time() - (0 if out else 6 * 3600 - 600), out[:n]]  # (none found: looked for again in ten minutes, not by every visit)
    return out[:n]


_featured_making = [False]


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
