"""Where each title was left, for every device: "Fortsätt titta" on the phone goes on from the TV's.

A device sends what it has watched (the same small notes it keeps for itself: how far, of how long, when, and the
title and picture to show) and asks for what the others have sent since it last asked. For each title the newest
note counts. Kept in data/progress.json, the newest 400. A device can keep to itself (a switch under Min lista):
it then neither sends nor asks. A device that hasn't entered the parental lock's code isn't told of what the lock
hides.

Clocks: notes are timed by the device that wrote them. One whose clock is more than two minutes off the PC's says
so by sending its time along, and its notes are moved to the PC's time, and back again for the one asking."""
from __future__ import annotations

import json
import math
import logging
import threading
import time

from fastapi import APIRouter
from pydantic import BaseModel

from . import config, iptv, iptv_vod, lock

log = logging.getLogger("progress")

FILE = config.DATA_DIR / "progress.json"
MOST = 400
_items: dict[str, dict] = {}  # the video's id -> its note ("at": when, in the PC's time; "seen": when it came)
_read_from: list = [None]
_mutex = threading.Lock()
router = APIRouter()


def _read() -> dict[str, dict]:
    if _read_from[0] != FILE:
        _read_from[0] = FILE
        _items.clear()
        try:
            d = json.loads(FILE.read_text(encoding="utf-8"))
            _items.update({k: v for k, v in d.items() if isinstance(v, dict)})
        except (OSError, ValueError, AttributeError):
            pass
    return _items


def _write() -> None:
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_items, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(FILE)
    except OSError as e:
        log.info("not written: %s", e)


def _shift(theirs: float, ours: float) -> float:
    return ours - theirs if theirs and abs(ours - theirs) > 120_000 else 0.0


def _hidden(vid: str) -> bool:
    if lock.is_open():
        return False
    c = iptv.channels.get(vid)
    return bool(c and c.get("x18")) or iptv_vod._x18(vid) or bool(lock.age_limit() and iptv_vod._too_old(vid))


class Notes(BaseModel):
    now: float = 0
    items: dict[str, dict] = {}


@router.post("/api/progress")
def api_put(body: Notes):
    kept = 0
    with _mutex:
        ours = time.time() * 1000  # (inside: a note stamped before an answer that came after it would never be sent)
        shift = _shift(body.now, ours)
        items = _read()
        for vid, e in list(body.items.items())[:300]:
            try:
                at = float(e.get("at") or 0) + shift
            except (TypeError, ValueError):
                continue
            if not math.isfinite(at):
                continue  # ("nan" would be kept, and no answer with it in could be sent)
            if not vid or len(vid) > 200 or len(json.dumps(e)) > 4000 or at <= items.get(vid, {}).get("at", 0):
                continue
            items[vid] = {**e, "at": min(at, ours), "seen": ours}
            kept += 1
        if kept:
            for vid in sorted(items, key=lambda k: -items[k]["at"])[MOST:]:
                del items[vid]
            _write()
    return {"now": ours, "kept": kept}


@router.get("/api/progress")
def api_get(since: float = 0, now: float = 0, limit: int = 200, gone: int = 0):
    """What came since `since` (the "now" of the last answer), newest first. gone: also the notes that say a title
    was taken away ({"at", "gone": 1}: its progress is under another id now), for an app that knows what they are."""
    with _mutex:
        ours = time.time() * 1000
        rows = sorted(((vid, e) for vid, e in _read().items() if e.get("seen", 0) > since), key=lambda r: -r[1]["at"])
    out, shift = {}, _shift(now, ours)
    for vid, e in rows[:max(1, min(limit, MOST))]:
        if not _hidden(vid) and (gone or not e.get("gone")):
            out[vid] = {**{k: v for k, v in e.items() if k != "seen"}, "at": e["at"] - shift}
    return {"now": ours, "items": out}
