"""Two ways to answer within a blink (the app's limit for anything on screen is 0.1 s).

answer(): a list that takes long to make (the chosen channels, a film row, A–Ö) is kept as the bytes that are
sent, packed and unpacked. Whoever asks gets what is kept at once; when that is older than a few seconds it is
made again behind the answer, so the next one to ask has it new. A change of what it is made from (its
`version`) makes it at once.

Index: a search in a quarter of a million names as one search in one long text, which Python does in C. Names
are folded first (fold): "jonssonligan" finds "Jönssonligan", as a TV's keyboard has no ö."""
from __future__ import annotations

import bisect
import contextvars
import gzip
import json
import logging
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from itertools import accumulate

from fastapi import Request, Response

log = logging.getLogger("quick")

MOST = 64                       # answers kept (one per list and device's own choices)
_kept: dict = {}                # key -> [made, version, bytes, packed bytes, being made again]
_mutex = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="quick")
WARM_FOR = 1800.0               # an answer kept warm is made again by itself this long after it was last asked for
_warm: dict = {}                # key -> [last asked, made again when this old, version, build, the asker's settings]
_warming: list = []             # (the thread that does it, once there is one)


def _make(key, version, build) -> list:
    raw = json.dumps(build(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    hit = [time.time(), version, raw, gzip.compress(raw, 5), False]
    with _mutex:
        _kept.pop(key, None)
        _kept[key] = hit  # (newest last)
        while len(_kept) > MOST:
            _kept.pop(next(iter(_kept)))
    return hit


def _again(key, version, build) -> None:
    try:
        _make(key, version, build)
    except Exception as e:  # what is kept stays, and the next one to ask tries again
        log.info("%s: not made again (%s)", key[0] if isinstance(key, tuple) else key, e)
        with _mutex:
            hit = _kept.get(key)
            if hit:
                hit[4] = False


def answer(request: Request, key, version, build, fresh: float = 20, keep: float = 900, warm: float = 0, ver=None,
           owner=None) -> Response:
    """What build() returns, as the answer to send. Kept under `key` while `version` stays the same: newer than
    `fresh` seconds it is sent as it is, older it is sent and made again behind it, older than `keep` it is made
    first. warm: made again by itself whenever it is that old, for half an hour after it was last asked for (a
    list that says what is on now: whoever comes back to it gets it at once, and it is never far behind). ver: what
    gives `version` anew, so a warm answer is also made again when what it is made from has changed (the channel
    lists are read anew twice a day, their guides more often: the next one to open Kanaler waited for it). owner:
    whose answer it is (a device): the one kept warm for it before, under another key, is let go."""
    now = time.time()
    if warm:
        _keep_warm(key, now, warm, version, build, ver, owner)
    with _mutex:
        hit = _kept.get(key)
        if hit and (hit[1] != version or now - hit[0] > keep):
            hit = None
        again = bool(hit) and now - hit[0] > fresh and not hit[4]
        if again:
            hit[4] = True
    if hit is None:
        hit = _make(key, version, build)
    elif again:  # (with this request's own settings: whether its device has entered the parental lock's code)
        _pool.submit(contextvars.copy_context().run, _again, key, version, build)
    packed = "gzip" in request.headers.get("accept-encoding", "")
    headers = {"Vary": "Accept-Encoding", "Cache-Control": "no-store"}
    if packed:
        headers["Content-Encoding"] = "gzip"
    return Response(hit[3] if packed else hit[2], media_type="application/json", headers=headers)


_owned: dict = {}  # a device -> the key kept warm for it


def _keep_warm(key, now: float, every: float, version, build, ver=None, owner=None) -> None:
    with _mutex:
        if owner is not None:
            old = _owned.get(owner)
            _owned[owner] = key
            while len(_owned) > 4 * MOST:
                _owned.pop(next(iter(_owned)))
            if old is not None and old != key and old not in _owned.values():
                _warm.pop(old, None)  # (its favourites or last channels changed: the list as it was isn't asked for
                _kept.pop(old, None)  # again, and if it is, it is made anew and not sent as it was then)
        tried = _warm[key][5] if key in _warm else 0.0
        _warm[key] = [now, every, version, build, contextvars.copy_context(), tried, ver]  # (the newest asker's settings)
        start = not _warming
        if start:
            _warming.append(threading.Thread(target=_warmer, daemon=True, name="quick-warm"))
    if start:
        _warming[0].start()


def _warm_due(now: float) -> list:
    """What is to be made again now (and what nobody came back to is let go)."""
    due, newer = [], {}
    with _mutex:
        asking = [(key, w[6]) for key, w in _warm.items() if w[6]]
    for key, ver in asking:  # (asked outside the lock: it may take one of its own)
        try:
            newer[key] = ver()
        except Exception:
            pass
    with _mutex:
        for key, w in list(_warm.items()):
            asked, every, version, build, ctx, tried, _ = w
            hit = _kept.get(key)
            if key in newer and newer[key] != version and hit is not None and now - asked <= WARM_FOR:
                if not hit[4] and now - tried > 5:  # what it is made from changed: made again now
                    hit[4], w[5], w[2] = True, now, newer[key]
                    due.append((ctx, key, newer[key], build))
            elif now - asked > WARM_FOR:
                del _warm[key]  # nobody came back to it: let go, and with it what was kept (it would be sent as it
                _kept.pop(key, None)  # is, up to half an hour old, to whoever asks next)
            elif hit is None or hit[1] != version:
                if now - asked > 15:  # (younger: it is being made for the one who asked, this very moment)
                    del _warm[key]  # (a new version is made when it is next asked for, and kept warm from then)
            elif now - max(hit[0], tried) > every and not hit[4]:  # (tried: one that couldn't be made isn't tried at once)
                hit[4], w[5] = True, now
                due.append((ctx, key, version, build))
    return due


def _warmer() -> None:
    while True:
        time.sleep(5)
        for ctx, key, version, build in _warm_due(time.time()):
            try:
                ctx.run(_again, key, version, build)  # (one at a time: none of them is waited for)
            except Exception as e:
                log.info("keeping an answer warm: %s", type(e).__name__)


def prime(key, version, build) -> None:
    """Make an answer before anyone asks (after a start), unless it is there."""
    with _mutex:
        hit = _kept.get(key)
    if not hit or hit[1] != version:
        _again(key, version, build)


def later(fn, *args) -> None:
    """Run it behind whatever is being answered."""
    _pool.submit(contextvars.copy_context().run, fn, *args)


def forget() -> None:
    with _mutex:
        _kept.clear()
        _warm.clear()
        _owned.clear()


_PLAIN = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "đ": "d", "ð": "d", "þ": "th", "ł": "l", "ı": "i", "\n": " ", "\r": " "})


def fold(s: str) -> str:
    """"Jönssonligan & Mäster" -> "jonssonligan & master": small letters without their marks."""
    s = (s or "").lower()
    if not s.isascii():
        s = "".join(ch for ch in unicodedata.normalize("NFKD", s.translate(_PLAIN)) if not unicodedata.combining(ch))
    return s.replace("\n", " ")


class Index:
    """Lines to search in (folded already). find(words): the numbers of the lines that hold every word."""

    def __init__(self, lines: list[str]):
        self.text = "\n".join(lines)
        self.starts = list(accumulate((len(x) + 1 for x in lines), initial=0))[:len(lines)]
        self.n = len(lines)

    def find(self, words: list[str], most: int = 0) -> list[int]:
        """most: stop after that many (a single letter is in nearly every line; the first lines are then it)."""
        words = sorted((w for w in words if w), key=len, reverse=True)  # the longest is the rarest
        if not words or not self.n:
            return []
        first, rest, text, starts, out, pos, size = words[0], words[1:], self.text, self.starts, [], 0, len(self.text)
        while True:
            i = text.find(first, pos)
            if i < 0:
                return out
            row = bisect.bisect_right(starts, i) - 1
            end = starts[row + 1] - 1 if row + 1 < self.n else size
            if not rest or all(w in text[starts[row]:end] for w in rest):
                out.append(row)
                if most and len(out) >= most:
                    return out
            pos = end + 1
            if pos >= size:
                return out
