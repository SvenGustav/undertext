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
    monkeypatch.setattr(iptv_vod, "play_info", lambda vid: {"duration": 20.5})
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
