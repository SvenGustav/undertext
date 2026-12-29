"""From the phone to a screen: every page of the app keeps a line open to this server (/api/link), and what a phone sends
is passed on to the screen it is meant for (static/web/link.js is both ends).

A screen (the TV, the Xbox, a computer) says what it shows; phones are told, and send back "play this", "pause" and so on.
Nothing is kept: a screen that closes its page is gone from the list."""
from __future__ import annotations

import asyncio
import json
import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()
log = logging.getLogger("link")
MOST = 40  # lines at a time: more than a home has
screens: dict[WebSocket, dict] = {}  # its line -> {"id", "name", "state"}
phones: set[WebSocket] = set()
_telling: set[asyncio.Future] = set()


async def _send(ws: WebSocket, what: dict) -> None:
    try:
        await asyncio.wait_for(ws.send_text(json.dumps(what, ensure_ascii=False)), 5)
    except Exception:  # gone, or asleep: its own loop ends and takes it off the list
        pass


async def _to_phones(what: dict) -> None:
    if phones:
        await asyncio.gather(*(_send(p, what) for p in list(phones)))


def _list() -> dict:
    return {"screens": [dict(s) for s in screens.values()]}


async def _watched() -> None:
    """A screen says more, and more often, only while a phone listens: an old TV has better things to do."""
    await asyncio.gather(*(_send(s, {"phones": len(phones)}) for s in list(screens)))


def _tell(what) -> None:
    """The others are told on a task of its own: a line that ends may be stopped before it has got round to it."""
    t = asyncio.ensure_future(what)
    _telling.add(t)  # (or it could be thrown away half done)
    t.add_done_callback(_telling.discard)


def _from_here(ws: WebSocket) -> bool:
    """Only the app's own pages: any other site open in a browser at home could otherwise steer the TV."""
    origin = ws.headers.get("origin")
    return not origin or urlsplit(origin).netloc.lower() == (ws.headers.get("host") or "").lower()


def _word(value, most: int) -> str:
    return value.strip()[:most] if isinstance(value, str) else ""


@router.websocket("/api/link")
async def line(ws: WebSocket):
    if not _from_here(ws) or len(screens) + len(phones) >= MOST:
        await ws.close(1008)
        return
    await ws.accept()
    try:
        while True:
            text = await ws.receive_text()
            if len(text) > 60000:
                continue
            try:
                m = json.loads(text)
            except ValueError:
                continue
            if isinstance(m, dict):
                await _take(ws, m)
    except (WebSocketDisconnect, KeyError, RuntimeError):  # (KeyError: something that isn't text)
        pass
    finally:
        if ws in phones:
            phones.discard(ws)
            _tell(_watched())
        if screens.pop(ws, None):
            _tell(_to_phones(_list()))


async def _take(ws: WebSocket, m: dict) -> None:
    if m.get("role") == "phone":
        phones.add(ws)
        await _send(ws, _list())
        await _watched()
    elif m.get("role") == "screen" and _word(m.get("id"), 40):
        me = _word(m["id"], 40)
        for old in [s for s, d in screens.items() if d["id"] == me and s is not ws]:  # its page loaded again
            screens.pop(old, None)
        screens[ws] = {"id": me, "name": _word(m.get("name"), 40) or "Skärm", "state": {}}
        await _send(ws, {"phones": len(phones)})
        await _to_phones(_list())
    elif ws in screens and isinstance(m.get("state"), dict):
        screens[ws]["state"] = m["state"]
        await _to_phones({"id": screens[ws]["id"], "state": m["state"]})
    elif ws in screens and isinstance(m.get("say"), str):
        await _to_phones({"id": screens[ws]["id"], "say": m["say"][:200]})
    elif ws in phones and isinstance(m.get("do"), str):
        to = next((s for s, d in screens.items() if d["id"] == m.get("to")), None)
        if to is None:
            await _send(ws, _list())  # (it left meanwhile)
        else:
            await _send(to, {k: v for k, v in m.items() if k != "to"})


@router.get("/api/link")
def now():
    """What is on where (for whoever is about to restart the server)."""
    return {"phones": len(phones), "screens": [{"name": s["name"], "playing": bool(s["state"].get("play")), "paused": bool(s["state"].get("paused")),
                                                 "show": s["state"].get("show") or ""} for s in screens.values()]}
