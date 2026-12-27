"""SubDL client: search results to candidates, and picking one episode out of a season pack."""
import io
from json import dumps
import zipfile

import pytest

from app import subdl as D


class FakeResp:
    def __init__(self, status=200, json=None, content=b""):
        self.status_code, self._json, self.text = status, json, ""
        self.content = content if json is None else dumps(json).encode()

    def json(self):
        return self._json


def test_search_and_pack_download(monkeypatch):
    monkeypatch.setattr(D.config, "SUBDL_API_KEY", "k")
    body = {"status": True, "results": [{"name": "The Bridge"}], "subtitles": [
        {"url": "/subtitle/9-9.zip", "release_name": "S01E03", "season": 1, "episode": 3},           # other episode
        {"url": "/subtitle/1-1.zip", "release_name": "pack", "full_season": True, "episode_from": 1,
         "episode_end": 10, "hi": False, "unpack_files": []},                                           # pack, no index
        {"url": "/subtitle/2-2.zip", "release_name": "pack2", "full_season": True, "unpack_files": [
            {"url": "/subtitle/2-2/f2?api_key=k", "season": 1, "episode": 2, "format": "srt"}]},                  # pack with files
        {"url": "/subtitle/3-3.zip?api_key=k", "release_name": "hi", "season": 1, "episode": 2, "hi": True},
    ]}
    seen = {}
    monkeypatch.setattr(D.httpx, "get", lambda url, params=None, **k: seen.update(params or {}) or FakeResp(json=body))
    c = D.client.search("bron", 1, 2, None, True)
    assert seen["episode_number"] == 2 and seen["type"] == "tv" and seen["languages"] == "EN"
    assert [x["file_id"] for x in c] == ["subdl:/subtitle/1-1.zip|1x2", "subdl:/subtitle/2-2/f2", "subdl:/subtitle/3-3.zip|1x2?"]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("The.Bridge.S01E01.srt", "one")
        z.writestr("The.Bridge.S01E02.srt", "two")
        z.writestr("The.Bridge.S01E12.srt", "twelve")
    monkeypatch.setattr(D.httpx, "get", lambda url, **k: FakeResp(content=buf.getvalue()))
    assert D.client.download("subdl:/subtitle/1-1.zip|1x2") == "two"
    assert D.client.download("subdl:/subtitle/1-1.zip|1x12") == "twelve"


def test_nothing_found_is_empty_not_error(monkeypatch):
    monkeypatch.setattr(D.config, "SUBDL_API_KEY", "k")
    monkeypatch.setattr(D.httpx, "get", lambda url, **k: FakeResp(json={"status": False, "error": "can't find movie or tv"}))
    assert D.client.search("okänd", None, None, None, False) == []


def _zip(*names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, n)
    return buf.getvalue()


def test_episode_zips(monkeypatch):
    def serve(data):
        monkeypatch.setattr(D.httpx, "get", lambda url, **k: FakeResp(content=data))
    serve(_zip("Bron.S01E01.srt", "Bron.S01E02.srt"))  # "one episode", but the zip holds two: the named one
    assert D.client.download("subdl:/subtitle/3-3.zip|1x2?") == "Bron.S01E02.srt"
    serve(_zip("bron-avsnitt-tva.srt"))  # one file, not named by episode: it's the one
    assert D.client.download("subdl:/subtitle/3-3.zip|1x2?") == "bron-avsnitt-tva.srt"
    serve(_zip("Bron.S01E01.srt", "Bron.S01E03.srt"))  # a pack without the episode: just this file is no good
    with pytest.raises(D.BadSubtitleFile):
        D.client.download("subdl:/subtitle/1-1.zip|1x2")
    serve(b"PK not really a zip")
    with pytest.raises(D.BadSubtitleFile):
        D.client.download("subdl:/subtitle/1-1.zip")
