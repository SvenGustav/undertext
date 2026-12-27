"""The logos of whole leagues at once, from ESPN's lists of teams (one read a league, kept for two months).

sport_pics.py asks TheSportsDB about a team at a time, ten a minute, which is an hour for an evening's matches. These lists
have the teams of the leagues shown most, so only the others are asked about there. Only the leagues' names go out.
"""
from __future__ import annotations

import logging
import threading
import time

import httpx

from . import config, disk, loose, net

log = logging.getLogger("iptv.sport")
URL = "https://site.api.espn.com/apis/site/v2/sports/{path}/teams?limit=1000"
FILE = config.DATA_DIR / "sport_teams.json"
KEEP, RETRY, PAUSE = 60 * 86400, 86400, 2

# Of a name that several have, the first league here has it.
PATHS = {
    "Fotboll": ["soccer/" + x for x in (
        "eng.1 esp.1 ita.1 ger.1 fra.1 swe.1 nor.1 den.1 ned.1 por.1 sco.1 bel.1 tur.1 eng.2 eng.3 eng.4 esp.2 ita.2 ger.2 fra.2 aut.1 gre.1 sui.1 "
        "uefa.champions uefa.europa uefa.europa.conf usa.1 mex.1 bra.1 arg.1 ksa.1").split()],
    "Ishockey": ["hockey/nhl"], "Basket": ["basketball/nba", "basketball/wnba", "basketball/mens-college-basketball"],
    "Amerikansk fotboll": ["football/nfl", "football/college-football"], "Baseboll": ["baseball/mlb"],
}
# Cups of other parts of the world: their Everton and Barcelona are not Europe's.
OWN = {"libertadores": ["soccer/conmebol.libertadores", "soccer/conmebol.sudamericana"], "asien": ["soccer/afc.champions", "soccer/jpn.1", "soccer/aus.1"],
       "afrika": ["soccer/caf.champions"], "concacaf": ["soccer/concacaf.champions"]}
ONLY = {"ncaa-bb": "basketball/mens-college-basketball", "ncaa-fb": "football/college-football"}

_lists: dict[str, dict] = {}   # path -> {"at", "teams": {name: logo, or "" when two teams share the name}}
_lock = threading.Lock()
_state = {"loaded": False, "reading": False}


def norm(name: str) -> str:
    from .iptv_sport import norm as n  # (here: that module loads this one)
    return n(name)


def _load() -> None:
    with _lock:
        if not _state["loaded"]:
            _state["loaded"] = True
            for k, v in loose.entries(disk.read(FILE), {"at": float, "teams": {}}, "at", "teams").items():
                _lists[k] = v | {"teams": {t: u for t, u in v["teams"].items() if isinstance(u, str)}}


def small(url: str) -> str:
    """ESPN's logos at 160 pixels (they are 500: slow for the TV to unpack)."""
    at = "https://a.espncdn.com"
    return f"{at}/combiner/i?img={url[len(at):]}&w=160&h=160" if url.startswith(at + "/i/") else url


def parse(raw: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    raw = loose.fit(raw, {"sports": [{"leagues": [{"teams": [{"team": {
        "displayName": str, "shortDisplayName": str, "name": str, "location": str, "logos": [{"href": str}]}}]}]}]}) or {}
    for league in (raw.get("sports") or [{}])[0].get("leagues") or []:
        for t in league.get("teams") or []:
            t = t.get("team") or {}
            url = next((x.get("href") or "" for x in t.get("logos") or []), "")
            if not url.startswith("https://a.espncdn.com/i/"):
                continue
            for n in {norm(t.get(k) or "") for k in ("displayName", "shortDisplayName", "name", "location")} - {""}:
                out[n] = url if out.get(n, url) == url else ""
    return out


def logo(key: str, sport: str, names: list[str]) -> str | None:
    """A team's logo by one of its names: from its own league first."""
    from . import sport_results
    _load()
    first = [p for p in (sport_results.PATHS.get(key), ONLY.get(key)) if p]
    paths = OWN[key] if key in OWN else list(dict.fromkeys(first + PATHS.get(sport, [])))
    for p in paths:
        teams = (_lists.get(p) or {}).get("teams") or {}
        for n in names:
            if teams.get(norm(n)):
                return small(teams[norm(n)])
    return None


def refresh() -> None:
    """Read the lists that are missing or two months old, one at a time, behind everything else."""
    _load()
    if _state["reading"]:
        return
    now = time.time()
    due = [p for p in dict.fromkeys(sum([*PATHS.values(), *OWN.values()], [])) if now - (_lists.get(p) or {}).get("at", 0) > KEEP]
    if not due:
        return
    _state["reading"] = True

    def work() -> None:
        try:
            for p in due:
                try:
                    r = net.get(URL.format(path=p), timeout=25)
                    r.raise_for_status()
                    e = {"at": time.time(), "teams": parse(loose.read(r.content, {}))}
                except (httpx.HTTPError, ValueError, AttributeError) as x:
                    log.info("no team list for %s: %s", p, type(x).__name__)
                    e = {"at": time.time() - KEEP + RETRY, "teams": (_lists.get(p) or {}).get("teams") or {}}
                with _lock:
                    _lists[p] = e
                    disk.keep(FILE, _lists)
                time.sleep(PAUSE)
        except OSError:
            log.exception("couldn't keep the team lists")
        finally:
            _state["reading"] = False
    threading.Thread(target=work, daemon=True, name="team-lists").start()
