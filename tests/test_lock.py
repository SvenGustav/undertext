"""The parental lock: what is for adults isn't listed, found or played until the code is entered on that device."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import iptv, iptv_vod, lock

A = "aaaaaaaa"


@pytest.fixture
def site(monkeypatch, tmp_path):
    def ch(i, name, group):
        return {"id": f"iptv-{i:010d}", "source": A, "name": name, "group": group, "num": i, "url": f"http://x.example/{i}", "headers": {}}
    monkeypatch.setattr(lock, "FILE", tmp_path / "lock.json")
    monkeypatch.setattr(lock, "ROUNDS", 1000)
    monkeypatch.setattr(lock, "_tokens", {})
    monkeypatch.setattr(lock, "_tries", {})
    monkeypatch.setattr(lock, "_age", [None])
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Listan", "kind": "file"}])
    monkeypatch.setattr(iptv, "channels", {})
    cs = iptv._tidy([ch(1, "SE: SVT1 HD", "Sweden - Nationella"), ch(2, "XX| Night Club HD", "XX | FOR ADULT"), ch(3, "UA: Playboy", "Ukraine"),
                     ch(4, "US: Adult Swim", "USA"), ch(5, "UK: Sky Sport+ 18", "United Kingdom - Sky Sports +")], A)
    monkeypatch.setattr(iptv, "channels", {c["id"]: c for c in cs})
    monkeypatch.setattr(iptv, "guide", {})
    monkeypatch.setattr(iptv, "prefs", {"groups": ["Sweden - Nationella", "XX - For Adult", "Ukraine", "USA", "United Kingdom - Sky Sports +"],
                                        "vod": ["m:Movies: Swedish", "m:ADULT +18 PORN"]})
    monkeypatch.setattr(iptv, "save_prefs", lambda: None)
    iptv._changed()
    monkeypatch.setattr(iptv_vod, "movies", {})
    monkeypatch.setattr(iptv_vod, "series", {})
    monkeypatch.setattr(iptv_vod, "cats", {})
    monkeypatch.setattr(iptv_vod, "by_tmdb", {})
    monkeypatch.setattr(iptv_vod, "by_name", {})
    film = lambda s, name, cat: {"s": s, "n": name, "y": 2020, "t": "", "a": s, "c": cat, "x": "mkv", "r": 0, "i": ""}
    iptv_vod._load(A, {"movies": [film(1, "Mackan", "Movies: Swedish"), film(2, "Nattfilm", "ADULT +18 PORN"), film(3, "xXx", "Movies: Action")], "series": []})
    monkeypatch.setattr(iptv_vod, "film_info", lambda vid: {"id": vid})
    app = FastAPI()
    for r in (iptv.router, iptv_vod.router, lock.router):
        app.include_router(r)
    app.add_middleware(lock.Middleware)
    yield lambda: TestClient(app)
    iptv._changed()


def _names(client, **params):
    return [c["name"] for c in client.get("/api/iptv/channels", params=params).json()["channels"]]


def test_what_counts_as_for_adults():
    assert lock.adult_group("XX - For Adult") and lock.adult_group("ADULT +18 PORN") and lock.adult_group("XXX") and lock.adult_group("Adults 18+")
    assert not lock.adult_group("United Kingdom - Sky Sports +") and not lock.adult_group("Movies: Action") and not lock.adult_group("USA - B1G+")
    assert lock.adult_channel("UA: Blue Hustler", "Ukraine") and lock.adult_channel("UA: Playboy", "Ukraine")
    assert not lock.adult_channel("US: Adult Swim", "USA") and not lock.adult_channel("UK: Sky Sport+ 18", "x")
    assert not lock.adult_channel("24/7-MY| Ajari Playboy Itu", "24/7 - Malasia") and not lock.adult_channel("PL: RMF Maxxx", "Radio")


def test_locked_until_the_code_is_entered_on_that_device(site):
    kid, parent = site(), site()
    assert kid.get("/api/lock").json() == {"set": False, "open": False, "age": 0}
    assert _names(kid) == ["SVT1", "Adult Swim", "Sky Sport+ 18"] == _names(kid, pick=1)
    assert _names(kid, q="night") == [] and _names(kid, q="playboy") == []
    assert kid.get("/api/iptv/channel/iptv-0000000002").status_code == 404        # not its page
    assert kid.get("/iptv/iptv-0000000002/index.m3u8").status_code == 404         # not its stream
    groups = lambda c: [g["name"] for k in c.get("/api/iptv/prefs").json()["countries"] for g in k["groups"]]
    assert groups(kid) == ["Sweden - Nationella", "United Kingdom - Sky Sports +", "USA"]   # ("Ukraine" has nothing else here)
    # films: not in the categories to choose, the rows, a search, or by their address
    assert [c["name"] for c in kid.get("/api/iptv/prefs").json()["vod_cats"]] == ["Movies: Action", "Movies: Swedish"]
    assert kid.get("/api/iptv/prefs").json()["vod"] == ["m:Movies: Swedish"]
    assert [r["key"] for r in kid.get("/api/iptv/vod/rows").json()] == ["m:Movies: Swedish"]
    assert kid.get("/api/iptv/vod/cat", params={"key": "m:ADULT +18 PORN"}).status_code == 404
    assert [c["title"] for c in kid.get("/api/iptv/vod/search", params={"q": "natt"}).json()] == []
    assert [c["title"] for c in kid.get("/api/iptv/vod/search", params={"q": "xxx"}).json()] == ["xXx"]   # (an action film)
    assert kid.get(f"/api/iptv/film/vod-{A}-m2").status_code == 404 and kid.get(f"/api/iptv/film/vod-{A}-m1").status_code == 200
    assert kid.get(f"/iptv/v/vod-{A}-m2/index.m3u8").status_code == 404

    # no code chosen: nothing opens it
    assert kid.post("/api/lock/open", json={"pin": ""}).status_code == 400
    assert parent.post("/api/lock/pin", json={"new": "12"}).status_code == 400          # four to eight digits
    assert parent.post("/api/lock/pin", json={"new": "4321"}).json() == {"set": True, "open": False, "age": 0}
    assert parent.post("/api/lock/open", json={"pin": "1111"}).status_code == 403
    assert parent.post("/api/lock/open", json={"pin": "4321"}).json() == {"set": True, "open": True, "age": 0}
    assert parent.get("/api/lock").json() == {"set": True, "open": True, "age": 0} and kid.get("/api/lock").json() == {"set": True, "open": False, "age": 0}
    assert _names(parent) == ["SVT1", "Night Club", "Playboy", "Adult Swim", "Sky Sport+ 18"]
    assert "XX - For Adult" in groups(parent)
    assert parent.get("/api/iptv/channel/iptv-0000000002").status_code == 200
    assert [r["key"] for r in parent.get("/api/iptv/vod/rows").json()] == ["m:Movies: Swedish", "m:ADULT +18 PORN"]
    assert [c["title"] for c in parent.get("/api/iptv/vod/search", params={"q": "natt"}).json()] == ["Nattfilm"]
    assert parent.get(f"/api/iptv/film/vod-{A}-m2").status_code == 200
    assert _names(kid) == ["SVT1", "Adult Swim", "Sky Sport+ 18"]                    # still closed for the other device

    # a locked device saving its choice of groups doesn't take away what it was never shown
    kid.put("/api/iptv/prefs", json={"groups": ["Sweden - Nationella"], "vod": ["m:Movies: Swedish"]})
    assert iptv.prefs["groups"] == ["Sweden - Nationella", "XX - For Adult"] and iptv.prefs["vod"] == ["m:Movies: Swedish", "m:ADULT +18 PORN"]

    assert parent.post("/api/lock/close").json() == {"set": True, "open": False, "age": 0}
    assert _names(parent) == ["SVT1", "Adult Swim", "Sky Sport+ 18"]

    # changing the code needs the old one, and locks every device again
    assert parent.post("/api/lock/open", json={"pin": "4321"}).status_code == 200
    assert kid.post("/api/lock/pin", json={"old": "0000", "new": "9999"}).status_code == 403
    assert parent.post("/api/lock/pin", json={"old": "4321", "new": "8765"}).status_code == 200
    assert parent.get("/api/lock").json() == {"set": True, "open": False, "age": 0}
    assert parent.post("/api/lock/open", json={"pin": "4321"}).status_code == 403
    assert parent.post("/api/lock/open", json={"pin": "8765"}).status_code == 200


def test_guessing_the_code_is_slowed_down(site):
    c = site()
    c.post("/api/lock/pin", json={"new": "4321"})
    assert [c.post("/api/lock/open", json={"pin": str(1000 + i)}).status_code for i in range(6)] == [403] * 5 + [429]
    assert c.post("/api/lock/open", json={"pin": "4321"}).status_code == 429       # even the right one waits now
    lock._tries.clear()
    assert c.post("/api/lock/open", json={"pin": "4321"}).status_code == 200


def test_what_runs_by_itself_runs_locked(site):
    site()
    assert iptv_vod.chosen_cats() == ["m:Movies: Swedish"] and iptv_vod.chosen_cats(shown=True) == ["m:Movies: Swedish"]
    assert iptv_vod._items("m:ADULT +18 PORN") == [] and ("m", "nattfilm") not in iptv_vod.by_name
    iptv_vod.wish([{"id": f"vod-{A}-m2", "at": 0}, {"id": f"vod-{A}-m1", "at": 12}])
    assert iptv_vod._wishes == [[f"vod-{A}-m1", 2]]
