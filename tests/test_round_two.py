"""Kept answers, people found at once, logos from this PC, unlocks through a restart, TMDB's adult list, and
"Fortsätt titta" from one device to the next."""
import gzip
import json
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import iptv, iptv_vod, kept, lock, people, progress

A = "aaaaaaaa"


def test_what_is_kept_is_there_after_a_restart(tmp_path, monkeypatch):
    kept.put("a", {"n": 1, "ö": ["x"]})
    at, value = kept.get("a")
    assert value == {"n": 1, "ö": ["x"]} and time.time() - at < 5 and kept.get("b") is None
    monkeypatch.setattr(kept, "_db", None)  # (the server started again)
    assert kept.get("a")[1]["n"] == 1
    kept.drop("a")
    assert kept.get("a") is None


def test_a_films_list_facts_and_tmdb_answers_are_asked_once(monkeypatch):
    asked = {"list": 0, "tmdb": 0}
    monkeypatch.setattr(iptv_vod, "movies", {f"vod-{A}-m1": {"src": A, "s": "1", "n": "Mackan", "y": 2020, "t": "55", "a": 1, "c": "Movies: Swedish", "x": "mkv", "r": 0, "i": "", "x18": False}})
    monkeypatch.setattr(iptv_vod, "series", {})
    monkeypatch.setattr(iptv_vod, "_info", {})
    monkeypatch.setattr(iptv_vod, "_sv_cache", {})
    monkeypatch.setattr(iptv, "down", lambda sid: False)
    monkeypatch.setattr(iptv_vod, "_src", lambda s: {})
    monkeypatch.setattr(iptv_vod, "_more", lambda *a: [])
    monkeypatch.setattr(iptv_vod, "twin", lambda *a: "")
    monkeypatch.setattr(iptv_vod, "find_poster", lambda *a: "")

    def api(src, what, **k):
        asked["list"] += 1
        return {"info": {"plot": "Från listan", "duration_secs": 5400, "director": "Någon", "password": "x"}}

    class Tmdb:
        enabled = True

        def get(self, path, **k):
            asked["tmdb"] += 1
            return {"overview": "Från TMDB", "genres": [{"id": 18, "name": "Drama"}]}

    monkeypatch.setattr(iptv_vod, "_api", api)
    monkeypatch.setattr(iptv_vod, "tmdb", Tmdb())
    first = iptv_vod.film_info(f"vod-{A}-m1")
    assert first["plot"] == "Från TMDB" and first["duration"] == 5400 and first["director"] == "Någon"
    monkeypatch.setattr(iptv_vod, "_info", {})  # the server started again: nothing in memory
    monkeypatch.setattr(iptv_vod, "_sv_cache", {})
    monkeypatch.setattr(iptv, "down", lambda sid: True)  # and the list doesn't even answer
    again = iptv_vod.film_info(f"vod-{A}-m1")
    assert again["plot"] == "Från TMDB" and again["duration"] == 5400 and asked == {"list": 1, "tmdb": 1}
    assert "password" not in kept.get(f"vod:vod-{A}-m1")[1]  # (only what the page shows is kept)


def test_people_are_found_by_the_start_of_a_word_and_only_those_asked_for_are_made(tmp_path, monkeypatch):
    monkeypatch.setattr(people, "DB_FILE", tmp_path / "people.db")
    monkeypatch.setattr(people, "_db", None)
    monkeypatch.setattr(people, "_ranked", {"at": 0.0, "n": -1, "jobs": {}})
    cast = [{"id": i, "name": n, "character": "x", "order": i} for i, n in enumerate(["Stellan Skarsgård", "Alexander Skarsgård", "Pernilla August", "Åsa Östlund"], 1)]
    people.keep("movie", 10, {"credits": {"cast": cast, "crew": [{"id": 3, "name": "Pernilla August", "job": "Director"}]}})
    titles = {"movie:10": {"card": {"title": "Filmen"}, "score": 7, "weight": 1}}
    try:
        got = people.listing(titles, "", "skarsgard")
        assert got["count"] == 2 and {p["name"] for p in got["items"]} == {"Stellan Skarsgård", "Alexander Skarsgård"}
        assert people.listing(titles, "", "karsgard")["count"] == 0  # the start of a word, not its middle
        assert [p["name"] for p in people.listing(titles, "", "ost asa")["items"]] == ["Åsa Östlund"]
        every = people.listing(titles, "", "", 0, 2)
        assert every["count"] == 4 and len(every["items"]) == 2  # (Pernilla August once: as an actor, her first job here)
        assert [p["sub"] for p in people.listing(titles, "", "pernilla")["items"]] == ["Skådespelare · 1 titel"]
        assert people.listing(titles, "director")["count"] == 1 and people.listing(titles, "actor", "", 2, 5)["count"] == 4
    finally:
        people._con().close()
        people._db = None


def test_a_logo_is_fetched_once_and_served_from_here(tmp_path, monkeypatch):
    monkeypatch.setattr(iptv, "LOGOS", tmp_path / "logos")
    monkeypatch.setattr(iptv, "_logo_at", {})
    monkeypatch.setattr(iptv, "_no_logo", {})
    monkeypatch.setattr(iptv, "_logo_asked", set())
    chans = {"iptv-1": {"id": "iptv-1", "name": "Ett", "logo": "http://logos.example/ett.png"},
             "iptv-2": {"id": "iptv-2", "name": "Två", "logo": "http://gone.example/x.png"},
             "iptv-3": {"id": "iptv-3", "name": "Tre", "logo": ""},
             "iptv-4": {"id": "iptv-4", "name": "Natt", "logo": "http://logos.example/n.png", "x18": True}}
    monkeypatch.setattr(iptv, "channels", chans)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    fetched = []

    class Stream:
        def __init__(self, url):
            self.url = url

        def __enter__(self):
            fetched.append(self.url)
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            if "gone" in self.url:
                raise iptv.httpx.ConnectError("no such host")

        def iter_bytes(self):
            yield png

    monkeypatch.setattr(iptv.httpx, "stream", lambda method, url, **k: Stream(url))

    class Now:  # (fetched at once, not behind the answer)
        def submit(self, fn, *a):
            fn(*a)

    monkeypatch.setattr(iptv, "_logo_pool", Now())
    app = FastAPI()
    app.include_router(iptv.router)
    app.add_middleware(lock.Middleware)
    c = TestClient(app, follow_redirects=False)
    where = iptv.logo_of(chans["iptv-1"])
    assert where.startswith("/api/iptv/logo/iptv-1?v=") and iptv.logo_of(chans["iptv-3"]) == ""
    first = c.get(where)
    assert first.status_code == 307 and first.headers["location"] == "http://logos.example/ett.png"  # as before, while it is fetched
    second = c.get(where)
    assert second.status_code == 200 and second.content == png and second.headers["content-type"] == "image/png"
    assert c.get("/api/iptv/logo/iptv-2").status_code == 307 and c.get("/api/iptv/logo/iptv-2").status_code == 404
    assert c.get("/api/iptv/logo/iptv-3").status_code == 404 and c.get("/api/iptv/logo/iptv-4").status_code == 404
    c.get(where), c.get("/api/iptv/logo/iptv-2")
    assert fetched == ["http://logos.example/ett.png", "http://gone.example/x.png"]  # each asked for once


def test_an_open_device_stays_open_through_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(lock, "FILE", tmp_path / "lock.json")
    monkeypatch.setattr(lock, "ROUNDS", 1000)
    monkeypatch.setattr(lock, "_tokens", {})
    monkeypatch.setattr(lock, "_tries", {})
    monkeypatch.setattr(lock, "_age", [None])
    app = FastAPI()
    app.include_router(lock.router)
    app.add_middleware(lock.Middleware)
    parent, kid = TestClient(app), TestClient(app)
    assert parent.post("/api/lock/pin", json={"new": "1234"}).json()["set"]
    assert parent.post("/api/lock/open", json={"pin": "1234"}).json()["open"]
    token = parent.cookies.get(lock.COOKIE)
    assert token and token not in (tmp_path / "lock.json").read_text(encoding="utf-8")  # only its fingerprint is kept
    monkeypatch.setattr(lock, "_tokens", {})  # the server started again
    monkeypatch.setattr(lock, "_read_from", [None])
    assert parent.get("/api/lock").json()["open"] and not kid.get("/api/lock").json()["open"]
    assert not parent.post("/api/lock/close").json()["open"]
    monkeypatch.setattr(lock, "_tokens", {})
    monkeypatch.setattr(lock, "_read_from", [None])
    parent.cookies.set(lock.COOKIE, token)
    assert not parent.get("/api/lock").json()["open"]  # locked there stays locked


def test_a_title_tmdb_lists_as_for_adults_is_behind_the_lock(tmp_path, monkeypatch):
    f = tmp_path / "adult.json.gz"
    with gzip.open(f, "wb") as z:
        z.write(b'{"adult":true,"id":777,"original_title":"x","popularity":1.0,"video":false}\n{"adult":true,"id":9,"original_title":"y"}\n')
    monkeypatch.setattr(iptv_vod, "_ADULT", {"movie": ("adult_movie_ids", f), "tv": ("adult_tv_series_ids", tmp_path / "none.gz")})
    monkeypatch.setattr(iptv_vod, "_adult", {"movie": set(), "tv": set()})
    for name in ("movies", "series", "cats", "by_tmdb", "by_name"):
        monkeypatch.setattr(iptv_vod, name, {})
    film = lambda s, name, t: {"s": s, "n": name, "y": 2020, "t": t, "a": s, "c": "Movies: Action", "x": "mkv", "r": 0, "i": ""}
    iptv_vod._adult_load()
    assert iptv_vod._adult["movie"] == {"777", "9"}
    iptv_vod._load(A, {"movies": [film(1, "Vanlig", "55"), film(2, "Inte för barn", "777"), film(3, "Utan nummer", "")], "series": []})
    assert [iptv_vod._x18(f"vod-{A}-m{n}") for n in (1, 2, 3)] == [False, True, False]
    assert not iptv_vod.cats["m:Movies: Action"]["x18"]  # its category is like any other
    assert ("m", 777) not in iptv_vod.by_tmdb and ("m", 55) in iptv_vod.by_tmdb
    monkeypatch.setattr(iptv_vod, "_adult", {"movie": {"55"}, "tv": set()})  # a newer list names one more
    assert iptv_vod._adult_mark() == 1 and iptv_vod._x18(f"vod-{A}-m1")


def test_what_was_watched_on_one_device_is_on_the_next(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "FILE", tmp_path / "progress.json")
    monkeypatch.setattr(progress, "_items", {})
    monkeypatch.setattr(progress, "_read_from", [None])
    monkeypatch.setattr(lock, "FILE", tmp_path / "lock.json")
    monkeypatch.setattr(lock, "_tokens", {})
    monkeypatch.setattr(lock, "_age", [None])
    monkeypatch.setattr(iptv, "channels", {})
    monkeypatch.setattr(iptv_vod, "movies", {f"vod-{A}-m2": {"src": A, "s": "2", "n": "Nattfilm", "x18": True}})
    monkeypatch.setattr(iptv_vod, "series", {})
    app = FastAPI()
    app.include_router(progress.router)
    app.add_middleware(lock.Middleware)
    tv, phone = TestClient(app), TestClient(app)
    now = time.time() * 1000
    note = lambda t, at: {"t": t, "d": 3000, "at": at, "title": "Avsnitt 3", "show": "Bron"}
    sent = tv.post("/api/progress", json={"now": now, "items": {"eXYZ": note(600, now - 5000), f"vod-{A}-m2": note(100, now - 4000)}}).json()
    assert sent["kept"] == 2
    got = phone.get("/api/progress", params={"since": 0, "now": now}).json()
    assert list(got["items"]) == ["eXYZ"] and got["items"]["eXYZ"]["t"] == 600  # (not what the lock hides)
    assert abs(got["items"]["eXYZ"]["at"] - (now - 5000)) < 1 and "seen" not in got["items"]["eXYZ"]
    assert phone.get("/api/progress", params={"since": got["now"], "now": now}).json()["items"] == {}  # nothing new since
    assert phone.post("/api/progress", json={"now": now, "items": {"eXYZ": note(300, now - 9000)}}).json()["kept"] == 0  # an older note
    assert phone.post("/api/progress", json={"now": now, "items": {"eXYZ": note(900, now)}}).json()["kept"] == 1
    assert tv.get("/api/progress", params={"since": got["now"], "now": now}).json()["items"]["eXYZ"]["t"] == 900
    # A device whose clock is an hour behind: its notes are timed by the PC's clock, and it gets them back by its own.
    late = now - 3600_000
    assert tv.post("/api/progress", json={"now": late, "items": {"eABC": note(50, late)}}).json()["kept"] == 1
    assert abs(phone.get("/api/progress", params={"since": 0, "now": now}).json()["items"]["eABC"]["at"] - now) < 2000
    assert abs(tv.get("/api/progress", params={"since": 0, "now": late}).json()["items"]["eABC"]["at"] - late) < 2000
    monkeypatch.setattr(progress, "_read_from", [None])  # the server started again
    assert set(json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))) == {"eXYZ", f"vod-{A}-m2", "eABC"}
    assert len(phone.get("/api/progress").json()["items"]) == 2
    # A note taken away on one device (the title is under another id now): the others are told, if they ask for it.
    mark = phone.get("/api/progress").json()["now"]
    assert tv.post("/api/progress", json={"now": 0, "items": {"eABC": {"at": time.time() * 1000, "gone": 1}}}).json()["kept"] == 1
    assert phone.get("/api/progress", params={"since": mark, "gone": 1}).json()["items"]["eABC"].get("gone") == 1
    assert phone.get("/api/progress", params={"since": mark}).json()["items"] == {}  # (an older app isn't shown what it can't read)
    assert set(phone.get("/api/progress").json()["items"]) == {"eXYZ"}


def test_svts_answers_are_there_after_a_restart_and_programmes_are_found_by_name(monkeypatch):
    from app import browse
    asked = []
    monkeypatch.setattr(browse, "_cache", {})
    fetch = lambda: asked.append(1) or [{"letter": "B", "items": [{"title": "Bron", "path": "/bron", "type": "TvSeries"},
                                                                   {"title": "Björnstad", "path": "/bjornstad", "type": "TvSeries"},
                                                                   {"title": "Sista bron", "path": "/video/abc123/sista-bron", "type": "Single"},
                                                                   {"title": "Bronsåldern", "path": "/bronsaldern", "type": "TvSeries"}]}]
    assert browse.cached("programs", 3600, fetch)[0]["letter"] == "B" and len(asked) == 1
    monkeypatch.setattr(browse, "_cache", {})  # the server started again
    assert browse.cached("programs", 3600, fetch)[0]["items"][0]["title"] == "Bron" and len(asked) == 1  # from the disk: SVT not asked
    monkeypatch.setattr(browse, "programs", lambda: browse.cached("programs", 3600, fetch))
    monkeypatch.setattr(browse, "_names", {"for": None, "rows": [], "index": None})
    assert [x["title"] for x in browse.search_names("bron")] == ["Bron", "Bronsåldern", "Sista bron"]  # begins with it, then a word of it
    assert [x["title"] for x in browse.search_names("bjornstad")] == ["Björnstad"] and browse.search_names("  ") == []
    assert browse.search_names("sista bro")[0] == {"title": "Sista bron", "sub": "", "path": "/video/abc123/sista-bron", "id": "abc123",
                                                   "video": None, "type": "Single", "img": None, "portrait": None, "blur": None}
    browse.cached("search:bron", 300, lambda: asked.append(2) or [])
    monkeypatch.setattr(browse, "_cache", {})
    browse.cached("search:bron", 300, lambda: asked.append(2) or [])
    assert asked == [1, 2, 2]  # (a search is not kept through a restart: there are too many of them)


def test_a_title_page_answers_at_once_from_what_is_known(monkeypatch):
    film = {"src": A, "s": "1", "n": "Mackan", "y": 2020, "t": "55", "a": 1, "c": "Movies: Swedish", "x": "mkv", "r": 6.4,
            "i": "https://image.tmdb.org/t/p/w342/p.jpg", "x18": False}
    monkeypatch.setattr(iptv_vod, "movies", {f"vod-{A}-m1": film})
    monkeypatch.setattr(iptv_vod, "series", {f"ser-{A}-7": {**film, "n": "Bron", "i": ""}})
    monkeypatch.setattr(iptv_vod, "_info", {})
    monkeypatch.setattr(iptv_vod, "_posters", {f"ser-{A}-7": [0, "https://image.tmdb.org/t/p/w342/s.jpg"]})
    monkeypatch.setattr(iptv, "down", lambda sid: False)
    monkeypatch.setattr(iptv_vod, "twin", lambda *a: "")
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("nobody is asked for the first answer"))
    monkeypatch.setattr(iptv_vod, "_api", boom)
    monkeypatch.setattr(iptv_vod, "_details", boom)
    monkeypatch.setattr(iptv_vod, "find_poster", boom)
    b = iptv_vod.api_film(f"vod-{A}-m1", brief=1)
    assert (b["title"], b["year"], b["rating"], b["brief"], b["category_label"]) == ("Mackan", 2020, 6.4, True, "Svenska filmer")
    assert b["poster"].endswith("/p.jpg") and "seasons" not in b
    s = iptv_vod.api_series(f"ser-{A}-7", brief=1)
    assert s["title"] == "Bron" and s["seasons"] == [] and s["brief"] and s["poster"].endswith("/s.jpg")
    whole = {"id": f"vod-{A}-m1", "title": "Mackan", "plot": "Allt"}
    iptv_vod._info[f"vod-{A}-m1"] = (__import__("time").time(), whole)
    assert iptv_vod.api_film(f"vod-{A}-m1", brief=1) is whole  # (the whole answer, when it is here already)


def test_a_channel_search_stops_when_it_has_enough(monkeypatch):
    from app import quick
    lines = [f"kanal {i} sport" for i in range(5000)]
    index = quick.Index(lines)
    assert index.find(["sport"], 40) == list(range(40)) and len(index.find(["sport"])) == 5000
    assert index.find(["kanal", "4999"], 40) == [4999]


def test_svts_last_answer_is_given_when_svt_is_away(monkeypatch):
    from app import browse
    import time as _t
    monkeypatch.setattr(browse, "_cache", {})
    assert browse.cached("categories", 60, lambda: ["Serier"]) == ["Serier"]
    clock = _t.time() + 3 * 86400  # three days later, and SVT is down
    monkeypatch.setattr(browse.time, "time", lambda: clock)

    def down():
        raise browse.SvtError("no answer")
    assert browse.cached("categories", 60, down) == ["Serier"]
    try:
        browse.cached("never-asked", 60, down)
        assert False, "nothing to give: the error is said"
    except browse.SvtError:
        pass


def test_two_devices_that_need_whisper_share_it(monkeypatch):
    from app import main
    import threading as _th

    class Tr:
        def __init__(self):
            self.running, self.last_seen, self.viewer, self.stopped = True, time.time(), "", _th.Event()

        def stop(self):
            self.running = False
            self.stopped.set()

    def job(tr):
        return type("J", (), {"transcriber": tr, "sv_ear": None})()
    tv, phone, old = Tr(), Tr(), Tr()
    tv.running = phone.running = False  # (not begun yet)
    a, b, c = job(tv), job(phone), job(old)
    monkeypatch.setattr(main, "jobs", {"a": a, "b": b, "c": c})
    monkeypatch.setattr(main.live_channel, "channels", {})
    mark = lock.who.set("192.168.1.144")
    try:
        main.gpu_for(job=c)   # the TV watched an episode...
        main.gpu_for(job=a)   # ...and went on to the next: its old one stops at once
        assert old.stopped.wait(2) and tv.viewer == "192.168.1.144"
        tv.running = True
        lock.who.set("192.168.1.20")
        main.gpu_for(job=b)   # the phone starts another programme: the TV's goes on
        phone.running = True
        time.sleep(0.2)
        assert tv.running and phone.running and phone.viewer == "192.168.1.20"
        lock.who.set("192.168.1.144")
        main.gpu_for(job=a)   # (and the TV's next asking leaves the phone's alone)
        time.sleep(0.2)
        assert tv.running and phone.running
        tv.last_seen = time.time() - 120   # the TV was turned off two minutes ago
        lock.who.set("192.168.1.20")
        main.gpu_for(job=b)
        assert tv.stopped.wait(2) and phone.running
    finally:
        lock.who.reset(mark)


def test_the_log_begins_anew_when_it_is_full(tmp_path):
    from app import serve
    log = serve.Log(tmp_path / "server.log", most=200)
    for i in range(30):
        print(f"line {i:02d} " + "x" * 20, file=log)
    log.flush()
    now, before = (tmp_path / "server.log").read_text(encoding="utf-8"), (tmp_path / "server.log.1").read_text(encoding="utf-8")
    assert len(now) <= 260 and "line 29" in now and "line 29" not in before and len(before) <= 260
    assert not log.isatty() and log.fileno() > 0
    log.f.close()


def test_a_film_search_stops_when_it_has_enough_and_finds_the_same(monkeypatch):
    from app import iptv, iptv_vod, quick
    A = "aaaaaaaa"

    def film(n, name, c):
        return {"s": n, "n": name, "y": 2000 + n % 20, "t": "", "a": n, "src": A, "c": c, "x": "mkv", "r": 0, "i": "", "x18": False}
    cats = ["Movies: Swedish", "Movies: Drama", "Movies: Kids"]
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}])
    monkeypatch.setattr(iptv, "prefs", {"vod": ["m:Movies: Swedish"]})
    monkeypatch.setattr(iptv_vod, "movies", {f"vod-{A}-m{n}": film(n, f"a film {n % 700} b", cats[n % 3]) for n in range(1, 3000)})
    monkeypatch.setattr(iptv_vod, "series", {})
    monkeypatch.setattr(iptv_vod, "by_name", {})
    monkeypatch.setattr(iptv_vod, "cats", {"m:" + c: {"key": "m:" + c, "name": c, "kind": "m", "label": c, "count": 1000} for c in cats})
    monkeypatch.setattr(iptv_vod, "_posters", {})
    monkeypatch.setattr(iptv_vod, "_names", {"gen": -1, "rows": [], "index": None})
    monkeypatch.setattr(iptv_vod, "_by_choice", {})
    index, rows = iptv_vod._name_index()
    chosen = frozenset(["Movies: Swedish"])
    iptv_vod._by_choice[chosen] = None  # (as while it is being made: the long way)
    long_way = {q: [c["id"] for c in iptv_vod.api_search(q)] for q in ("a b", "film", "film 12", "b 69", "nothing")}
    iptv_vod._chosen_first_make(index, chosen)
    made = iptv_vod._chosen_first(index, chosen)
    assert made and made[0] is index and all(rows[i][2]["c"] == "Movies: Swedish" for i in made[2][:999])
    asked = []
    monkeypatch.setattr(quick.Index, "find", lambda self, words, most=0, _f=quick.Index.find: asked.append((self is index, most)) or _f(self, words, most))
    for q, ids in long_way.items():
        assert [c["id"] for c in iptv_vod.api_search(q)] == ids, q
    assert len(long_way["a b"]) == 60 and long_way["nothing"] == [] and asked[0] == (False, 480)  # (it asked for 480, not 20,000)
    first = [iptv_vod.movies[i] for i in long_way["a b"]]
    assert all(v["c"] == "Movies: Swedish" for v in first) and [v["a"] for v in first] == sorted((v["a"] for v in first), reverse=True)
    # the lists were read again: the names of the reading before are not used for the new rows
    monkeypatch.setattr(iptv_vod, "_names", {"gen": -1, "rows": [], "index": None})
    index2, _ = iptv_vod._name_index()
    assert index2 is not index and iptv_vod._chosen_first(index2, chosen) is None


def test_a_channel_does_not_wait_for_the_matches(monkeypatch):
    import time as _time
    from app import iptv_sport as sport, quick
    made, behind, key = [], [], [("gen", 100, ("Sverige",))]
    monkeypatch.setattr(sport, "find", lambda: made.append(1) or [{"stop": _time.time() + 3600, "n": len(made)}])
    monkeypatch.setattr(sport, "_key", lambda: key[0])
    monkeypatch.setattr(sport, "_cache", {"key": None, "at": 0.0, "all": []})
    monkeypatch.setattr(quick, "later", lambda fn, *a: behind.append((fn, a)))
    assert sport.current()[0]["n"] == 1 and len(made) == 1                  # none yet: made now
    sport._cache["at"] -= 100
    key[0] = ("gen", 250, ("Sverige",))                                     # the guide grew, a minute passed:
    assert sport.current()[0]["n"] == 1 and len(made) == 1 and not behind   # the list there is, at once
    sport._cache["at"] -= 600
    assert sport.current()[0]["n"] == 1 and len(made) == 1 and len(behind) == 1  # ten minutes old: given, and made again behind
    assert sport.current()[0]["n"] == 1 and len(behind) == 1                # (once, not for every asker)
    behind[0][0](*behind[0][1])
    assert sport.current()[0]["n"] == 2 and len(made) == 2 and not sport._cache["making"] and sport._cache["key"] == key[0]
    sport._cache["at"] -= 4000
    assert sport.current()[0]["n"] == 3 and len(made) == 3 and len(behind) == 1  # far too old: made now
    key[0] = ("gen", 250, ("Norge", "Sverige"))
    assert sport.current()[0]["n"] == 4                                     # another choice of channel groups: made now
    monkeypatch.setattr(sport, "find", lambda: 1 / 0)
    sport._cache["at"] -= 700
    sport.current()
    behind[-1][0](*behind[-1][1])                                           # a failure behind leaves the old list,
    assert sport.current()[0]["n"] == 4 and not sport._cache["making"] and len(behind) == 2  # and isn't tried again at once


def test_what_is_kept_for_every_device_is_what_a_locked_one_may_see(monkeypatch, tmp_path):
    import contextvars
    from app import genres, iptv, iptv_vod, kept, lock
    A = "aaaaaaaa"

    def film(n, name, t, x18=False):
        return {"s": n, "n": name, "y": 2020, "t": t, "a": n, "src": A, "c": "Movies: Drama", "x": "mkv", "r": 0, "i": "", "x18": x18}
    monkeypatch.setattr(lock, "FILE", tmp_path / "lock.json")
    monkeypatch.setattr(lock, "_age", [0])
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}])
    monkeypatch.setattr(iptv, "prefs", {"vod": ["m:Movies: Drama"]})
    monkeypatch.setattr(iptv_vod, "movies", {f"vod-{A}-m1": film(1, "Lugn film", "101"), f"vod-{A}-m2": film(2, "Inte för barn", "102", x18=True),
                                             f"vod-{A}-m3": film(3, "Från femton", "103"), f"vod-{A}-m4": film(4, "Den här", "104")})
    monkeypatch.setattr(iptv_vod, "series", {})
    monkeypatch.setattr(iptv_vod, "by_name", {})
    monkeypatch.setattr(iptv_vod, "by_tmdb", {("m", 101): f"vod-{A}-m1", ("m", 102): f"vod-{A}-m2", ("m", 103): f"vod-{A}-m3"})
    monkeypatch.setattr(iptv_vod, "cats", {"m:Movies: Drama": {"key": "m:Movies: Drama", "name": "Movies: Drama", "kind": "m", "label": "Drama", "count": 4, "x18": False}})
    monkeypatch.setattr(iptv_vod, "_posters", {})
    monkeypatch.setattr(iptv_vod, "_info", {})
    monkeypatch.setattr(iptv_vod, "age_of", lambda kind, v: 15 if v["t"] == "103" else 7)
    monkeypatch.setattr(lock, "age_limit", lambda: 11)
    names = lambda cards: sorted(c["title"] for c in cards)

    def as_open(fn, *a):
        def run():
            lock._open.set(True)
            return fn(*a)
        return contextvars.Context().run(run)

    # a row of an ordinary category: one marked for adults by itself, and one for older viewers, only for an open device
    assert names(iptv_vod._items("m:Movies: Drama")) == ["Den här", "Lugn film"]
    assert names(as_open(iptv_vod._items, "m:Movies: Drama")) == ["Den här", "Från femton", "Inte för barn", "Lugn film"]
    assert all(k != f"vod-{A}-m2" for _, k in genres._iptv_keys()) or not genres._iptv_cats()

    # "more like this", put together when an OPEN device asked first, is still the locked one's for everybody else
    recs = {"recommendations": {"results": [{"id": 101}, {"id": 102}, {"id": 103}]}}
    more = as_open(lambda: lock.as_locked(iptv_vod._more, "m", f"vod-{A}-m4", recs, "Movies: Drama"))
    assert names(more) == ["Lugn film"]
    page = {"id": f"vod-{A}-m4", "tmdb": "104", "category": "Movies: Drama", "more": more}
    monkeypatch.setattr(iptv_vod, "_details", lambda kind, tid: recs)
    mine = as_open(iptv_vod._mine, page)
    assert names(mine["more"]) == ["Från femton", "Inte för barn", "Lugn film"] and "more_open" not in mine
    locked = iptv_vod._mine(page)
    assert names(locked["more"]) == ["Lugn film"] and "more_open" not in locked and "more_open" in page
    assert iptv_vod._mine({"id": "x", "brief": True}) == {"id": "x", "brief": True}

    # another age limit: the pages kept were chosen by the old one
    iptv_vod._info["k"] = (1.0, {})
    iptv_vod._featured[:] = [9e9, [{"id": "old"}]]
    iptv_vod._age_changed()
    assert not iptv_vod._info and iptv_vod._featured == [0.0, []]
    assert iptv_vod._ser_key("ser-1") == "ser2:11:ser-1"


def test_small_things_that_broke_an_answer(monkeypatch, tmp_path):
    import contextvars
    import sqlite3
    import threading
    from app import iptv, kept, lock, main, progress
    # a note with "nan" for its time is not kept (no answer with it in could be sent)
    monkeypatch.setattr(progress, "FILE", tmp_path / "progress.json")
    got = progress.api_put(progress.Notes(now=0, items={"a": {"at": "nan"}, "b": {"at": float("inf")}, "c": {"at": 5.0, "pos": 1}}))
    assert got["kept"] == 1 and list(progress.api_get(gone=1)["items"]) == ["c"]

    # a programme started by a device runs in that device's name (whose Whisper may go on beside it)
    seen, done = [], threading.Event()
    monkeypatch.setattr(main, "process", lambda job: (seen.append(lock.who.get()), done.set()))

    def ask():
        lock.who.set("192.168.1.50")
        main.start(object())
    contextvars.Context().run(ask)
    assert done.wait(5) and seen == ["192.168.1.50"]

    # a search with no word in it is no search, and doesn't fail
    assert iptv.api_channels(q="´", limit=400)["channels"] == iptv.api_channels(limit=400)["channels"]

    # the answers kept: a file that is no database is put aside and begun anew
    bad = tmp_path / "kept.db"
    bad.write_bytes(b"this is not a database at all, " * 200)
    monkeypatch.setattr(kept, "DB_FILE", bad)
    kept.put("k", {"a": 1})
    assert kept.get("k")[1] == {"a": 1} and (tmp_path / "kept.db.bad").exists()
    with kept._lock:
        kept._con().close()
        kept._db = None


def test_two_screens_and_one_list_take_turns(monkeypatch):
    """A list has one connection. The screen that said "Spela här" has it; the other is told so (409) instead of
    being let in, where before each took the connection back with every piece it asked for."""
    import contextvars
    from fastapi import HTTPException
    from app import iptv, iptv_vod, lock
    A = "aaaaaaaa"
    for name in ("_using", "_users", "_watchers", "_held"):
        monkeypatch.setattr(iptv, name, {})
    monkeypatch.setattr(iptv, "claims", [])
    monkeypatch.setattr(iptv, "taken_hooks", [])
    monkeypatch.setattr(iptv, "channels", {"iptv-0000000001": {"source": A, "name": "SVT1"}, "iptv-0000000002": {"source": A, "name": "TV4"}})
    monkeypatch.setattr(iptv_vod, "name_of", lambda vid: "Filmen")
    who = contextvars.ContextVar("who", default="")
    monkeypatch.setattr(lock, "who", who)
    tv, phone, film = "192.168.1.144", "192.168.1.20", f"vod-{A}-m7"

    def at(device, fn, *a):
        t = who.set(device)
        try:
            return fn(*a)
        finally:
            who.reset(t)
    at(tv, iptv.using, film)                       # the TV watches a film
    assert at(phone, iptv.lost, "iptv-0000000001") == film
    with pytest.raises(HTTPException) as e:        # the phone's player may not simply take the list
        at(phone, iptv.using, "iptv-0000000001")
    assert e.value.status_code == 409 and "Filmen" in e.value.detail
    assert at(tv, iptv.api_taken, film) == {"taken": False, "by": ""}
    at(phone, iptv.take, "iptv-0000000001")        # "Spela här" on the phone
    at(phone, iptv.using, "iptv-0000000001")
    assert at(tv, iptv.api_taken, film) == {"taken": True, "by": "SVT1"}
    with pytest.raises(HTTPException):             # now the TV's film is the one that waits, and stays waiting
        at(tv, iptv.using, film)
    at(phone, iptv.using, "iptv-0000000001")       # (the phone goes on playing)
    at(phone, iptv.using, "iptv-0000000002")       # the phone changes channel: its own turn, nobody is asked
    at(phone, iptv.using, "iptv-0000000001")       # (a late piece of the channel it left is no quarrel either)
    assert at(tv, iptv.lost, film)
    at(phone, iptv.released, "iptv-0000000001")
    at(phone, iptv.released, "iptv-0000000002")    # the phone left: the list is free
    at(tv, iptv.using, film)
    # Two screens on one film share it: one leaving doesn't end it for the other.
    at(phone, iptv.using, film)
    at(tv, iptv.released, film)
    assert film in iptv._using and at(tv, iptv.watched_by_others, film)
    at(phone, iptv.released, film)
    assert film not in iptv._using and A not in iptv._held


def test_reading_ahead_leaves_a_watched_film_alone(monkeypatch, tmp_path):
    from app import iptv, iptv_vod
    A = "aaaaaaaa"
    for name in ("_using", "_users", "_watchers", "_held"):
        monkeypatch.setattr(iptv, name, {})
    vid = f"vod-{A}-m7"
    started = []

    class Run:
        def __init__(self): self.asked, self.seen, self.first, self.lock, self.stolen = time.time(), 0, 0, threading.Lock(), False
        def running(self): return True
        def edge(self): return 3
        def path(self, n): return tmp_path / f"s{n}.ts"
        def start(self, n): started.append(n)
    monkeypatch.setattr(iptv_vod, "_runs", {vid: Run()})
    monkeypatch.setattr(iptv_vod, "from_shelf", lambda r, n: None)
    assert iptv_vod.piece(vid, 400, wait=False) is None and started == []   # being watched: its encoder stays where it is
    iptv_vod._runs[vid].asked = time.time() - 60
    assert iptv_vod.piece(vid, 400, wait=False) is None and started == [400]  # (nobody watching: read ahead as before)


def test_a_wish_that_cannot_be_made_is_left_for_an_hour(monkeypatch):
    from app import iptv_vod
    made = []
    monkeypatch.setattr(iptv_vod, "_wishes", [("vod-aaaaaaaa-m1", 0), ("vod-aaaaaaaa-m2", 0), ("vod-aaaaaaaa-m3", 0)])
    monkeypatch.setattr(iptv_vod, "_shelf_failed", {})
    monkeypatch.setattr(iptv_vod, "_shelf_has", lambda vid: None)
    monkeypatch.setattr(iptv_vod, "_idle", lambda: True)
    monkeypatch.setattr(iptv_vod, "_nobody_on_account", lambda vid: True)
    monkeypatch.setattr(iptv_vod, "_shelf_trim", lambda keep: None)

    def make(vid, n):
        made.append(vid)
        if vid.endswith("m1"):
            raise RuntimeError("gone from the list")
        return False if vid.endswith("m2") else None
    monkeypatch.setattr(iptv_vod, "_make_ahead", make)
    iptv_vod._shelf_round()
    assert made == ["vod-aaaaaaaa-m1", "vod-aaaaaaaa-m2", "vod-aaaaaaaa-m3"]  # one that fails doesn't stop the rest
    iptv_vod._shelf_round()
    assert made[3:] == ["vod-aaaaaaaa-m3"]  # the two that couldn't be made aren't tried again (the third gave way: it is)


def test_a_next_episode_already_begun_is_made_ahead_in_one_place_only(monkeypatch):
    from app import config, iptv_vod
    shelf, made = {}, []
    monkeypatch.setattr(config, "LIGHT", False)
    monkeypatch.setattr(iptv_vod, "_wishes", [["vod-aaaaaaaa-e1-s1", -1], ["vod-aaaaaaaa-e2-s1", 5], ["vod-aaaaaaaa-e8-s2", -1]])
    monkeypatch.setattr(iptv_vod, "_next_episode", lambda vid: {"vod-aaaaaaaa-e1-s1": "vod-aaaaaaaa-e2-s1", "vod-aaaaaaaa-e8-s2": "vod-aaaaaaaa-e9-s2"}[vid])
    monkeypatch.setattr(iptv_vod, "_shelf_failed", {})
    monkeypatch.setattr(iptv_vod, "_shelf_has", shelf.get)
    monkeypatch.setattr(iptv_vod, "_idle", lambda: True)
    monkeypatch.setattr(iptv_vod, "_nobody_on_account", lambda vid: True)
    monkeypatch.setattr(iptv_vod, "_shelf_trim", lambda keep: None)

    def make(vid, n):
        made.append((vid, n))
        shelf[vid] = (n, iptv_vod.SHELF_N)
    monkeypatch.setattr(iptv_vod, "_make_ahead", make)
    for _ in range(3):
        iptv_vod._shelf_round()
    assert made == [("vod-aaaaaaaa-e2-s1", 5), ("vod-aaaaaaaa-e9-s2", 0)]  # (once each, however many rounds)


def test_a_youtube_film_is_looked_up_once(monkeypatch, tmp_path):
    from app import catalog, kept, youtube
    monkeypatch.setattr(kept, "DB_FILE", tmp_path / "kept.db")
    monkeypatch.setattr(kept, "_db", None, raising=False)
    monkeypatch.setattr(youtube, "_film_failed", {})
    asked = []

    def ids_for(title, series, year):
        asked.append(title)
        if title == "Trasig":
            raise RuntimeError("TMDB is away")
        return {"kind": "movie", "tmdb": 11, "imdb": "tt1"} if title == "Mackan" else None
    monkeypatch.setattr(catalog, "ids_for", ids_for)
    monkeypatch.setattr(youtube, "film_title", lambda t: (t, 1977))
    b = {"vid": "abc", "title": "Mackan", "duration": 6000, "licensed": True}
    assert youtube.film_of(b)["tmdb"] == 11 and youtube.film_of(b)["tmdb"] == 11 and asked == ["Mackan"]
    c = {"vid": "def", "title": "Inte en film", "duration": 6000, "licensed": True}
    assert youtube.film_of(c) is None and youtube.film_of(c) is None and asked == ["Mackan", "Inte en film"]
    d = {"vid": "ghi", "title": "Trasig", "duration": 6000, "licensed": True}
    assert youtube.film_of(d) is None and youtube.film_of(d) is None and asked.count("Trasig") == 1  # (not at every visit)


def test_each_device_keeps_its_wishes(monkeypatch, tmp_path):
    """What one device wants made ready ahead doesn't replace what another asked for (an empty list from a new
    phone wiped the TV's)."""
    import contextvars
    from app import iptv_vod, lock
    monkeypatch.setattr(iptv_vod, "_wishes", [])
    monkeypatch.setattr(iptv_vod, "_wish_by", {})
    monkeypatch.setattr(iptv_vod, "SHELF_FILE", tmp_path / "ready.json")
    monkeypatch.setattr(iptv_vod, "_x18", lambda vid: False)
    who = contextvars.ContextVar("who", default="")
    monkeypatch.setattr(lock, "who", who)

    def at(device, items):
        t = who.set(device)
        try:
            iptv_vod.wish(items)
        finally:
            who.reset(t)
    A = "aaaaaaaa"
    at("tv", [{"id": f"vod-{A}-m1", "at": 60}, {"id": f"vod-{A}-m2", "at": 0}])
    at("phone", [])
    assert [w[0] for w in iptv_vod._wishes] == [f"vod-{A}-m1", f"vod-{A}-m2"]
    at("phone", [{"id": f"vod-{A}-m3", "at": 0}, {"id": f"vod-{A}-m1", "at": 0}])
    assert [w[0] for w in iptv_vod._wishes] == [f"vod-{A}-m3", f"vod-{A}-m1", f"vod-{A}-m2"]  # in turn, the newest word first, each once
    at("tv", [])
    assert [w[0] for w in iptv_vod._wishes] == [f"vod-{A}-m3", f"vod-{A}-m1"]


def test_a_name_with_nothing_to_clean_is_left_as_it_is():
    from app import iptv_vod
    for name, want in (("Bron", ("Bron", None)), ("SE:Trespasses (2025)", ("Trespasses", 2025)), ("4K-NC:Gremlins", ("Gremlins", None)),
                       ("Bron - 2011", ("Bron", 2011)), ("Blade Runner 2049", ("Blade Runner 2049", None)), ("1917", ("1917", None)),
                       ("Spider-Man", ("Spider-Man", None)), ("Bron [4K]", ("Bron", None)), ("Hjälp, vi har köpt en bondgård!", ("Hjälp, vi har köpt en bondgård!", None))):
        assert iptv_vod.clean(name) == want, name


def test_a_shared_channel_and_its_copies(monkeypatch):
    """Two screens on one channel: neither may move on within the list unasked, and a screen that opens another
    copy of the channel the other is on is sent to that copy (a second copy would be a second connection)."""
    import contextvars
    from fastapi import HTTPException
    from app import iptv, iptv_sport, lock
    A = "aaaaaaaa"
    for name in ("_using", "_users", "_watchers", "_held", "_health"):
        monkeypatch.setattr(iptv, name, {})
    monkeypatch.setattr(iptv, "claims", [])
    monkeypatch.setattr(iptv, "taken_hooks", [])
    chans = {f"iptv-000000000{i}": {"id": f"iptv-000000000{i}", "source": A, "name": n, "group": "SE", "url": "", "headers": {}}
             for i, n in ((1, "SVT1 FHD"), (2, "SVT1 HD"), (3, "TV4"))}
    monkeypatch.setattr(iptv, "channels", chans)
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}])
    monkeypatch.setattr(iptv, "guide", {})
    monkeypatch.setattr(iptv, "families", lambda: ({"iptv-0000000001": "iptv-0000000001", "iptv-0000000002": "iptv-0000000001"},
                                                   {"iptv-0000000001": [("iptv-0000000001", "FHD"), ("iptv-0000000002", "HD")]}))
    monkeypatch.setattr(iptv, "_brief", lambda c, now: {"id": c["id"], "name": c["name"]})
    monkeypatch.setattr(iptv_sport, "match_on", lambda cid: None)
    who = contextvars.ContextVar("who", default="")
    monkeypatch.setattr(lock, "who", who)
    tv, phone = "192.168.1.144", "192.168.1.20"

    def at(device, fn, *a):
        t = who.set(device)
        try:
            return fn(*a)
        finally:
            who.reset(t)
    at(tv, iptv.using, "iptv-0000000001")
    d = at(phone, iptv.api_channel, "iptv-0000000002")          # the phone remembers the other copy of the channel
    assert d["instead"] == "iptv-0000000001" and d["same"] and d["busy"]
    assert "instead" not in at(tv, iptv.api_channel, "iptv-0000000002")  # (the TV itself may change copy as it likes)
    at(phone, iptv.using, "iptv-0000000001")                    # both on the same copy now, the phone asked last
    assert at(phone, iptv.api_channel, "iptv-0000000003")["busy"]   # either of them moving on is asked first:
    assert at(tv, iptv.api_channel, "iptv-0000000003")["busy"]      # the other is still watching
    for device in (tv, phone):
        with pytest.raises(HTTPException):
            at(device, iptv.using, "iptv-0000000003")
    at(phone, iptv.left, "iptv-0000000001")                     # the phone leaves: the TV is alone and free to zap
    assert "busy" not in at(tv, iptv.api_channel, "iptv-0000000003")
    at(tv, iptv.using, "iptv-0000000003")


def test_tmdb_ids_are_remembered_through_a_restart(monkeypatch):
    from app import catalog
    asked = []
    monkeypatch.setattr(catalog.tmdb, "api_key", "k", raising=False)
    monkeypatch.setattr(type(catalog.tmdb), "enabled", property(lambda self: True))
    monkeypatch.setattr(catalog, "_ids_of", lambda kind, tid, norm: asked.append(tid) or {"tmdb": tid, "imdb": "tt1", "titles": []})
    monkeypatch.setattr(catalog, "_ids_cache", {})
    assert catalog.ids_for_tmdb("movie", 603, "The Matrix")["imdb"] == "tt1"
    monkeypatch.setattr(catalog, "_ids_cache", {})  # a restart: what was in memory is gone
    assert catalog.ids_for_tmdb("movie", 603, "The Matrix")["imdb"] == "tt1" and asked == [603]
    # "TMDB can't tell" is an answer too, and isn't asked for again either
    said = []
    assert catalog.remembered(("only", "movie", "murha paratiisissa"), lambda: said.append(1)) is None
    monkeypatch.setattr(catalog, "_ids_cache", {})
    assert catalog.remembered(("only", "movie", "murha paratiisissa"), lambda: said.append(1)) is None and said == [1]


def test_a_locked_device_does_not_see_others_jobs(monkeypatch):
    from fastapi import HTTPException
    from app import main, progress
    job = main.Job("", svt_id="vod-9")
    job.info = {"svt_id": "vod-9", "title": "For adults", "is_series": False}
    monkeypatch.setattr(main, "jobs", {job.id: job})
    monkeypatch.setattr(progress, "_hidden", lambda vid: vid == "vod-9")
    assert main.api_queue() == [] and main.eval_list() == []
    with pytest.raises(HTTPException):
        main.get_job(job.id)
    with pytest.raises(HTTPException):
        main._not_for_this_device("vod-9")
    monkeypatch.setattr(progress, "_hidden", lambda vid: False)
    assert [j["id"] for j in main.api_queue()] == [job.id] and main.get_job(job.id) is job


def test_every_request_shares_one_tls_setup():
    """httpx.Client(...) and httpx.get(...) each read the list of certificate authorities again (0.3-1.4 s here):
    for every piece of a channel, every playlist reload, every search. app/net.py makes that once."""
    import re
    from pathlib import Path
    from app import net
    for f in sorted((Path(__file__).parent.parent / "app").glob("*.py")):
        if f.name != "net.py":
            found = re.findall(r"\bhttpx\.(?:Async)?(?:Client|get|post|put|head|stream|request)\(", f.read_text(encoding="utf-8"))
            assert not found, f"{f.name}: {found}"
    a, b = net.client(timeout=5), net.client(timeout=5)
    try:
        t0 = time.perf_counter()
        for _ in range(20):
            net.client(timeout=5).close()
        assert time.perf_counter() - t0 < 1.0 and net.tls() is net.tls()
    finally:
        a.close(), b.close()


def test_a_subtitle_file_that_was_bad_is_not_downloaded_again(tmp_path, monkeypatch):
    """An empty file, a broken zip, a season's pack without the episode: each restart tried it anew, and each
    download counts against the site's daily limit."""
    from app import main

    class Site:
        name, asked = "subdl", 0

        def download(self, file_id):
            Site.asked += 1
            raise main.BadSubtitleFile("SubDL's file was a broken zip.")

    class J:
        cache = tmp_path
    monkeypatch.setattr(main, "provider_of", lambda file_id: Site())
    for _ in range(3):
        with pytest.raises(main.BadSubtitleFile):
            main._file_cues(J(), "abc")
    assert Site.asked == 1
    import os
    note = next(tmp_path.glob("subdl_*.srt"))
    os.utime(note, (time.time() - 90000, time.time() - 90000))   # a day later it is asked for once more
    with pytest.raises(main.BadSubtitleFile):
        main._file_cues(J(), "abc")
    assert Site.asked == 2


def test_a_list_that_says_what_is_on_now_is_kept_at_hand(monkeypatch):
    """The chosen channels took a quarter of a second to make whenever nobody had asked for two minutes, and the
    page was empty meanwhile. Now it is made again by itself each minute for half an hour after it was asked for."""
    from app import quick

    class Req:
        headers = {}
    made = []

    def build():
        made.append(time.time())
        return {"n": len(made)}
    monkeypatch.setattr(quick, "_kept", {})
    monkeypatch.setattr(quick, "_warm", {})
    monkeypatch.setattr(quick, "_warming", [threading.Thread()])  # (the test makes the rounds itself)
    assert json.loads(quick.answer(Req(), ("k",), 1, build, fresh=15, keep=1800, warm=60).body) == {"n": 1}
    assert quick._warm_due(time.time() + 30) == []                # not yet a minute old
    due = quick._warm_due(time.time() + 61)
    assert len(due) == 1 and quick._warm_due(time.time() + 62) == []  # once, while it is being made
    ctx, key, version, b = due[0]
    ctx.run(quick._again, key, version, b)
    assert len(made) == 2
    assert json.loads(quick.answer(Req(), ("k",), 1, build, fresh=15, keep=1800, warm=60).body) == {"n": 2} and len(made) == 2
    assert quick._warm_due(time.time() + quick.WARM_FOR + 1) == [] and not quick._warm   # nobody came back: let go
    quick.answer(Req(), ("k",), 2, build, warm=60)                # what it is made from changed: made at once
    assert len(made) == 3 and quick._warm[("k",)][2] == 2
    now_is = [2]
    quick.answer(Req(), ("v",), 2, build, warm=60, ver=lambda: now_is[0])
    n = len(made)
    assert not [d for d in quick._warm_due(time.time() + 6) if d[1] == ("v",)]   # nothing changed: left alone
    now_is[0] = 3                                                 # the lists were read anew: made again by itself, now
    ctx, key, version, b = [d for d in quick._warm_due(time.time() + 6) if d[1] == ("v",)][0]
    ctx.run(quick._again, key, version, b)
    assert version == 3 and len(made) == n + 1 and quick._kept[("v",)][1] == 3
    quick.answer(Req(), ("v",), 3, build, warm=60, ver=lambda: now_is[0])
    assert len(made) == n + 1                                     # whoever asks next has it at once

    def broken():
        raise ValueError("no")
    quick._warm[("k",)][3] = broken
    del quick._warm[("v",)]
    then = time.time() + 61
    ctx, key, version, b = quick._warm_due(then)[0]
    ctx.run(quick._again, key, version, b)                        # couldn't be made: what is kept stays,
    assert quick._warm_due(then + 5) == [] and len(quick._warm_due(then + 62)) == 1  # and it isn't tried again at once


def test_a_channel_is_answered_while_the_start_still_reads_the_films():
    """A restart took a channel off the TV until the film lists were read (8-16 s of the start). Its playlist and
    pieces need none of them: they are answered at once, and everything else waits until the start is done."""
    from app import main
    mini = FastAPI()

    @mini.get("/iptv/{cid}/index.m3u8")
    def piece(cid: str):
        return {"ok": cid}

    @mini.get("/api/x")
    def other():
        return {"ok": 1}
    mini.add_middleware(main._WaitForStart)
    c = TestClient(mini)
    main._started.clear()
    try:
        t = time.time()
        assert c.get("/iptv/iptv-695b567d15/index.m3u8").status_code == 200 and time.time() - t < 0.5
        for path in ("/api/x", "/iptv/v/index.m3u8"):       # (a film's playlist is not a channel's)
            main._started.clear()
            threading.Timer(0.4, main._started.set).start()
            t = time.time()
            assert c.get(path).status_code == 200 and 0.3 < time.time() - t < 3
    finally:
        main._started.set()
    t = time.time()
    assert c.get("/api/x").status_code == 200 and time.time() - t < 0.3


def test_a_film_s_lines_are_placed_without_reading_the_whole_file_each_time(monkeypatch):
    """While a film is watched its subtitle file is placed again every few seconds, stretch by stretch: the file's
    words were gone through anew for each stretch (0.6 s an hour into a film). Now once for a file."""
    from app import subtitles
    cues = [{"s": 10 + i * 8.0, "e": 13 + i * 8.0, "t": f"karlsson{i} lillebror{i} rooftop{i} propeller"} for i in range(300)]
    heard = [{"s": c["s"] + 4, "e": c["e"] + 4, "t": c["t"]} for c in cues[:120]]
    read = []
    words = subtitles._words
    monkeypatch.setattr(subtitles, "_words", lambda text: read.append(text) or words(text))
    monkeypatch.setattr(subtitles, "_indexed", [])
    first = subtitles.follow(heard, cues)
    n = len(read)
    again = subtitles.follow(heard, cues)
    assert first == again and abs(first[200]["s"] - (cues[200]["s"] + 4)) < 0.5
    assert len(read) - n == n - len(cues)                         # the file's 300 lines were read once, not for each stretch
    other = [dict(c) for c in cues]                               # another file (or the same one read anew): its own words
    assert subtitles.follow(heard, other) == first and len(subtitles._indexed) == 2


def test_the_server_gives_answers_their_turn(monkeypatch):
    import sys
    from app import serve
    was = sys.getswitchinterval()
    try:
        assert serve.quick_turns().startswith("turns after 2 ms") and abs(sys.getswitchinterval() - 0.002) < 1e-6
    finally:
        sys.setswitchinterval(was)


def test_a_stop_in_the_middle_of_a_start_writes_nothing_over_what_was_not_read(tmp_path, monkeypatch):
    """The film lists are read behind the start now, so a stop can come before the categories' facts and the
    posters were read: writing the (empty) ones in memory would wipe months of answers from TMDB."""
    from app import genres
    facts, posters = tmp_path / "genre_facts.json", tmp_path / "posters.json"
    one = {"t": 1.0, "r": 7.5, "v": 900, "g": [18], "c": ["SE"], "k": ["noir"], "y": 1994}
    facts.write_text(json.dumps({"movie:1": one}), encoding="utf-8")
    posters.write_text('{"k": "/p.jpg"}', encoding="utf-8")
    monkeypatch.setattr(genres, "FACTS_FILE", facts)
    monkeypatch.setattr(genres, "_facts", {})
    monkeypatch.setattr(genres, "_read", [])
    monkeypatch.setattr(iptv_vod, "POSTERS_FILE", posters)
    monkeypatch.setattr(iptv_vod, "_posters", {})
    monkeypatch.setattr(iptv_vod, "_posters_read", [])
    genres.stop()
    iptv_vod._posters_save()
    assert json.loads(facts.read_text(encoding="utf-8")) == {"movie:1": one}
    assert json.loads(posters.read_text(encoding="utf-8")) == {"k": "/p.jpg"}
    genres._load()
    iptv_vod._posters_load()
    genres._facts["movie:2"] = one
    genres.stop()
    iptv_vod._posters_save()
    assert set(json.loads(facts.read_text(encoding="utf-8"))) == {"movie:1", "movie:2"}
    genres._stop.clear()


def test_a_list_kept_at_hand_stays_so_while_it_is_made_and_one_per_device(monkeypatch):
    """The round that came while a list was being made for the first time found nothing kept yet and forgot it:
    nothing kept it at hand until it was asked for again. And each channel played gave the device a new list
    (its last channels are part of it) while the old ones were all still made again every minute."""
    from app import quick

    class Req:
        headers = {}
    monkeypatch.setattr(quick, "_kept", {})
    monkeypatch.setattr(quick, "_warm", {})
    monkeypatch.setattr(quick, "_owned", {})
    monkeypatch.setattr(quick, "_warming", [threading.Thread()])  # (the test makes the rounds itself)
    during = []

    def slow():
        during.append(quick._warm_due(time.time()))               # a round comes while it is being made
        return {"ok": 1}
    quick.answer(Req(), ("a", "x"), 1, slow, warm=60, owner="tv")
    assert during == [[]] and ("a", "x") in quick._warm           # still kept at hand
    quick.answer(Req(), ("a", "y"), 1, lambda: {"ok": 2}, warm=60, owner="tv")       # the same device, one more channel played
    assert list(quick._warm) == [("a", "y")]
    quick.answer(Req(), ("a", "y"), 1, lambda: {"ok": 2}, warm=60, owner="phone")    # another device with the same list
    quick.answer(Req(), ("a", "z"), 1, lambda: {"ok": 3}, warm=60, owner="tv")
    assert set(quick._warm) == {("a", "y"), ("a", "z")}           # the phone's is kept
    assert len(quick._warm_due(time.time() + 61)) == 2
    # nobody came back for half an hour: not sent as it was to whoever asks next
    assert quick._warm_due(time.time() + quick.WARM_FOR + 1) == [] and not quick._kept
