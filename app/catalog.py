"""Ratings and themed rows ("Nordic noir med högst betyg") for what's on SVT Play.

Every programme in SVT Play's A–Ö list is looked up once on TMDB (themoviedb.org). SVT's own page
for it says what it is ("Känslofylld brittisk dramaserie", "Svensk långfilm från 2026") and when it is
from, so the right TMDB entry can be told apart from others with the same name; a programme that
can't be told apart gets no rating rather than a wrong one. The results are kept in
data/catalog.json and refreshed in the background: new programmes daily, ratings weekly.
Themed rows are rules over TMDB's genres, countries and keywords plus SVT's own categories.
"""
import logging
import math
import os
import re
import threading
import time
from datetime import date

from . import browse, config, disk, kept, loose, match
from .tmdb import TmdbError, client as tmdb

log = logging.getLogger("app.catalog")

INDEX_FILE = config.DATA_DIR / "catalog.json"
RECHECK_SVT = 14 * 86400      # SVT's page for a programme: looked at again after two weeks
RECHECK_TMDB = 7 * 86400      # TMDB rating: refreshed weekly (a "not found" too: TMDB grows)
MIN_VOTES = 10                # fewer votes than this: no rating shown
NORDIC = {"SE", "NO", "DK", "FI", "IS"}

# Country words in SVT's descriptions ("Svensk-dansk kriminalserie", "Brittisk dramaserie").
_COUNTRY_WORDS = {
    "svensk": "SE", "norsk": "NO", "dansk": "DK", "finsk": "FI", "finländsk": "FI", "isländsk": "IS",
    "brittisk": "GB", "engelsk": "GB", "skotsk": "GB", "walesisk": "GB", "nordirländsk": "GB", "irländsk": "IE",
    "amerikansk": "US", "kanadensisk": "CA", "australisk": "AU", "nyzeeländsk": "NZ", "fransk": "FR",
    "tysk": "DE", "österrikisk": "AT", "schweizisk": "CH", "spansk": "ES", "italiensk": "IT",
    "nederländsk": "NL", "holländsk": "NL", "belgisk": "BE", "polsk": "PL", "tjeckisk": "CZ", "ungersk": "HU",
    "estnisk": "EE", "lettisk": "LV", "litauisk": "LT", "rysk": "RU", "ukrainsk": "UA", "grekisk": "GR",
    "portugisisk": "PT", "turkisk": "TR", "israelisk": "IL", "indisk": "IN", "japansk": "JP",
    "koreansk": "KR", "sydkoreansk": "KR", "kinesisk": "CN", "mexikansk": "MX", "argentinsk": "AR",
    "brasiliansk": "BR", "chilensk": "CL", "colombiansk": "CO", "sydafrikansk": "ZA", "iransk": "IR",
}


def svt_countries(byline: str) -> set[str]:
    words = re.findall(r"[a-zåäöé]+", (byline or "").lower())
    out = set()
    for w in words:
        for stem, code in _COUNTRY_WORDS.items():
            if w == stem or w == stem + "a" or w.startswith(stem + "-"):
                out.add(code)
    return out


def svt_kind(svt_type: str, byline: str) -> list[str]:
    """Where to look on TMDB, most likely first."""
    b = (byline or "").lower()
    if re.search(r"(lång|spel|kort|dokumentär|animerad |tecknad )?film\b", b) and "serie" not in b:
        return ["movie"]  # SVT says it's a film: a TV series with the same name is never it
    if "serie" in b:
        return ["tv"]
    if svt_type in ("TvSeries", "TvShow", "KidsTvShow"):
        return ["tv", "movie"]
    return ["movie", "tv"]


def svt_years(year_text: str, byline: str) -> tuple[int | None, int | None]:
    """(first, last) year SVT gives: "2024–2025", or "Svensk långfilm från 1986"."""
    ys = [int(y) for y in re.findall(r"(?<!\d)(19\d\d|20\d\d)(?!\d)", f"{year_text} {byline}")]
    return (min(ys), max(ys)) if ys else (None, None)


def pick(cands: list[dict], kind: str, title: str, years: tuple, countries: set) -> dict | None:
    """The TMDB search hit that is this programme, or None when it's not clear which one is."""
    first, last = years
    scored = []
    for c in cands:
        name, orig = c.get("name") or c.get("title") or "", c.get("original_name") or c.get("original_title") or ""
        sim = max(match.score(title, name), match.score(title, orig))
        if sim < 0.8:
            continue
        y = (c.get("first_air_date") or c.get("release_date") or "")[:4]
        y = int(y) if y.isdecimal() else None
        s = sim
        if y and first:
            if kind == "movie":  # a film's year is exact (±1 for release dates)
                if abs(y - first) > 1:
                    continue
                s += 0.3
            else:  # a series: SVT's years are the seasons it has, the series began then or earlier
                if y > (last or first) + 1:
                    continue
                s += 0.1
        cc = set(c.get("origin_country") or [])
        if countries and cc:
            if not countries & cc:
                continue
            s += 0.3
        s += min(math.log10((c.get("vote_count") or 0) + 1) / 10, 0.33)  # 1,885 votes beats 1 vote of the same name
        scored.append((s, c))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.15:
        return None  # two equally likely ("Doktor Glas" 1942 and 2026 with no year): no guess
    return scored[0][1]


def lookup(svt: dict) -> dict | None:
    """TMDB facts for one SVT programme, or None if it isn't (clearly) on TMDB."""
    years, countries = svt_years(svt.get("year", ""), svt.get("byline", "")), svt_countries(svt.get("byline", ""))
    for kind in svt_kind(svt.get("svt_type", ""), svt.get("byline", "")):
        hit = pick(tmdb.search(kind, svt["title"]), kind, svt["title"], years, countries)
        if not hit:
            continue
        d = tmdb.details(kind, hit["id"])
        if not d:
            continue
        kw = (d.get("keywords") or {}).get("results" if kind == "tv" else "keywords") or []
        when = (d.get("first_air_date") or d.get("release_date") or "")[:4]
        prod = [c.get("iso_3166_1") for c in d.get("production_countries") or [] if c.get("iso_3166_1")]
        return {
            "id": d.get("id"), "kind": kind,
            "rating": round(float(d.get("vote_average") or 0), 1), "votes": int(d.get("vote_count") or 0),
            "genres": [g["id"] for g in d.get("genres") or [] if g.get("id")],
            "countries": sorted(set(d.get("origin_country") or []) | set(prod)),
            "keywords": sorted({k["name"].lower() for k in kw if k.get("name")}),
            "year": int(when) if when.isdecimal() else None,
            "language": d.get("original_language") or "",
        }
    return None


# ---------------------------------------------------------------- the index

_lock = threading.Lock()
_items: dict[str, dict] = {}   # SVT path -> {"svt": {...}, "tmdb": {...} | None, ...}
_status = {"running": False, "done": 0, "total": 0, "error": ""}


_FACTS = {"id": int, "kind": str, "rating": float, "votes": int, "genres": [int], "countries": [str], "keywords": [str], "language": str}
_ENTRY = {"svt": {"title": str, "svt_type": str, "byline": str, "year": str, "categories": [str], "id": str, "description": str}, "svt_at": float,
          "tmdb": _FACTS, "tmdb_at": float}


def _whole(e) -> dict | None:
    """An entry as the rules below read it; without what TMDB said (it is asked again) when that isn't all there."""
    e = loose.fit(e, _ENTRY)
    if not e or not (e.get("svt") or {}).get("title"):
        return None
    if e.get("tmdb") and not all(k in e["tmdb"] for k in _FACTS):
        e.pop("tmdb"), e.pop("tmdb_at", None)
    if e.get("tmdb"):
        e["tmdb"]["year"] = loose.whole(e["tmdb"].get("year"))
    return e


def _load() -> None:
    global _items
    got = (disk.read(INDEX_FILE) or {}).get("items")
    _items = {k: e for k, e in ((k, _whole(e)) for k, e in got.items()) if e} if isinstance(got, dict) else {}


def _save() -> None:
    with _lock:
        data = {"saved": time.time(), "items": dict(_items)}
    disk.keep(INDEX_FILE, data)


def refresh(limit: int | None = None) -> None:
    """Bring the index up to date with SVT Play's A–Ö list. Safe to stop at any point."""
    if not tmdb.enabled:
        return
    _status.update(running=True, error="")
    try:
        listed = [x for g in browse.programs() for x in g["items"]]
        paths = {x["path"] for x in listed}
        with _lock:
            gone = [p for p in _items if p not in paths]
            if len(gone) > max(200, len(_items) // 3):  # (half a list, not a third of SVT Play taken down in a day)
                log.warning("catalog: SVT's list lacks %d of %d programmes: none is forgotten", len(gone), len(_items))
                gone = []
            for p in gone:
                del _items[p]
        now = time.time()
        todo = [x for x in listed if now - (_items.get(x["path"]) or {}).get("tmdb_at", 0) > RECHECK_TMDB]
        todo.sort(key=lambda x: x["path"] in _items)  # new programmes first
        if limit:
            todo = todo[:limit]
        _status.update(done=0, total=len(todo))
        for n, x in enumerate(todo, 1):
            entry = dict(_items.get(x["path"]) or {})
            try:
                if now - entry.get("svt_at", 0) > RECHECK_SVT or "svt" not in entry:
                    t = browse.title(x["path"])
                    entry["svt"] = {"title": t["title"] or x["title"], "svt_type": x.get("type") or "",
                                    "byline": t.get("byline") or "", "year": t.get("year") or "",
                                    "categories": [c["title"] for c in t.get("categories") or []],
                                    "img": t.get("img"), "id": t.get("id"), "description": (t.get("description") or "")[:300]}
                    entry["svt_at"] = time.time()
                entry["tmdb"] = lookup(entry["svt"])
                entry["tmdb_at"] = time.time()
            except TmdbError as e:
                _status["error"] = str(e)
                log.warning("TMDB: %s", e)
                if "refused" in str(e):
                    break
                continue
            except browse.SvtError as e:  # a programme SVT no longer shows
                log.info("catalog: %s: %s", x["path"], e)
                continue
            except Exception as e:  # (one programme's page made no sense: the rest are still looked up)
                log.warning("catalog: %s: %s: %s", x["path"], type(e).__name__, e)
                continue
            with _lock:
                _items[x["path"]] = entry
            _status["done"] = n
            if n % 50 == 0:
                _save()
        _save()
        found = sum(1 for e in _items.values() if e.get("tmdb"))
        log.info("catalog: %d programmes, %d found on TMDB", len(_items), found)
    except Exception as e:  # never take the server down over this
        log.exception("catalog refresh failed")
        _status["error"] = str(e)
    finally:
        _status["running"] = False


def start_background() -> None:
    """Load the index, then keep it fresh: a little after startup, then once a day."""
    _load()

    def loop():
        time.sleep(90)  # let the server and Whisper start first
        while True:
            refresh()
            time.sleep(24 * 3600)
    if tmdb.enabled:
        threading.Thread(target=loop, daemon=True, name="catalog").start()


def status() -> dict:
    with _lock:
        n, found = len(_items), sum(1 for e in _items.values() if e.get("tmdb"))
    return {"enabled": tmdb.enabled, "programmes": n, "on_tmdb": found, **_status}


# ---------------------------------------------------------------- ratings on cards

def entry(path: str | None) -> dict | None:
    """The TMDB facts for a programme, when there are enough votes to show its rating."""
    e = _items.get(path or "")
    t = e and e.get("tmdb")
    return t if t and t["votes"] >= MIN_VOTES and t["rating"] > 0 else None


def rating_of(path: str | None) -> float | None:
    t = entry(path)
    return t["rating"] if t else None


def picture_of(path: str | None) -> list | None:
    """SVT's picture for a programme, as [id, version]."""
    return ((_items.get(path or "") or {}).get("svt") or {}).get("img")


def key_of(path: str | None) -> str | None:
    """What a programme is, whoever shows it: "movie:550" / "tv:1399" (TMDB), the same for an IPTV list's copy."""
    t = (_items.get(path or "") or {}).get("tmdb")
    return f"{t['kind']}:{t['id']}" if t else None


_twins: list = [0.0, {}]  # (when, TMDB (kind, id) -> SVT path)


def svt_twin(kind: str, tid) -> dict | None:
    """SVT Play's card for a TMDB film ("movie") or series ("tv"), if SVT has it: SVT's copy is the one to show
    (better picture, and SVT's own Swedish subtitles to translate)."""
    if time.time() - _twins[0] > 600:
        _twins[:] = [time.time(), _by_tmdb()]
    try:
        path = _twins[1].get((kind, int(tid)))
    except (TypeError, ValueError):
        return None
    e = _items.get(path or "")
    if not e or not e.get("tmdb"):
        return None
    s = e["svt"]
    return {"title": s["title"], "sub": s.get("byline") or "", "path": path, "id": s.get("id"), "type": s.get("svt_type"),
            "img": s.get("img"), "rating": rating_of(path), "k": f"{kind}:{int(tid)}", "src": "svt"}


def annotate(obj):
    """Add "rating" and "k" (key_of) to every card (any dict with a programme "path") in a browse response."""
    if isinstance(obj, dict):
        r = rating_of(obj.get("path")) if isinstance(obj.get("path"), str) else None
        if r is not None:
            obj["rating"] = r
        k = key_of(obj.get("path")) if isinstance(obj.get("path"), str) else None
        if k:
            obj["k"] = k
        for v in obj.values():
            if isinstance(v, (dict, list)):
                annotate(v)
    elif isinstance(obj, list):
        for v in obj:
            annotate(v)
    return obj


# ---------------------------------------------------------------- themed rows

# TMDB genre ids (films and series share some).
CRIME, MYSTERY, THRILLER, DRAMA, COMEDY, DOC, FAMILY, KIDS, HISTORY, WAR, WAR_POLITICS = 80, 9648, 53, 18, 35, 99, 10751, 10762, 36, 10752, 10768
SCIFI, FANTASY, SCIFI_TV, ROMANCE, ANIMATION, HORROR, MUSIC, ACTION = 878, 14, 10765, 10749, 16, 27, 10402, 28
NEWS, REALITY, TALK = 10763, 10764, 10767


def _has(t, *genres) -> bool:
    return any(g in t["genres"] for g in genres)


def _grown_up(t) -> bool:
    """Drama, films and the like: not children's, cartoons, reality, talk shows or news."""
    return not _has(t, KIDS, FAMILY, ANIMATION, REALITY, TALK, NEWS)


def _kw(t, *words) -> bool:
    return any(any(w in k for w in words) for k in t["keywords"])


def _cat(e, *names) -> bool:
    return any(c in (e["svt"].get("categories") or []) for c in names)


def _countries(e) -> set:
    """Where it's from: SVT's own word first ("Kinesisk långfilm" stays Chinese, whoever co-produced)."""
    return svt_countries(e["svt"].get("byline", "")) or set(e["tmdb"]["countries"])


def _nordic(e) -> bool:
    return bool(_countries(e) & NORDIC)


# (id, title, rule, minimum votes). Rules see the entry e (e["svt"], e["tmdb"]) and t = e["tmdb"].
THEMES = [
    ("nordic-noir", "Nordic noir med högst betyg", lambda e, t: _nordic(e) and (_has(t, CRIME) or _kw(t, "nordic noir", "detective", "police")) and _grown_up(t) and not _has(t, DOC, COMEDY, ACTION), 15),
    ("brittiska-deckare", "Brittiska deckare i toppklass", lambda e, t: "GB" in _countries(e) and (_has(t, CRIME, MYSTERY) or _kw(t, "detective", "murder investigation")) and not _has(t, DOC), 20),
    ("serier-toppbetyg", "Serier med högst betyg", lambda e, t: t["kind"] == "tv" and _grown_up(t) and not _has(t, DOC), 100),
    ("filmer-toppbetyg", "Filmer med högst betyg", lambda e, t: t["kind"] == "movie" and not _has(t, DOC), 300),
    ("dolda-parlor", "Dolda pärlor: högt betyg, få har sett dem", lambda e, t: t["rating"] >= 7.3 and t["votes"] <= 150 and _grown_up(t) and _has(t, DRAMA, CRIME, MYSTERY, THRILLER, COMEDY, DOC, HISTORY), 12),
    ("kostymdrama", "Kostymdrama och historiska serier", lambda e, t: t["kind"] == "tv" and not _has(t, DOC) and (_cat(e, "Kostymdrama") or _kw(t, "period drama", "costume drama") or (_has(t, DRAMA) and _has(t, HISTORY, WAR) and not _has(t, CRIME, THRILLER))), 15),
    ("sanna-historier", "Baserat på verkliga händelser", lambda e, t: _kw(t, "based on true story", "based on a true story", "biography", "true crime") and not _has(t, DOC), 20),
    ("skandinaviskt-drama", "Skandinaviskt drama att fastna i", lambda e, t: _nordic(e) and _has(t, DRAMA) and _grown_up(t) and not _has(t, CRIME, DOC), 15),
    ("hyllade-dokumentarer", "Hyllade dokumentärer", lambda e, t: _has(t, DOC) or _cat(e, "Dokumentär", "Dokumentärserier"), 10),
    ("morka-thrillers", "Mörka thrillers", lambda e, t: (_has(t, THRILLER, HORROR) or _kw(t, "psychological thriller", "serial killer")) and _grown_up(t) and not _has(t, DOC, COMEDY), 30),
    ("komedier", "Komedier med högst betyg", lambda e, t: _has(t, COMEDY) and _grown_up(t) and not _has(t, DOC, THRILLER, CRIME, HORROR), 25),
    ("filmklassiker", "Filmklassiker", lambda e, t: t["kind"] == "movie" and (t["year"] or 9999) < 1995 and not _has(t, DOC), 150),
    ("scifi-fantasy", "Science fiction och fantasy", lambda e, t: _has(t, SCIFI, FANTASY, SCIFI_TV) and _grown_up(t) and not _has(t, DOC), 25),
    ("karlek", "Romantik och relationer", lambda e, t: _has(t, ROMANCE) and not _has(t, THRILLER, CRIME, HORROR, ACTION), 25),
    ("hela-familjen", "Familjefavoriter med högst betyg", lambda e, t: _has(t, FAMILY, KIDS, ANIMATION) or e["svt"].get("svt_type") == "KidsTvShow", 15),
    ("musik", "Musik på riktigt", lambda e, t: _has(t, MUSIC) or _cat(e, "Musik"), 10),
    ("svenska-filmer", "Svenska filmer med högst betyg", lambda e, t: t["kind"] == "movie" and "SE" in _countries(e) and _grown_up(t) and not _has(t, DOC), 15),
    ("svenska-serier", "Svenska serier i toppklass", lambda e, t: t["kind"] == "tv" and "SE" in _countries(e) and _grown_up(t) and not _has(t, DOC), 12),
    ("brittiskt-drama", "Brittiskt drama", lambda e, t: "GB" in _countries(e) and _has(t, DRAMA) and _grown_up(t) and not _has(t, CRIME, DOC, COMEDY), 15),
    ("europeiskt", "Europeiskt drama: Frankrike, Tyskland, Italien …", lambda e, t: _countries(e) & {"FR", "DE", "IT", "ES", "BE", "NL", "AT", "CH", "PL", "CZ", "HU", "PT", "GR"} and _has(t, DRAMA) and _grown_up(t) and not _has(t, DOC), 20),
    ("bocker", "Från boksidan till skärmen", lambda e, t: _kw(t, "based on novel or book", "based on short story", "literary adaptation") and _grown_up(t) and not _has(t, DOC), 20),
    ("mysterier", "Mord och mysterier", lambda e, t: _kw(t, "whodunit", "murder mystery", "detective", "investigation") and _grown_up(t) and not _has(t, DOC), 20),
    ("andra-varldskriget", "Andra världskriget", lambda e, t: (_kw(t, "world war ii", "holocaust") or _cat(e, "Andra världskriget", "Förintelsen")) and not _has(t, 12, ACTION, COMEDY), 10),
    ("miniserier", "Miniserier att se på en helg", lambda e, t: t["kind"] == "tv" and (_kw(t, "miniseries") or _cat(e, "Miniserier")) and _grown_up(t), 10),
    ("ma-bra", "Må bra-filmer och serier", lambda e, t: _kw(t, "comforting", "hopeful", "lighthearted", "sentimental", "inspirational", "feel-good", "heartwarming") and _grown_up(t) and not _has(t, CRIME, THRILLER, HORROR, WAR), 15),
    ("mork-humor", "Mörk humor och satir", lambda e, t: _kw(t, "dark comedy", "satire", "absurd", "black comedy", "parody") and _has(t, COMEDY) and _grown_up(t) and not _has(t, DOC, ACTION), 15),
    ("sanna-brott", "Sanna brott", lambda e, t: (_has(t, DOC) and _kw(t, "true crime", "serial killer", "murder", "crime")) or _kw(t, "true crime") or _cat(e, "True crime"), 10),
    ("kvinnliga-regissorer", "Regisserat av kvinnor", lambda e, t: _kw(t, "woman director") and _grown_up(t), 15),
    ("1900-talet", "Berättelser från 1900-talet", lambda e, t: _kw(t, "1920s", "1930s", "1940s", "1950s", "1960s", "1970s") and _has(t, DRAMA) and _grown_up(t) and not _has(t, DOC), 15),
    ("nytt-och-hyllat", "Nytt och hyllat", lambda e, t: (t["year"] or 0) >= date.today().year - 2 and t["rating"] >= 6.8 and _grown_up(t), 10),
]
SEASONAL = {  # only in season
    12: ("jul", "Jul på SVT Play", lambda e, t: _kw(t, "christmas", "holiday", "santa claus") or _cat(e, "Julstämning", "Julfilmer"), 10),
}
MIN_ROW = 6


def _score(t: dict, mean: float = 6.6, m: int = 60) -> float:
    """Rating weighted by how many voted: 9.0 from 5 votes doesn't beat 8.2 from 2,000."""
    v = t["votes"]
    return (v * t["rating"] + m * mean) / (v + m)


def _card(path: str, e: dict) -> dict:
    s, t = e["svt"], e["tmdb"]
    sub = s.get("byline") or ""
    return {"title": s["title"], "sub": sub, "path": path, "id": s.get("id"), "type": s.get("svt_type"),
            "img": s.get("img"), "rating": t["rating"], "votes": t["votes"]}


_themes_cache: dict = {}


def themes(full: bool = False, only: str | None = None) -> list[dict]:
    """Rows of programmes for each theme that has enough of them (best first). Kept 10 minutes."""
    key = (full, only, len(_items), _status.get("running"))
    hit = _themes_cache.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    out = _themes(full, only)
    if len(_themes_cache) > 50:
        _themes_cache.clear()
    _themes_cache[key] = (time.time(), out)
    return out


def _themes(full: bool, only: str | None) -> list[dict]:
    with _lock:
        entries = [(p, e) for p, e in _items.items()
                   if e.get("tmdb") and e["tmdb"]["votes"] >= MIN_VOTES and e["tmdb"]["rating"] > 0 and e.get("svt", {}).get("img")]
    out = []
    themes_now = THEMES + ([SEASONAL[date.today().month]] if date.today().month in SEASONAL else [])
    for tid, title, rule, min_votes in themes_now:
        if only and tid != only:
            continue
        hits = []
        for p, e in entries:
            t = e["tmdb"]
            if tid != "hela-familjen" and (e["svt"].get("svt_type") == "KidsTvShow" or _cat(e, "Barn")):
                continue  # SVT's own word for children's programmes, which TMDB doesn't always tag
            try:
                if t["votes"] >= min_votes and rule(e, t):
                    hits.append((p, e))
            except (KeyError, TypeError):
                continue
        key = (lambda pe: -pe[1]["tmdb"]["rating"]) if tid == "dolda-parlor" else (lambda pe: -_score(pe[1]["tmdb"]))
        hits.sort(key=key)
        if len(hits) >= MIN_ROW:
            out.append({"id": "tema-" + tid, "theme": tid, "title": title, "style": "wide",
                        "items": [_card(p, e) for p, e in hits[: (200 if full else 24)]], "count": len(hits)})
    return out


def themes_for_home(n: int = 4) -> list[dict]:
    """A few themes for the start page, a different few each day."""
    rows = themes()
    if not rows:
        return []
    k = date.today().toordinal() % len(rows)
    return (rows[k:] + rows[:k])[:n]


# ---------------------------------------------------------------- ids for subtitle searches

_ids_cache: dict[tuple, tuple[float, dict | None]] = {}


def _ids_known(key: tuple):
    """What was found for it in the last week (also before a restart: on disk), as (when, what), or None."""
    hit = _ids_cache.get(key)
    if hit is None:
        disk = kept.get("ids:" + "|".join(str(k) for k in key))
        if disk:
            hit = _ids_cache[key] = (disk[0], disk[1])
    return hit if hit and time.time() - hit[0] < 7 * 86400 else None


def _ids_keep(key: tuple, out) -> None:
    _ids_cache[key] = (time.time(), out)
    kept.put("ids:" + "|".join(str(k) for k in key), out)


def remembered(key: tuple, find):
    """find()'s answer about a title (ids, or None for "TMDB can't tell"), asked for once a week at most."""
    hit = _ids_known(key)
    if hit:
        return hit[1]
    out = find()
    _ids_keep(key, out)
    return out


def ids_for(title: str, is_series: bool, year: int | None) -> dict | None:
    """IMDb/TMDB ids and the English and original titles of a programme, so subtitle sites can be
    searched by id ("Vår tid är nu" is "The Restaurant" there). None if TMDB can't tell which it is."""
    if not tmdb.enabled or not title:
        return None
    key = (match.norm(title), is_series, year)
    hit = _ids_known(key)
    if hit:
        return hit[1]
    found = None
    # The index already matched it using SVT's description: use that when one programme has this name.
    with _lock:
        same = [e["tmdb"] for e in _items.values()
                if e.get("tmdb") and match.norm(e.get("svt", {}).get("title", "")) == key[0]
                and (e["tmdb"]["kind"] == "tv") == is_series]
    if len(same) == 1:
        found = (same[0]["kind"], same[0]["id"])
    else:
        r = lookup({"title": title, "svt_type": "TvSeries" if is_series else "Single",
                    "byline": "serie" if is_series else "film", "year": str(year or "")})
        if r:
            found = (r["kind"], r["id"])
    out = _ids_of(found[0], found[1], key[0]) if found else None
    _ids_keep(key, out)
    return out


def _ids_of(kind: str, tid, norm_title: str) -> dict:
    d = tmdb.get(f"/{kind}/{tid}", language="en-US", append_to_response="external_ids")
    imdb = (d.get("external_ids") or {}).get("imdb_id") or d.get("imdb_id") or ""
    titles = [t for t in (d.get("name") or d.get("title"), d.get("original_name") or d.get("original_title"))
              if t and match.norm(t) != norm_title]
    return {"kind": kind, "tmdb": tid, "imdb": imdb if imdb.startswith("tt") else "", "titles": list(dict.fromkeys(titles))}


def ids_for_tmdb(kind: str, tid, title: str) -> dict | None:
    """The same, when the TMDB id is known already (IPTV films and series carry it)."""
    if not tmdb.enabled or not tid:
        return None
    key = ("tmdb", kind, str(tid))
    hit = _ids_known(key)
    if hit:
        return hit[1]
    out = _ids_of(kind, tid, match.norm(title))
    _ids_keep(key, out)
    return out


# ---------------------------------------------------------------- recommendations

_recs_cache: dict[str, tuple[float, list]] = {}


def _by_tmdb() -> dict[tuple, str]:
    with _lock:
        return {(e["tmdb"]["kind"], e["tmdb"]["id"]): p for p, e in _items.items() if e.get("tmdb")}


def similar(path: str, n: int = 24) -> list[dict]:
    """Programmes on SVT Play like this one: TMDB's recommendations and similar titles that SVT has,
    then the closest by genre, country and keywords from the index. Best first."""
    hit = _recs_cache.get(path)
    if hit and time.time() - hit[0] < 86400:
        return hit[1][:n]
    with _lock:
        me = _items.get(path)
    if not me or not me.get("tmdb"):
        return []
    t = me["tmdb"]
    lookup_ = _by_tmdb()
    picked: dict[str, float] = {}
    if tmdb.enabled:
        for kind_path in ("recommendations", "similar"):
            try:
                res = tmdb.get(f"/{t['kind']}/{t['id']}/{kind_path}", language="en-US", page=1).get("results") or []
            except TmdbError as e:
                log.info("TMDB %s for %s: %s", kind_path, path, e)
                continue
            for rank, r in enumerate(res):
                p = lookup_.get((t["kind"], r.get("id"))) or lookup_.get(("movie" if t["kind"] == "tv" else "tv", r.get("id")))
                if p and p != path:
                    picked[p] = max(picked.get(p, 0), (3.0 if kind_path == "recommendations" else 2.0) - rank / 20)
    # From the index: shared genres, country and keywords.
    mine_c = _countries(me)
    with _lock:
        pool = [(p, e) for p, e in _items.items() if p != path and e.get("tmdb") and e["tmdb"]["votes"] >= MIN_VOTES
                and e.get("svt", {}).get("img")]
    kids_me = me["svt"].get("svt_type") == "KidsTvShow" or not _grown_up(t)
    for p, e in pool:
        o = e["tmdb"]
        if (e["svt"].get("svt_type") == "KidsTvShow" or not _grown_up(o)) != kids_me:
            continue
        g = len(set(o["genres"]) & set(t["genres"])) / max(1, len(set(o["genres"]) | set(t["genres"])))
        k = len(set(o["keywords"]) & set(t["keywords"]))
        score = 1.2 * g + 0.15 * min(k, 6) + (0.3 if _countries(e) & mine_c else 0) + (0.2 if o["kind"] == t["kind"] else 0)
        score += (_score(o) - 6.6) / 4
        if g >= 0.34 and score > 0.9:
            picked[p] = max(picked.get(p, 0), score)
    with _lock:
        ranked = [(p, _items[p]) for p in sorted(picked, key=lambda p: -picked[p]) if p in _items and _items[p].get("svt", {}).get("img")]
    out = [_card(p, e) for p, e in ranked[:40]]
    _recs_cache[path] = (time.time(), out)
    return out[:n]


def title_of(path: str) -> str:
    e = _items.get(path) or {}
    return (e.get("svt") or {}).get("title", "")
