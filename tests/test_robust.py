"""Everything the app reads from outside, broken in every way one field at a time: it may say "that didn't work" in
the way its callers expect, but nothing else may come out of it. (Each sample below is a whole, good answer.)"""
import copy
import io
import json
import math
import random
import re
import time
import traceback
import zipfile

import httpx
import pytest

from app import (browse, genres, iptv, iptv_vod, live_captions, live_channel, opensubs, people, sport_results, sport_teams,
                 sport_tv, subdl, subsource, subtitles, svt, tmdb, trailers, youtube)

ODD = (None, "", "x", "ä\x00\ud800", 0, -1, 1.5, 10 ** 30, float("nan"), float("inf"), True, [], {}, [None], ["x"], {"x": 1}, [[]])


def broken(x):
    """Copies of x with one thing in it replaced or missing, and then whole answers of another kind."""
    def paths(v, at=()):
        yield at
        for k, y in (v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ()):
            yield from paths(y, at + (k,))
    for at in paths(x):
        for odd in ODD:
            if not at:
                yield at, odd, odd
                continue
            new = copy.deepcopy(x)
            box = new
            for k in at[:-1]:
                box = box[k]
            box[at[-1]] = odd
            yield at, odd, new
        if at and isinstance(at[-1], str):
            new = copy.deepcopy(x)
            box = new
            for k in at[:-1]:
                box = box[k]
            del box[at[-1]]
            yield at, "(missing)", new


def survives(fn, tries, ok=(), good=None):
    """fn(x) for each x: only the exceptions in `ok` may come, and good(result) must hold."""
    faults = {}
    n = 0
    for at, odd, x in tries:
        n += 1
        t = time.perf_counter()
        try:
            got = fn(x)
            if good and not good(got):
                raise AssertionError(f"answered {str(got)[:80]}")
        except ok:
            pass
        except Exception as e:
            own = [f for f in traceback.extract_tb(e.__traceback__) if "app" in f.filename.replace("\\", "/").split("/")]
            where = f"{own[-1].filename.replace(chr(92), '/').split('/')[-1]}:{own[-1].lineno}" if own else "?"
            faults.setdefault((where, type(e).__name__), []).append((at, odd, str(e)[:60]))
        if time.perf_counter() - t > 2:
            faults.setdefault(("slow", ""), []).append((at, odd, f"{time.perf_counter() - t:.1f} s"))
    assert n > 10
    assert not faults, "\n" + "\n".join(f"{w} {e} x{len(v)}: {v[0]}" for (w, e), v in sorted(faults.items()))


def odd_texts(sample: str, n: int = 400, seed: int = 1):
    """The text cut off, with pieces of it doubled, swapped, or replaced by what doesn't belong."""
    rnd = random.Random(seed)
    junk = ["\x00", "\r", "\n\n\n", "-->", "\\n", "\\N", "{\\an8}", "<", "<i>", "&#0;", "&#99999999999;", "&bogus;", "99999999999999", "-5", "nan", "",
            "\ufeff", "\u2028", "\U0001f600", "::", "1e999", "00:00:00,000", "#EXTINF:", "#EXTINF:abc,", "#EXT-X-MEDIA-SEQUENCE:x", '"', "'", "=", "|", "%"]
    for s in ("", " ", "\n", "\x00" * 50, "<html><body>502 Bad Gateway</body></html>", "null", "{}", "\ufeff", sample.replace("\n", "\r"), sample.replace("\n", "\r\n"), sample * 3):
        yield "whole", s[:20], s
    for _ in range(n):
        s = sample
        for _ in range(rnd.randint(1, 4)):
            a = rnd.randint(0, len(s))
            b = min(len(s), a + rnd.randint(0, 25))
            s = rnd.choice((s[:a], s[:a] + rnd.choice(junk) + s[b:], s[:a] + s[a:b] * 3 + s[b:], s[:a] + s[b:]))
        yield "text", s[:40], s


def finite(cues):
    return all(math.isfinite(c["s"]) and math.isfinite(c["e"]) and c["s"] <= c["e"] and isinstance(c["t"], str) and c["t"].strip() for c in cues)


# ---------------------------------------------------------------- texts

SRT = ("1\n00:00:01,000 --> 00:00:03,000\n<i>Hello</i> there\n- You\n\n2\n00:01:04,500 --> 00:01:06,000\nSecond &amp; line\n\n"
       "3\n01:00:07,000 --> 01:00:09,000 X1:10 X2:20\n{\\an8}Third\n\n")
VTT = "WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000\n\n00:00:01.000 --> 00:00:03.000 align:middle\n<c.ljud>JUBEL</c>\n\n00:00:04.000 --> 00:00:06.000\nHej\n"
HLS = ('#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:100\n#EXT-X-MAP:URI="init.mp4"\n'
       '#EXT-X-PROGRAM-DATE-TIME:2026-12-26T20:00:00.000Z\n#EXTINF:6.000,\na.ts\n#EXTINF:6.0,\nb.ts\n#EXTINF:6.0,\nc.ts\n')
MASTER = ('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",LANGUAGE="sv",DEFAULT=YES,URI="a/sv.m3u8"\n'
          '#EXT-X-STREAM-INF:BANDWIDTH=100000,RESOLUTION=1280x720\nv/720.m3u8\n')
M3U = ('#EXTM3U url-tvg="http://x.example/guide.xml.gz"\n#EXTINF:-1 tvg-id="svt1.se" tvg-logo="http://x.example/1.png" group-title="Sverige",SVT 1\n'
       '#EXTVLCOPT:http-user-agent=VLC\nhttp://x.example/1.m3u8|Referer=http://y.example\n#EXTINF:-1 tvg-chno="7",TV 4, Göteborg\n#EXTGRP:Nyheter\nhttps://x.example/4.ts\n')


def test_subtitle_files():
    survives(subtitles.parse, odd_texts(SRT), good=finite)
    survives(subtitles.parse, odd_texts(VTT, seed=2), good=finite)
    survives(lambda s: subtitles.parse(subtitles.to_vtt(subtitles.parse(s))), odd_texts(SRT, 100, 3), good=finite)


def test_captions():
    survives(live_captions.parse, odd_texts(VTT.replace(" align:middle", "")), good=lambda c: all(b >= a for a, b, _ in c))


def test_stream_playlists():
    survives(lambda s: live_channel.parse_media_playlist(s, "http://x.example/a/b.m3u8"), odd_texts(HLS),
             good=lambda r: all(math.isfinite(s.start) and math.isfinite(s.dur) for s in r[1]))
    survives(lambda s: svt._audio_playlist("http://x.example/m.m3u8", s), odd_texts(MASTER))


@pytest.mark.parametrize("sample", [HLS, HLS.replace("#EXT-X-PROGRAM-DATE-TIME:2026-12-26T20:00:00.000Z\n", ""), MASTER])
@pytest.mark.parametrize("mp4", [0, 1, 2])
def test_a_channels_playlist_is_passed_on(sample, mp4, monkeypatch):
    monkeypatch.setattr(iptv, "_clock", {})
    monkeypatch.setattr(iptv, "mp4_wanted", lambda cid: True)
    survives(lambda s: iptv.rewrite("iptv-1", s, "http://x.example/a/b.m3u8", {}, mp4=mp4), odd_texts(sample, 250),
             good=lambda s: isinstance(s, str) and not re.search(r"(TIME-OFFSET=-?|&[ab]=)(nan|inf)", s))


def test_channel_lists():
    survives(iptv.parse_m3u, odd_texts(M3U), good=lambda r: all(c["name"] and c["url"].startswith("http") for c in r[1]))
    survives(lambda s: iptv._tidy([{**c, "id": f"iptv-{i}", "num": i} for i, c in enumerate(iptv.parse_m3u(s)[1])], "s"), odd_texts(M3U, 200))


XMLTV = ('<?xml version="1.0" encoding="UTF-8"?><tv><channel id="svt1.se"><display-name>SVT 1</display-name></channel>'
         '<programme start="{a} +0100" stop="{b} +0100" channel="svt1.se"><title>Rapport</title><desc>Nyheter</desc><date>2026</date>'
         '<category>News</category><episode-num system="xmltv_ns">0.1.</episode-num><episode-num>S1E2</episode-num></programme></tv>')


def test_programme_guides():
    t = time.time()
    at = [time.strftime("%Y%m%d%H%M%S", time.localtime(t + s)) for s in (0, 1800)]
    wanted = [{"id": "iptv-1", "tvg_id": "svt1.se", "name": "SVT 1"}]
    survives(lambda s: iptv.parse_xmltv(io.BytesIO(s.encode("utf-8", "surrogatepass")), wanted), odd_texts(XMLTV.format(a=at[0], b=at[1])),
             ok=(iptv.ET.ParseError, ValueError), good=lambda g: all(p[0] < p[1] and isinstance(p[2], str) for v in g.values() for p in v))


def test_the_sport_listing():
    survives(sport_tv.parse, odd_texts('<div class="match" id="1"> 2026-12-26 20:00 <a>Lag - Lag</a></div>', 100))


# ---------------------------------------------------------------- answers in JSON

class Client:
    """httpx.Client, with one answer to everything."""

    def __init__(self, answer):
        self.answer = answer

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, *a, **k):
        return self.answer()

    post = get


@pytest.fixture
def web(monkeypatch):
    """What every site answers with: web(value) -> that value as JSON; web(raw=...) -> just that; web(text=...) for texts."""
    box = {}

    def answer(*a, **k):
        if "raw" in box:
            return httpx.Response(box.get("status", 200), content=box["raw"], request=httpx.Request("GET", "http://x.example"))
        body = json.dumps(box["value"]).encode()
        return httpx.Response(box.get("status", 200), content=body, request=httpx.Request("GET", "http://x.example"))

    from app import net
    monkeypatch.setattr(net, "get", answer)
    monkeypatch.setattr(net, "client", lambda **k: Client(answer))
    monkeypatch.setattr(browse, "_client", Client(answer))
    monkeypatch.setattr(time, "sleep", lambda s: None)

    def put(value=None, **kw):
        box.clear()
        box.update(kw or {"value": value})
    return put


PAGES = (b"", b"<html>502</html>", b"null", b"[]", b"{}", b'"x"', b"1", b"\xff\xfe\x00", b"{", b'{"data": {"a": ')


def pages():
    """What isn't an answer at all: an error page, half an answer, nothing."""
    return ((p, s, (p, s)) for p in PAGES for s in (200, 204, 302, 404, 429, 500, 503))


def cards(c):
    return isinstance(c, list) and all(isinstance(x, dict) and x["file_id"] for x in c)


OPENSUBS = {"data": [{"attributes": {"release": "Film.2020", "download_count": 5, "fps": 25.0, "hearing_impaired": False, "from_trusted": True,
                                     "files": [{"file_id": 7, "file_name": "a.srt"}],
                                     "feature_details": {"title": "Film", "year": 2020, "imdb_id": 123, "parent_imdb_id": 123, "episode_number": 2, "season_number": 1}}}] * 2}
SUBDL = {"status": True, "results": [{"name": "Serie", "imdb_id": "tt123"}],
         "subtitles": [{"url": "/subtitle/1-2.zip", "release_name": "S01E02", "episode_from": 1, "episode_end": 4, "full_season": True, "hi": False},
                       {"url": "/subtitle/3.zip", "episode": 2, "season": 1, "unpack_files": [{"episode": 2, "season": 1, "format": "srt", "url": "/x.srt"}]}]}
SUBSOURCE = {"data": [{"movieId": 5, "imdbId": "tt123", "season": 1, "title": "Serie", "releaseYear": 2020, "subtitleId": 9, "files": 1,
                       "releaseInfo": ["Serie S01E02"], "downloads": 3, "hearingImpaired": False, "productionType": "retail"}]}


@pytest.mark.parametrize("site,key,sample,error", [(opensubs, "OPENSUBTITLES_API_KEY", OPENSUBS, opensubs.OpenSubsError),
                                                   (subdl, "SUBDL_API_KEY", SUBDL, opensubs.OpenSubsError),
                                                   (subsource, "SUBSOURCE_API_KEY", SUBSOURCE, opensubs.OpenSubsError)])
def test_subtitle_sites(site, key, sample, error, web, monkeypatch):
    monkeypatch.setattr(site.config, key, "k")
    for name in ("OPENSUBTITLES_USERNAME", "OPENSUBTITLES_PASSWORD"):
        monkeypatch.setattr(site.config, name, "")

    def ask(series, imdb):
        def go(x):
            web(x)
            return type(site.client)().search("Serie", 1 if series else None, 2 if series else None, 2020, series, imdb=imdb)
        return go
    for series, imdb in ((True, "tt123"), (False, "")):
        survives(ask(series, imdb), broken(sample), ok=(error,), good=cards)

    def page(x):
        web(raw=x[0], status=x[1])
        return type(site.client)().search("Serie", 1, 2, None, True)
    survives(page, pages(), ok=(error,), good=cards)

    def file(x):
        web(raw=x[0], status=x[1])
        return type(site.client)().download({"subdl": "subdl:/subtitle/1.zip", "subsource": "subsource:1|1x2"}.get(site.client.name, 7))
    survives(file, pages(), ok=(error,), good=lambda s: isinstance(s, str))

    def check(x):
        web(raw=x[0], status=x[1])
        return type(site.client)().check()
    survives(check, pages(), good=lambda st: st["ok"] in (True, False))


def test_archives():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Serie.S01E02.srt", SRT)
        z.writestr("readme.txt", "x")
    whole, rnd = b.getvalue(), random.Random(1)

    def damaged():
        for _ in range(300):
            d = bytearray(whole)
            for _ in range(rnd.randint(1, 6)):
                d[rnd.randrange(2, len(d))] = rnd.randrange(256)
            yield "zip", "", bytes(d[:rnd.choice((len(d), rnd.randint(2, len(d))))])
    for want in ("1x2", ""):
        survives(lambda d: subdl.from_archive(d, want, False, "x"), damaged(), ok=(opensubs.OpenSubsError,), good=lambda s: isinstance(s, str))


IMG = {"id": 1, "changed": 2, "blurHash": "x"}
TEASER = {"heading": "<em>Serie</em>", "subHeading": "s", "images": {"wide": IMG, "portrait": IMG}, "badge": {"text": "Nytt"}, "description": "d", "durationFormatted": "5 min",
          "item": {"name": "Serie", "svtId": "a", "videoSvtId": "b", "__typename": "Episode", "urls": {"svtplay": "/video/b"}, "positionInSeason": "Säsong 1 — Avsnitt 2",
                   "number": 2, "duration": 300}}
START = {"data": {"startForSvtPlay": {"modules": {"items": [{"hero": {"heading": "H", "urls": {"svtplay": "/x"}, "image": {**IMG, "description": "d"}}},
                                                           {"id": "m", "selection": {"id": "s", "name": "Rad", "items": [TEASER]}}]}}}}
DETAILS = {"data": {"detailsPageByPath": {"id": "p", "heading": "Serie", "description": "d", "images": {"wide": IMG}, "item": {"name": "Serie", "parent": {"name": "Serie", "__typename": "TvSeries"}},
                                          "moreDetails": {"productionYearRange": "2020", "restrictions": {"onlyAvailableInSwedenFormatted": "x"}},
                                          "categories": [{"id": "drama", "heading": "Drama"}], "video": {"svtId": "b", "urls": {"svtplay": "/video/b"}},
                                          "smartStart": {"label": "Spela", "videoSvtId": "b", "item": {**TEASER["item"], "videos": [{"name": "Avsnitt 2"}]}},
                                          "associatedContent": [{"id": "g", "name": "Säsong 1", "selectionType": "season", "items": [TEASER]}]}}}
SEARCH = {"data": {"searchPage": {"flat": {"hits": [{"teaser": TEASER}]}}}}
PROGRAMS = {"data": {"programAtillO": {"selections": [{"id": "s", "name": "S", "items": [TEASER]}]}}}


def svt_page(blob) -> bytes:
    return ("<script>window.URQL_DATA = " + json.dumps({"1": {"data": json.dumps(blob)}}) + ";</script>").encode()


@pytest.fixture
def svt_web(web, monkeypatch):
    monkeypatch.setattr(browse, "cached", lambda key, ttl, fn, fresh=False: fn())
    return web


@pytest.mark.parametrize("fn,sample", [(lambda: browse.home(), START), (lambda: browse.title("/serie"), DETAILS), (lambda: browse.search("serie"), SEARCH), (lambda: browse.programs(), PROGRAMS)])
def test_svt_plays_pages(fn, sample, svt_web):
    def go(x):
        svt_web(x)
        return json.dumps(fn(), allow_nan=False)
    go(sample)
    survives(go, broken(sample), ok=(svt.SvtError,))

    def page(x):
        svt_web(raw=x[0], status=x[1])
        return fn()
    survives(page, pages(), ok=(svt.SvtError,))


CHANNELS = {"channels": {"channels": [{"id": "ch-svt1", "name": "SVT 1", "running": {"id": "r", "name": "Rapport", "subHeading": "s", "progress": 0.5, "image": IMG,
                                                                                     "item": {"parent": {"svtId": "x", "__typename": "TvShow"}}}}]}}
MAIN = {"mainCategories": {"categories": [{"id": "drama", "heading": "Drama"}]}}
CATEGORY = {"categoryPage": {"heading": "Drama", "description": "d", "image": IMG, "lazyLoadedTabs": [{"modules": [{"id": "m", "selection": {"id": "s", "name": "Rad", "items": [TEASER]}}]}]}}


@pytest.mark.parametrize("fn,sample", [(lambda: browse.channels(), CHANNELS), (lambda: browse.categories(), MAIN), (lambda: browse.category("drama"), CATEGORY)])
def test_svt_plays_pages_read_from_the_site(fn, sample, svt_web):
    def go(x):
        svt_web(raw=svt_page(x))
        return json.dumps(fn(), allow_nan=False)
    go(sample)
    survives(go, broken(sample), ok=(svt.SvtError,))

    def page(x):
        svt_web(raw=x[0], status=x[1])
        return fn()
    survives(page, pages(), ok=(svt.SvtError,))


VIDEO = {"programTitle": "Serie", "episodeTitle": "Avsnitt 2", "contentDuration": 1800, "rights": {"drmCopyProtection": False}, "firstFrame": "http://x.example/1.jpg",
         "videoReferences": [{"format": "hls-cmaf-avc", "url": "http://x.example/m.m3u8"}, {"format": "hls-cmaf-live", "url": "http://x.example/l.m3u8"}],
         "subtitleReferences": [{"language": "sv", "type": "subtitle", "url": "http://x.example/s.vtt"}]}


def test_svts_videos(web):
    for fn in (lambda: svt.resolve(svt_id="abc"), lambda: live_channel.live_audio_url("ch-svt1"), lambda: live_captions.caption_url("ch-svt1")):
        def go(x):
            web(x)
            return fn()
        survives(go, broken(VIDEO), ok=(svt.SvtError,))

        def page(x):
            web(raw=x[0], status=x[1])
            return fn()
        survives(page, pages(), ok=(svt.SvtError,))

    def link(x):
        web(raw=svt_page({"detailsPageByPath": x}))
        return svt._details_from_page("http://x.example", Client(lambda: __import__("app").net.get("")))
    survives(link, broken(DETAILS["data"]["detailsPageByPath"]), ok=(svt.SvtError,))
    survives(svt._season_episode, broken({"analytics": {"json": {"viewId": "a/säsong 1/avsnitt 2"}}, "item": {"name": "Avsnitt 2"}}))


TMDB = {"id": 5, "name": "Serie", "vote_average": 7.5, "vote_count": 100, "genres": [{"id": 18}], "origin_country": ["SE"], "production_countries": [{"iso_3166_1": "SE"}],
        "first_air_date": "2020-01-01", "episode_run_time": [45], "original_language": "sv", "poster_path": "/p.jpg", "seasons": [{}], "keywords": {"results": [{"name": "Murder"}]},
        "networks": [{"id": 1, "name": "SVT", "logo_path": "/l.png"}], "production_companies": [{"id": 2, "name": "Bolag"}], "created_by": [{"id": 3, "name": "Någon"}],
        "aggregate_credits": {"cast": [{"id": 1, "name": "A B", "order": 0, "roles": [{"character": "C"}], "profile_path": "/a.jpg"}],
                              "crew": [{"id": 2, "name": "D E", "jobs": [{"job": "Director"}], "total_episode_count": 3}]}}


def test_tmdb(web, tmp_path, monkeypatch):
    monkeypatch.setattr(people, "DB_FILE", tmp_path / "people.db")
    monkeypatch.setattr(people, "_db", None)
    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "k")
    c = tmdb.Tmdb()
    monkeypatch.setattr(genres, "tmdb", c)
    if hasattr(c, "_client"):
        c._client = None

    def go(x):
        web(x)
        return json.dumps(genres._fetch("tv", 5), allow_nan=False)
    go(TMDB)
    survives(go, broken(TMDB), ok=(tmdb.TmdbError,))
    survives(lambda x: (web({"results": x}), trailers.best(c.get("/tv/5/videos").get("results") or []))[1],
             broken([{"site": "YouTube", "key": "k", "type": "Trailer", "iso_639_1": "sv", "official": True, "size": 1080}] * 2), ok=(tmdb.TmdbError,), good=lambda s: isinstance(s, str))

    def page(x):
        web(raw=x[0], status=x[1])
        return c.search("tv", "x")
    survives(page, pages(), ok=(tmdb.TmdbError,), good=lambda r: isinstance(r, list))
    people._con().close()
    people._db = None


YOUTUBE = {"items": [{"id": "abc", "snippet": {"title": "T", "channelTitle": "C", "description": "d", "publishedAt": "2020-01-01T00:00:00Z", "thumbnails": {"high": {"url": "http://x.example/1.jpg"}}},
                      "contentDetails": {"duration": "PT1H2M3S", "caption": "true", "licensedContent": True}, "statistics": {"viewCount": "5"}, "status": {"embeddable": True}}]}


def test_youtube(web, tmp_path, monkeypatch):
    monkeypatch.setattr(youtube, "FILE", tmp_path / "y.json")
    monkeypatch.setattr(youtube.config, "YOUTUBE_API_KEY", "k")

    def fresh():
        monkeypatch.setattr(youtube, "_cache", {"videos": {}, "search": {}})
        monkeypatch.setattr(youtube, "_missing", {})

    def go(x):
        fresh()
        web(x)
        return json.dumps(youtube.videos(["abc"]), allow_nan=False)
    go(YOUTUBE)
    survives(go, broken(YOUTUBE), ok=(youtube.YoutubeError,))

    def stub(x):
        fresh()
        web(raw=x[0], status=x[1])
        return youtube.video("abc")
    survives(stub, pages())


def test_sport():
    espn = {"events": [{"id": 1, "date": "2026-12-26T20:00Z", "status": {"type": {"state": "in"}},
                        "competitions": [{"competitors": [{"team": {"displayName": "A", "logo": "https://a.espncdn.com/i/1.png"}}, {"team": {"displayName": "B"}}]}]}]}
    survives(sport_results._events, broken(espn), ok=(ValueError,), good=lambda r: isinstance(r, list) and json.dumps(r, allow_nan=False))
    teams = {"sports": [{"leagues": [{"teams": [{"team": {"displayName": "A", "name": "A", "logos": [{"href": "https://a.espncdn.com/i/1.png"}]}}]}]}]}
    survives(sport_teams.parse, broken(teams), ok=(ValueError,), good=lambda r: isinstance(r, dict))


# ---------------------------------------------------------------- the lists

XT = {"id": "aaaaaaaa", "kind": "xtream", "name": "L", "server": "x.example", "username": "u", "password": "p"}


@pytest.fixture
def lists(tmp_path, monkeypatch):
    monkeypatch.setattr(iptv, "DIR", tmp_path / "iptv")
    monkeypatch.setattr(iptv, "SOURCES_FILE", tmp_path / "iptv" / "sources.json")
    monkeypatch.setattr(iptv, "PREFS_FILE", tmp_path / "iptv" / "prefs.json")
    for name in ("channels", "guide", "prefs"):
        monkeypatch.setattr(iptv, name, {})
    src = dict(XT)
    monkeypatch.setattr(iptv, "sources", [src])
    monkeypatch.setattr(iptv, "after_refresh", [])
    monkeypatch.setattr(iptv_vod, "movies", {})
    monkeypatch.setattr(iptv_vod, "series", {})
    (tmp_path / "iptv").mkdir()
    return src


class Answers:
    def __init__(self, x):
        self.x = x

    @property
    def content(self):
        return self.x if isinstance(self.x, bytes) else json.dumps(self.x).encode()

    def json(self):
        return json.loads(self.content)


def test_a_lists_channels(lists, monkeypatch):
    me = {"user_info": {"auth": 1}}
    cats = [{"category_id": "1", "category_name": "Sverige"}]
    streams = [{"stream_id": 5, "name": "SVT 1", "stream_icon": "http://x.example/1.png", "category_id": "1", "epg_channel_id": "svt1.se", "num": 1},
               {"stream_id": 6, "name": "TV 4", "category_id": "1", "num": 2}]
    now = {}
    monkeypatch.setattr(iptv, "_get", lambda url, params=None, **k: Answers(now[(params or {}).get("action", "me")]))

    def go(x):
        now.update({"me": me, "get_live_categories": cats, "get_live_streams": streams} | x)
        iptv.refresh(lists, guide_too=False)
        for c in iptv.channels.values():
            assert isinstance(c["name"], str) and isinstance(c["group"], str) and isinstance(c["num"], int), c
        json.dumps(list(iptv.channels.values()), allow_nan=False)
        return len(iptv.channels)
    assert go({}) == 2
    for part, whole in (("me", me), ("get_live_categories", cats), ("get_live_streams", streams)):
        # Whatever comes: what was there before stays, or the rest of what came is used. Never an empty list.
        survives(go, ((at, odd, {part: x}) for at, odd, x in broken(whole)), good=lambda n: n >= 1)


def test_a_lists_films(lists, monkeypatch):
    films = [{"stream_id": 5, "name": "Film (2020)", "stream_icon": "http://x.example/1.png", "category_id": "1", "tmdb": "7", "container_extension": "mkv", "added": "1700000000", "rating": "7.1"},
             {"stream_id": 6, "name": "Annan", "category_id": "1"}]
    shows = [{"series_id": 5, "name": "Serie", "cover": "", "category_id": "1", "releaseDate": "2020-01-01", "last_modified": "1700000000", "rating": 5, "plot": "p", "genre": "g"},
             {"series_id": 6, "name": "Annan", "category_id": "1"}]
    cats = [{"category_id": "1", "category_name": "Movies: Swedish"}]
    now = {}
    monkeypatch.setattr(iptv_vod, "_api", lambda src, action, *a, **k: now[action])
    monkeypatch.setattr(iptv_vod.tmdb, "client", iptv_vod.tmdb, raising=False)

    def go(x):
        now.update({"get_vod_categories": cats, "get_series_categories": cats, "get_vod_streams": films, "get_series": shows} | x)
        try:
            iptv_vod.refresh(lists)
        except ValueError:  # (said in the log by who asked, and what was there stays)
            pass
        json.dumps([list(iptv_vod.movies.values()), list(iptv_vod.series.values())], allow_nan=False)
        return len(iptv_vod.movies), len(iptv_vod.series)
    assert go({}) == (2, 2)
    for part, whole in (("get_vod_categories", cats), ("get_vod_streams", films), ("get_series", shows)):
        survives(go, ((at, odd, {part: x}) for at, odd, x in broken(whole)), good=lambda n: n[0] >= 1 and n[1] >= 1)
