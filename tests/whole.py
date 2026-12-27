"""The whole server, started in a process of its own on a data folder made here, with no network and no ffmpeg:
python tests/whole.py <how its files are damaged>. Every address it answers is asked with odd values, and what went
wrong is printed as JSON (test_whole.py reads it). Run by the tests; it never sees the real data folder."""
import json
import os
import random
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOW = sys.argv[1]
ROOT = Path(__file__).resolve().parent.parent
_away = tempfile.TemporaryDirectory(prefix="svt-whole-", ignore_cleanup_errors=True)
AWAY = Path(_away.name)
DATA = AWAY / "data"
os.environ.update(DATA_DIR=str(DATA), TEMP=str(AWAY), TMP=str(AWAY), TMPDIR=str(AWAY), HF_HOME=str(AWAY / "hf"), HF_HUB_OFFLINE="1", LIGHT="1", PORT="9",
                  **{k: "" for k in ("OPENSUBTITLES_API_KEY", "OPENSUBTITLES_USERNAME", "OPENSUBTITLES_PASSWORD", "SUBDL_API_KEY", "SUBSOURCE_API_KEY",
                                     "TMDB_API_KEY", "YOUTUBE_API_KEY")})
tempfile.tempdir = None
sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------- nothing outside

_connect = socket.socket.connect


def connect(self, address):
    if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1") and address[1] not in (9, 8000):
        return _connect(self, address)  # (Python's own event loop)
    raise ConnectionRefusedError("no network in this test")


def no_names(*a, **k):
    raise socket.gaierror("no network in this test")


def no_programs(*a, **k):
    raise FileNotFoundError("no programs in this test")


socket.socket.connect, socket.getaddrinfo, subprocess.Popen.__init__ = connect, no_names, no_programs

# ---------------------------------------------------------------- what a server has after a while

A, NOW = "aaaaaaaa", time.time()


def film(s, n, cat="Movies: Swedish", **more):
    return {"s": s, "n": n, "y": 2020, "t": "", "a": 1700000000 + s, "c": cat, "x": "mkv", "r": 7.1, "i": ""} | more


CUES = [{"s": i * 4.0, "e": i * 4.0 + 3, "t": f"Line {i}"} for i in range(40)]
FILES = {
    "iptv/sources.json": [{"id": A, "name": "Lista", "kind": "xtream", "server": "http://list.example", "username": "u", "password": "p", "refreshed": NOW, "guide_refreshed": NOW}],
    "iptv/prefs.json": {"groups": ["Sweden - Nationella", "Sweden - Sport"], "vod": ["m:Movies: Swedish"], "sport": {"show": True, "learn": True}},
    f"iptv/{A}.channels.json": [{"id": f"iptv-{i}", "name": n, "url": f"http://list.example/live/u/p/{i}.m3u8", "group": g, "logo": "", "tvg_id": f"c{i}.se", "num": i,
                                 "headers": {}} for i, n, g in ((1, "SE: SVT 1 HD", "Sweden - Nationella"), (2, "SE: V Sport 1", "Sweden - Sport"), (3, "XXX", "XX - For Adult"))],
    f"iptv/{A}.guide.json": {f"iptv-{i}": [[NOW - 1800 + k * 3600, NOW + 1800 + k * 3600, t, "Om programmet"] for k, t in enumerate(("Arsenal - Chelsea", "Nyheter"))] for i in (1, 2)},
    f"iptv/{A}.vod.json": {"movies": [film(1, "Mackan"), film(2, "Nattfilm", "ADULT +18 PORN")],
                           "series": [{"s": 5, "n": "Serie", "y": 2020, "t": "", "a": 1700000000, "c": "Series: Swedish", "r": 5, "i": "", "p": "", "g": ""}]},
    "iptv/ages.json": {"movie:1": [NOW, 11]}, "iptv/found.json": {"m|mackan|2020": [NOW, "77"]}, "iptv/posters.json": {f"vod-{A}-m1": [NOW, "", 1]},
    "iptv/probes.json": {f"vod-{A}-m1": {"duration": 3600.0, "audio": 0, "language": "sv", "height": 1080, "texts": []}}, "iptv/ready.json": [[f"vod-{A}-m1", 2]],
    "iptv/shown.json": {"Arsenal - Chelsea": NOW}, "iptv/silent.json": {"iptv-2": [NOW, True, "Sweden - Sport|v sport"]},
    "iptv/teams.json": {"7b3649fbc555": {"name": "Arsenal", "at": NOW, "badge": "http://x.example/a.png"}},
    "iptv/watched.json": {"teams": {"Fotboll:arsenal": {"name": "Arsenal", "min": 37, "times": [NOW], "last": NOW}}},
    "sport_teams.json": {"soccer/eng.1": {"at": NOW, "teams": {"arsenal": "http://x.example/a.png"}}},
    "sport_tv.json": {"at": NOW, "events": {"1": {"id": "1", "title": "Arsenal - Chelsea", "a": "Arsenal", "b": "Chelsea", "key": "premier-league", "league": "PL", "start": NOW, "channels": []}}},
    "sport_results/soccer_eng.1_20261227.json": {"path": "soccer/eng.1", "day": "20261227", "at": NOW, "events": [
        {"start": NOW, "state": "in", "name": "", "teams": [["Arsenal", "Arsenal", "Arsenal", "ARS"], ["Chelsea", "Chelsea", "Chelsea", "CHE"]]}]},
    "progress.json": {"abc1": {"t": 78.6, "d": 3483.8, "at": NOW * 1000, "seen": NOW * 1000, "done": False, "title": "Avsnitt 2", "show": "Serien", "path": "/video/abc1/x"},
                      f"vod-{A}-m1": {"t": 100, "d": 3600, "at": NOW * 1000, "done": False, "title": "Mackan"}},
    "genre_facts.json": {"movie:77": {"t": NOW, "r": 6.4, "v": 71, "g": [18], "c": ["SE"], "o": ["SE"], "k": ["christmas"], "y": 2020, "l": "sv", "rt": 83, "p": "/x.jpg", "n": None}},
    "trailers.json": {"movie:77": [NOW, "UCXoXFdNa1o"]},
    "youtube.json": {"search": {"x": [NOW, ["jNQXAC9IVRw"]]}, "videos": {"jNQXAC9IVRw": [NOW, {"vid": "jNQXAC9IVRw", "title": "Me at the zoo", "duration": 0}]}},
    "lock.json": {"salt": "b3b6eb19", "hash": "3c6b034d", "age": 0},
    "catalog.json": {"saved": NOW, "items": {"/video/abc1/x": {"svt": {"title": "Serien", "svt_type": "Single", "byline": "", "year": "2020", "categories": ["Drama"], "img": ["1", "2"], "id": "abc1",
                                                                     "description": "Om"}, "svt_at": NOW, "tmdb": {"id": 77, "kind": "movie", "votes": 71, "rating": 6.4}, "tmdb_at": NOW}}},
    "jobs.json": [{"id": "c75d4002", "url": "https://www.svtplay.se/video/abc1/x", "query": "", "created": NOW, "svt_id": "abc1", "hints": {"title": "Serien", "season": 1, "episode": 2},
                   "source": "whisper", "selected_file": None, "os_tried": True, "hand_picked": False},
                  {"id": "c75d4003", "url": "", "query": "", "created": NOW - 9, "svt_id": f"vod-{A}-m1", "hints": {}, "source": "opensubtitles", "selected_file": 5, "os_tried": True, "hand_picked": True}],
    "cache/abc1/whisper.json": {"cues": CUES, "covered": [[0, 160]], "format": 1},
}
SRT = "".join(f"{i + 1}\n00:0{i // 15}:{i * 4 % 60:02d},000 --> 00:0{i // 15}:{i * 4 % 60 + 3:02d},000\nLine {i}\n\n" for i in range(40))
OTHERS = {f"cache/vod-{A}-m1/opensubs_5.srt": SRT, "brand.txt": "undertext\n", f"iptv/{A}.m3u": "#EXTM3U\n"}
DATABASES = ("kept.db", "people.db", "searches.db")

rnd = random.Random(HOW)
ODD = [None, True, -1, 0, 1e300, "", "nan", "\u00b2", "x" * 3000, [], {}, [None], {"a": None}, [[1]]]


def bent(x, deep=0):
    """The same file with about one value in twenty something else, or gone."""
    if deep and rnd.random() < .05:
        return rnd.choice(ODD)
    if isinstance(x, dict):
        return {k: bent(v, deep + 1) for k, v in x.items() if rnd.random() > .02}
    return [bent(v, deep + 1) for v in x] if isinstance(x, list) else x


def damaged(data: bytes, whole) -> bytes | None:
    return {"sound": lambda: data, "missing": lambda: None, "empty": lambda: b"", "half": lambda: data[:len(data) // 2], "zeros": lambda: bytes(len(data)),
            "null": lambda: b"null", "list": lambda: b'[1, "x", null, {"id": null}, ["y"], [1, 2, 3, 4]]', "dict": lambda: b'{"a": 1, "b": null, "c": [1, 2], "d": {}, "e": "x"}',
            "bytes": lambda: rnd.randbytes(len(data)),
            }.get(HOW, lambda: json.dumps(bent(whole)).encode() if whole is not None else rnd.randbytes(60))()


for name, x in [*FILES.items(), *OTHERS.items()]:
    got = damaged(x.encode() if isinstance(x, str) else json.dumps(x).encode(), None if isinstance(x, str) else x)
    if got is not None:
        (DATA / name).parent.mkdir(parents=True, exist_ok=True)
        (DATA / name).write_bytes(got)
if HOW not in ("sound", "missing"):
    for name in DATABASES:
        (DATA / name).write_bytes(damaged(b"SQLite format 3\0" + rnd.randbytes(4000), None) or b"")

# ---------------------------------------------------------------- what goes wrong

faults: dict[str, dict] = {}
odd: dict[str, str] = {}
_mutex = threading.Lock()


def fault(kind: str, e: BaseException, asked: str = "") -> None:
    ours = [f for f in traceback.extract_tb(e.__traceback__) if "\\app\\" in f.filename or "/app/" in f.filename]
    at = f"{Path(ours[-1].filename).name}:{ours[-1].lineno}" if ours else "?"
    with _mutex:
        got = faults.setdefault(f"{kind} {type(e).__name__} {at}", {"n": 0, "said": str(e)[:160], "asked": asked[:200], "by": " < ".join(f"{Path(f.filename).name}:{f.lineno}" for f in ours[::-1][:5])})
        got["n"] += 1


threading.excepthook = lambda a: fault("a thread died:", a.exc_value)

import logging  # noqa: E402


class Noted(logging.Handler):
    """What the app caught without having planned for it: it goes on, and says so with the whole trace."""

    def emit(self, r):
        if r.exc_info and r.exc_info[1] and type(r.exc_info[1]).__name__ not in ("HTTPException", "FileNotFoundError", "SvtError"):  # (planned answers)
            fault("logged:", r.exc_info[1], r.getMessage())


logging.getLogger().addHandler(Noted())
logging.getLogger().setLevel(logging.INFO)

from fastapi.routing import APIRoute  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402

WORDS = ["", " ", "nan", "inf", "-inf", "-1", "0", "1.5", "99999999999999999999", "1e309", "\u00b2", "null", "../../x", "..\\x", "a\0b", "\u00e5\U0001f600", "a" * 3000, "(", "[", "%", "'", "x|y",
         "iptv-1", "iptv-2", f"vod-{A}-m1", f"vod-{A}-m9", f"vod-{A}-e1-s5", f"ser-{A}-5", "c75d4002", "c75d4003", "abc1", "/video/abc1/x", "p1", "c1", "movie:77", "s00001.ts", "1.ts", A]
BODIES = [None, True, 0, -1, 1e308, "", "nan", "\u00b2", "x" * 3000, [], ["x", None], {}, {"a": {"b": None}}, {f"vod-{A}-m1": {"at": "x", "t": None}}]
slow: list = []
answers: dict[int, int] = {}


def ask(c, method: str, path: str, **kw) -> None:
    t = time.time()
    try:
        r = c.request(method, path, **kw)
        with _mutex:
            answers[r.status_code] = answers.get(r.status_code, 0) + 1
        if r.status_code == 500:
            fault(f"{method} {path[:60]}", RuntimeError(r.text[:100]))
        elif r.headers.get("content-type", "").startswith("application/json"):
            said = json.loads(r.content, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f"{x} in the answer")))
            if r.status_code == 200:
                for what in holes(said, ""):
                    odd.setdefault(f"{path.split('?')[0].replace(A, 'A')[:50]} {what}", path)
    except Exception as e:
        fault(f"{method} {kw.pop('route', '')}", e, f"{path} {kw}")
    if time.time() - t > 3:
        slow.append((round(time.time() - t, 1), method, path[:80], str(kw)[:80]))


def holes(x, at: str):
    """What an app that draws this answer would fall over: nothing where a list has its things, a name that isn't text."""
    if isinstance(x, list):
        kinds = {type(v) for v in x}
        if type(None) in kinds and not kinds <= {type(None), str}:  # (badges: a team without one)
            yield f"{at}[] null"
        elif len(kinds & {dict, list, str}) > 1 and dict in kinds:
            yield f"{at}[] mixed"
        for v in x:
            yield from holes(v, at + "[]")
    elif isinstance(x, dict):
        for k, v in x.items():
            if k in ("id", "title", "name", "slug", "group", "key", "league", "sport") and v is not None and not isinstance(v, (str, int)):
                yield f"{at}.{k} {type(v).__name__}"
            elif k in ("items", "rows", "groups", "channels", "sports", "leagues", "seasons", "episodes", "categories", "countries") and not isinstance(v, (list, dict, int)):
                yield f"{at}.{k} {type(v).__name__}"
            yield from holes(v, f"{at}.{k}" if not re.search(r"[\d:/]", k) else at + ".*")


def asks():
    from urllib.parse import quote
    for r in main.app.routes:
        if not isinstance(r, APIRoute):
            continue
        method = sorted(r.methods)[0]
        inside, queries = re.findall(r"{(\w+)(?::\w+)?}", r.path), [q.name for q in r.dependant.query_params]
        plain = {k: (f"vod-{A}-m1" if "vod" in r.path or k in ("vid", "what") else "iptv-1" if k == "cid" else "c75d4002" if k == "job_id" else "1") for k in inside}
        body = r.body_field and {f: "x" for f in getattr(r.body_field.field_info.annotation, "model_fields", {})}
        fill = lambda v: re.sub(r"{(\w+)(?::\w+)?}", lambda m: quote(v[m[1]], safe="") or "%20", r.path)
        yield method, fill(plain), {"json": {}} if body is not None else {}
        for k in inside:
            for w in WORDS:
                yield method, fill(plain | {k: w}), {"json": {}} if body is not None else {}
        for q in queries:
            for w in WORDS:
                yield method, fill(plain), {"params": {q: w}} | ({"json": {}} if body is not None else {})
        if body is not None:
            for b in BODIES:
                yield method, fill(plain), {"content": json.dumps(b)}
            for f in body:
                for b in BODIES:
                    yield method, fill(plain), {"content": json.dumps({k: "x" for k in body if k in ("kind", "source", "query")} | {f: b})}
            yield method, fill(plain), {"content": b"\xff\xfe{"}
            yield method, fill(plain), {"content": b'{"start": NaN, "position": Infinity, "now": NaN, "items": {"x": {"at": NaN}}}'}


t0 = time.time()
with TestClient(main.app, follow_redirects=False) as c:
    up = time.time() - t0
    main._started.wait(20)
    ready = time.time() - t0
    everything = list(asks())
    rnd.shuffle(everything)
    real = re.compile(rf"{A}|iptv-1|abc1|movie:77|c75d400|\{{\}}")  # (of the damaged files, whether what is in them is answered; the odd questions once)
    part = everything if HOW == "sound" else [x for i, x in enumerate(everything) if i % 12 == 0 or real.search(str(x))]
    with ThreadPoolExecutor(12) as pool:
        for method, path, kw in part:
            pool.submit(ask, c, method, path, **kw)
    time.sleep(max(0.0, 6 - (time.time() - t0)))  # (what starts a few seconds after the rest)

    def code(p: str):
        try:
            return c.get(p).status_code
        except Exception as e:
            fault("GET at the end " + p, e)
            return type(e).__name__
    after = {p: code(p) for p in ("/api/info", "/api/queue", "/api/iptv/channels", "/api/iptv/sources", "/api/iptv/vod/rows", "/api/iptv/live-sport", "/api/iptv/matches",
                                               "/api/progress", "/api/lock", "/api/genres", "/api/people", "/lg/", "/", "/manifest.json")}
    channels = len(c.get("/api/iptv/channels").json().get("channels", [])) if after["/api/iptv/channels"] == 200 else -1
print("RESULT " + json.dumps({"how": HOW, "up": round(up, 1), "ready": round(ready, 1), "asked": len(part), "took": round(time.time() - t0, 1), "faults": faults, "odd": odd, "answers": answers, "slow": sorted(slow)[::-1][:8],
                              "after": after, "channels": channels}))
sys.stdout.flush()
os._exit(0)  # (threads that wait for the network don't keep it)
