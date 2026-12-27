"""SubSource: season entries, episode picking from release names and season packs."""
import io
from json import dumps
import zipfile

import pytest

from app import subsource as SS
from app.opensubs import BadSubtitleFile

SRT = "1\n00:00:01,000 --> 00:00:02,000\nHello.\n"


class FakeResp:
    def __init__(self, json=None, content=b"", status=200):
        self._json, self.status_code = json, status
        self.content = content if json is None else dumps(json).encode()

    def json(self):
        return self._json


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(SS.config, "SUBSOURCE_API_KEY", "k")
    routes, seen = {}, []

    def get(url, params=None, **k):
        seen.append((url, dict(params or {}), k.get("headers", {})))
        for path, resp in routes.items():
            if url.endswith(path):
                return resp
        return FakeResp(status=404)
    monkeypatch.setattr(SS.httpx, "get", get)
    return routes, seen


def sub(sid, names, files=1, ptype="retail", hi=False, downloads=1):
    return {"subtitleId": sid, "releaseInfo": names, "files": files, "productionType": ptype,
            "hearingImpaired": hi, "downloads": downloads}


def test_series_by_imdb_id_picks_the_season_and_episode(api):
    routes, seen = api
    routes["/movies/search"] = FakeResp(json={"data": [
        {"movieId": 1, "title": "The Restaurant", "alternateTitle": "Vår tid är nu", "imdbId": "tt5603140", "season": 1},
        {"movieId": 2, "title": "Other", "imdbId": "tt999", "season": 1}]})
    routes["/subtitles"] = FakeResp(json={"data": [
        sub(10, ["V&#229;r.Tid.&#196;r.Nu.S01.SweSub.720p"], files=10, ptype="transcript", downloads=343),
        sub(11, ["Var.Tid.Ar.Nu.S01E03.1080p"]),          # another episode's file: left out
        sub(12, ["Var.Tid.Ar.Nu.S01E02.1080p"]),          # this one, alone in its zip
        sub(13, ["Var.Tid.Ar.Nu.S01.NORDiC.1080p.WEB"], files=10)]})
    got = SS.client.search("", 1, 2, 2017, True, imdb="tt5603140")
    ids = [c["file_id"] for c in got]
    assert "subsource:11|1x2" not in ids and not any(i.startswith("subsource:11") for i in ids)
    assert ids[0] == "subsource:12|1x2?"                     # retail first, single named file may be loose
    assert "subsource:13|1x2" in ids and "subsource:10|1x2" in ids  # packs: strict
    assert all(c["by_id"] for c in got)
    assert got[-1]["release"] == "Vår.Tid.Är.Nu.S01.SweSub.720p"   # HTML entities undone
    search = next(p for u, p, h in seen if u.endswith("/movies/search"))
    assert search["searchType"] == "imdb" and search["season"] == 1
    assert all(h.get("X-API-Key") == "k" for u, p, h in seen)


def test_film_by_title(api):
    routes, seen = api
    routes["/movies/search"] = FakeResp(json={"data": [{"movieId": 5, "title": "Where the Crawdads Sing", "imdbId": "tt9411972"}]})
    routes["/subtitles"] = FakeResp(json={"data": [sub(50, ["Where.the.Crawdads.Sing.2022.1080p"])]})
    got = SS.client.search("Där kräftorna sjunger", None, None, 2022, False)
    assert got[0]["file_id"] == "subsource:50" and not got[0]["by_id"]
    search = next(p for u, p, h in seen if u.endswith("/movies/search"))
    assert search["searchType"] == "text" and search["year"] == 2022


def test_download_picks_the_episode_from_a_season_pack(api):
    routes, _ = api
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Show.S01E01.srt", "1\n00:00:01,000 --> 00:00:02,000\nOne.\n")
        z.writestr("Show.S01E02.srt", SRT)
    routes["/subtitles/13/download"] = FakeResp(content=buf.getvalue())
    assert "Hello." in SS.client.download("subsource:13|1x2")
    with pytest.raises(BadSubtitleFile):
        SS.client.download("subsource:13|1x7")


def test_refused_key(api, monkeypatch):
    monkeypatch.setattr(SS.httpx, "get", lambda *a, **k: FakeResp(status=401))
    with pytest.raises(SS.SubSourceError):
        SS.client.search("x", None, None, None, False)
