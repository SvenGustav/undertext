"""What Swedish television shows of sport, and on which channel: the listing of tvmatchen.nu.

The scoreboard (sport_results.py) knows the results of the big leagues. This knows every sport that is sent in Sweden, when
it starts, and the channels that have it: so a match or a race is known to be on, one that the guide has no word of is
found, and the channel that has it is the one that opens.

One page is read, every four hours (it has the day until late in the night), and kept on disk: a restart asks nothing. The page
leaves out what has been on for a while, so what was read is kept until it is over. Nothing goes out but the request for the page.
"""
from __future__ import annotations

import html
import logging
import re
import threading
import time
from datetime import datetime

import httpx

from . import config, disk, iptv, iptv_sport as sp, loose, net, sport_world
from .sport_results import _same

log = logging.getLogger("iptv.sporttv")
URL = "https://www.tvmatchen.nu/"
FILE = config.DATA_DIR / "sport_tv.json"
EVERY, RETRY = 4 * 3600, 1800
EARLY = 10 * 60           # a channel is on the air this long before the start

_lock = threading.Lock()
_state: dict = {"at": 0.0, "events": {}}
_loaded: list[bool] = []
_ROW = re.compile(r'(?=<div id="\d+" data-analytics-element="match_click")')
_HEAD = re.compile(r'<div id="(\d+)"[^>]*?data-analytics-match="([^"]*?) \| (\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)" data-analytics-sport="([^"]*)" data-analytics-league="([^"]*)"')
_CHANNEL = re.compile(r'class="match-details-channel-rt" alt="([^"]*)"')
# Its names of leagues that ours don't have the words of, and what a sport is when the league is unknown.
_LEAGUES = {"portugisiska ligan": "primeira", "national league": "hockey-eu", "alpina världscupen": "alpint", "skidskytte världscupen": "biathlon",
            "längdskidor världscupen": "skidor"}
_SPORTS = {"Fotboll": "fotboll-ovrigt", "Ishockey": "ishockey-ovrigt", "Basket": "basket-ovrigt", "Handboll": "handboll-ovrigt", "Rugby": "rugby", "Dart": "dart",
           "Snooker": "snooker", "Cykel": "cykling", "Golf": "golf", "Tennis": "tennis", "Volleyboll": "volley", "Bandy": "bandy", "Innebandy": "ssl",
           "Motor": "motorsport", "Fighting": "kampsport", "Friidrott": "friidrott", "Simning": "simning", "Gymnastik": "gymnastik", "Padel": "racket",
           "Badminton": "racket", "Bordtennis": "racket", "Trav": "hast", "Ridsport": "hast", "Amerikansk fotboll": "fb-us-other", "Baseball": "baseball"}


def _key(sport: str, league: str, title: str) -> str | None:
    key = _LEAGUES.get(league.lower()) or sp._by_words(league) or sp._by_words(f"{league} {title}")
    plain = _SPORTS.get(sport)
    if key and plain and sp.LEAGUES[plain][0] in sport_world.TEAM_SPORTS and sp.LEAGUES[key][0] != sp.LEAGUES[plain][0]:
        key = None  # (a league's words that are another sport's)
    key = key or plain
    return key if key in sp.LEAGUES else None


def parse(page: str) -> list[dict]:
    out = []
    for part in _ROW.split(page)[1:]:
        m = _HEAD.match(part)
        if not m:
            continue
        title, sport, league = (html.unescape(m[i]).strip() for i in (2, 8, 9))
        key = _key(sport, league, title)
        if not key:
            continue
        a = b = ""
        if sp.LEAGUES[key][0] in sport_world.TEAM_SPORTS:
            a, sep, b = title.partition(" - ")
            if not sep:
                continue  # (a studio, a draw)
        out.append({"id": m[1], "title": title, "a": a.strip(), "b": b.strip(), "key": key, "league": league,
                    "start": sp._epoch(datetime(*(int(m[i]) for i in range(3, 8))), 1),  # (Swedish time)
                    "channels": list(dict.fromkeys(html.unescape(c) for c in _CHANNEL.findall(part)))})
    return out


def _load() -> None:
    with _lock:
        if _loaded:
            return
        _loaded.append(True)
        got = disk.read(FILE) or {}
        if loose.number(got.get("at")) is not None and isinstance(got.get("events"), dict):
            _state.update(at=got["at"], events={k: e for k, e in got["events"].items() if isinstance(e, dict) and loose.number(e.get("start")) is not None
                                                  and e.get("key") in sp.LEAGUES and all(isinstance(e.get(x), str) for x in ("id", "title", "a", "b"))})


def refresh(now: float | None = None, fetch=None) -> int:
    """The page read again when it is due; 1 when it was."""
    now = now or time.time()
    _load()
    if now - _state["at"] < EVERY:
        return 0
    try:
        got = parse((fetch or _get)())
        if not got:
            log.warning("tvmatchen: no events found on the page (has it changed?)")
    except (httpx.HTTPError, OSError, ValueError) as e:
        log.info("tvmatchen: %s", type(e).__name__)
        got = []
    with _lock:
        events = {i: e for i, e in _state["events"].items() if e["start"] > now - 12 * 3600} | {e["id"]: e for e in got}
        _state.update(at=now if got else now - EVERY + RETRY, events=events)
        disk.keep(FILE, _state)
    return 1


def _get() -> str:
    r = net.get(URL, timeout=15, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True)
    r.raise_for_status()
    return r.text


def stop(e: dict) -> float:
    return e["start"] + sp.LEAGUES[e["key"]][4] * 60


def on(now: float) -> list[dict]:
    """What is on now, the last to start first."""
    _load()
    with _lock:
        events = list(_state["events"].values())
    return sorted((e for e in events if e["start"] - EARLY <= now < stop(e)), key=lambda e: -e["start"])


def later(now: float, until: float) -> list[dict]:
    """What starts after now, the first first."""
    _load()
    with _lock:
        events = list(_state["events"].values())
    return sorted((e for e in events if now < e["start"] <= until), key=lambda e: e["start"])


def about(key: str, a: str, b: str, start: float, now: float) -> tuple[str, dict] | None:
    """("in" | "later", the listing's event) for what a channel shows, or None when the listing doesn't have it.
    Two teams are told by their names, an event by its league and that the programme starts near it."""
    sport = sp.LEAGUES[key][0]
    live = on(now)
    if sport not in sport_world.TEAM_SPORTS:
        e = next((e for e in live if e["key"] == key and e["start"] - 90 * 60 <= start < stop(e)), None)
        return ("in", e) if e else None
    with _lock:
        coming = [e for e in _state["events"].values() if e["start"] - EARLY > now]
    for state, events in (("in", live), ("later", coming)):
        for e in events:
            if e["b"] and sp.LEAGUES[e["key"]][0] == sport and ((_same(a, [e["a"]]) and _same(b, [e["b"]])) or (_same(a, [e["b"]]) and _same(b, [e["a"]]))):
                return state, e
    return None


def by_kickoff(key: str, a: str, b: str, start: float, now: float) -> dict | None:
    """The same match under other names ("Celta Fortuna" is "Celta de Vigo II"): one team and the kick-off are enough, as no team plays twice at once."""
    return next((e for e in on(now) if e["b"] and sp.LEAGUES[e["key"]][0] == sp.LEAGUES[key][0] and abs(e["start"] - start) <= 15 * 60
                 and any(_same(x, [y]) for x in (a, b) for y in (e["a"], e["b"]))), None)


def _name(s: str) -> str:
    """"V Sport Vinter", "V Vinter" and "Viasat Sport Vinter" are one channel; so are "TV6" and "TV6 Sweden"."""
    s = re.sub(r"\b(?:sweden|sverige|hd|se)\b|\(.*?\)", " ", s.lower())
    s = re.sub(r"\bv(?:iasat)? sport\b", "v", s)
    return re.sub(r"[^a-z0-9åäö+]", "", s)


def channels_of(e: dict, ours: dict[str, dict]) -> list[dict]:
    """Our channels that have the event; `ours` is swedish()."""
    return [ours[n] for n in map(_name, e["channels"]) if n in ours]


def swedish(of: dict) -> dict[str, dict]:
    """name -> channel, for the Swedish ones (the first copy of each)."""
    out: dict[str, dict] = {}
    for c in list(iptv.channels.values()):
        if iptv.country_of(c.get("group") or "") in ("Sweden", "Sverige") and not (c.get("drm") or c.get("x18")) and of.get(c["id"], c["id"]) == c["id"]:
            if not iptv._EVENT_NAME.match(c["name"]):
                out.setdefault(_name(iptv._strip(c["name"])[0]), c)
    return out


def shown_as(e: dict) -> str:
    """"Alpina Världscupen: Slalom (Herr), Åk 2", "Leeds – Fulham"."""
    if e["b"]:
        return " – ".join(re.sub(r"(?i)^(?:hc|fc|if)\s+(?=\S{4})|\s+(?:fc|hf|cf)$", "", t) for t in (e["a"], e["b"]))
    t = e["title"].replace(" - ", ", ")
    return t if not e["league"] or e["league"].lower() in t.lower() or e["key"] == "dart" else f"{e['league']}: {t}"
