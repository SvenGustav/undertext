"""The parental lock.

What a list marks as for adults only (a channel group like "XX | FOR ADULT", a film category like "ADULT +18")
is left out of every list, search and row, and can't be played either, on every device, until the code is
entered on that device. A device stays open for four hours, or until it is locked again there (through a restart
of the server too: which devices are open is kept beside the code, as a fingerprint of what each holds).

Without a code chosen, nothing opens it: the adult content is simply not there. The code is chosen under
"Hantera listor"; changing it needs the old one. A forgotten code: delete data/lock.json on the PC.

With a code there can be an age limit too (7, 11 or 15): a locked device is then not shown, and can't play, a
film or series from a list that is for older viewers than that, as far as its age rating is known.

Who is asking is known per request (a cookie); everything that runs by itself (reading ahead, posters, the
start page's banner) runs locked.
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import re
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from . import config

FILE = config.DATA_DIR / "lock.json"
COOKIE = "sg_lock"
OPEN_FOR = 4 * 3600
ROUNDS = 200_000

# A channel group or film category that is for adults ("XX | FOR ADULT", "ADULT +18 PORN", "XXX"), and channels
# that are by their name wherever a list put them. Not "Adult Swim" (cartoons) or "Sky Sport+ 18" (a number).
ADULT_GROUP = re.compile(r"(?i)\bxxx?\b|\bfor adults?\b|\badults? ?(?:only|\+ ?18|18 ?\+|tv|channels?|movies?|vod)\b|\+ ?18\b|\b18 ?\+|\bporn|\berotic|\bvuxen")
ADULT_NAME = re.compile(r"(?i)\bxxx\b|\bporn|\berotic|\bhustler\b|\bbrazzers\b|\bpenthouse\b|\bdorcel\b|\bredlight\b|\bprivate tv\b|\bplayboy(?: tv)?\s*$")

_open: contextvars.ContextVar[bool] = contextvars.ContextVar("lock_open", default=False)
who: contextvars.ContextVar[str] = contextvars.ContextVar("who", default="")  # the address of the device asking
_tokens: dict[str, float] = {}      # the fingerprint of a device's token -> when it stops opening
_read_from: list = [None]           # the file those were read from
_tries: dict[str, dict] = {}        # device -> wrong codes in a row, and until when no more are taken from it
_mutex = threading.RLock()  # (also around every reading-changing-writing of the file: two at once lost one's change)
AGES = (0, 7, 11, 15)               # the age limits to choose from (0: none)
_age: list = [None]                 # the limit chosen (None: not read yet)


def adult_group(name: str) -> bool:
    return bool(ADULT_GROUP.search(name or ""))


def adult_channel(name: str, group: str) -> bool:
    return adult_group(group) or bool(ADULT_NAME.search(name or ""))


def is_open() -> bool:
    """Whether the one asking has entered the code (on this device, in the last hours)."""
    return _open.get()


def hidden(adult) -> bool:
    return bool(adult) and not _open.get()


def as_locked(fn, *args):
    """Run it as for a device that hasn't entered the code: for what is put together once and kept for every
    device (a title's "more like this", the banner, A–Ö), whoever happened to ask first."""
    mark = _open.set(False)
    try:
        return fn(*args)
    finally:
        _open.reset(mark)


def age_limit() -> int:
    """The oldest age rating a locked device is shown (0: no limit)."""
    if _age[0] is None:
        a = _stored().get("age")
        _age[0] = a if a in AGES else 0
    return _age[0]


def too_old(age) -> bool:
    """Whether a title with this age rating (None: not known) is kept from the device asking."""
    return bool(age) and not _open.get() and 0 < age_limit() < age


# ---------------------------------------------------------------- the code

def _stored() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _hash(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), ROUNDS).hex()


def has_pin() -> bool:
    return bool(_stored().get("hash"))


def _right(pin: str) -> bool:
    """Whether `pin` is the code. Wrong ones are counted: after five in a row comes a wait, longer each time."""
    with _mutex:  # (counted for each device: a child guessing on one doesn't make the others wait)
        now = time.time()
        for k in [k for k, t in _tries.items() if t["until"] < now - 3600]:
            del _tries[k]
        mine = _tries.setdefault(who.get(), {"n": 0, "until": 0.0})
        if now < mine["until"]:
            raise HTTPException(429, f"För många försök. Vänta {int(mine['until'] - now) + 1} sekunder.")
        s = _stored()
        ok = bool(s.get("hash")) and hmac.compare_digest(_hash(pin or "", s["salt"]), s["hash"])
        if ok:
            mine.update(n=0, until=0.0)
        else:
            mine["n"] += 1
            mine["until"] = now + min(900, 30 * 2 ** (mine["n"] - 5)) if mine["n"] >= 5 else now
        return ok


def set_pin(new: str) -> None:
    with _mutex:
        if not new:
            FILE.unlink(missing_ok=True)  # (and the age limit with it: nothing could lift it)
            _age[0] = 0
        else:
            salt = secrets.token_hex(16)
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"salt": salt, "hash": _hash(new, salt), "age": age_limit()}), encoding="utf-8")
            tmp.replace(FILE)
        _opened().clear()  # every device is locked again
        _keep_opened()


def set_age(age: int) -> None:
    with _mutex:
        s = _stored()
        s["age"] = age
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s), encoding="utf-8")
        tmp.replace(FILE)
        _age[0] = age
    for f in list(age_changed):
        f()


age_changed: list = []  # called when the age limit changes (films' ratings are then fetched)


def _token_of(cookie_header: str) -> str:
    m = re.search(r"(?:^|;\s*)" + COOKIE + r"=([0-9a-f]{32})", cookie_header or "")
    return m.group(1) if m else ""


def _mark(token: str) -> str:
    return hashlib.sha256(token.encode("ascii", "replace")).hexdigest()


def _opened() -> dict[str, float]:
    """The open devices, read from the file the first time (they stay open through a restart)."""
    if _read_from[0] != FILE:
        _read_from[0] = FILE
        now = time.time()
        _tokens.update({k: u for k, u in (_stored().get("open") or {}).items() if isinstance(u, (int, float)) and u > now})
    return _tokens


def _keep_opened() -> None:
    s = _stored()
    if not s.get("hash"):
        return
    now = time.time()
    s["open"] = {k: u for k, u in _tokens.items() if u > now}
    try:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s), encoding="utf-8")
        tmp.replace(FILE)
    except OSError:  # (then a restart locks them, as before)
        pass


def _valid(token: str) -> bool:
    return bool(token) and _opened().get(_mark(token), 0) > time.time()


class Middleware:
    """Tells the rest of the server, for the length of one request, whether the device asking is open."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        me = who.set((scope.get("client") or ("",))[0] or "")
        cookie = next((v.decode("latin-1") for k, v in scope.get("headers") or () if k == b"cookie"), "") if _opened() else ""
        mark = _open.set(_valid(_token_of(cookie)))
        try:
            await self.app(scope, receive, send)
        finally:
            _open.reset(mark)
            who.reset(me)


# ---------------------------------------------------------------- API

router = APIRouter()


class PinIn(BaseModel):
    pin: str = ""
    old: str = ""
    new: str = ""
    age: int = 0


@router.get("/api/lock")
def api_state():
    return {"set": has_pin(), "open": is_open(), "age": age_limit()}


@router.post("/api/lock/age")
def api_age(body: PinIn):
    """The age limit for locked devices: from a device that is open, or with the code."""
    if not has_pin():
        raise HTTPException(400, "Ingen kod är vald än.")
    if body.age not in AGES:
        raise HTTPException(400, "Välj 7, 11 eller 15 år, eller ingen gräns.")
    if not is_open() and not _right(body.pin):
        raise HTTPException(403, "Fel kod.")
    set_age(body.age)
    return api_state()


@router.post("/api/lock/open")
def api_open(body: PinIn, response: Response):
    if not has_pin():
        raise HTTPException(400, "Ingen kod är vald än.")
    if not _right(body.pin):
        raise HTTPException(403, "Fel kod.")
    token = secrets.token_hex(16)
    with _mutex:
        now = time.time()
        for t in [t for t, until in _opened().items() if until < now]:
            del _tokens[t]
        _tokens[_mark(token)] = now + OPEN_FOR
        _keep_opened()
    response.set_cookie(COOKIE, token, max_age=OPEN_FOR, httponly=True, samesite="lax", path="/")
    return {"set": True, "open": True, "age": age_limit()}


@router.post("/api/lock/close")
def api_close(request: Request, response: Response):
    with _mutex:
        _opened().pop(_mark(_token_of(request.headers.get("cookie", ""))), None)
        _keep_opened()
    response.delete_cookie(COOKIE, path="/")
    return {"set": has_pin(), "open": False, "age": age_limit()}


@router.post("/api/lock/pin")
def api_pin(body: PinIn, response: Response):
    """Choose the code, change it (with the old one), or take it away (new: "")."""
    if has_pin() and not _right(body.old):
        raise HTTPException(403, "Fel kod.")
    if body.new and not re.fullmatch(r"\d{4,8}", body.new):
        raise HTTPException(400, "Koden ska vara fyra till åtta siffror.")
    set_pin(body.new)
    response.delete_cookie(COOKIE, path="/")
    return {"set": has_pin(), "open": False, "age": age_limit()}
