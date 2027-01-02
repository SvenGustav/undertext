import json
import threading
from pathlib import Path

import pytest

from app import iptv, iptv_vod


@pytest.mark.parametrize("raw, want", [
    ("Mackan (2020)", ("Mackan", 2020)),
    ("SE:Trespasses (2025)", ("Trespasses", 2025)),
    ("Skurkarnas skurk - 2026", ("Skurkarnas skurk", 2026)),
    ("Teenage Mutant Ninja Turtles: Mutant Mayhem (SE)", ("Teenage Mutant Ninja Turtles: Mutant Mayhem", None)),
    ("Blade Runner 2049", ("Blade Runner 2049", None)),
    ("Spider-Man - Across the Spider-Verse", ("Spider-Man - Across the Spider-Verse", None)),
])
def test_clean(raw, want):
    assert iptv_vod.clean(raw) == want
    assert iptv_vod.clean(want[0]) == (want[0], None)  # cleaning twice changes nothing


def test_labels():
    assert iptv_vod.label("Movies: Swedish", "m") == "Svenska filmer"
    assert iptv_vod.label("Movies: Swedish Kids", "m") == "Svenska barnfilmer"
    assert iptv_vod.label("Series: Nordic HBO", "s") == "Nordiska serier: HBO"
    assert iptv_vod.label("Series: Julkalender (SE)", "s") == "Julkalendrar"
    assert iptv_vod.label("Movies: Horror", "m") == "Skräck – filmer"


def test_channel_names_and_countries():
    assert iptv.clean_name("SE: SE Sport FHD") == "SE Sport FHD"
    assert iptv.clean_name("|UK| Sky Sports Main Event") == "Sky Sports Main Event"
    assert iptv.clean_name("SVT1 HD") == "SVT1 HD"
    assert iptv.country_of("United Kingdom - Sky Sports +") == "United Kingdom"
    assert iptv.country_of("Sverige") == "Sverige"


def test_default_groups(monkeypatch):
    groups = ["Sweden - Sport", "Sweden - Barn", "Norway - Viaplay", "United Kingdom - Sport", "United Kingdom - Championship",
              "United Kingdom - BBC Red Button", "United Kingdom - Entertainment", "United Kingdom", "Denmark - Sport", "USA - Sports"]
    monkeypatch.setattr(iptv, "channels", {str(i): {"id": str(i), "group": g} for i, g in enumerate(groups)})
    monkeypatch.setattr(iptv, "prefs", {})
    assert iptv.default_groups() == ["Norway - Viaplay", "Sweden - Barn", "Sweden - Sport", "United Kingdom - BBC Red Button",
                                     "United Kingdom - Championship", "United Kingdom - Sport"]
    assert iptv.chosen_groups() == set(iptv.default_groups())
    monkeypatch.setattr(iptv, "prefs", {"groups": ["USA - Sports"]})
    assert iptv.chosen_groups() == {"USA - Sports"}


def test_ids():
    assert iptv_vod.is_vod("vod-0a1b2c3d-m56823")
    assert iptv_vod.is_vod("vod-0a1b2c3d-e359795-s13985")
    assert not iptv_vod.is_vod("iptv-0a1b2c3d-1")
    assert not iptv_vod.is_vod("vod-0a1b2c3d-m56823/../x")


def test_playlist_covers_the_film(monkeypatch):
    monkeypatch.setattr(iptv_vod, "play_info", lambda vid, **k: {"duration": 20.5})
    text = iptv_vod.vod_playlist("vod-0a1b2c3d-m1").body.decode()
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in text and text.rstrip().endswith("#EXT-X-ENDLIST")
    assert [l for l in text.splitlines() if l.startswith("#EXTINF")] == ["#EXTINF:6.000,"] * 3 + ["#EXTINF:2.500,"]
    assert [l for l in text.splitlines() if l.endswith(".ts")] == ["0.ts", "1.ts", "2.ts", "3.ts"]


def test_copies_of_a_channel_are_one(monkeypatch):
    names = ["SE: SVT 1 FHD", "SE: SVT 1 HD", "SE: SVT 1", "SE: SVT 2 HD", "SE: TV4 Sweden UHD", "SE: TV4",
             "SE: TV4 Fotboll FHD (T2)", "SE: TV4 Fotboll FHD", "SE: Viaplay Golf FHD [Live During Events Only]", "SE: Viaplay Golf",
             "UK: Sky Sport Main Events HD", "UK: Sky Sport Main Event FHD P50", "UK: Sky Sport PL HD", "UK: Sky Sport Premier League FHD"]
    chans = {str(i): {"id": str(i), "name": n, "group": "G", "source": "s", "num": i} for i, n in enumerate(names)}
    chans["99"] = {"id": "99", "name": "SE: SVT 1 HD", "group": "Other", "source": "s", "num": 99}  # another group: its own
    monkeypatch.setattr(iptv, "channels", chans)
    monkeypatch.setattr(iptv, "_fam", {"gen": 1, "built": -1, "of": {}, "members": {}})  # put back afterwards
    of, members = iptv.families()
    order = lambda first: [(chans[m]["name"].split(": ", 1)[1], label) for m, label in members[first]]
    assert order(of["1"]) == [("SVT 1 FHD", "FHD"), ("SVT 1 HD", "HD"), ("SVT 1", "Standard")]
    assert order(of["5"]) == [("TV4", "Standard"), ("TV4 Sweden UHD", "UHD")]  # 4K is heavy: last
    assert order(of["6"]) == [("TV4 Fotboll FHD", "FHD"), ("TV4 Fotboll FHD (T2)", "FHD · reserv 2")]
    assert order(of["8"])[0] == ("Viaplay Golf", "Standard")  # "only live during events": last
    assert of["10"] == of["11"] and of["12"] == of["13"]
    assert of["99"] == "99" and of["3"] == "3"
    assert iptv._brief(chans[of["1"]], 0)["name"] == "SVT 1" and iptv._brief(chans[of["1"]], 0)["copies"] == 3
    assert iptv._brief(chans["5"], 0)["name"] == "TV4"


def test_poster_sizes():
    assert iptv_vod.img("https://image.tmdb.org/t/p/w600_and_h900_bestv2/abc.jpg") == "https://image.tmdb.org/t/p/w342/abc.jpg"
    assert iptv_vod.img("https://image.tmdb.org/t/p/w600_and_h900_bestv2") == ""  # no picture in the address
    assert iptv_vod.img("https://other.example/p.jpg") == "https://other.example/p.jpg"
    assert iptv_vod.img("") == ""


def test_poster_choice_and_search(monkeypatch):
    v = iptv_vod
    monkeypatch.setattr(v, "_posters", {})
    own = {"i": "https://image.tmdb.org/t/p/w600_and_h900_bestv2/abc.jpg"}
    assert v._poster("k1", own) == ("https://image.tmdb.org/t/p/w342/abc.jpg", "/api/iptv/poster/k1?skip=1")
    assert v._poster("k2", {"i": ""}) == ("/api/iptv/poster/k2", "")      # none in the list: the server looks
    v._posters["k3"] = [0, "https://image.tmdb.org/t/p/w342/found.jpg"]
    assert v._poster("k3", {"i": ""})[0].endswith("found.jpg")
    v._posters["k4"] = [0, "", 2]
    assert v._poster("k4", {"i": ""}) == ("", "")                        # nothing anywhere: the title card

    asked = []
    def search(kind, q):
        asked.append((kind, q))
        return [{"title": "Wonder Park", "release_date": "2019-03-15", "poster_path": "/wp.jpg"}] if q == "Wonder Park" else []
    monkeypatch.setattr(v.tmdb, "search", search)
    assert v._search_poster("movie", "Wonder Park (Swedish)", None).endswith("/wp.jpg")
    assert ("movie", "Wonder Park") in asked
    assert v._search_poster("movie", "Wonder Park", 2001) == ""          # wrong year: not taken
    assert v._search_poster("tv", "?", None) == "" and ("tv", "?") not in asked


def test_quality_tags_stripped():
    assert iptv_vod.clean("4K-NC:Gremlins")[0] == "Gremlins"
    assert iptv_vod.clean("HD | Beck 08 - Spår i Mörker")[0] == "Beck 08 - Spår i Mörker"
    assert iptv_vod.clean("M3GAN (2022)") == ("M3GAN", 2022)


def test_tracks_from_ffmpeg_report():
    """The encoder's own report stands in for a separate read of the film (the account has one connection)."""
    from app import iptv_vod
    dump = """  Metadata:
    title           : A film
  Duration: 01:48:06.08, start: 0.000000, bitrate: 4201 kb/s
  Stream #0:0[0x1](und): Video: h264 (Main), yuv420p(progressive), 3840x2160 [SAR 1:1 DAR 16:9], 25 fps
  Stream #0:1(eng): Audio: aac (LC), 48000 Hz, stereo, fltp
  Stream #0:2(swe): Audio: ac3, 48000 Hz, 5.1(side), fltp, 384 kb/s (default)
  Stream #0:3(swe): Subtitle: subrip (srt)
    Metadata:
      title           : Svenska""".splitlines()
    pr = iptv_vod._from_dump(dump)
    assert pr["duration"] == 6486.08 and pr["audio"] == 1 and pr["language"] == "sv" and pr["height"] == 2160
    assert pr["texts"] == [{"index": 3, "codec": "subrip", "lang": "sv", "title": "Svenska"}]
    assert iptv_vod._from_dump(["  Metadata:"]) is None


def test_svt_plays_what_it_has_too(monkeypatch):
    """A film in the IPTV list that SVT Play also has is shown as SVT's (with the list's poster), once; the rest stay
    the list's, and A–Ö gets only those."""
    from app import catalog
    v = iptv_vod
    svt = {"/video/abc/borg": {"svt": {"title": "Borg", "byline": "Svensk långfilm från 2017", "svt_type": "Single",
                                       "img": ["1", "2"], "id": "x1"},
                               "tmdb": {"kind": "movie", "id": 395834, "rating": 7.0, "votes": 900}}}
    monkeypatch.setattr(catalog, "_items", svt)
    monkeypatch.setattr(catalog, "_twins", [0.0, {}])
    monkeypatch.setattr(v, "_posters", {})
    films = {"vod-aaaaaaaa-m1": {"s": 1, "n": "Borg", "y": 2017, "i": "http://p/borg.jpg", "c": "Movies: Swedish", "t": "395834", "a": 2, "r": 7, "src": "aaaaaaaa"},
             "vod-aaaaaaaa-m2": {"s": 2, "n": "Sune", "y": 2018, "i": "http://p/sune.jpg", "c": "Movies: Swedish", "t": "5", "a": 1, "r": 6, "src": "aaaaaaaa"}}
    monkeypatch.setattr(v, "movies", films)
    monkeypatch.setattr(v, "series", {})
    monkeypatch.setattr(v, "cats", {"m:Movies: Swedish": {"key": "m:Movies: Swedish", "name": "Movies: Swedish", "kind": "m", "label": "Svenska filmer", "count": 2}})
    monkeypatch.setattr(v, "chosen_cats", lambda: ["m:Movies: Swedish"])
    borg, sune = v._items("m:Movies: Swedish")
    assert borg["src"] == "svt" and borg["path"] == "/video/abc/borg" and borg["portrait"] == "http://p/borg.jpg"
    assert borg["k"] == "movie:395834" == catalog.key_of("/video/abc/borg") and borg["iptv"] == "vod-aaaaaaaa-m1"
    assert sune["src"] == "iptv" and sune["k"] == "movie:5" and sune["href"] == "#/iptv/film/vod-aaaaaaaa-m2"
    assert [x["title"] for x in v.api_ao()] == ["Sune"]


def test_a_copy_without_tmdb_id_borrows_its_twins(monkeypatch):
    v = iptv_vod
    monkeypatch.setattr(v, "movies", {}); monkeypatch.setattr(v, "series", {})
    monkeypatch.setattr(v, "cats", {}); monkeypatch.setattr(v, "by_tmdb", {}); monkeypatch.setattr(v, "by_name", {})
    v._load("aaaaaaaa", {"movies": [
        {"s": 1, "n": "Borg vs McEnroe", "y": None, "i": "", "c": "Movies: Swedish", "t": "", "a": 1, "r": 0},
        {"s": 2, "n": "Borg vs McEnroe", "y": 2017, "i": "", "c": "Movies: Nordic", "t": "397538", "a": 1, "r": 0},
        {"s": 3, "n": "Hel", "y": 2001, "i": "", "c": "Movies: Nordic", "t": "11", "a": 1, "r": 0},
        {"s": 4, "n": "Hel", "y": 2019, "i": "", "c": "Movies: Nordic", "t": "12", "a": 1, "r": 0},
        {"s": 5, "n": "Hel", "y": None, "i": "", "c": "Movies: Swedish", "t": "", "a": 1, "r": 0}], "series": []})
    assert v.tmdb_id("m", v.movies["vod-aaaaaaaa-m1"]) == "397538"
    assert v.tmdb_id("m", v.movies["vod-aaaaaaaa-m5"]) == ""  # two different films called Hel: no guess


def test_tmdb_id_zero_is_none(monkeypatch):
    monkeypatch.setattr(iptv_vod, "by_name", {})
    assert iptv_vod.tmdb_id("s", {"t": "0", "n": "Okänd"}) == ""


# ---------------------------------------------------------------- the same film in a second list

A, B = "aaaaaaaa", "bbbbbbbb"


def _two_lists(monkeypatch):
    def film(src, s, name, t="", y=2020, a=1):
        return {"s": s, "n": name, "y": y, "t": t, "a": a, "src": src, "c": "Movies", "x": "mkv", "r": 0, "i": ""}
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}, {"id": B, "name": "Andra", "kind": "xtream"}])
    monkeypatch.setattr(iptv, "_health", {})
    import contextvars
    from app import lock
    monkeypatch.setattr(lock, "who", contextvars.ContextVar("who", default="192.168.1.9"))  # the device these tests ask from
    for name in ("_held", "_watchers", "_users"):
        monkeypatch.setattr(iptv, name, {})
    monkeypatch.setattr(iptv_vod, "movies", {
        f"vod-{A}-m1": film(A, 1, "Mackan", "100"), f"vod-{B}-m7": film(B, 7, "Mackan", "100"), f"vod-{B}-m8": film(B, 8, "Mackan", "100", a=5),
        f"vod-{A}-m2": film(A, 2, "Utan nummer"), f"vod-{B}-m9": film(B, 9, "utan nummer"), f"vod-{B}-m10": film(B, 10, "Utan nummer", y=1999),
        f"vod-{A}-m3": film(A, 3, "Bara här", "300")})
    monkeypatch.setattr(iptv_vod, "series", {f"ser-{A}-5": film(A, 5, "Serien", "500"), f"ser-{B}-6": film(B, 6, "Serien", "500")})
    monkeypatch.setattr(iptv_vod, "by_name", {})
    ep = lambda src, i, ser, sn, en, **kw: {"video": f"vod-{src}-e{i}-s{ser}", "sn": sn, "en": en, **kw}
    monkeypatch.setattr(iptv_vod, "_info", {
        f"ser-{A}-5": (0, {"seasons": [{"episodes": [ep(A, 11, 5, 1, 1), ep(A, 12, 5, 1, 2), ep(A, 13, 5, 1, 3, loose=True)]}], "also": []}),
        f"ser-{B}-6": (9e12, {"id": f"ser-{B}-6", "seasons": [{"episodes": [ep(B, 21, 6, 1, 1), ep(B, 22, 6, 1, 2)]}], "also": []})})


def _fail(sid, times=2):
    for _ in range(times):
        iptv.note_list(sid, "catalogue", False, hard=True)


def test_the_same_film_in_the_other_list(monkeypatch):
    _two_lists(monkeypatch)
    assert iptv_vod.twin(f"vod-{A}-m1") == f"vod-{B}-m8"      # by TMDB id: the newest copy there
    assert iptv_vod.twin(f"vod-{A}-m2") == f"vod-{B}-m9"      # no id: by name and year
    assert iptv_vod.twin(f"vod-{A}-m3") is None
    assert iptv_vod.twin(f"ser-{A}-5") == f"ser-{B}-6"
    assert iptv_vod.twin(f"vod-{A}-e12-s5") == f"vod-{B}-e22-s6"   # the same episode number
    assert iptv_vod.twin(f"vod-{A}-e13-s5") is None              # (its number isn't known)
    assert iptv_vod.twin(f"vod-{A}-e99-s5") is None
    _fail(B)
    assert iptv_vod.twin(f"vod-{A}-m1") is None                # (the other list is down as well)


def test_a_film_plays_from_the_other_list_only_while_its_own_is_down(monkeypatch):
    _two_lists(monkeypatch)
    monkeypatch.setattr(iptv_vod, "stop_others", lambda vid: None)
    monkeypatch.setattr(iptv_vod, "play_info", lambda vid, **k: {"stream": vid})
    monkeypatch.setattr(iptv_vod, "film_info", lambda vid: {"id": vid})
    assert iptv_vod.api_play(f"vod-{A}-m1") == {"stream": f"vod-{A}-m1"}
    assert iptv_vod.api_film(f"vod-{A}-m1")["id"] == f"vod-{A}-m1"
    _fail(A, 1)
    assert not iptv.down(A) and iptv_vod.api_play(f"vod-{A}-m1") == {"stream": f"vod-{A}-m1"}  # (once is a hiccup)
    _fail(A, 1)
    assert iptv.down(A)
    assert iptv_vod.api_play(f"vod-{A}-m1") == {"instead": f"vod-{B}-m8"}
    assert iptv_vod.api_play(f"vod-{A}-e11-s5") == {"instead": f"vod-{B}-e21-s6"}
    assert iptv_vod.api_film(f"vod-{A}-m1")["id"] == f"vod-{B}-m8"
    assert iptv_vod.api_series(f"ser-{A}-5")["id"] == f"ser-{B}-6"
    assert iptv_vod.api_play(f"vod-{A}-m3") == {"stream": f"vod-{A}-m3"}  # only this list has it: tried as it is
    iptv.note_list(A, f"vod-{A}-m3", True)  # it answered: the list is back
    assert iptv_vod.api_play(f"vod-{A}-m1") == {"stream": f"vod-{A}-m1"}


def test_two_lists_fill_one_row_and_a_title_is_there_once(monkeypatch):
    t = iptv_vod.tidy_cat
    assert t("[SW] SWEDISH MOVIES", "m") == "Movies: Swedish" and t("[SW] SERIES", "s") == "Series: Swedish"
    assert t("[SW] NETFLIX", "s") == "Series: Swedish Netflix" and t("[SC] NORDIC KIDS MOVIES", "m") == "Movies: Nordic Kids"
    assert t("[DK] DANISH MOVIES", "m") == "Movies: Danish" and t("[EN] NEW RELEASES", "m") == "[EN] NEW RELEASES"
    assert t("Movies: Swedish", "m") == "Movies: Swedish" and iptv_vod.label(t("[SW] NETFLIX", "s"), "s") == "Svenska serier: Netflix"
    for name in ("movies", "series", "cats", "by_tmdb", "by_name"):
        monkeypatch.setattr(iptv_vod, name, {})
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}, {"id": B, "name": "Andra", "kind": "xtream"}])
    monkeypatch.setattr(iptv_vod.catalog, "svt_twin", lambda kind, tid: None)
    f = lambda s, name, cat, t="", a=1, y=2020: {"s": s, "n": name, "y": y, "t": t, "a": a, "c": cat, "x": "mkv", "r": 0, "i": ""}
    iptv_vod._load(A, {"movies": [f(1, "Mackan", "Movies: Swedish", "100", a=3), f(2, "Utan nummer", "Movies: Swedish", a=2), f(3, "Bara första", "Movies: Swedish", a=1),
                                  f(4, "Mackan", "Movies: Swedish", "100", a=4)],
                       "series": [f(5, "Serien", "Series: Swedish", "500", a=1), f(6, "Serien", "Series: Swedish", "500", a=2)]})
    iptv_vod._load(B, {"movies": [f(7, "Mackan", "[SW] SWEDISH MOVIES", a=9), f(8, "utan nummer", "[SW] SWEDISH MOVIES", a=8), f(9, "Bara andra", "[SW] SWEDISH MOVIES", a=7)],
                       "series": [f(10, "Serien", "[SW] SERIES", "500", a=9), f(11, "Bara andra", "[SW] SERIES", a=1)]})
    ids = lambda key: [c["id"] for c in iptv_vod._items(key)]
    # newest first; the film both lists have is the first list's copy, standing where the newest copy stood
    assert ids("m:Movies: Swedish") == [f"vod-{A}-m4", f"vod-{A}-m2", f"vod-{B}-m9", f"vod-{A}-m3"]
    # a series: the first list's two entries stay two, the second list's copy of it isn't a third
    assert ids("s:Series: Swedish") == [f"ser-{A}-6", f"ser-{A}-5", f"ser-{B}-11"]
    assert "m:[SW] SWEDISH MOVIES" not in iptv_vod.cats and iptv_vod.cats["m:Movies: Swedish"]["count"] == 7


def test_a_title_without_a_number_is_found_by_its_name_and_a_kids_row_holds_only_kids_films(monkeypatch, tmp_path):
    from app import genres
    assert iptv_vod.tidy_cat("[SW] SWEED", "m") == "Movies: Swedish"
    for name in ("movies", "series", "cats", "by_tmdb", "by_name", "_found"):
        monkeypatch.setattr(iptv_vod, name, {})
    monkeypatch.setattr(iptv_vod, "FOUND_FILE", tmp_path / "found.json")
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}])
    monkeypatch.setattr(iptv_vod.catalog, "svt_twin", lambda kind, tid: None)
    f = lambda s, name, cat, t="": {"s": s, "n": name, "y": None, "t": t, "a": s, "c": cat, "x": "mkv", "r": 0, "i": ""}
    iptv_vod._load(A, {"movies": [f(1, "I Rymden Finns Inga Känslor", "Movies: Swedish Kids"), f(2, "Bamse", "Movies: Swedish Kids", "20"),
                                  f(3, "Okänd film", "Movies: Swedish Kids"), f(4, "Mackan", "Movies: Swedish", "40")], "series": []})
    asked = []

    class Tmdb:
        enabled = True

        def search(self, kind, q):
            asked.append((kind, q))
            return [{"id": 7, "title": "I rymden finns inga känslor (kortfilm)", "original_language": "sv"},
                    {"id": 8, "title": "Simple Simon", "original_title": "I rymden finns inga känslor", "original_language": "en", "release_date": "1990-01-01"},
                    {"id": 9, "title": "I rymden finns inga känslor", "original_language": "sv", "release_date": "2010-09-03"}] if "rymden" in q.lower() else []
    monkeypatch.setattr(iptv_vod, "tmdb", Tmdb())
    m = iptv_vod.movies
    assert iptv_vod.tmdb_id("m", m[f"vod-{A}-m1"]) == ""
    # exactly this name, and of two such the one in the category's language
    assert iptv_vod.find_id("m", "I Rymden Finns Inga Känslor", None, "Movies: Swedish Kids") == "9"
    assert iptv_vod.find_id("m", "I Rymden Finns Inga Känslor", 1990, "Movies: Swedish Kids") == "8"       # (of that year)
    assert iptv_vod.find_id("m", "Okänd film", None) == "" and iptv_vod.find_id("m", "Okänd film", None) == ""
    assert len(asked) == 3 and json.loads((tmp_path / "found.json").read_text(encoding="utf-8"))   # asked once each, and kept
    assert iptv_vod.tmdb_id("m", m[f"vod-{A}-m1"]) == "9"
    # what TMDB knows of it says whether it is a film for children
    monkeypatch.setattr(genres, "_facts", {"movie:9": {"g": [35, 18]}, "movie:20": {"g": [16, 10751]}})
    ids = lambda key: [c["id"] for c in iptv_vod._items(key)]
    assert ids("m:Movies: Swedish Kids") == [f"vod-{A}-m3", f"vod-{A}-m2"]        # (nothing known of "Okänd film": it stays)
    assert ids("m:Movies: Swedish") == [f"vod-{A}-m4", f"vod-{A}-m1"]
    assert iptv_vod.shown_cat("m", m[f"vod-{A}-m2"], [35]) == "Movies: Swedish" and iptv_vod.shown_cat("m", m[f"vod-{A}-m4"]) == "Movies: Swedish"
    # a children's film TMDB calls neither family nor animation stays ("Scooby-Doo", a Disney Channel film), a dark one doesn't
    stays = lambda g: iptv_vod.shown_cat("m", m[f"vod-{A}-m2"], g) == "Movies: Swedish Kids"
    assert stays([9648, 12, 35]) and stays([35, 10402, 10770]) and stays([12, 18, 14]) and not stays([12, 27]) and not stays([35, 18])


def test_each_list_serves_a_viewer_of_its_own(monkeypatch):
    import time
    _two_lists(monkeypatch)
    monkeypatch.setattr(iptv, "channels", {"iptv-0000000001": {"id": "iptv-0000000001", "source": A, "name": "SVT1", "group": "Sweden"}})
    monkeypatch.setattr(iptv, "_using", {})
    monkeypatch.setattr(iptv_vod, "play_info", lambda vid, **k: {"stream": vid})

    class Run:
        def __init__(self, vid):
            self.vid, self.stolen, self.proc, self.dead = vid, False, self, False

        def running(self):
            return not self.dead

        def halt(self):
            self.dead = True
    runs = {v: Run(v) for v in (f"vod-{A}-m2", f"vod-{B}-m9", f"vod-{A}-m3")}
    monkeypatch.setattr(iptv_vod, "_runs", runs)
    # a film starting stops the other film of its own list, not the one another viewer has from the other list
    assert iptv_vod.api_play(f"vod-{A}-m3") == {"stream": f"vod-{A}-m3"}
    assert runs[f"vod-{A}-m2"].dead and runs[f"vod-{A}-m2"].stolen and not runs[f"vod-{B}-m9"].dead and not runs[f"vod-{A}-m3"].dead
    # a channel of the first list is on another screen: a film both lists have plays from the second
    iptv._using["iptv-0000000001"] = time.time()
    assert iptv_vod.api_play(f"vod-{A}-m1") == {"instead": f"vod-{B}-m8"}
    assert iptv_vod.api_play(f"vod-{A}-m3") == {"busy": "SVT1"}                  # only the first list has it: the viewer is asked
    assert iptv_vod.api_play(f"vod-{A}-m3", force=1) == {"stream": f"vod-{A}-m3"}  # (and said yes)
    iptv._using[f"vod-{B}-m9"] = time.time()                                      # (the second list is taken too)
    assert iptv_vod.api_play(f"vod-{A}-m1") == {"busy": "SVT1"}
    # a paused film that still reads gives its list up when a channel of that list is wanted, another list's film doesn't
    runs = {v: Run(v) for v in (f"vod-{A}-m2", f"vod-{B}-m9")}
    monkeypatch.setattr(iptv_vod, "_runs", runs)
    monkeypatch.setattr(iptv, "_using", {f"vod-{A}-m2": time.time() - 60, f"vod-{B}-m9": time.time() - 60})
    iptv_vod.film_yield("iptv-0000000001")
    assert runs[f"vod-{A}-m2"].dead and not runs[f"vod-{B}-m9"].dead
    runs[f"vod-{A}-m2"].dead = False
    iptv._using[f"vod-{A}-m2"] = time.time()                                      # (being watched: it keeps its connection)
    iptv_vod.film_yield("iptv-0000000001")
    assert not runs[f"vod-{A}-m2"].dead


def test_a_search_needs_no_swedish_letters_and_an_age_limit_keeps_titles_from_a_locked_device(monkeypatch, tmp_path):
    from app import lock, quick
    assert quick.fold("Jönssonligan & Mäster Åke – Blåbärsfälten") == "jonssonligan & master ake – blabarsfalten"
    ix = quick.Index(["ronja rovardotter", "jonssonligan", "the jonsson gang", ""])
    assert ix.find(["jonsson"]) == [1, 2] and ix.find(["gang", "jonsson"]) == [2] and ix.find(["x"]) == [] and ix.find([]) == []
    assert quick.Index([]).find(["a"]) == []

    def film(s, name, t, c="Movies: Swedish", a=1):
        return {"s": s, "n": name, "y": 2020, "t": t, "a": a, "src": A, "c": c, "x": "mkv", "r": 0, "i": "", "x18": False}
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}])
    monkeypatch.setattr(iptv, "prefs", {"vod": ["m:Movies: Swedish"]})
    monkeypatch.setattr(iptv_vod, "movies", {f"vod-{A}-m1": film(1, "Jönssonligan på Mallorca", "100", a=3), f"vod-{A}-m2": film(2, "Mördaren", "200", a=2),
                                             f"vod-{A}-m3": film(3, "Okänd ålder", "300")})
    monkeypatch.setattr(iptv_vod, "series", {})
    monkeypatch.setattr(iptv_vod, "by_name", {})
    monkeypatch.setattr(iptv_vod, "cats", {"m:Movies: Swedish": {"key": "m:Movies: Swedish", "name": "Movies: Swedish", "kind": "m", "label": "Svenska filmer", "count": 3, "x18": False}})
    monkeypatch.setattr(iptv_vod, "_posters", {})
    names = lambda q: [c["title"] for c in iptv_vod.api_search(q)]
    assert names("jonssonligan") == names("JÖNSSONLIGAN mallorca") == ["Jönssonligan på Mallorca"] and names("mordaren") == ["Mördaren"]
    assert names("a") == ["Jönssonligan på Mallorca", "Mördaren", "Okänd ålder"] and names(" ") == []     # (the newest first)

    # the ratings as TMDB gives them: Sweden's first, a film's and a series' shape, words and numbers
    assert iptv_vod._age_from("movie", {"results": [{"iso_3166_1": "US", "release_dates": [{"certification": "R"}]},
                                                    {"iso_3166_1": "SE", "release_dates": [{"certification": ""}, {"certification": "15"}]}]}) == 15
    assert iptv_vod._age_from("tv", {"results": [{"iso_3166_1": "US", "rating": "TV-MA"}]}) == 17
    assert iptv_vod._age_from("movie", {"results": [{"iso_3166_1": "SE", "release_dates": [{"certification": "Btl"}]}]}) == 0
    assert iptv_vod._age_from("tv", {"results": []}) is None and iptv_vod._age_in_years("K-16") == 16 and iptv_vod._age_in_years("PG-13") == 13

    monkeypatch.setattr(lock, "FILE", tmp_path / "lock.json")
    monkeypatch.setattr(lock, "ROUNDS", 1000)
    monkeypatch.setattr(lock, "_age", [None])
    monkeypatch.setattr(lock, "age_changed", [])
    monkeypatch.setattr(iptv_vod, "_ages", {"movie:100": [0, 7], "movie:200": [0, 15]})
    row = lambda: [c["title"] for c in iptv_vod._items("m:Movies: Swedish")]
    assert row() == ["Jönssonligan på Mallorca", "Mördaren", "Okänd ålder"]          # no limit chosen
    lock.set_pin("4321")
    lock.set_age(11)
    assert lock.age_limit() == 11 and lock.too_old(15) and not lock.too_old(11) and not lock.too_old(None) and not lock.too_old(0)
    assert row() == ["Jönssonligan på Mallorca", "Okänd ålder"] and names("mordaren") == []   # (a title of unknown age is shown)
    assert iptv_vod._too_old(f"vod-{A}-m2") and not iptv_vod._too_old(f"vod-{A}-m1")
    mark = lock._open.set(True)                                                     # a device that entered the code
    try:
        assert row() == ["Jönssonligan på Mallorca", "Mördaren", "Okänd ålder"] and names("mordaren") == ["Mördaren"]
    finally:
        lock._open.reset(mark)
    lock.set_pin("")                                                                # the code taken away: the limit with it
    assert lock.age_limit() == 0 and row() == ["Jönssonligan på Mallorca", "Mördaren", "Okänd ålder"]



def test_a_list_s_names_are_cleaned_once_and_not_at_every_start(tmp_path, monkeypatch):
    """300 000 names went through the clean-up at each start. The file now holds them cleaned and says so; a file
    from before, or from another version of the clean-up, is cleaned as it is read."""
    v = iptv_vod
    monkeypatch.setattr(v, "_file", lambda sid: tmp_path / f"{sid}.vod.json")
    monkeypatch.setattr(v, "movies", {})
    monkeypatch.setattr(v, "series", {})
    raw = {"movies": [{"s": 1, "n": "SE: Trespasses (2025)", "y": None, "i": "", "c": "[SW] SWEDISH MOVIES", "t": "", "x": "mp4", "a": 0, "r": 0}],
           "series": []}
    assert v._load("cccccccc", raw) is False
    assert v.movies["vod-cccccccc-m1"]["n"] == "Trespasses" and v.movies["vod-cccccccc-m1"]["y"] == 2025
    v._save_cleaned("cccccccc", raw)
    kept = json.loads((tmp_path / "cccccccc.vod.json").read_text(encoding="utf-8"))
    assert kept["clean"] == v._clean_mark() and kept["movies"][0]["n"] == "Trespasses" and kept["movies"][0]["y"] == 2025
    assert "src" not in kept["movies"][0] and "x18" not in kept["movies"][0]
    asked = []
    clean = v.clean
    monkeypatch.setattr(v, "clean", lambda name: asked.append(name) or clean(name))
    assert v._load("cccccccc", kept) is True and asked == []          # the next start: nothing to clean
    m = v.movies["vod-cccccccc-m1"]
    assert (m["n"], m["y"], m["src"], m["x18"]) == ("Trespasses", 2025, "cccccccc", False)
    kept["clean"] = "another"                                         # the clean-up was changed since
    assert v._load("cccccccc", kept) is False and asked == ["Trespasses"]


def test_a_film_s_copies_are_one_film_in_search_with_its_versions_on_its_page(monkeypatch, tmp_path):
    """"About A Boy (SUB)" in two countries, "About A Boy - Un Ragazzo" and a plain one: one card in search, the
    versions on the film's page, and a copy its list refused passed over for the next."""
    from app import quick

    def film(s, name, t, c, src=A, a=1, y=2002):
        return {"s": s, "n": name, "y": y, "t": t, "a": a, "src": src, "c": c, "x": "mkv", "r": 0, "i": "", "x18": False}
    films = {f"vod-{B}-m1": film(1, "About A Boy  (SUB)", "", "[NL] FILMS", B, a=5),
             f"vod-{B}-m2": film(2, "About A Boy (SUB)", "", "[MT] MALTA MOVIES", B, a=4),
             f"vod-{B}-m3": film(3, "About A Boy - Un Ragazzo", "", "[IT] DRAMMA ", B, a=3),
             f"vod-{A}-m4": film(4, "About a Boy", "245", "Movies: Nordic [Multi-Sub]", a=2),
             f"vod-{A}-m5": film(5, "About Time", "122906", "Movies: English", a=1, y=2013)}
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "xtream"}, {"id": B, "name": "Andra", "kind": "xtream"}])
    monkeypatch.setattr(iptv, "prefs", {"vod": ["m:Movies: Nordic [Multi-Sub]"]})
    monkeypatch.setattr(iptv_vod, "movies", films)
    monkeypatch.setattr(iptv_vod, "series", {})
    monkeypatch.setattr(iptv_vod, "by_name", {})
    monkeypatch.setattr(iptv_vod, "_posters", {})
    monkeypatch.setattr(iptv_vod, "_found", {})
    monkeypatch.setattr(iptv_vod, "_refused", {})
    monkeypatch.setattr(iptv_vod, "FOUND_FILE", tmp_path / "found.json")
    monkeypatch.setattr(iptv_vod, "_same", {"gen": -1, "by": {}})
    monkeypatch.setattr(iptv_vod, "cats", {f"m:{v['c']}": {"key": f"m:{v['c']}", "name": v["c"], "kind": "m", "label": v["c"], "count": 1, "x18": False}
                                           for v in films.values()})
    monkeypatch.setattr(iptv_vod.config, "TMDB_API_KEY", "")  # (nothing is asked outside)
    monkeypatch.setattr(quick, "later", lambda fn, *a: fn(*a))
    looked = []
    monkeypatch.setattr(iptv_vod, "_look_up_later", looked.extend)
    for k, v in films.items():  # the names without their tags, as a reading makes them
        if v["t"]:
            iptv_vod.by_name[("m", v["n"].casefold())] = v["t"]
            iptv_vod.by_name[("m", "~" + iptv_vod._core(v["n"]))] = v["t"]

    assert iptv_vod._core("About A Boy  (SUB)") == iptv_vod._core("About a Boy") == "about a boy"
    names = lambda q: [c["title"] for c in iptv_vod.api_search(q)]
    # "(SUB)" is known by its title without the tag; the Italian title isn't the same title, until its page found its id
    assert names("about a boy") == ["About a Boy", "About A Boy - Un Ragazzo"]   # (the chosen category's copy first)
    assert [k for _, k, _ in looked] == [f"vod-{B}-m3"]   # (looked up behind the search: the next one knows it)
    iptv_vod.remember_id("m", films[f"vod-{B}-m3"], "245", f"vod-{B}-m3")
    assert names("about a boy") == ["About a Boy"] and names("about") == ["About a Boy", "About Time"]
    assert (tmp_path / "found.json").exists()  # (kept: a restart knows it)

    vs = iptv_vod.versions(f"vod-{B}-m1")
    assert [v["id"] for v in vs][0] == f"vod-{A}-m4" and len(vs) == 4   # the chosen category's first, then the newest
    by = {v["id"]: v["label"] for v in vs}
    assert by[f"vod-{B}-m1"] == "Nederländsk · textad" and by[f"vod-{B}-m2"] == "Maltesisk · textad"
    assert by[f"vod-{B}-m3"] == "Italiensk · About A Boy - Un Ragazzo" and by[f"vod-{A}-m4"] == "Nordisk · flera textspråk"
    assert all(v["list"] == "" for v in vs) and not any(v["refused"] for v in vs)   # (no two look the same: no list named)
    assert [v["id"] for v in iptv_vod.versions(f"vod-{A}-m5")] == [f"vod-{A}-m5"]   # (one copy: its page shows no versions)

    # SVT's page for a film it hasn't got yet plays the nearest copy, not just the newest one
    monkeypatch.setattr(iptv_vod, "_poster", lambda k, m: ("", 0))
    assert iptv_vod.copy_of("movie", 245)["id"] == f"vod-{A}-m4"

    # its list refused the Italian copy: the next ask for it gets another (a free one, not refused itself)
    assert iptv_vod._other_version(f"vod-{B}-m3") is None
    iptv_vod._refused[f"vod-{B}-m3"] = __import__("time").time()
    assert iptv_vod._other_version(f"vod-{B}-m3") == f"vod-{A}-m4"
    assert [v["refused"] for v in iptv_vod.versions(f"vod-{B}-m3") if v["id"] == f"vod-{B}-m3"] == [True]


def test_a_file_too_small_for_its_film_is_said_to_be_broken(monkeypatch):
    small, whole = "vod-0a0a0a0a-m1", "vod-0a0a0a0a-m2"
    for name in ("_stubs", "_refused"):
        monkeypatch.setattr(iptv_vod, name, {})
    monkeypatch.setattr(iptv_vod, "_probe_cache", {small: {"duration": 5587.0}, whole: {"duration": 5587.0}})
    monkeypatch.setattr(iptv_vod, "_raw_size", {small: 50_000_000, whole: 700_000_000})
    assert iptv_vod._is_stub(small) and not iptv_vod._is_stub(whole) and not iptv_vod._is_stub("vod-0a0a0a0a-m3")
    iptv_vod._raw_size.clear()  # (forgotten after a while: that the file is broken isn't)
    assert iptv_vod._is_stub(small)
    monkeypatch.setattr(iptv_vod, "versions", lambda *a, **k: [])
    monkeypatch.setattr(iptv_vod, "_taken", lambda vid: None)
    with pytest.raises(iptv_vod.HTTPException) as e:
        iptv_vod.api_play(small)
    assert e.value.status_code == 502 and "trasig" in e.value.detail


def test_a_file_that_is_not_there_is_not_asked_for_over_and_over(monkeypatch):
    vid = "vod-0a0a0a0a-e1-s1"
    monkeypatch.setattr(iptv_vod, "_strikes", {})
    for said in ("Server returned 403 Forbidden", "Server returned 400 Bad Request", "Server returned 400 Bad Request"):
        iptv_vod._strike(vid, said)
    assert not iptv_vod._struck_out(vid)   # (403 is said by a busy list too: it counts half)
    iptv_vod._strike(vid, "Server returned 403 Forbidden")
    assert iptv_vod._struck_out(vid)
    monkeypatch.setattr(iptv_vod, "_instead", lambda v: None)
    monkeypatch.setattr(iptv_vod, "_taken", lambda v: None)
    monkeypatch.setattr(iptv_vod, "_other_version", lambda v: None)
    with pytest.raises(iptv_vod.HTTPException) as e:
        iptv_vod.api_play(vid)
    assert e.value.status_code == 502
    monkeypatch.setattr(iptv_vod.iptv, "using", lambda v: None)
    with pytest.raises(iptv_vod.HTTPException) as e:
        iptv_vod.piece(vid, 0)
    assert e.value.status_code == 410   # (what the player stops at)
    iptv_vod._strikes[vid] = [(t - 61, n) for t, n in iptv_vod._strikes[vid]]
    assert not iptv_vod._struck_out(vid)


def test_a_file_too_broken_to_tell_its_length_is_measured_by_the_lists(monkeypatch):
    vid = "vod-0a0a0a0a-m7"
    for name in ("_stubs", "_refused", "_probe_cache"):
        monkeypatch.setattr(iptv_vod, name, {})
    monkeypatch.setattr(iptv_vod, "_raw_size", {vid: 20_700_000})
    monkeypatch.setattr(iptv_vod, "play_info", lambda v, **k: {"duration": 5587})
    assert not iptv_vod._is_stub(vid)            # (the list's length can be wrong: not at once)
    assert iptv_vod._is_stub(vid, listed=True)
    monkeypatch.setattr(iptv_vod, "_stubs", {})
    monkeypatch.setattr(iptv_vod, "_raw_size", {})  # (its index is kept from before: the size is there)
    monkeypatch.setattr(iptv_vod, "_idx_meta", lambda v: {"size": 20_700_000})
    assert iptv_vod._is_stub(vid, listed=True)


SRT = "WEBVTT\n\n" + "\n\n".join(f"{m:02d}:{s:02d}.000 --> {m:02d}:{s + 2:02d}.000\nDet är inte jag som har sagt att vi ska gå {m * 60 + s}" for m in range(20) for s in (5, 25, 45))


def test_a_films_own_swedish_text_is_chosen(monkeypatch):
    t = lambda index, codec="subrip", lang="sv", title="": {"index": index, "codec": codec, "lang": lang, "title": title}
    pick = lambda *texts: iptv_vod.text_tracks("vod-x", {"texts": list(texts)})
    assert pick(t(2, lang="en"), t(3, title="Swedish [SDH]"), t(4), t(5, title="Forced")) == [4, 3]  # (all the speech, before the one with the sounds)
    assert pick(t(3, "hdmv_pgs_subtitle"), t(4, "dvd_subtitle")) == []                              # (pictures of words)
    assert pick(t(3, lang=None, title="Svenska")) == [3] and pick(t(3, lang=None)) == [] and pick() == []
    # an MP4's text only when it lies beside its picture: ffmpeg would go back and forth in the file for it
    monkeypatch.setattr(iptv_vod, "_idx_meta", lambda vid: {})
    assert pick(t(3, "mov_text")) == []
    monkeypatch.setattr(iptv_vod, "_text_near", lambda vid: True)
    assert pick(t(3, "mov_text")) == [3]
    cmd = iptv_vod._ffmpeg("vod-x", 3, {"audio": 1, "height": 720}, "libx264", iptv_vod.Path("o"), turn=2, texts=[4])
    at = cmd.index("webvtt")
    assert cmd[at - 3:at] == ["-map", "0:4", "-c:s"] and cmd[-1].endswith("text4.2.vtt") and "18.000" in cmd[at:] and iptv_vod.SEG == 6


def test_the_text_read_with_the_pieces_is_kept_and_joined(tmp_path, monkeypatch):
    monkeypatch.setattr(iptv_vod.config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(iptv_vod, "_texts", {})
    f, vid = tmp_path / "text.vtt", "vod-0a1b2c3d-m1"
    assert iptv_vod.own_text(vid, 10.0) is None
    f.write_text(SRT, encoding="utf-8")
    t = iptv_vod._text(vid)
    t.take([f], 0, 306)     # as far as the pieces are made: what comes after is there the next time
    assert len(t.cues) == 16 and t.spans == [[0, 306]] and t.version == 1 and not t.bad
    t.take([f], 0, 306)
    assert t.version == 1   # (the same again is no news)
    t.take([f], 900, 1200)  # the viewer jumped
    assert t.spans == [[0, 306], [900, 1200]] and len(t.cues) == 31
    t.keep()
    monkeypatch.setattr(iptv_vod, "_texts", {})  # another day
    assert len(iptv_vod.own_text(vid, 1000.0)["cues"]) == 31 and iptv_vod.own_text(vid, 600.0) is None  # (not read there)
    t = iptv_vod._Text("vod-0a1b2c3d-m2")
    f.write_text(SRT.replace("Det är inte jag som har sagt att vi ska gå", "It is not what you and I have said that they will"), encoding="utf-8")
    t.take([f], 0, 1200)
    assert t.bad            # labelled Swedish, but it isn't
    signs = iptv_vod._Text("vod-0a1b2c3d-m3")
    f.write_text("\n\n".join(SRT.split("\n\n")[:5]), encoding="utf-8")
    signs.take([f], 0, 1200)
    assert signs.bad        # four lines in twenty minutes: only the signs


def test_how_far_an_mp4s_text_is_from_its_picture(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg isn't here")
    from app import film_holes
    (tmp_path / "a.vtt").write_text(SRT, encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=5:d=300", "-i", str(tmp_path / "a.vtt"), "-map", "0:v", "-map", "1:s", "-t", "300",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "25", "-c:s", "mov_text", str(tmp_path / "f.mp4")], check=True, timeout=60)
    d = (tmp_path / "f.mp4").read_bytes()
    assert film_holes.text_far(d) is not None and film_holes.text_far(d) < 1 << 20
    assert film_holes.text_far(d[:1000]) is None and film_holes.text_far(d[-400:]) is None


def test_a_film_begun_without_its_text_has_it_from_where_that_is_read(tmp_path, monkeypatch):
    """Its tracks weren't known when it was opened: it is read on with the text, and before that place there is none."""
    monkeypatch.setattr(iptv_vod.config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(iptv_vod, "_texts", {})

    class R:
        first, texts, wanted = 5, [3], []
        running = lambda self: True
        read_text = lambda self: None
        want_text = lambda self, pos: self.wanted.append(pos)
    r = R()
    monkeypatch.setattr(iptv_vod, "_runs", {"vod-0a1b2c3d-m1": r})
    assert iptv_vod.own_text("vod-0a1b2c3d-m1", 8.0) is None and r.wanted == [8.0]
    assert iptv_vod.own_text("vod-0a1b2c3d-m1", 31.0)["cues"] == []  # (on its way: nothing else is looked for)
    r.texts = []
    assert iptv_vod.own_text("vod-0a1b2c3d-m1", 31.0) is None


def test_an_episode_a_list_has_twice_is_shown_once_and_the_next_one_follows(monkeypatch):
    from app import iptv_vod

    def ep(e, n, title, exact=1200.0):
        return {"video": f"vod-aaaaaaaa-e{e}-s1", "title": title, "sn": 1, "en": n, "exact": exact}
    two = [ep(1, 1, "Avsnitt 1", 1112.0), ep(11, 1, "Avsnitt 1", 1140.0), ep(2, 2, "Avsnitt 2"), ep(12, 2, "Tvåan", 1500.0),
           ep(3, 3, "Del ett", 1200.0), ep(13, 3, "En helt annan", 2700.0)]  # (one number given to two different episodes: both stay)
    seasons, also = iptv_vod._sort_out([{"n": 1, "name": "Säsong 1", "episodes": two}], "", {})
    assert [e["video"].split("-")[2] for e in seasons[0]["episodes"]] == ["e1", "e2", "e3", "e13"]
    assert {e["video"].split("-")[2]: e["as"].split("-")[2] for e in also} == {"e11": "e1", "e12": "e2"}
    d = {"seasons": seasons, "also": also}
    monkeypatch.setattr(iptv_vod, "_episode", lambda vid: (d, next(e for e in seasons[0]["episodes"] + also if e["video"] == vid)))
    assert iptv_vod._next_episode("vod-aaaaaaaa-e1-s1") == iptv_vod._next_episode("vod-aaaaaaaa-e11-s1") == "vod-aaaaaaaa-e2-s1"  # (from either copy)


def test_a_list_in_use_in_another_home_is_said_and_not_asked_over_and_over(monkeypatch):
    vid, starts = "vod-0a0a0a0a-m9", []

    class Run:
        stolen, namer, asked, made, at, first, encoder, reopened = False, None, 0, 0, None, 0, "libx264", 0.0
        lock = threading.RLock()
        def running(self): return False
        def edge(self): return -1
        def path(self, n): return Path("not there")
        def start(self, n): starts.append(n)
        def flow(self, n): return None
        def failed(self): return "Error opening input: Server returned 4XX Client Error, but not one of 40{0,1,3,4}"
    monkeypatch.setattr(iptv_vod, "_full", {})
    monkeypatch.setattr(iptv_vod, "_runs", {vid: Run()})
    monkeypatch.setattr(iptv_vod.iptv, "using", lambda v: None)
    monkeypatch.setattr(iptv_vod.time, "sleep", lambda s: None)
    for name in ("_other_version", "_instead", "_taken"):
        monkeypatch.setattr(iptv_vod, name, lambda v: None)
    for name in ("from_shelf", "_is_stub"):
        monkeypatch.setattr(iptv_vod, name, lambda *a, **k: None)
    for _ in range(4):
        with pytest.raises(iptv_vod.HTTPException) as e:
            iptv_vod.piece(vid, 0)
        assert e.value.status_code == 429
    assert len(starts) == 3                                   # (the player's next asks cost the list nothing)
    monkeypatch.setattr(iptv_vod, "twin", lambda v: None)
    assert iptv_vod.api_play(vid) == {"full": True}
    monkeypatch.setattr(iptv_vod, "twin", lambda v: "vod-0b0b0b0b-m9")
    assert iptv_vod.api_play(vid) == {"instead": "vod-0b0b0b0b-m9"}
    assert not iptv_vod._TAKEN_AWAY.search("Server returned 403 Forbidden") and not iptv_vod._TAKEN_AWAY.search("Server returned 404 Not Found")


def test_the_start_page_shows_only_films_that_can_be_played_now(monkeypatch):
    a, b = "0a0a0a0a", "0b0b0b0b"
    items = [{"id": f"vod-{a}-m1"}, {"id": f"vod-{a}-m2"}, {"id": f"vod-{b}-m3"}, {"id": f"ser-{a}-4"}]
    monkeypatch.setattr(iptv_vod, "chosen_cats", lambda shown=False: ["m:x", "m:y"])
    monkeypatch.setattr(iptv_vod, "cats", {"m:x": {"label": "X"}, "m:y": {"label": "Y"}})
    monkeypatch.setattr(iptv_vod, "_items", lambda k: items if k == "m:x" else items[:1])
    monkeypatch.setattr(iptv_vod, "twin", lambda k: f"vod-{b}-m2" if k == f"vod-{a}-m2" else None)
    monkeypatch.setattr(iptv_vod, "featured", lambda: items)
    monkeypatch.setattr(iptv_vod.iptv, "look", lambda: None)
    monkeypatch.setattr(iptv_vod.iptv, "_health", {})
    ids = lambda xs: [x["id"][-2:] for x in xs]
    assert [ids(r["items"]) for r in iptv_vod.api_rows()] == [["m1", "m2", "m3", "-4"], ["m1"]]
    iptv_vod.iptv._counted[a] = 9e12  # in use elsewhere: what the other list has too stays, and a row of nothing goes
    assert [ids(r["items"]) for r in iptv_vod.api_rows()] == [["m2", "m3"]] and ids(iptv_vod.api_featured()) == ["m2", "m3"]
    assert ids(iptv_vod.api_rows(1)[0]["items"]) == ["m2"]
