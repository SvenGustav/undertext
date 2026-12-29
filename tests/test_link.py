"""The phone as a remote (app/link.py): what a phone sends reaches the screen it is meant for, and nobody else's page may send."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import link


@pytest.fixture
def home():
    link.screens.clear()
    link.phones.clear()
    app = FastAPI()
    app.include_router(link.router)
    with TestClient(app) as c:
        yield c


def test_a_press_reaches_the_chosen_screen_only(home):
    with home.websocket_connect("/api/link") as tv, home.websocket_connect("/api/link") as xbox, home.websocket_connect("/api/link") as phone:
        tv.send_json({"role": "screen", "id": "a", "name": "TV:n"})
        assert tv.receive_json() == {"phones": 0}
        xbox.send_json({"role": "screen", "id": "b", "name": "Xbox"})
        assert xbox.receive_json() == {"phones": 0}
        phone.send_json({"role": "phone"})
        assert [s["name"] for s in phone.receive_json()["screens"]] == ["TV:n", "Xbox"]
        assert tv.receive_json() == xbox.receive_json() == {"phones": 1}  # (now they say more)
        tv.send_json({"state": {"play": "abc", "show": "Bron", "paused": False}})
        assert phone.receive_json() == {"id": "a", "state": {"play": "abc", "show": "Bron", "paused": False}}
        phone.send_json({"to": "a", "do": "key", "v": "Enter"})
        phone.send_json({"to": "b", "do": "pause"})
        assert tv.receive_json() == {"do": "key", "v": "Enter"}
        assert xbox.receive_json() == {"do": "pause"}
        assert home.get("/api/link").json()["screens"][0] == {"name": "TV:n", "playing": True, "paused": False, "show": "Bron"}


def test_a_screen_that_closes_is_gone_and_one_loaded_again_is_there_once(home):
    with home.websocket_connect("/api/link") as phone:
        phone.send_json({"role": "phone"})
        assert phone.receive_json() == {"screens": []}
        with home.websocket_connect("/api/link") as one, home.websocket_connect("/api/link") as again:
            one.send_json({"role": "screen", "id": "a", "name": "TV:n"})
            assert len(phone.receive_json()["screens"]) == 1
            again.send_json({"role": "screen", "id": "a", "name": "TV:n"})
            assert len(phone.receive_json()["screens"]) == 1
        assert phone.receive_json() == {"screens": []}
        phone.send_json({"to": "a", "do": "key", "v": "Enter"})
        assert phone.receive_json() == {"screens": []}  # (told that it isn't there)


def test_another_site_cannot_steer_and_nonsense_ends_nothing(home):
    with pytest.raises(WebSocketDisconnect):
        with home.websocket_connect("/api/link", headers={"origin": "https://example.com"}) as ws:
            ws.receive_json()
    with home.websocket_connect("/api/link", headers={"origin": "http://testserver"}) as ws:
        for junk in ("{", "[]", "7", '{"role": 5}', '{"role": "screen", "id": []}', '{"do": "key"}', '{"state": 3}', "x" * 70000):
            ws.send_text(junk)
        ws.send_json({"role": "phone"})
        assert ws.receive_json() == {"screens": []}
