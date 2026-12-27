"""Very specific categories ("Svenska kriminalserier baserade på böcker", "Danska dramer om
familjehemligheter"), made by combining facts from TMDB about everything there is to watch: SVT Play's
programmes (those found on TMDB) and the films and series of the IPTV lists.

Each category is a combination of a kind of story (kriminalserier, dramer, julfilmer …) with where it is
from, what it is about (TMDB's keywords), a decade or a rating. Only combinations with enough titles are
kept, and of two that would show mostly the same titles only the more interesting one.

The facts (genres, keywords, countries, year, rating, Swedish poster) are fetched once per title in the
background, about 2 a second, and kept in data/genre_facts.json; only TMDB ids are sent. The same request
brings the cast and crew, which app/people.py keeps."""
import logging
import math
import re
import threading
import time
import unicodedata
from datetime import date

from . import catalog, config, disk, iptv_vod, loose, people, quick
from .tmdb import TmdbError, client as tmdb

log = logging.getLogger("genres")

FACTS_FILE = config.DATA_DIR / "genre_facts.json"
POSTER = "https://image.tmdb.org/t/p/w342"
MIN_ITEMS = 8        # fewer titles than this: no category
MAX_SHOWN = 200      # categories in all

_facts: dict[str, dict] = {}   # "movie:123" / "tv:123" -> compact facts
_facts_lock = threading.Lock()
_status = {"running": False, "done": 0, "total": 0}
_built: dict = {"at": 0.0, "key": None, "cats": [], "by_id": {}}
_build_lock = threading.Lock()
_ensure_lock = threading.Lock()
_stop = threading.Event()

# TMDB genre ids
CRIME, MYSTERY, THRILLER, DRAMA, COMEDY, DOC, FAMILY, KIDS, HISTORY, WAR, WAR_POLITICS = 80, 9648, 53, 18, 35, 99, 10751, 10762, 36, 10752, 10768
SCIFI, FANTASY, SCIFI_TV, ROMANCE, ANIMATION, HORROR, MUSIC, ACTION, ACTION_TV = 878, 14, 10765, 10749, 16, 27, 10402, 28, 10759
NEWS, REALITY, TALK, SOAP = 10763, 10764, 10767, 10766
CHILDISH = {FAMILY, KIDS, ANIMATION}
NOT_STORIES = {REALITY, TALK, NEWS, SOAP}


# ---------------------------------------------------------------- facts from TMDB

_FACT = {"t": float, "r": float, "v": int, "g": [int], "c": [str], "o": [str], "k": [str], "y": int, "l": str, "rt": int, "p": str, "n": int}


def _load() -> None:
    got = loose.entries(disk.read(FACTS_FILE), _FACT, "t")
    _facts.update({k: v for k, v in got.items() if re.fullmatch(r"(?:movie|tv):[0-9]+", k) and (v.get("gone") or all(x in v for x in ("r", "v", "g", "c", "k")))})
    _read.append(True)


def _save() -> None:
    with _facts_lock:
        data = dict(_facts)
    disk.keep(FACTS_FILE, data)


def _fetch(kind: str, tid: int) -> dict:
    d = tmdb.get(f"/{kind}/{tid}", language="sv-SE", append_to_response="keywords," + people.append_for(kind))
    if people.unreadable(kind, d):
        people.rename(kind, d, tmdb.get(f"/{kind}/{tid}/{people.append_for(kind)}", language="en-US"))
    people.keep(kind, tid, d)
    if not d:
        return {"t": time.time(), "gone": 1}
    kw = (d.get("keywords") or {}).get("results" if kind == "tv" else "keywords") or []
    when = (d.get("first_air_date") or d.get("release_date") or "")[:4]
    run = d.get("runtime") or (d.get("episode_run_time") or [None])[0]
    prod = [c.get("iso_3166_1") for c in d.get("production_countries") or [] if c.get("iso_3166_1")]
    return {"t": time.time(), "r": round(float(d.get("vote_average") or 0), 1), "v": int(d.get("vote_count") or 0),
            "g": [g["id"] for g in d.get("genres") or [] if g.get("id")], "c": sorted(set(d.get("origin_country") or []) | set(prod)),
            "o": sorted(set(d.get("origin_country") or [])),
            "k": sorted({k["name"].lower() for k in kw if k.get("name")}), "y": int(when) if when.isdecimal() else None,
            "l": d.get("original_language") or "", "rt": run, "p": d.get("poster_path") or "",
            "n": len(d.get("seasons") or []) if kind == "tv" else None}


def ensure(kind: str, tid: int) -> None:
    """The cast and crew of one title now, when its page is opened before the background has come to it."""
    key = f"{kind}:{tid}"
    with _ensure_lock:
        if key in people.known() or not tmdb.enabled:
            return
        try:
            f = _fetch(kind, tid)
        except TmdbError as e:
            log.info("people of %s: %s", key, e)
            return
    with _facts_lock:
        _facts[key] = f


def _targets() -> list[tuple[str, int]]:
    """What to know about: SVT's programmes found on TMDB, then the IPTV titles of the chosen and Nordic categories."""
    out, seen = [], set()
    with catalog._lock:
        svt = [e["tmdb"] for e in catalog._items.values() if e.get("tmdb")]
    for t in svt:
        out.append((t["kind"], int(t["id"])))
    for kind, key in _iptv_keys():
        v = iptv_vod.movies.get(key) or iptv_vod.series.get(key)
        t = iptv_vod.tmdb_id("m" if kind == "movie" else "s", v) if v else ""  # (its own, or the one found by its title)
        if t:
            out.append((kind, int(t)))
    return [x for x in out if not (x in seen or seen.add(x))]


def _iptv_cats() -> list[str]:
    chosen = list(iptv_vod.chosen_cats())
    return chosen + [k for k in iptv_vod.cats if k not in chosen and re.search(r"Swedish|Nordic|Norw|Danish|Julkalender", k)]


def _iptv_keys() -> list[tuple[str, str]]:
    names = {}
    for ck in _iptv_cats():
        kind, name = ck.split(":", 1)
        names.setdefault(kind, set()).add(name)
    out = []
    with iptv_vod._lock:
        for kind, d in (("m", iptv_vod.movies), ("s", iptv_vod.series)):
            for k, v in d.items():
                if v["c"] in names.get(kind, ()) and not v.get("x18"):  # (one for adults is in no genre, and isn't asked about)
                    out.append(("movie" if kind == "m" else "tv", k))
    return out


def _collect() -> None:
    if not tmdb.enabled:
        return
    _status["running"] = True
    try:
        have = people.known()
        todo = [(k, i) for k, i in _targets()
                if f"{k}:{i}" not in _facts or f"{k}:{i}" not in have or time.time() - _facts[f"{k}:{i}"].get("t", 0) > 45 * 86400]
        _status.update(done=0, total=len(todo))
        if todo:
            log.info("genres: fetching TMDB facts for %d titles", len(todo))
        failed = 0
        for n, (kind, tid) in enumerate(todo, 1):
            if _stop.wait(0.4):  # unhurried: TMDB is asked about 2 times a second
                break
            try:
                f = _fetch(kind, tid)
            except TmdbError as e:
                log.info("genres: %s", e)
                failed += 1
                if failed == 5 or "refused" in str(e):  # it doesn't want to answer now: the rest next time
                    break
                _stop.wait(60 * 2 ** failed)
                continue
            failed = 0
            with _facts_lock:
                _facts[f"{kind}:{tid}"] = f
            _status["done"] = n
            if n % 100 == 0:
                _save()
        _save()
        if todo:
            log.info("genres: facts for %d titles", len(_facts))
    except Exception:
        log.exception("genres: collecting facts failed")
    finally:
        _status["running"] = False


def start_background() -> None:
    _load()

    def loop():
        time.sleep(90)  # after the catalogue and the IPTV lists have loaded
        while not _stop.is_set():
            try:
                _collect()
                build(force=True)
            except Exception:  # (tried again the next time round: it used to end here until a restart)
                log.exception("genres: the categories weren't made")
            _stop.wait(12 * 3600)
    threading.Thread(target=loop, daemon=True, name="genres").start()


_read: list = []  # (set once the facts kept on disk have been read)


def stop() -> None:
    _stop.set()
    if _read:  # a stop in the middle of a start, before they were read, would write an empty file over them
        _save()


def status() -> dict:
    return {**_status, "facts": len(_facts), "categories": len(_built["cats"])}


# ---------------------------------------------------------------- the words categories are made of

def _kw(f, *words) -> bool:
    """A keyword that is one of the words, or has it as whole words ("police detective" has "detective";
    "police" doesn't have "ice")."""
    ks = f.get("_kp")
    if ks is None:
        ks = f["_kp"] = [f" {k} " for k in f["k"]]
    return any(f" {w} " in k for k in ks for w in words)


def _has(f, *g) -> bool:
    return any(x in f["g"] for x in g)


def _grown(f) -> bool:
    return not (set(f["g"]) & (CHILDISH | NOT_STORIES)) and not f.get("kids")


# (id, group, (films, series, both), rule)
NOUNS = [
    ("kriminal", "Kriminalare och deckare", ("kriminalfilmer", "kriminalserier", "kriminalfilmer och -serier"),
     lambda f: _has(f, CRIME) and _grown(f) and not _has(f, DOC, COMEDY)),
    ("deckare", "Kriminalare och deckare", ("deckare", "deckarserier", "deckare"),
     lambda f: _kw(f, "detective", "whodunit", "murder investigation", "police investigation", "inspector", "murder mystery") and _grown(f) and not _has(f, DOC)),
    ("thriller", "Thrillers och skräck", ("thrillers", "thrillerserier", "thrillers"),
     lambda f: _has(f, THRILLER) and _grown(f) and not _has(f, COMEDY, DOC)),
    ("skrack", "Thrillers och skräck", ("skräckfilmer", "skräckserier", "skräck"),
     lambda f: _has(f, HORROR) and not _has(f, COMEDY, DOC)),
    ("drama", "Drama", ("dramer", "dramaserier", "dramer"),
     lambda f: _has(f, DRAMA) and _grown(f) and not _has(f, CRIME, THRILLER, COMEDY, DOC, HORROR)),
    ("komedi", "Komedi", ("komedier", "komediserier", "komedier"),
     lambda f: _has(f, COMEDY) and _grown(f) and not _has(f, DOC, HORROR)),
    ("romantik", "Kärlek och relationer", ("romantiska filmer", "romantiska serier", "romantiska filmer och serier"),
     lambda f: _has(f, ROMANCE) and _grown(f) and not _has(f, THRILLER, HORROR, CRIME, DOC)),
    ("dokumentar", "Dokumentärer", ("dokumentärer", "dokumentärserier", "dokumentärer"),
     lambda f: _has(f, DOC)),
    ("familj", "Barn och familj", ("familjefilmer", "barn- och familjeserier", "familjefilmer och -serier"),
     lambda f: bool(set(f["g"]) & CHILDISH) or f.get("kids")),
    ("historiskt", "Historia och krig", ("historiska dramer", "historiska serier", "historiska dramer"),
     lambda f: _has(f, HISTORY, WAR, WAR_POLITICS) and _grown(f) and not _has(f, DOC, COMEDY)),
    ("scifi", "Sci-fi, fantasy och action", ("sci-fi- och fantasyfilmer", "sci-fi- och fantasyserier", "sci-fi och fantasy"),
     lambda f: _has(f, SCIFI, FANTASY, SCIFI_TV) and _grown(f) and not _has(f, DOC)),
    ("action", "Sci-fi, fantasy och action", ("actionfilmer", "actionserier", "action"),
     lambda f: _has(f, ACTION, ACTION_TV) and _grown(f) and not _has(f, DOC)),
    ("jul", "Jul", ("julfilmer", "julserier och julkalendrar", "julfilmer och -serier"),
     lambda f: _kw(f, "christmas", "santa claus", "advent calendar") or f.get("xmas")),
]
NOUN = {n[0]: n for n in NOUNS}

ORIGINS = [  # (word, countries)
    ("svenska", {"SE"}), ("norska", {"NO"}), ("danska", {"DK"}), ("finska", {"FI"}), ("isländska", {"IS"}),
    ("nordiska", catalog.NORDIC), ("brittiska", {"GB"}), ("irländska", {"IE"}), ("amerikanska", {"US"}),
    ("kanadensiska", {"CA"}), ("australiska", {"AU"}), ("franska", {"FR"}), ("tyska", {"DE"}), ("spanska", {"ES"}),
    ("italienska", {"IT"}), ("koreanska", {"KR"}), ("japanska", {"JP"}),
]

# (id, words after the noun, rule)
QUALS = [
    ("bocker", "baserade på böcker", lambda f: _kw(f, "based on novel", "based on book", "literary adaptation", "based on short story", "based on young adult novel", "based on children's book")),
    ("sant", "baserade på verkliga händelser", lambda f: _kw(f, "based on true story", "based on a true story", "true story", "biography", "historical event")),
    ("seriemordare", "om seriemördare", lambda f: _kw(f, "serial killer")),
    ("smastad", "i småstadsmiljö", lambda f: _kw(f, "small town", "village", "provincial town")),
    ("landsbygd", "på landsbygden", lambda f: _kw(f, "countryside", "rural", "farm", "farmer")),
    ("familjehemligheter", "om familjehemligheter", lambda f: _kw(f, "family secret", "secret past", "dark secret", "family history")),
    ("kvinnor", "med kvinnor i huvudrollen", lambda f: _kw(f, "female protagonist", "female detective", "strong woman", "female lead")),
    ("vanskap", "om vänskap", lambda f: _kw(f, "friendship", "best friend")),
    ("karlek", "om första kärleken", lambda f: _kw(f, "first love", "teenage love", "teen romance", "young love")),
    ("uppvaxt", "om att växa upp", lambda f: _kw(f, "coming of age", "adolescence", "growing up", "teenager", "teenage girl", "teenage boy")),
    ("kalla-fall", "om kalla fall", lambda f: _kw(f, "cold case")),
    ("makt", "om makt och korruption", lambda f: _kw(f, "corruption", "politics", "political", "politician", "power struggle")),
    ("spioner", "om spioner", lambda f: _kw(f, "spy", "espionage", "secret agent", "cold war")),
    ("ww2", "om andra världskriget", lambda f: _kw(f, "world war ii", "nazi", "holocaust", "german occupation", "resistance")),
    ("mork-humor", "med mörk humor", lambda f: _kw(f, "dark comedy", "black comedy", "satire", "absurd")),
    ("stockholm", "som utspelar sig i Stockholm", lambda f: _kw(f, "stockholm")),
    ("goteborg", "som utspelar sig i Göteborg", lambda f: _kw(f, "gothenburg", "göteborg")),
    ("london", "som utspelar sig i London", lambda f: _kw(f, "london")),
    ("kopenhamn", "som utspelar sig i Köpenhamn", lambda f: _kw(f, "copenhagen")),
    ("oslo", "som utspelar sig i Oslo", lambda f: _kw(f, "oslo")),
    ("new-york", "som utspelar sig i New York", lambda f: _kw(f, "new york")),
    ("havet", "vid havet och i skärgården", lambda f: _kw(f, "archipelago", "island", "seaside", "coast", "fishing village", "lighthouse")),
    ("vinter", "i snö och vinterkyla", lambda f: _kw(f, "snow", "winter", "arctic", "lapland", "blizzard")),
    ("missbruk", "om beroende och missbruk", lambda f: _kw(f, "addiction", "alcoholism", "drug abuse", "drug addict")),
    ("hamnd", "om hämnd", lambda f: _kw(f, "revenge", "vengeance")),
    ("forsvunnen", "om försvinnanden", lambda f: _kw(f, "missing person", "disappearance", "kidnapping", "missing child")),
    ("sorg", "om sorg och förlust", lambda f: _kw(f, "grief", "death of a child", "loss of loved one", "mourning", "loss of father", "loss of mother")),
    ("djur", "med djur", lambda f: _kw(f, "dog", "dogs", "horse", "horses", "animal", "animals", "cat", "bear", "wolf", "pony")),
    ("idrott", "om idrott", lambda f: _kw(f, "sport", "sports", "football", "soccer", "ice hockey", "boxing", "skiing", "athlete")),
    ("musik", "om musik och musiker", lambda f: _kw(f, "musician", "rock band", "singer", "music band", "pop star", "rock and roll")),
    ("skola", "som utspelar sig i skolan", lambda f: _kw(f, "high school", "school", "student", "teacher", "boarding school")),
    ("bröllop", "om bröllop och äktenskap", lambda f: _kw(f, "wedding", "marriage", "divorce")),
    ("magi", "med magi och övernaturligt", lambda f: _kw(f, "magic", "magical", "supernatural", "witch", "ghost", "troll", "trolls", "fairy tale")),
    ("rattegang", "om rättegångar och advokater", lambda f: _kw(f, "lawyer", "courtroom", "trial", "court case")),
    ("hogt-betyg", "med högt betyg", lambda f: f["r"] >= 7.3 and f["v"] >= 60),
    ("dolda", "som få har sett", lambda f: f["r"] >= 7.0 and 10 <= f["v"] <= 120),
    ("kort", "under 90 minuter", lambda f: f.get("kind") == "movie" and f.get("rt") and 40 <= f["rt"] < 90),
    ("mini", "på en säsong", lambda f: f.get("kind") == "tv" and f.get("n") == 1),
]
QUAL_WEIGHT = {"kort": 0.6, "mini": 0.6, "hogt-betyg": 1.0}  # length and rating say less than a subject (1.3)
DECADES = [(y, f"från {str(y)[2:]}-talet" if y < 2000 else f"från {y}-talet") for y in range(1950, 2030, 10)]

FAVOURED = {"svenska", "norska", "danska", "nordiska", "brittiska"}


def _slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:80]


# ---------------------------------------------------------------- what there is to watch

def _pool() -> list[dict]:
    """Everything with facts: SVT's programmes first, then IPTV titles not also on SVT. Each: the facts
    (with "kind" and "from"), a card, and a score to sort by."""
    out, seen = [], set()
    with catalog._lock:
        svt = [(p, e) for p, e in catalog._items.items() if e.get("tmdb") and e.get("svt", {}).get("img")]
    for p, e in svt:
        t = e["tmdb"]
        key = f"{t['kind']}:{t['id']}"
        f = _facts.get(key)
        if not f or f.get("gone"):
            f = {"r": t["rating"], "v": t["votes"], "g": t["genres"], "c": t["countries"], "k": t["keywords"],
                 "y": t["year"], "l": t.get("language", ""), "rt": None, "p": "", "n": None}
        s = e["svt"]
        f = {**f, "kind": t["kind"], "from": catalog.svt_countries(s.get("byline", "")) or set(f.get("o") or f["c"]),
             "kids": s.get("svt_type") == "KidsTvShow" or "Barn" in (s.get("categories") or []),
             "xmas": "Julstämning" in (s.get("categories") or [])}
        card = {"title": s["title"], "sub": s.get("byline") or "", "path": p, "id": s.get("id"), "type": s.get("svt_type"),
                "img": s.get("img"), "portrait": POSTER + f["p"] if f.get("p") else "",
                "rating": f["r"] if f["v"] >= catalog.MIN_VOTES else None}
        seen.add(key)
        out.append({"f": f, "card": card, "key": key})
    for kind, k in _iptv_keys():
        v = iptv_vod.movies.get(k) or iptv_vod.series.get(k)
        t = iptv_vod.tmdb_id("m" if kind == "movie" else "s", v) if v else ""  # (its own, another copy's, or found by its title)
        if not t:
            continue
        key = f"{kind}:{int(t)}"
        f = _facts.get(key)
        if key in seen or not f or f.get("gone"):
            continue
        seen.add(key)
        c = iptv_vod._card(k)
        if not c:
            continue
        if f.get("p"):  # TMDB's (Swedish) poster: the list's own are sometimes on a server that doesn't answer
            c["portrait"], c["alt"] = POSTER + f["p"], c.get("portrait") or ""
        if f.get("r") and f.get("v", 0) >= catalog.MIN_VOTES:  # TMDB's 7.4 rather than the list's rounded 7
            c["rating"] = f["r"]
        f = {**f, "kind": kind, "from": set(f.get("o") or f["c"]), "kids": "Kids" in v["c"], "xmas": "Julkalender" in v["c"]}
        out.append({"f": f, "card": c, "key": key})
    for x in out:
        f = x["f"]
        x["score"] = (f["v"] * f["r"] + 60 * 6.6) / (f["v"] + 60) + (0.4 if x["f"]["from"] & catalog.NORDIC else 0)
    return out


def build(force: bool = False) -> list[dict]:
    """All the categories there are now, most interesting first. Worked out again at most every 20 minutes."""
    key = (len(_facts), len(catalog._items), len(iptv_vod.movies) + len(iptv_vod.series), date.today().month)
    def fresh():  # the same inputs within 20 minutes, or anything within 2 (facts keep arriving while they're fetched)
        age = time.time() - _built["at"]
        return _built["cats"] and (age < 120 or (_built["key"] == key and age < 1200))
    if not force and fresh():
        return _built["cats"]
    if not force and _built["cats"]:  # stale: answer with what there is, and work it out again in the background
        if _build_lock.acquire(blocking=False):
            _build_lock.release()
            threading.Thread(target=build, kwargs={"force": True}, daemon=True, name="genres-build").start()
        return _built["cats"]
    with _build_lock:
        if not force and fresh():
            return _built["cats"]
        t0 = time.time()
        pool = _pool()
        cats = _build(pool)
        _built.update(at=time.time(), key=key, cats=cats, by_id={c["id"]: c for c in cats}, titles={x["key"]: {
            "card": x["card"], "score": x["score"], "weight": math.log10(x["f"]["v"] + 10) * (3 if x["f"]["from"] & catalog.NORDIC else 1)} for x in pool})
        log.info("genres: %d categories in %.1f s", len(cats), time.time() - t0)
        quick.later(people.ahead, _built["titles"])
        return cats


def _build(pool: list[dict]) -> list[dict]:
    idx = range(len(pool))
    def where(rule) -> frozenset:
        out = set()
        for i in idx:
            try:
                if rule(pool[i]["f"]):
                    out.add(i)
            except (KeyError, TypeError):
                pass
        return frozenset(out)
    kinds = {"movie": where(lambda f: f["kind"] == "movie"), "tv": where(lambda f: f["kind"] == "tv")}
    kinds["both"] = kinds["movie"] | kinds["tv"]
    nouns = {n[0]: where(n[3]) for n in NOUNS}
    origins = {w: where(lambda f, c=c: bool(f["from"] & c)) for w, c in ORIGINS}
    quals = {q[0]: where(q[2]) for q in QUALS}
    decades = {y: where(lambda f, y=y: f["y"] and y <= f["y"] < y + 10) for y, _ in DECADES}
    if date.today().month not in (11, 12, 1):
        nouns.pop("jul", None)  # Christmas only in season

    cands = []
    def add(parts, sets, noun_id, kind, facets, origin=""):
        s = sets[0]
        for x in sorted(sets[1:], key=len):
            s = s & x
            if len(s) < MIN_ITEMS:
                return
        if len(s) < MIN_ITEMS:
            return
        label = NOUN[noun_id][2][{"movie": 0, "tv": 1, "both": 2}[kind]]
        words = [w for w in parts if w]
        title = " ".join([origin.capitalize() + " " + label if origin else label.capitalize()] + words)
        n = len(s)  # narrow is the point: 10-60 titles best
        interest = facets * 10 + (4 if 10 <= n <= 60 else 0) - (8 if n > 90 else 0) + (4 if origin in FAVOURED else 0)
        cands.append({"title": title, "set": s, "noun": noun_id, "interest": interest})

    for nid, ns in nouns.items():
        for kind in ("movie", "tv", "both"):
            base = ns & kinds[kind]
            if len(base) < MIN_ITEMS:
                continue
            spec = 0 if kind == "both" else 0.3
            O, D = 1.0, 0.7  # a subject says most, a decade least
            for qid, qtxt, _ in QUALS:
                qs, Q = quals[qid], QUAL_WEIGHT.get(qid, 1.3)
                add([qtxt], [base, qs], nid, kind, Q + spec)
                for w, _c in ORIGINS:
                    add([qtxt], [base, qs, origins[w]], nid, kind, Q + O + spec, w)
                for y, dtxt in DECADES:
                    add([dtxt, qtxt], [base, qs, decades[y]], nid, kind, Q + D + spec)
            for w, _c in ORIGINS:
                if nid == "jul":  # in season, "Svenska julserier och julkalendrar" is specific enough
                    add([], [base, origins[w]], nid, kind, O + 1.6 + spec, w)
                for y, dtxt in DECADES:
                    add([dtxt], [base, origins[w], decades[y]], nid, kind, O + D + spec, w)

    # The most interesting first; a category mostly made of titles an earlier one shows is left out.
    cands.sort(key=lambda c: -c["interest"])
    kept, per_noun, taken = [], {}, set()
    for share in (6, 18):  # first a few for every kind of story (so Christmas isn't crowded out), then the rest
        for n, c in enumerate(cands):
            if n in taken or per_noun.get(c["noun"], 0) >= share or len(kept) >= MAX_SHOWN:
                continue
            s = c["set"]
            if any(len(s & k["set"]) / min(len(s), len(k["set"])) > 0.6 for k in kept):
                continue
            kept.append(c); taken.add(n)
            per_noun[c["noun"]] = per_noun.get(c["noun"], 0) + 1
    kept.sort(key=lambda c: -c["interest"])

    out, ids = [], set()
    for c in kept:
        items = sorted(c["set"], key=lambda i: -pool[i]["score"])
        cid = _slug(c["title"])
        if cid in ids:
            continue
        ids.add(cid)
        out.append({"id": cid, "title": c["title"], "group": NOUN[c["noun"]][1], "count": len(items),
                    "items": [pool[i]["card"] for i in items]})
    return out


def listing() -> list[dict]:
    """For the Kategorier page: each category with three posters to show on its tile."""
    out = []
    for c in build():
        pics = [x["portrait"] for x in c["items"] if x.get("portrait")][:3]
        pics += [x["img"] for x in c["items"] if not x.get("portrait") and x.get("img")][:3 - len(pics)]  # SVT's picture until TMDB's poster is known
        out.append({"id": c["id"], "title": c["title"], "group": c["group"], "count": c["count"], "posters": pics})
    return out


def titles() -> dict[str, dict]:
    """Everything there is to watch, by TMDB key: {"card", "score", "weight": how much it says about who is in it}."""
    build()
    return _built.get("titles") or {}


def get(cid: str) -> dict | None:
    build()
    return _built["by_id"].get(cid)


def for_home(n: int = 3) -> list[dict]:
    """A few Nordic or highly rated categories for the start page: different ones each day."""
    cats = [c for c in build() if re.match(r"(Svenska|Norska|Danska|Nordiska|Brittiska) ", c["title"]) or "högt betyg" in c["title"]]
    if not cats:
        return []
    k = (date.today().toordinal() * 7) % len(cats)
    pick, groups, decade = [], set(), False
    for c in cats[k:] + cats[:k]:  # varied: each from its own kind of story, and at most one "från 80-talet"
        is_decade = "-talet" in c["title"]
        if c["group"] in groups or (is_decade and decade):
            continue
        pick.append(c); groups.add(c["group"]); decade = decade or is_decade
        if len(pick) == n:
            break
    return [{"id": "smal-" + c["id"], "title": c["title"], "style": "portrait", "more": "#/smal/" + c["id"],
             "items": c["items"][:24], "count": c["count"]} for c in pick]


# ---- a few words about one title, for the card that opens on hovering ("Mörk · Spännande · Kriminal") ----

GENRE_SV = {28: "Action", 12: "Äventyr", 16: "Animerat", 35: "Komedi", 80: "Kriminal", 99: "Dokumentär", 18: "Drama",
            10751: "Familj", 14: "Fantasy", 36: "Historia", 27: "Skräck", 10402: "Musik", 9648: "Mysterium",
            10749: "Romantik", 878: "Sci-fi", 10770: "TV-film", 53: "Thriller", 10752: "Krig", 37: "Western",
            10759: "Action", 10762: "Barn", 10763: "Nyheter", 10764: "Reality", 10765: "Fantasy", 10766: "Såpa",
            10767: "Talkshow", 10768: "Krig och politik"}
MOODS = [  # TMDB keyword(s) -> the word shown, most telling first
    (("suspenseful", "tense", "intense"), "Spännande"), (("dark", "bleak", "gloomy", "grim"), "Mörk"),
    (("feel-good", "heartwarming", "heartfelt", "uplifting", "inspirational"), "Hjärtevärmande"),
    (("witty", "absurd", "satire", "dark comedy", "farce"), "Kvick"), (("romantic",), "Romantisk"),
    (("gritty", "violence", "brutality"), "Rå"), (("thoughtful", "philosophical", "melancholy"), "Eftertänksam"),
    (("based on novel or book", "based on novel"), "Baserad på bok"), (("based on true story",), "Verklig historia"),
    (("nordic noir",), "Nordic noir"), (("miniseries",), "Miniserie"),
]


def about(kind: str, tid) -> dict:
    """{"tags": up to three words, "runtime": minutes, "seasons": n} from what is known of a TMDB title."""
    f = _facts.get(f"{kind}:{tid}")
    if not f or f.get("gone"):
        return {}
    tags = [w for ks, w in MOODS if _kw(f, *ks)][:2]
    for g in f.get("g") or []:
        name = GENRE_SV.get(g)
        if name and name not in tags and len(tags) < 3:
            tags.append(name)
    return {"tags": tags, "runtime": f.get("rt") or None, "seasons": f.get("n") or None}
