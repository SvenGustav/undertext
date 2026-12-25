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

import functools
import json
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
_TAG = re.compile(r"^\s*\[[^\]]*\]\s*(?=\S)")  # ("[Horse Racing] Kempton": what the channel calls the sport, not the title)
_CHAFF = re.compile(r"\s*[|(\[].*$|\s+-\s+.*$|\s*:\s+(?:round|week|matchday|game|jornada|giornata|spieltag|rd)\b.*$", re.I)


def _teams(title: str) -> tuple[str, str] | None:
    """The two teams of "Premier League 26/27 - Brighton x Ipswich" or "Arsenal vs Manchester United - English Premier League"."""
    two = sp._split(title)
    if two:
        a, b = (re.sub(r",\s.*$", "", x).strip() for x in two[1:])  # ("Werder B., Bundesliga 2026/2027": the league after a comma)
        a = re.split(r"\s*:\s+|(?<=[^\W\d_]{5})\.\s+", a)[-1] or a  # ("PKO BP Ekstraklasa: Motor Lublin", "Prancūzijos futbolo taurė. Milizac")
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


# The sport a title names itself, in the languages of the guides: the clubs can't tell ("Košarka: Evroliga: Milano - Paris" was a
# French football cup, a round of show jumping in Barcelona a Spanish one).
_SAID = [(re.compile(r"(?i)\bko[šs]ark|koszyk|\bbasket|\bpallacanestro|\bkrep[šs]in|баскетбол"), "Basket"),
         (re.compile(r"(?i)je[źz]dziec|\bequestrian|\bridsport|\bshow ?jumping|longines|\bkonjeni|\bhípica"), "Hästsport"),
         (re.compile(r"(?i)čiuožim|figure skating|konst[åa]kning|łyżwiarst|\bisu grand prix|patinage artistique|eiskunstlauf|umetnostno drsanje"), "Konståkning"),
         (re.compile(r"(?i)\bodbojk|siatk[óo]wk|\bvolley|\bpallavolo|\btinklin|волейбол"), "Volleyboll"),
         (re.compile(r"(?i)\brukomet|\brokomet|pi[łl]ka r[ęe]czna|\bhandb|\bhåndb|\bbalonmano|\bpallamano|\brankin|гандбол"), "Handboll"),
         (re.compile(r"(?i)\bhokej|\bledo ritul|\bishockey|\bice hockey|хокке"), "Ishockey")]
_ANY_LEAGUE = {"Basket": "basket-ovrigt", "Volleyboll": "volley", "Handboll": "handboll-ovrigt", "Ishockey": "ishockey-ovrigt"}
_EURO_BASKET = re.compile(r"(?i)\be[uv]ro(?:lig|leag|leg|cup|kup|puchar)")


def _of_sport(key: str | None, title: str) -> str | None:
    """The league, when it is of the sport the title names; else that sport's own (None: a sport with no two teams)."""
    said = next((s for rx, s in _SAID if rx.search(title)), None)
    if not said or (key and sp.LEAGUES[key][0] == said):
        return key
    if said == "Basket" and _EURO_BASKET.search(title):
        return "euroleague"
    return _ANY_LEAGUE.get(said)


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
    key = _of_sport(key, title)
    if not key or not sport_world.in_season(key, now):
        return None
    team_sport = sp.LEAGUES[key][0] in sport_world.TEAM_SPORTS
    if team_sport and not teams:
        return None  # a programme about it
    if key.endswith("-ovrigt") and not teams:
        return None
    return key, *(teams if teams and (team_sport or key in ("dart", "snooker", "kampsport", "tennis", "tennis-gs")) else ("", ""))


@functools.lru_cache(maxsize=30000)
def _tid(key: str, name: str) -> str:
    """A team's identity, however a channel writes it ("Brighton and Hove Albion", "Brighton & Hove Albion")."""
    return " ".join(re.sub(r"\band\b", " ", sp.team_id(key, name)).split())


def _sport(key: str) -> str:
    return sport_world.SHOWN.get(key) or sp.LEAGUES[key][0]


def _rank(c: dict, want: set[str]) -> tuple:
    group = c.get("group") or "Övrigt"
    return (group not in want, sp._COUNTRY_RANK.get(iptv.country_of(group), 9), c.get("num") or 0)


# A list names a channel for every match of a service, and sends only some of them: the others answer 407. That is known only by
# asking, so what the channels answered when they were opened is kept: one that had nothing is left out for a while, and
# so is a whole service when three of its channels had nothing and none had something.
SILENT, SERVICE_SILENT = 30 * 60, 12 * 3600
_told: dict = {"file": None, "by": {}}  # channel -> [when, had something, its service]


def _service_of(c: dict) -> str:
    m = re.match(r"\s*\[([^\]]+)\]", c["name"])
    return f"{c.get('group') or ''}|{m[1].lower() if m else ''}"


def _silent(events: list[dict], now: float) -> set[str]:
    """The ids of the channels made for one event that are known to send nothing."""
    f = iptv.DIR / "silent.json"
    if _told["file"] != f:
        try:
            got = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {}
        _told.update(file=f, by=got if isinstance(got, dict) else {})
    by, before = _told["by"], len(_told["by"])
    new = False
    for c in events:
        a = iptv.answered.get(c["url"])
        if a and (c["id"] not in by or by[c["id"]][0] < a[0]):
            by[c["id"]] = [a[0], a[1], _service_of(c)]
            new = True
    for k in [k for k, v in by.items() if now - v[0] > SERVICE_SILENT]:
        del by[k]
    if new or len(by) != before:
        try:
            f.write_text(json.dumps(by, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            log.info("couldn't keep which channels are silent: %s", e)
    count: dict[str, list[int]] = {}
    for _, ok, service in by.values():
        count.setdefault(service, [0, 0])[bool(ok)] += 1
    dead = {s for s, (no, yes) in count.items() if no >= 3 and not yes}
    return {c["id"] for c in events if _service_of(c) in dead or (c["id"] in by and not by[c["id"]][1] and now - by[c["id"]][0] < SILENT)}


def _of_event(c: dict) -> bool:
    return bool(iptv._EVENT_NAME.match(c["name"])) or ((c.get("group") or "") in sp._DATED_ZONE and bool(sp._DATED_NAME.match(c["name"])))


def find(now: float | None = None) -> list[dict]:
    """Everything on now, one item for each match or event."""
    now = now or time.time()
    want = iptv.chosen_groups()
    of, _ = iptv.families()
    found: list[dict] = []
    silent = _silent([c for c in list(iptv.channels.values()) if _of_event(c)], now)
    for c in list(iptv.channels.values()):
        if c["id"] in silent or c.get("drm") or c.get("x18") or of.get(c["id"], c["id"]) != c["id"]:
            continue
        name, group = c["name"], c.get("group") or ""
        dated = group in sp._DATED_ZONE and sp._DATED_NAME.match(name)
        if dated or iptv._EVENT_NAME.match(name):
            e = None if dated and _NOT_LIVE.search(name) else sp._event(c, now)
            if e and e["start"] <= now < e["start"] + sp.LEAGUES[e["league"]][4] * 60:
                found.append({"key": e["league"], "a": e["a"], "b": e["b"], "title": e["title"], "start": e["start"],
                              "stop": e["start"] + sp.LEAGUES[e["league"]][4] * 60, "c": c, "where": e["label"], "sure": True, "kickoff": True})
            continue
        progs = iptv.guide.get(c["id"])
        if not progs or not _sporty(group, name):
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
                found.append({"key": key, "a": ta, "b": tb, "title": f"{ta} – {tb}" if tb else re.sub(r"\s+", " ", _TAG.sub("", title)).strip()[:90],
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


_NOT_ONCE = {"Cricket", "Baseboll"}  # (a match of several days, two in a day: the same teams again is no repeat)


# (the same names and titles are asked about every other minute, tens of thousands of them: the answers are kept)
@functools.lru_cache(maxsize=80000)
def _sporty(group: str, name: str) -> bool:
    return bool(_SPORTY.search(f"{group} {name}"))


@functools.lru_cache(maxsize=30000)
def _not_live(title: str) -> bool:
    return bool(_NOT_LIVE.search(title))


KEPT = 36 * 3600  # (what was on is remembered this long: the guide forgets it each time it is read anew)
_shown: dict = {"titles": None, "file": None, "saved": 0.0}


def _shown_titles() -> dict[str, float]:
    """Title -> when it was first on, of the last day and a half."""
    f = iptv.DIR / "shown.json"
    if _shown["titles"] is None or _shown["file"] != f:
        try:
            got = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {}
        _shown.update(titles=got if isinstance(got, dict) else {}, file=f, saved=0.0)
    return _shown["titles"]


def _remember(titles: dict[str, float], now: float) -> None:
    for t in [t for t, a in titles.items() if a < now - KEPT]:
        del titles[t]
    if now - _shown["saved"] > 600:
        _shown["saved"] = now
        try:
            _shown["file"].write_text(json.dumps(titles, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            log.info("couldn't keep what has been shown: %s", e)


def _seen_earlier(found: list[dict], now: float) -> set[int]:
    """The ones (by their place in the list) whose two teams were on another channel hours before: a match is played once, and
    this is it again. (One cup match was in the guide at 02:30, 04:30, 10:00, 13:30, 15:30 and 18:00 on the same day.)"""
    ask = [(i, f) for i, f in enumerate(found) if f["b"] and not f.get("kickoff") and sp.LEAGUES[f["key"]][0] in sport_world.TEAM_SPORTS - _NOT_ONCE]
    earlier = _shown_titles()
    for c in list(iptv.channels.values()):
        if not _sporty(c.get('group') or '', c['name']):
            continue
        for a, b, title, *_ in iptv.guide.get(c["id"]) or []:
            if a > now:
                break
            if a > now - KEPT and b - a >= MATCH_MIN and a < earlier.get(title, now) and _teams_of(title) and not _not_live(title):
                earlier[title] = a
    _remember(earlier, now)
    pairs = [(a, two) for title, a in earlier.items() if (two := _teams_of(title))]
    out = set()
    for i, f in ask:
        mine = tuple(sorted(_tid(f["key"], t) for t in (f["a"], f["b"])))
        apart = (4 if f["sure"] else 2.5) * 3600  # (a guide can be an hour or two wrong)
        if any(a < f["start"] - apart and _alike(mine, tuple(sorted(_tid(f["key"], t) for t in two))) for a, two in pairs):
            out.add(i)
    return out


@functools.lru_cache(maxsize=20000)
def _teams_of(title: str) -> tuple[str, str] | None:
    return _teams(title)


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
_NO_START = {k: (22.75, 11.0) for k in _EUROPE} | {"cl": (22.75, 14.0), "el": (22.75, 14.0), "euroleague": (22.75, 15.0), "chl": (22.75, 14.0)} | {"asien": (21.0, 3.0), "rugby": (22.75, 4.0)} | dict.fromkeys(("volley", "handboll-ovrigt", "ishockey-ovrigt"), (22.75, 5.0))


def _at_night(key: str, start: float) -> bool:
    if key not in _NO_START:
        return False
    t = datetime.fromtimestamp(start)
    h, (a, b) = t.hour + t.minute / 60, _NO_START[key]
    return h >= a or h < b


def _checked(found: list[dict], now: float) -> list[dict]:
    """What the guide says is on, against the scoreboard and the listing: a match that is over, tomorrow's or not played today
    is dropped. What neither knows stays, but isn't said to be live unless the guide does."""
    out, again = [], _seen_earlier(found, now)
    for i, f in enumerate(found):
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
        if not (tv or f.get("result") or f.get("kickoff")) and (i in again or _at_night(f["key"], f["start"])):
            continue  # (whatever the guide calls it: "Coupe de France LIVE" at half past four was a repeat)
        if not (f["sure"] or sp.LEAGUES[f["key"]][0] in sport_world.TEAM_SPORTS or f["key"] in sport_world.SEASON):
            continue  # (an event that doesn't say it is live, of a sport with no season: as likely a repeat of one gone by)
        out.append(f)
    return out


def _alike(x: tuple, y: tuple) -> bool:
    """Two pairs of team ids that are the same two teams, one of the names written shorter."""
    if not all((*x, *y)):
        return False  # (a name in Arabic or Greek letters is empty here: it was "part of" every other)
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

_cache: dict = {"at": 0.0, "items": [], "next": [], "key": None, "making": False}
_lock = threading.Lock()


def _key() -> tuple:
    return (iptv._fam["gen"], len(iptv.guide))


def coming(now: float) -> list[dict]:
    """The next few on Swedish television that the lists have a channel for: what the page tells when nothing is on."""
    out, ours = [], None
    for e in sport_tv.later(now, now + 24 * 3600):
        ours = sport_tv.swedish(iptv.families()[0]) if ours is None else ours
        cs = sport_tv.channels_of(e, ours)
        if cs and all(m["title"] != sport_tv.shown_as(e) for m in out):
            out.append({"title": sport_tv.shown_as(e), "start": e["start"], "where": iptv._strip(cs[0]["name"])[0]})
        if len(out) == 4:
            break
    return out


def _renew() -> None:
    try:
        items = find()
        if sport_tv.refresh() + sport_results.refresh({k for k in _asked if sp.LEAGUES[k][0] in sport_world.TEAM_SPORTS}):
            _asked.clear()
            items = find()  # (a scoreboard or the listing was read: the matches that are not on can go now)
        with _lock:
            _cache.update(items=items, next=coming(time.time()), at=time.time(), key=_key())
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
               for s in sports for k, n in sorted(((k, sum(1 for m in by_sport[s] if m["key"] == k and m["sure"])) for k in {m["key"] for m in by_sport[s]}),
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
    return {"at": now, "total": (known := sum(1 for m in items if m["sure"])), "maybe": len(items) - known,  # (maybe: no one says they are live, they can be repeats)
            "next": [] if known else [n for n in _cache["next"] if n["start"] > now],
            "sports": [{"name": s, "slug": sport_world.slug(s), "count": sum(1 for m in by_sport[s] if m["sure"])} for s in sports], "leagues": leagues if sport else [],
            "items": [{"id": m["c"]["id"], "title": m["title"], "slug": sport_world.slug(_sport(m["key"])),
                       "league": sp._short(m["key"], m["a"], m["b"]), "key": m["key"], "start": m["start"], "stop": m["stop"], "sure": m["sure"],
                       "where": m["where"], **_live_bit(m),
                       "photo": _photo(m, photos), "badges": _badges(m, _sport(m["key"]))} for m in shown]}


@router.get("/api/iptv/live-sport")
def api_live_sport(sport: str = "", per: int = 0):
    return api_live(sport, per)
