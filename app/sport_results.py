"""Is the match really on? Asked of a public scoreboard (ESPN's), because a channel's guide can't tell a match from its repeat.

A guide says "Leeds – Fulham, 19:15–21:15" the same way for the match and for the repeat on the next evening. The scoreboard
knows who plays today, which has started, and which is over. For a match of a league it covers, a match that isn't on its
day's board, is over, or starts in more than 25 minutes is left out. A league it doesn't cover, or a board that can't be had,
says nothing: then the guide's word stands.

Asked seldom and kept on disk: the day's matches are set, and whether one is on follows from its kick-off, so a board is read
every six hours (which is why no score is shown: it would be old). A restart asks nothing. Only the league's name and the date go out.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from . import config, disk, iptv_sport as sp, loose, net

log = logging.getLogger("iptv.results")
DIR = config.DATA_DIR / "sport_results"
URL = "https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day}&limit=300"

EVERY, RETRY = 6 * 3600, 1800
SOON = 25 * 60            # a match that starts within this is shown with its kick-off
PATHS = {
    "pl": "soccer/eng.1", "championship": "soccer/eng.2", "laliga": "soccer/esp.1", "seriea": "soccer/ita.1", "bundesliga": "soccer/ger.1",
    "ligue1": "soccer/fra.1", "eredivisie": "soccer/ned.1", "primeira": "soccer/por.1", "superlig": "soccer/tur.1", "scotland": "soccer/sco.1",
    "belgium": "soccer/bel.1", "mls": "soccer/usa.1", "ligamx": "soccer/mex.1", "brasil": "soccer/bra.1", "argentina": "soccer/arg.1",
    "saudi": "soccer/ksa.1", "eliteserien": "soccer/nor.1", "allsvenskan": "soccer/swe.1", "superliga": "soccer/den.1",
    "nba": "basketball/nba", "wnba": "basketball/wnba", "nfl": "football/nfl", "nhl": "hockey/nhl", "mlb": "baseball/mlb",
}
ALL_SOCCER = "soccer/all"  # (says what it has; no word from it says nothing)
_lock = threading.Lock()
_boards: dict[tuple[str, str], dict] = {}
_loaded: list[bool] = []
_STOP = {"fc", "cf", "afc", "sc", "ac", "as", "club", "de", "the", "and", "ii", "u21", "u23", "b"}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s.replace("&", " and ")).strip()


def _tokens(s: str) -> set[str]:
    return {t for t in _norm(s).split() if t not in _STOP and (len(t) > 1 or t.isdecimal())}


def _same(ours: str, names: list[str]) -> bool:
    """A channel's "Athletic", "B Dortmund", "CLE" or "Man Utd" against a team's names on the board."""
    n, t = _norm(ours), _tokens(ours)
    for i, v in enumerate(names):
        if n and n == _norm(v):
            return True
        tv = _tokens(v)
        # (the board's name within ours counts for its full names only: "Los Angeles" is in both the Lakers and the Clippers)
        if t and tv and (t <= tv or (i < 2 and tv <= t and any(len(x) >= 4 for x in tv))):
            return True
    return False


def _day(now: float, back: int = 0) -> str:
    return (datetime.fromtimestamp(now) - timedelta(days=back)).strftime("%Y%m%d")


def _file(path: str, day: str) -> Path:
    return DIR / (path.replace("/", "_") + "_" + day + ".json")


def _load() -> None:
    if _loaded:
        return
    _loaded.append(True)
    for f in list(DIR.glob("*.json")):  # (one damaged file is one board less, not all that come after it)
        d = disk.read(f)
        if d and isinstance(d.get("path"), str) and isinstance(d.get("day"), str) and isinstance(d.get("events"), list) and loose.number(d.get("at")) is not None:
            _boards[(d["path"], d["day"])] = d


def _events(raw: dict) -> list[dict]:
    out = []
    for e in (loose.fit(raw, {"events": [{"date": str}]}) or {}).get("events") or []:
        try:
            c = e["competitions"][0]
            st = e["status"]["type"]
            when = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).timestamp()
            out.append({"id": str(e["id"]), "start": when, "state": str(st.get("state") or ""), 
                        "teams": [[str(x["team"].get(k) or "") for k in ("displayName", "shortDisplayName", "name", "location", "abbreviation")]
                                  for x in c["competitors"]],
                        "logos": [x["team"].get("logo", "") if str(x["team"].get("logo", "")).startswith("https://a.espncdn.com/") else "" for x in c["competitors"]]})
        except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
            continue
    return out


def _stale(b: dict | None, now: float) -> bool:
    if not b or (b["events"] and "logos" not in b["events"][0]):  # (or kept by an older version, without the teams' pictures)
        return True
    return now - b["at"] > (RETRY if b.get("err") else EVERY)


def refresh(keys: set[str], now: float | None = None, fetch=None) -> int:
    """Read again the boards (of the leagues in `keys`, today's and yesterday's) that are due; how many were asked for."""
    now = now or time.time()
    _load()
    paths = sorted({PATHS[k] for k in keys if k in PATHS} | ({ALL_SOCCER} if any(k not in PATHS for k in keys) else set()))
    asked = 0
    for path in paths:
        for back in (0, 1):
            day = _day(now, back)
            with _lock:
                due = _stale(_boards.get((path, day)), now)
            if not due:
                continue
            asked += 1
            try:
                raw = (fetch or _get)(path, day)
                b = {"path": path, "day": day, "at": now, "events": _events(raw)}
            except (httpx.HTTPError, ValueError, OSError) as e:
                log.info("no scoreboard for %s %s: %s", path, day, type(e).__name__)
                with _lock:
                    old = _boards.get((path, day))
                b = {"path": path, "day": day, "at": now, "err": True, "events": (old or {}).get("events", [])}
            with _lock:
                _boards[(path, day)] = b
            disk.keep(_file(path, day), b)
            if fetch is None:
                time.sleep(0.4)  # (slowly)
    return asked


def _get(path: str, day: str) -> dict:
    r = net.get(URL.format(path=path, day=day), timeout=10, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True)
    r.raise_for_status()
    return loose.read(r.content, {})


def verdict(key: str, a: str, b: str, now: float | None = None) -> dict | None:
    """What the board says of a match: {"state": "in" | "soon" | "over" | "later" | "none", "id", "start", "logos"}, or None when it can't tell."""
    now = now or time.time()
    _load()
    path = PATHS.get(key)
    mapped = bool(path)
    path = path or ALL_SOCCER
    boards = []
    with _lock:
        for back in (0, 1):
            bd = _boards.get((path, _day(now, back)))
            if bd and not bd.get("err") and now - bd["at"] < 2 * EVERY:
                boards.append(bd)
    if not boards:
        return None
    for bd in boards:
        for e in bd["events"]:
            if len(e["teams"]) == 2 and ((_same(a, e["teams"][0]) and _same(b, e["teams"][1])) or (_same(a, e["teams"][1]) and _same(b, e["teams"][0]))):
                if e["state"] == "post" or now >= e["start"] + sp.LEAGUES[key][4] * 60:
                    state = "over"
                elif e["start"] <= now:
                    state = "in"
                else:
                    state = "soon" if e["start"] - now <= SOON else "later"
                flip = len(e["teams"]) == 2 and not _same(a, e["teams"][0])  # (the board may name them the other way round)
                lg = e.get("logos") or ["", ""]
                return {"state": state, "id": e["id"], "start": e["start"], "logos": lg[::-1] if flip else lg}
    # (not on a board that has today's and yesterday's matches: not played today. A board of "all soccer" lists only some.)
    return {"state": "none"} if mapped and len(boards) == 2 else None
