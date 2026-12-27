"""OpenSubtitles client: network trouble becomes OpenSubsError, and an expired login is renewed."""
from json import dumps

import httpx
import pytest

from app import opensubs as O


class Resp:
    def __init__(self, status=200, json=None, content=b""):
        self.status_code, self._json, self.text = status, json, ""
        self.content = content if json is None else dumps(json).encode()

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


class FakeClient:
    def __init__(self, handler):
        self.handler = handler

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, **k):
        return self.handler("GET", url, k)

    def post(self, url, **k):
        return self.handler("POST", url, k)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(O.config, "OPENSUBTITLES_API_KEY", "k")
    monkeypatch.setattr(O.config, "OPENSUBTITLES_USERNAME", "u")
    monkeypatch.setattr(O.config, "OPENSUBTITLES_PASSWORD", "p")
    c = O.OpenSubtitles()

    def use(handler):
        monkeypatch.setattr(O.httpx, "Client", lambda **k: FakeClient(handler))
    return c, use


def test_network_errors_are_opensubs_errors(client):
    c, use = client

    def down(method, url, k):
        raise httpx.ConnectError("no route")
    use(down)
    with pytest.raises(O.OpenSubsError):
        c.search("bron", 1, 2, None, True)
    with pytest.raises(O.OpenSubsError):
        c.download(1)
    use(lambda m, url, k: Resp(200, json={"no": "link"}) if url.endswith("/download") else Resp(200, json={"token": "t"}))
    with pytest.raises(O.OpenSubsError):
        c.download(1)


def test_expired_login_is_renewed(client):
    c, use = client
    c._token = "old"
    calls = []

    def handler(method, url, k):
        calls.append(url.rsplit("/", 1)[-1])
        if url.endswith("/login"):
            return Resp(200, json={"token": "new"})
        if url.endswith("/download"):
            ok = k["headers"].get("Authorization") == "Bearer new"
            return Resp(200, json={"link": "https://dl/file"}) if ok else Resp(401, json={})
        return Resp(200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHi\n")
    use(handler)
    assert "Hi" in c.download(1)
    assert calls == ["download", "login", "download", "file"]
