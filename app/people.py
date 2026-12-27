"""Who made it and who is in it: actors, directors, creators, writers, producers and production companies
of the films and series there are to watch, with their photos, from TMDB.

Each title is asked about once, in the same request as its other facts (app/genres.py), and the answer is kept
in data/people.db. A person's own facts (biography, birthday) are fetched when their page is first opened, and
kept for half a year. Only TMDB's numbers are sent."""
import functools
import logging
import re
import sqlite3
import threading
import time
import unicodedata

from . import config, disk, quick
from .tmdb import TmdbError, client as tmdb

log = logging.getLogger("people")

DB_FILE = config.DATA_DIR / "people.db"
PHOTO, LOGO = "https://image.tmdb.org/t/p/w342", "https://image.tmdb.org/t/p/w300"
KEEP_BIO = 180 * 86400
JOBS = ("actor", "director", "creator", "writer", "producer", "company")
CREW = {"Director": "director", "Writer": "writer", "Screenplay": "writer", "Novel": "writer",
        "Producer": "producer", "Executive Producer": "producer"}
MOST = {"actor": 20, "director": 6, "creator": 4, "writer": 5, "producer": 8, "company": 4}  # kept of each, per title

_lock = threading.RLock()
_db: sqlite3.Connection | None = None
_ranked: dict = {"at": 0.0, "n": -1, "jobs": {}}  # and, once made: rows, index, titles, making


def _con() -> sqlite3.Connection:
    global _db
    if _db is None:
        DB_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            _db = _open()
        except sqlite3.DatabaseError as e:
            if not disk.is_damaged(e):
                raise
            disk.put_aside(DB_FILE)
            _db = _open()
    return _db


def _or(empty):
    """What is asked for, or `empty` when the database can't give it: a title's page opens without its people rather
    than not at all. A damaged one is begun anew (genres.py then asks TMDB again, as for a new title)."""
    def wrap(fn):
        @functools.wraps(fn)
        def run(*a, **k):
            global _db
            try:
                return fn(*a, **k)
            except sqlite3.Error as e:
                log.warning("people: %s: %s", fn.__name__, e)
                if disk.is_damaged(e):
                    with _lock:
                        if _db is not None:
                            _db.close()
                            _db = None
                            disk.put_aside(DB_FILE)
                return empty()
        return run
    return wrap


def _open() -> sqlite3.Connection:
    db = sqlite3.connect(DB_FILE, check_same_thread=False)
    try:
        db.executescript("""PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;
            CREATE TABLE IF NOT EXISTS title (key TEXT PRIMARY KEY, at REAL);
            CREATE TABLE IF NOT EXISTS person (id TEXT PRIMARY KEY, name TEXT, find TEXT, photo TEXT);
            CREATE TABLE IF NOT EXISTS credit (key TEXT, id TEXT, job TEXT, role TEXT, ord INTEGER, PRIMARY KEY (key, id, job)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS credit_id ON credit (id);
            CREATE TABLE IF NOT EXISTS bio (id TEXT PRIMARY KEY, at REAL, text TEXT, born TEXT, died TEXT, place TEXT);""")
    except Exception:
        db.close()
        raise
    return db


def _plain(s: str) -> str:
    """For searching: "Björn Kjellman" -> "bjorn kjellman"."""
    s = unicodedata.normalize("NFKD", s.lower().replace("ø", "o").replace("æ", "ae").replace("ð", "d"))
    return re.sub(r"[^\w]+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip()


# ---------------------------------------------------------------- what TMDB says about a title

def append_for(kind: str) -> str:
    return "aggregate_credits" if kind == "tv" else "credits"  # a series' whole run, not only its last season


_LATIN = re.compile(r"[A-Za-zÀ-ɏ]{2}")


def unreadable(kind: str, d: dict) -> bool:
    """Asked in Swedish, TMDB gives some names in their own letters (황동혁): English has them as Hwang Dong-hyuk."""
    cr = d.get(append_for(kind)) or {}
    return any(not _LATIN.search(p.get("name") or "") for p in (cr.get("cast") or [])[:20] + (cr.get("crew") or []) + (d.get("created_by") or []))


def rename(kind: str, d: dict, en: dict) -> None:
    """The English answer's names put in for the unreadable ones."""
    names = {p["id"]: p.get("name") for p in (en.get("cast") or []) + (en.get("crew") or []) if p.get("id")}
    cr = d.get(append_for(kind)) or {}
    for p in (cr.get("cast") or []) + (cr.get("crew") or []) + (d.get("created_by") or []):
        if not _LATIN.search(p.get("name") or ""):
            p["name"] = names.get(p.get("id")) or p.get("name")


def parse(kind: str, d: dict) -> list[tuple]:
    """TMDB's answer -> [(id, name, photo, job, role, order)], the most important of each job first."""
    cr = d.get(append_for(kind)) or {}
    found: dict[str, list] = {j: [] for j in JOBS}
    for p in sorted(cr.get("cast") or [], key=lambda p: p.get("order", 999)):
        role = p.get("character") or next((r.get("character") for r in p.get("roles") or [] if r.get("character")), "")
        found["actor"].append((p, role))
    for p in d.get("created_by") or []:
        found["creator"].append((p, ""))
    for p in sorted(cr.get("crew") or [], key=lambda p: -(p.get("total_episode_count") or 0)):
        for j in [p["job"]] if p.get("job") else [x.get("job") for x in p.get("jobs") or []]:
            if CREW.get(j):
                found[CREW[j]].append((p, ""))
    out = []
    for job, ps in found.items():
        seen = set()
        for p, role in ps:
            if p.get("id") and p.get("name") and p["id"] not in seen and len(seen) < MOST[job]:
                role = re.sub(r"\s*\((voice|röst)\)", " (röst)", role, flags=re.I)[:80] if _LATIN.search(role) else ""  # not in Korean letters
                out.append((f"p{p['id']}", p["name"], p.get("profile_path") or "", job, role, len(seen)))
                seen.add(p["id"])
    firms = (d.get("networks") or []) + (d.get("production_companies") or []) if kind == "tv" else d.get("production_companies") or []
    names = set()
    for c in firms:  # a network and a company can share a number: told apart by the name
        if c.get("id") and c.get("name") and c["name"] not in names and len(names) < MOST["company"]:
            out.append(("c" + _plain(c["name"]).replace(" ", "-"), c["name"], c.get("logo_path") or "", "company", "", len(names)))
            names.add(c["name"])
    return out


@_or(lambda: None)
def keep(kind: str, tid, d: dict) -> None:
    key, rows = f"{kind}:{tid}", parse(kind, d)
    with _lock, _con() as con:
        con.execute("DELETE FROM credit WHERE key=?", (key,))
        con.executemany("INSERT INTO person VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, find=excluded.find, "
                        "photo=CASE WHEN excluded.photo='' THEN photo ELSE excluded.photo END",
                        [(i, n, _plain(n), ph) for i, n, ph, *_ in rows])
        con.executemany("INSERT OR IGNORE INTO credit VALUES (?,?,?,?,?)", [(key, i, j, r, o) for i, n, ph, j, r, o in rows])
        con.execute("INSERT OR REPLACE INTO title VALUES (?,?)", (key, time.time()))


def known() -> set[str]:
    with _lock:
        return {k for k, in _con().execute("SELECT key FROM title")}


def _card(i: str, name: str, photo: str, sub: str = "") -> dict:
    base = LOGO if i[0] == "c" else PHOTO
    return {"id": i, "name": name, "photo": base + photo if photo else "", "sub": sub}


JOB_SV = {"actor": "Skådespelare", "director": "Regi", "creator": "Skapare", "writer": "Manus", "producer": "Producent", "company": "Produktionsbolag"}


@_or(list)
def of(key: str) -> list[dict]:
    """Everyone known for a title: the director or creator first, then the cast, then writers and producers.
    Someone with several jobs is there once, with all of them."""
    with _lock:
        rows = _con().execute("SELECT c.id, p.name, p.photo, c.job, c.role, c.ord FROM credit c JOIN person p ON p.id=c.id WHERE c.key=?", (key,)).fetchall()
    order = ("creator", "actor", "director", "writer", "producer", "company") if key.startswith("tv:") else \
        ("director", "creator", "actor", "writer", "producer", "company")  # a series has a director per episode
    rows.sort(key=lambda r: (order.index(r[3]), r[5]))
    out: dict[str, dict] = {}
    for i, name, photo, job, role, _ in rows:
        c = out.setdefault(i, _card(i, name, photo) | {"jobs": []})
        c["jobs"].append(job)
        c["sub"] = ", ".join(x for x in (c["sub"], role if job == "actor" and role else JOB_SV[job]) if x)
    return list(out.values())


# ---------------------------------------------------------------- everyone, and one of them

def _rank(titles: dict[str, dict]) -> dict[str, list]:
    """{job: [(id, name, find, photo, number of titles)]}, those who matter most in what there is to watch first.
    titles: what there is, by key, each with how much it weighs."""
    with _lock:
        n = _con().execute("SELECT COUNT(*) FROM title").fetchone()[0]
        if _ranked["jobs"] and (_ranked["n"] == n or time.time() - _ranked["at"] < 120) and time.time() - _ranked["at"] < 3600:
            return _ranked["jobs"]
        if _ranked["jobs"] and (_ranked.get("titles") is titles or _ranked.get("making")):
            if not _ranked.get("making"):  # (most of a second: what there is answers, and this is made behind it)
                _ranked["making"] = True
                quick.later(_rank_make, titles, n)
            return _ranked["jobs"]
    return _rank_make(titles, n)


def ahead(titles: dict[str, dict]) -> None:
    """What there is to watch was worked out again (in the background): so is who matters in it, before anyone
    asks. Never the first time: that is whoever asks first, or the start."""
    with _lock:
        if not _ranked["jobs"]:
            return
        if _ranked.get("making"):
            _ranked["next"] = titles  # (the one being made is of what there was before: this one after it)
            return
        _ranked["making"] = True
        n = _con().execute("SELECT COUNT(*) FROM title").fetchone()[0]
    _rank_make(titles, n)


def _rank_make(titles: dict[str, dict], n: int) -> dict[str, list]:
    try:
        return _rank_now(titles, n)
    finally:
        with _lock:
            after = _ranked.pop("next", None)
            _ranked["making"] = after is not None
        if after is not None:
            quick.later(_rank_after, after)


def _rank_after(titles: dict[str, dict]) -> None:
    with _lock:
        n = _con().execute("SELECT COUNT(*) FROM title").fetchone()[0]
    _rank_make(titles, n)


def _rank_now(titles: dict[str, dict], n: int) -> dict[str, list]:
    with _lock:
        people = {i: (name, find, photo) for i, name, find, photo in _con().execute("SELECT id, name, find, photo FROM person")}
        credits = _con().execute("SELECT key, id, job, ord FROM credit").fetchall()
    sums: dict[tuple, list] = {}
    for key, i, job, o in credits:
        t = titles.get(key)
        if t:
            s = sums.setdefault((job, i), [0, 0.0])
            s[0] += 1
            s[1] += t["weight"] / (1 + o / 4)  # a leading part counts for more than the twentieth
    jobs: dict[str, list] = {j: [] for j in JOBS}
    for (job, i), (count, w) in sums.items():
        name, find, photo = people[i]
        jobs[job].append((w * (1 if photo else .3), (i, name, find, photo, count)))
    made = {j: [x for _, x in sorted(v, key=lambda y: -y[0])] for j, v in jobs.items()}
    rows, seen = {j: [x + (j,) for x in v] for j, v in made.items()}, set()
    rows[""] = [x + (j,) for j in JOBS for x in made[j] if not (x[0] in seen or seen.add(x[0]))]  # anyone, once, under their first job
    index = {j: quick.Index([" " + x[2] for x in v]) for j, v in rows.items()}  # (a space before each word: a word is found by its start)
    _ranked.update(at=time.time(), n=n, jobs=made, rows=rows, index=index, pair=(rows, index), titles=titles)
    return made


@_or(lambda: {"count": 0, "items": []})
def listing(titles: dict[str, dict], job: str = "actor", q: str = "", offset: int = 0, limit: int = 60) -> dict:
    """The people with one job (or with any, for job ""), the best known here first; q: words in the name."""
    _rank(titles)
    job = job if job in JOBS else ""
    rows_by, index_by = _ranked["pair"]  # (read together: a new ranking may replace both at any moment)
    rows, words = rows_by[job], _plain(q).split()
    hits = index_by[job].find([" " + w for w in words]) if words else range(len(rows))
    out = []
    for n in hits[offset:offset + limit]:  # (only the ones asked for are made into cards: there are 160 000)
        i, name, _, photo, count, j = rows[n]
        out.append(_card(i, name, photo, ("" if job else JOB_SV[j] + " · ") + ("1 titel" if count == 1 else f"{count} titlar")))
    return {"count": len(hits), "items": out}


@_or(dict)
def _bio(pid: str) -> dict:
    with _lock:
        hit = _con().execute("SELECT at, text, born, died, place FROM bio WHERE id=?", (pid,)).fetchone()
    if hit and time.time() - hit[0] < KEEP_BIO:
        return dict(zip(("text", "born", "died", "place"), hit[1:]))
    try:  # in Swedish, or in English when nobody has written it in Swedish: one request for both
        d = tmdb.get(f"/person/{pid[1:]}", language="sv-SE", append_to_response="translations") if tmdb.enabled else {}
    except TmdbError as e:
        log.info("person %s: %s", pid, e)
        return dict(zip(("text", "born", "died", "place"), hit[1:])) if hit else {}
    en = next(((t.get("data") or {}).get("biography") for t in (d.get("translations") or {}).get("translations") or [] if t.get("iso_639_1") == "en"), "")
    b = {"text": re.sub(r"_+([^_]+)_+", r"\1", d.get("biography") or en or ""),  # written as _Title_
         "born": d.get("birthday") or "", "died": d.get("deathday") or "", "place": d.get("place_of_birth") or ""}
    if tmdb.enabled:
        with _lock, _con() as con:
            con.execute("INSERT OR REPLACE INTO bio VALUES (?,?,?,?,?,?)", (pid, time.time(), b["text"], b["born"], b["died"], b["place"]))
    return b


@_or(lambda: None)
def person(pid: str, titles: dict[str, dict]) -> dict | None:
    """One person or company: the facts, and what there is to watch by each job."""
    with _lock:
        p = _con().execute("SELECT name, photo FROM person WHERE id=?", (pid,)).fetchone()
        rows = _con().execute("SELECT key, job, role FROM credit WHERE id=?", (pid,)).fetchall() if p else []
    if not p:
        return None
    groups, shown = [], set()
    mine = {job: {k: role for k, j, role in rows if j == job and k in titles} for job in JOBS}
    for job in sorted(JOBS, key=lambda j: -len(mine[j])):  # a title is shown once, under what they do most
        keys = sorted((k for k in mine[job] if k not in shown), key=lambda k: -titles[k]["score"])
        shown.update(keys)
        if keys:
            groups.append({"job": job, "title": JOB_SV[job], "items": [titles[k]["card"] | ({"sub": mine[job][k]} if mine[job][k] else {}) for k in keys]})
    return {**_card(pid, *p), **(_bio(pid) if pid[0] == "p" else {}), "groups": groups}
