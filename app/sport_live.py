"""Every sport and league that is on right now, from all the IPTV channels (the Sport page).

Two kinds of channel tell what they show now. The "event" channels have it in their name, with the teams and the start
("[DAZN] (21/12) 20:45 Barcelona - Girona": iptv_sport.py reads those). The ordinary sports channels have the guide:
what is on now has a title, and the words of a league in it ("Premier League 26/27 - Brighton x Ipswich", "GP Portogallo:
Gara", "NBA: Lakers at Celtics"). Both are told apart by the words of sport_world.py and iptv_sport.py. What is a
repeat, a summary, a magazine or a studio is left out, so is a programme of a team sport that doesn't say who plays.

The same match on several channels is one card; it opens the first of them (your countries and chosen groups first)
and the player has the others to change to. It is put together from all channels, not only the chosen groups, as the
channels of every group can be played and found; it takes about a second, so the answer is kept and made again behind
the page every minute.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timezone

from fastapi import APIRouter

from . import iptv, iptv_sport as sp, quick, sport_pics, sport_results, sport_teams, sport_tv, sport_world

log = logging.getLogger("iptv.sport")
router = APIRouter()

PER_SPORT, PER_LEAGUE, MOST = 24, 30, 150   # the first page shows this many of each sport; a sport on its own, this many of each league, and in all
_SPORTY = re.compile(r"(?i)sport|f1|formula|moto|racing|nascar|dazn|ppv|\bnba\b|\bnfl\b|\bnhl\b|\bmlb\b|ufc|box|eurosport|espn|bein|\btnt\b|golf|tennis|cricket|"
                     r"rugby|arena|eleven|\btsn\b|fight|wwe|event|liga|premier|league|hockey|f[uú]tbol|football|foot\b|fotboll|calcio|handbal|basket|volley|darts|"
                     r"snooker|cycl|\bski|biathlon|padel|match|stadium|viaplay|\bsky\b|setanta|\bmax\b|disney|\bprime\b|dsport|supersport|premiere")
# What isn't the match itself: a repeat, a summary, a studio, news, a film about it.
_NOT_LIVE = re.compile(
    r"(?i)repris|replay|re-?run|\brepeat|\(r\)|\brerun|highlight|h[öo]jdpunkt|h[øo]jdepunkt|resum[eé]|sammandrag|zusammenfassung|resumen|riassunto|sintesi|melhores momentos|"
    r"magazin|magasin|\bnews\b|nyheter|studio|preview|preshow|pre-?match|post-?match|\bclassic|archive|arkiv|documentary|dokument[äa]r|\bbest of\b|story of|"
    r"\bon demand\b|\bdelayed\b|diferido|differita|registrazione|aufzeichnung|\bdiff[ée]r[ée]|שידור חוזר|\bnewsletter|\bpodcast|talk\b|\bshow\b|"
    r"\bhistory of|\bthe story\b|programming|no longer available|coming (?:soon|up)|sändningsuppehåll|\bcountdown|\bwarm-?up|\bpress conf|\bwhiparound|"
    r"\bsportscenter|\bweekly\b|\bweekend\b.*\bshow|\bfocus\b|\bgoals?\b.*\bshow|nedtelling|\bhistorien|\bretro|\bgreatest|"
    r"on-?board|\bbonus\b|driver tracker|timing channel|pit lane|mixed camera|multi-?cam|\bcams?\b|\bfeed\b|\bupcoming\b|strike ?zone|encore|official film|"
    r"being iconic|\bfilm\b|\bmini\b|\bHL\b|\bbehind the\b|motonautisme|powerboat|motorboat|jet ?ski|"
    r"hoogtepunt|samenvatting|uitzending|herhaling|sammanfattning|oppsummering|opsummering|sammendrag|\bsummary|\brecap|\bcompilation|\bmoments\b|\bmemor(?:y|ies)|\brewind|"
    r"\bre-?live|throwback|flashback|\bvault\b|\blegends?\b|season review|year in review|\bwrap\b|[:\-–]\s*the match\s*$|"
    r"\bworkout|weigh-?in|face-?off|\bfan ?fest|tomorrow'?s |caf[eé]\b|\binside\b|\bextra\b|\bbest moments|\bunseen\b|\bthe week\b|an[aá]lisis|analyse|an[aá]lise|\banalysis|repercusi|\bel cierre\b")
# A repeat is often told by the description only.
_REPEAT = re.compile(r"(?i)repris|replay|re-?run|repeat|re-?air|encore|highlights?|h[öo]jdpunkt|שידור חוזר|aufzeichnung|wiederholung|herhaling|powt[óo]rka|gentagelse|"
                     r"differita|diferido|ritrasmissione|rediffusion|repeti[cç][aã]o|reposi[cç][aã]o|repetici[óo]n|\(r\)|\bfrom (?:19|20)\d\d\b|\brecorded\b|\barchive|classic")
# Said to be live, in the languages the guides are in.
_LIVE = re.compile(r"(?i)\blive\b|\bdirekt|\bdirect\b|diretta|en vivo|en directo|ao vivo|na [żz]ywo|\bluzem\b|\bживо\b|بث مباشر|שידור חי|\bin direct|\bdirekte\b|\blive-|\blive:|\bjetzt\b")
_OLD = re.compile(r"\b(?:\d{1,2}[./-]\d{1,2}[./-])?(20\d\d)\b(?![/-]\d\d)")  # (a season, 2026/27 or 2026-27, is not a year gone by)
_TWO = re.compile(r"\s+(?:vs?\.?|x|@|at|/|ضد|contre|gegen|mot)\s+", re.I)
_NOT_TEAM = re.compile(r"(?i)^(?:\d|day\b|round\b|week\b|session\b|final\b|semi|quarter|group\b|part\b|ep\b|episode|season)|[ée]dition|\bfinals?\b|\bfina[lł]")
# What a channel is called says what it shows, but not for these: a channel of wrestling shows much else, and "motorsport" is no league.
_NOT_FROM_NAME = {"wrestling", "kampsport", "motorsport", "hast"}
_CHAFF = re.compile(r"\s*[|(\[].*$|\s+-\s+.*$|\s*:\s+(?:round|week|matchday|game|jornada|giornata|spieltag|rd)\b.*$", re.I)


def _teams(title: str) -> tuple[str, str] | None:
    """The two teams of "Premier League 26/27 - Brighton x Ipswich" or "Arsenal vs Manchester United - English Premier League"."""
    two = sp._split(title)
    if two:
        a, b = (re.sub(r",\s.*$", "", x).strip() for x in two[1:])  # ("Werder B., Bundesliga 2026/2027": the league after a comma)
        a = re.split(r"\s*:\s+", a)[-1] or a  # ("PKO BP Ekstraklasa: Motor Lublin")
        b = re.sub(r"(?i)\s+\d+(?:st|nd|rd|th)\s+(?:odi|t20i?|test)\b.*$", "", b)
        return None if _NOT_TEAM.search(a) or _NOT_TEAM.search(b) else (a, b)
    main = re.sub(r"^\[[^\]]*\]\s*", "", title)
    parts = _TWO.split(main, maxsplit=1)
    if len(parts) != 2:
        return None
    a = re.split(r"\s+-\s+|\s*:\s+", parts[0])[-1].strip(" .")
    b = re.sub(r",\s.*$", "", _CHAFF.sub("", parts[1])).strip(" .")
    if not all(re.search(r"[^\W\d_]{2}", p) and len(p) < 40 and not _NOT_TEAM.search(p) for p in (a, b)):
        return None
    return a, b


_DATED = re.compile(r"(?<![\d:])(\d{1,2})\\?[/.]\s?(\d{1,2})\\?[/.]\s?(\d{4}|\d{2})\b")  # ("Strasbourg - Lorient 5/12/26", day first)


def _is_old(title: str, now: float) -> bool:
    """A year gone by in the title, or a date before today ("5/12/26" is the 5th of December)."""
    year = datetime.fromtimestamp(now, timezone.utc).year
    if any(int(m.group(1)) < year for m in _OLD.finditer(title)):
        return True
    today = datetime.fromtimestamp(now).date()
    for d, m, y in _DATED.findall(title):
        try:
            if datetime(int(y) + (2000 if len(y) == 2 else 0), int(m), int(d)).date() < today:
                return True
        except ValueError:
            pass
    return False


def classify(title: str, name: str, group: str, now: float, desc: str = "") -> tuple[str, str, str] | None:  # noqa: C901
    """(league key, team a, team b) of what a channel shows, or None when it isn't a match or an event of a sport."""
    title = title.strip()
    if not title or sp._NOT.search(title) or _NOT_LIVE.search(title) or sp._YOUTH.search(title) or _is_old(title, now) or _REPEAT.search((desc or "")[:140]):
        return None
    teams = _teams(title)
    key = sp._by_words(title)
    if key == "motorsport":  # ("GP Portogallo: Gara" on a MotoGP channel)
        key = sp._by_words(name) or key
    if not key and teams:
        key = sp.league_of("", title, teams[0], teams[1], now)
    if not key:
        tail = group.split(" - ", 1)[-1]
        key = sp._by_words(name) or (sp._by_words(f"{tail} {title}") if len(tail) <= 9 else None)
        if key in _NOT_FROM_NAME:
            return None
    if not key or not sport_world.in_season(key, now):
        return None
    team_sport = sp.LEAGUES[key][0] in sport_world.TEAM_SPORTS
    if team_sport and not teams:
        return None  # a programme about it
    if key.endswith("-ovrigt") and not teams:
        return None
    return key, *(teams if teams and (team_sport or key in ("dart", "snooker", "kampsport", "tennis", "tennis-gs")) else ("", ""))


def _tid(key: str, name: str) -> str:
    """A team's identity, however a channel writes it ("Brighton and Hove Albion", "Brighton & Hove Albion")."""
    return " ".join(re.sub(r"\band\b", " ", sp.team_id(key, name)).split())


def _sport(key: str) -> str:
    return sport_world.SHOWN.get(key) or sp.LEAGUES[key][0]


def _rank(c: dict, want: set[str]) -> tuple:
    group = c.get("group") or "Övrigt"
    return (group not in want, sp._COUNTRY_RANK.get(iptv.country_of(group), 9), c.get("num") or 0)


def find(now: float | None = None) -> list[dict]:
    """Everything on now, one item for each match or event."""
    now = now or time.time()
    want = iptv.chosen_groups()
    of, _ = iptv.families()
    found: list[dict] = []
    for c in list(iptv.channels.values()):
        if c.get("drm") or c.get("x18") or of.get(c["id"], c["id"]) != c["id"]:
            continue
        name, group = c["name"], c.get("group") or ""
        if iptv._EVENT_NAME.match(name):
            e = sp._event(c, now)
            if e and e["start"] <= now < e["start"] + sp.LEAGUES[e["league"]][4] * 60:
                found.append({"key": e["league"], "a": e["a"], "b": e["b"], "title": e["title"], "start": e["start"],
                              "stop": e["start"] + sp.LEAGUES[e["league"]][4] * 60, "c": c, "where": e["label"], "sure": True, "kickoff": True})
            continue
        progs = iptv.guide.get(c["id"])
        if not progs or not _SPORTY.search(f"{group} {name}"):
            continue
        before: list[tuple[float, str]] = []  # (what this channel showed earlier: a match shown twice in a day is shown again)
        for a, b, title, *more in progs:
            if a > now:
                break
            if b <= now and (len(before) < 40):
                before.append((a, title))
            if b <= now or not 40 * 60 <= b - a <= 9 * 3600:
                continue
            got = classify(title, name, group, now, more[0] if more else "")
            if got:
                key, ta, tb = got
                if tb and sp.LEAGUES[key][0] in sport_world.TEAM_SPORTS and (b - a < MATCH_MIN or _shown_before(key, ta, tb, before)):
                    break  # a summary is a short programme; and a match seen on this channel earlier is shown again
                said = _LIVE.search(f"{title} {(more[0] if more else '')[:200]}")
                found.append({"key": key, "a": ta, "b": tb, "title": f"{ta} – {tb}" if tb else re.sub(r"\s+", " ", title).strip()[:90],
                              "start": a, "stop": b, "c": c, "where": iptv._strip(name)[0], "sure": bool(said)})
            break
    _asked.update(m["key"] for m in found if m["b"])
    found = _on_tv(of, now) + _checked(found, now)
    # the same match on several channels is one: by the teams, else by the league and the half hour it started in
    out: dict[tuple, dict] = {}
    for f in sorted(found, key=lambda f: (not f.get("listed"), _rank(f["c"], want))):  # (the channel the listing names comes first)
        ids = tuple(sorted(_tid(f["key"], t) for t in (f["a"], f["b"]))) if f["b"] else ()
        if f.get("tv"):
            k = ("tv", f["tv"])
        elif f.get("result"):
            k = ("results", f["result"]["id"])
        elif ids:
            k = (_sport(f["key"]), ids)
        else:
            k = (f["key"], int(f["start"] // 1800), "" if f["key"] in sport_world_event_leagues() else f["title"][:30].lower())
        if k not in out and ids:  # ("Bilbao – Real Betis" is "Athletic Bilbao – Real Betis": a name that is part of the other)
            k = next((o for o, m in out.items() if m["b"] and _sport(m["key"]) == _sport(f["key"]) and abs(m["start"] - f["start"]) < 150 * 60
                      and _alike(ids, tuple(sorted(_tid(m["key"], t) for t in (m["a"], m["b"]))))), k)
        if k in out:  # (the same match told as two leagues: the bigger one)
            m = out[k]
            if all(f["c"]["id"] != i for i, _ in m["copies"]):
                m["copies"].append((f["c"]["id"], f["where"]))
            m["sure"] = m["sure"] or f["sure"]
            if f.get("result") and not m.get("result"):
                m["result"] = f["result"]
            if ids and not m.get("tv") and sp.LEAGUES[f["key"]][2] > sp.LEAGUES[m["key"]][2] and abs(f["start"] - m["start"]) < 100 * 60:
                m["key"] = f["key"]
        else:
            out[k] = f | {"copies": [(f["c"]["id"], f["where"])]}
    return list(out.values())


_asked: set[str] = set()  # the leagues of matches seen on the channels, the dropped ones too: their scoreboards are read


def _result(f: dict, now: float) -> dict | None:
    return sport_results.verdict(f["key"], f["a"], f["b"], now) if f["b"] and sp.LEAGUES[f["key"]][0] in sport_world.TEAM_SPORTS else None


def _on_tv(of: dict, now: float) -> list[dict]:
    """What Swedish television has on now, on the channels of the lists that the listing names (the guide may not know of it)."""
    out, ours = [], None
    for e in sport_tv.on(now):
        ours = sport_tv.swedish(of) if ours is None else ours
        f = {"key": e["key"], "a": e["a"], "b": e["b"], "title": sport_tv.shown_as(e), "start": e["start"], "stop": sport_tv.stop(e), "sure": True, "tv": e["id"], "listed": True}
        if e["b"]:
            _asked.add(e["key"])
        v = _result(f, now)
        if v and v["state"] in ("over", "later"):
            continue
        if v and v["state"] != "none":
            f["result"] = v
        out += [f | {"c": c, "where": iptv._strip(c["name"])[0]} for c in sport_tv.channels_of(e, ours)]
    return out


# When no match of a league starts, by the clock here (from, to): what a channel shows then is a repeat, when no scoreboard or listing says otherwise.
_EUROPE = {"cl", "pl", "allsvenskan", "laliga", "seriea", "bundesliga", "el", "cup", "ligue1", "championship", "eliteserien", "ettan", "dam-cl", "shl", "chl",
           "ha", "hockeyettan", "liiga", "handbollsligan", "euroleague", "basketligan", "ssl", "bandy", "eredivisie", "primeira", "superlig", "scotland",
           "belgium", "superliga", "veikkaus", "fb-lower", "fb-other", "basket-eu", "hockey-eu", "hb-eu", "hb-landslag"}
_NO_START = {k: (22.75, 9.0) for k in _EUROPE} | {"asien": (21.0, 3.0), "rugby": (22.75, 4.0)} | dict.fromkeys(("volley", "handboll-ovrigt", "ishockey-ovrigt"), (22.75, 5.0))


def _at_night(key: str, start: float) -> bool:
    if key not in _NO_START:
        return False
    t = datetime.fromtimestamp(start)
    h, (a, b) = t.hour + t.minute / 60, _NO_START[key]
    return h >= a or h < b


def _checked(found: list[dict], now: float) -> list[dict]:
    """What the guide says is on, against the scoreboard and the listing: a match that is over, tomorrow's or not played today
    is dropped. What neither knows stays, but isn't said to be live unless the guide does."""
    out = []
    for f in found:
        v, tv = _result(f, now), sport_tv.about(f["key"], f["a"], f["b"], f["start"], now)
        state = v["state"] if v else ""
        if state in ("over", "later") or (tv and tv[0] == "later" and state in ("", "none")) or (state == "none" and not tv):
            continue
        if v and state != "none":
            f = f | {"result": v, "sure": True}
            tv = tv or (("in", e) if (e := sport_tv.by_kickoff(f["key"], f["a"], f["b"], v["start"], now)) else None)
        if tv and tv[0] == "in":
            f = f | {"tv": tv[1]["id"], "sure": True}
            if not tv[1]["key"].endswith("-ovrigt"):
                f["key"] = tv[1]["key"]  # (Celta's second team isn't in La Liga: the listing knows which league it is)
        if not (tv or f.get("result") or f.get("kickoff")) and _at_night(f["key"], f["start"]):
            continue  # (whatever the guide calls it: "Coupe de France LIVE" at half past four was a repeat)
        if not (f["sure"] or sp.LEAGUES[f["key"]][0] in sport_world.TEAM_SPORTS or f["key"] in sport_world.SEASON):
            continue  # (an event that doesn't say it is live, of a sport with no season: as likely a repeat of one gone by)
        out.append(f)
    return out


def _alike(x: tuple, y: tuple) -> bool:
    """Two pairs of team ids that are the same two teams, one of the names written shorter."""
    part = lambda p, q: set(p.split()) <= set(q.split()) or set(q.split()) <= set(p.split())
    return len(x) == len(y) == 2 and ((part(x[0], y[0]) and part(x[1], y[1])) or (part(x[0], y[1]) and part(x[1], y[0])))


MATCH_MIN = 70 * 60  # a match of a team sport is at least this long on a channel (less is a summary)


def _shown_before(key: str, a: str, b: str, before: list[tuple[float, str]]) -> bool:
    want = sorted((_tid(key, a), _tid(key, b)))
    for _, t in before:
        two = _teams(t)
        if two and sorted((_tid(key, two[0]), _tid(key, two[1]))) == want:
            return True
    return False


_EVENT_LEAGUES: set[str] = set()


def sport_world_event_leagues() -> set[str]:
    """The leagues where two programmes at the same time are one event, whatever the channels call it (a race, a round)."""
    if not _EVENT_LEAGUES:
        _EVENT_LEAGUES.update(k for k, v in sp.LEAGUES.items() if v[0] not in sport_world.TEAM_SPORTS)
    return _EVENT_LEAGUES


# ---------------------------------------------------------------- kept for a minute

_cache: dict = {"at": 0.0, "items": [], "key": None, "making": False}
_lock = threading.Lock()


def _key() -> tuple:
    return (iptv._fam["gen"], len(iptv.guide))


def _renew() -> None:
    try:
        items = find()
        if sport_tv.refresh() + sport_results.refresh({k for k in _asked if sp.LEAGUES[k][0] in sport_world.TEAM_SPORTS}):
            _asked.clear()
            items = find()  # (a scoreboard or the listing was read: the matches that are not on can go now)
        with _lock:
            _cache.update(items=items, at=time.time(), key=_key())
        sport_teams.refresh()
        for m in sorted(items, key=lambda m: -sp.LEAGUES[m["key"]][2]):  # (their pictures are found before the page is opened)
            _badges(m, "")
            _photo(m, {})
    except Exception:
        log.exception("couldn't put together what is on now")
        _cache["at"] = max(_cache["at"], time.time() - 30)
    finally:
        _cache["making"] = False


def current() -> list[dict]:
    """What is on now: at once from what was put together within a minute; older, the answer is given and made again behind."""
    age = time.time() - _cache["at"]
    if _cache["key"] is None or age > 1800:
        with _lock:
            if _cache["key"] is None or time.time() - _cache["at"] > 1800:
                _cache.update(items=find(), at=time.time(), key=_key())
    elif (age > 60 or _cache["key"] != _key()) and not _cache["making"]:
        _cache["making"] = True
        quick.later(_renew)
    now = time.time()
    return [m for m in _cache["items"] if m["stop"] > now]


def keep_fresh() -> None:
    """Made again every two minutes, so the Sport page opens at once whenever it is asked for (it takes 0.5 s to make)."""
    def loop() -> None:
        while True:
            time.sleep(20)
            try:
                if not _cache["making"] and (_cache["key"] != _key() or time.time() - _cache["at"] > 110):
                    _cache["making"] = True
                    _renew()
            except Exception:
                log.exception("couldn't keep what is on now fresh")
    threading.Thread(target=loop, daemon=True, name="sport-live-fresh").start()


# ---------------------------------------------------------------- the answer

_photos: dict[str, str] = {}  # what is on -> its photo, while it is on


def _photo(m: dict, photos: dict[str, str]) -> str:
    """The home team's ground, or a photo of the sport."""
    own = sport_pics.ground(sp.LEAGUES[m["key"]][0], sp.team_id(m["key"], m["a"]), m["a"]) if m["b"] else None
    return (own or photos.get(m["c"]["id"]) or "").rsplit("/", 1)[-1]


def _live_bit(m: dict) -> dict:
    v = m.get("result")
    if not v:
        return {}
    return {"soon": v["state"] == "soon", "kickoff": v["start"]}


def _badges(m: dict, sport: str) -> list[str]:
    logos = (m.get("result") or {}).get("logos") or []
    if m["b"] and len(logos) == 2 and all(logos):  # (the scoreboard's own pictures of both teams)
        return [sport_pics.given_badge(sp.LEAGUES[m["key"]][0], sp.team_id(m["key"], t), t, u) for t, u in zip((m["a"], m["b"]), logos)]
    if not m["b"]:
        return []
    both = [sport_pics.badge(sp.LEAGUES[m["key"]][0], sp.team_id(m["key"], t), t, m["key"]) or "" for t in (m["a"], m["b"])]
    return both if any(both) else []  # (one of them missing: the card has the team's letters there)


def api_live(sport: str = "", per: int = 0) -> dict:
    now = time.time()
    items = current()
    by_sport: dict[str, list] = {}
    for m in items:
        by_sport.setdefault(_sport(m["key"]), []).append(m)

    def order(m: dict) -> tuple:
        # the biggest league first, then yours (a country's order), then the one that started last: it is the freshest
        return (not m["sure"], -sp.LEAGUES[m["key"]][2], _rank(m["c"], set()), -m["start"])
    sports = sorted(by_sport, key=lambda s: (sport_world.ORDER.index(s) if s in sport_world.ORDER else 99, s))
    leagues = [{"sport": s, "key": k, "league": sp.LEAGUES[k][1], "count": n}
               for s in sports for k, n in sorted(((k, sum(1 for m in by_sport[s] if m["key"] == k)) for k in {m["key"] for m in by_sport[s]}),
                                                  key=lambda x: -sp.LEAGUES[x[0]][2])]
    shown: list[dict] = []
    few = max(1, min(per or PER_SPORT, PER_SPORT * 2))  # (the TV asks for fewer: it reads an answer slowly)
    for s in sports:
        if sport and sport not in (s, sport_world.slug(s)):
            continue
        got, seen = [], {}
        for m in sorted(by_sport[s], key=order):
            seen[m["key"]] = seen.get(m["key"], 0) + 1
            if seen[m["key"]] <= PER_LEAGUE and len(got) < (MOST if sport else few):
                got.append(m)
        shown += got
    photos = sport_pics.photos([(m["c"]["id"], m["key"] if m["key"] in sport_pics.PHOTOS else _sport(m["key"])) for m in items], _photos)
    return {"at": now, "total": len(items),
            "sports": [{"name": s, "slug": sport_world.slug(s), "count": len(by_sport[s])} for s in sports], "leagues": leagues if sport else [],
            "items": [{"id": m["c"]["id"], "title": m["title"], "slug": sport_world.slug(_sport(m["key"])),
                       "league": sp._short(m["key"], m["a"], m["b"]), "key": m["key"], "start": m["start"], "stop": m["stop"], "sure": m["sure"],
                       "where": m["where"], **_live_bit(m),
                       "photo": _photo(m, photos), "badges": _badges(m, _sport(m["key"]))} for m in shown]}


@router.get("/api/iptv/live-sport")
def api_live_sport(sport: str = "", per: int = 0):
    return api_live(sport, per)
