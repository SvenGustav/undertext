from datetime import datetime, timezone

import pytest

from app import iptv, iptv_sport as sport, sport_pics, sport_teams

# Tuesday 15 December 2026, 19:00 in Sweden
NOW = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def tv(monkeypatch, tmp_path):
    """A list of channels: tv([(group, name), ...]) -> their ids."""
    monkeypatch.setattr(iptv, "DIR", tmp_path)
    monkeypatch.setattr(sport, "WATCHED_FILE", tmp_path / "watched.json")
    monkeypatch.setattr(sport, "watched", {"teams": {}, "leagues": {}, "shows": {}})
    monkeypatch.setattr(sport, "_loaded", [True])
    monkeypatch.setattr(sport.time, "time", lambda: NOW)
    monkeypatch.setattr(sport_pics, "_known", {})
    monkeypatch.setattr(sport_teams, "_state", {"loaded": True, "reading": True})  # (no list is read)
    monkeypatch.setattr(sport_teams, "_lists", {})
    monkeypatch.setattr(sport_pics, "_queue", [])
    monkeypatch.setattr(sport_pics, "_given", {})
    monkeypatch.setattr(sport_pics, "_loaded", [True])
    monkeypatch.setattr(sport_pics, "_worker", [None])  # nothing is looked up during tests
    monkeypatch.setattr(iptv, "PREFS_FILE", tmp_path / "prefs.json")
    for d in (iptv.channels, iptv.guide, iptv.prefs):
        monkeypatch.setattr(iptv, next(k for k, v in vars(iptv).items() if v is d), {})

    def fill(rows):
        for i, (group, name) in enumerate(rows):
            cid = f"iptv-{i:010x}"
            iptv.channels[cid] = {"id": cid, "name": name, "group": group, "num": i, "source": "s", "url": "x", "headers": {}}
        iptv._changed()
        sport._cache["key"] = None
        return list(iptv.channels)
    yield fill
    sport._cache["key"] = None
    iptv._changed()


def titles(ms):
    return [m["title"] for m in ms]


def test_a_match_is_found_once_with_its_other_channels(tv):
    ids = tv([("Norway - Viaplay", "[Viaplay NO] (15/12) 18:55 Skellefteå - Fribourg-Gottéron"),
              ("Sweden - Viaplay", "[Viapaly SE] (15/12) 18:55 Skellefteå - Fribourg-Gottéron")])
    m, = sport.big(NOW)
    assert m["live"] and m["league"] == "Champions Hockey League"
    assert m["id"] == ids[1] and m["channels"] == [ids[1], ids[0]]  # the Swedish one first


def test_old_names_and_programmes_about_sport_are_left_out(tv):
    tv([("Sweden - Viaplay", "[Viapaly SE] (14/12) 18:55 Skellefteå - Fribourg-Gottéron"),   # yesterday
        ("Sweden - Viaplay", "[Viapaly SE] (15/12) 14:00 Frölunda - Davos"),                # over
        ("Sweden - Viaplay", "[Viapaly SE] (15/12) 18:00 NHL On The Fly"),
        ("Sweden - DAZN", "[daznSE] (15/12) 18:00 [Boxing] Angry Ginge vs. Gymskin: Launch Press Conference"),
        ("Sweden - Svensk Hockey.tv", "[Svensk] (15/12) 18:30 U20H: IF Björklöven Vs Modo Hockey"),
        ("Sweden - Disney+", "[DisneySE] (15/12) 18:55 Campbell vs. #6 Duke")])
    iptv.prefs["leagues"] = list(sport.LEAGUES)
    assert sport.big(NOW) == []


@pytest.mark.parametrize("service, title, day, league", [
    ("Viapaly SE", "Man City - Bradford", 15, "cup"),
    ("Bladet", "Coppa Italia: Bologna – Palermo", 15, "cup"),
    ("DisneySE", "Real Zaragoza - Barcelona", 15, "cup"),
    ("DisneySE", "Arosa - Atlético Madrid", 16, "cup"),
    ("DisneySE", "Bayern v Barcelona", 16, "dam-cl"),      # the women's Champions League, though nothing says so
    ("DisneySE", "HB Køge - Benfica", 16, "dam-cl"),
    ("TV4Play", "Bayern - Barcelona", 16, "cl"),
    ("DisneySE", "Atalanta - Mjällby", 17, "el"),
    ("PrimeSE", "Liverpool v Spurs", 19, "pl"),
    ("Vgtv", "Skellefteå AIK vs Växjö Lakers", 17, "shl"),
    ("Vgtv", "Lecce vs Inter", 18, "seriea"),
    ("Vgtv", "Brighton vs Chelsea", 19, "dam"),
    ("Viapaly SE", "Boston - Florida", 16, "nhl"),
    ("DisneySE", "Buffalo vs. Florida", 16, None),         # college sports: no league here
    ("Viapaly SE", "Frankrike - Sverige", 15, "hb-landslag"),
    ("Expressen", "Sverige vs Finland", 26, "ih-landslag"),
    ("Expressen", "Edsbyn vs Sirius", 18, "bandy"),
    ("Expressen", "Borås vs Sloga", 15, "basketligan"),
    ("Hockey", "Tyringe SoSS vs Karlskrona HK", 17, "hockeyettan"),
])
def test_the_league_follows_from_teams_and_service(service, title, day, league):
    t, a, b = sport._split(title)
    assert sport.league_of(service, t, a, b, datetime(2026, 12, day, 19, 50, tzinfo=timezone.utc).timestamp()) == league


def test_a_dash_the_list_wrote_as_vs():
    assert sport._split("Paris Saint vs Germain vs Mamelodi Sundowns")[1:] == ("Paris Saint-Germain", "Mamelodi Sundowns")


def test_times_follow_the_country_summer_time_and_the_year():
    utc = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M")  # noqa: E731
    assert utc(sport._when(15, 12, 20, 55, sport._zone("Viapaly SE", "Sweden - Viaplay"), NOW)) == "2026-12-15 19:55"
    assert utc(sport._when(15, 12, 19, 55, sport._zone("X", "United Kingdom - Sport"), NOW)) == "2026-12-15 19:55"
    assert utc(sport._when(15, 12, 21, 55, sport._zone("HBOMax SE", "Sweden - HBO Max Sport"), NOW)) == "2026-12-15 19:55"
    assert utc(sport._when(1, 7, 21, 0, 1, NOW)) in ("2026-07-01 19:00", "2027-07-01 19:00")
    assert utc(sport._when(2, 1, 20, 0, 1, NOW)) == "2027-01-02 19:00"


def test_the_guide_counts_only_when_it_gives_the_match_start(tv):
    a, b, c = tv([("Sweden - Sport", "SE: V Sport Premium FHD"), ("Sweden - Sport", "SE: TV4 Sport Live 1"), ("Sweden - Sport", "SE: V Fotboll FHD")])
    text = 'Matcher. Matchen börjar: <span class="times-rw nd" data-start="%d">'
    iptv.guide[a] = [[NOW - 600, NOW + 7200, "Fotboll: Engelska Ligacupen", text % (NOW - 300)]]
    iptv.guide[b] = [[NOW - 600, NOW + 7200, "Ishockey: SHL", text % (NOW + 2 * 86400)]]   # the text of Thursday's match
    iptv.guide[c] = [[NOW - 600, NOW + 7200, "Fotboll: Engelska Premier League", "Matcher från Premier League."]]  # a repeat
    assert titles(sport.big(NOW)) == ["Engelska Ligacupen"]


SHL = [("Sweden - TV4 Play", f"[TV4Play] (15/12) 18:50 {t}") for t in
       ("Timrå - Örebro", "Rögle - HV71", "Brynäs - Linköping", "Växjö Lakers - Björklöven", "Luleå - Färjestad", "Malmö Redhawks - Skellefteå", "Frölunda - Djurgården")]


def test_your_teams_come_first_and_whatever_the_league(tv):
    tv(SHL + [("Sweden - Hockeyettan", "[Hockey] (15/12) 18:45 HC Vita Hästen vs Grästorps IK")])
    assert len(sport.big(NOW)) == sport.PER_LEAGUE and sport.big(NOW)[0]["title"] == "Luleå – Färjestad"
    iptv.prefs["teams"] = ["Timrå IK", "Vita Hästen"]
    assert set(titles(sport.big(NOW))[:2]) == {"Timrå – Örebro", "HC Vita Hästen – Grästorps IK"}


def test_your_team_is_first_even_before_it_starts(tv):
    tv(SHL[:2] + [("Sweden - TV4 Play", "[TV4Play] (15/12) 21:00 Davos - Frölunda")])
    iptv.prefs["teams"] = ["Frölunda"]
    assert [(m["title"], m["live"]) for m in sport.big(NOW)][0] == ("Davos – Frölunda", False)


def test_the_ticked_leagues_decide(tv):
    tv(SHL[:1] + [("Sweden - Handbollsligan", "[Hand] (15/12) 18:45 Amo Handboll - LUGI HF")])
    assert titles(sport.big(NOW)) == ["Timrå – Örebro"]
    sport.api_set_sport(sport.SportIn(leagues=["handbollsligan", "nonsense"]))
    assert iptv.prefs["leagues"] == ["handbollsligan"] and titles(sport.big(NOW)) == ["Amo Handboll – LUGI HF"]
    sport.api_set_sport(sport.SportIn(reset_leagues=True))
    assert titles(sport.big(NOW)) == ["Timrå – Örebro"]


def test_watching_a_league_adds_it_until_leagues_are_ticked(tv):
    cid = tv([("Sweden - Handbollsligan", "[Hand] (15/12) 18:45 Amo Handboll - LUGI HF")])[0]
    for _ in range(9):
        sport.note_minute(cid, NOW)
    assert sport.big(NOW) == []  # a short look says nothing
    sport.note_minute(cid, NOW)
    assert titles(sport.big(NOW)) == ["Amo Handboll – LUGI HF"]
    iptv.prefs["leagues"] = ["shl"]
    assert sport.big(NOW) == []


def test_a_team_is_learned_from_its_second_match(tv):
    cid = tv(SHL)[0]
    for _ in range(30):
        sport.note_minute(cid, NOW)
    assert sport.learned()["teams"] == {}  # Timrå or Örebro? not known yet
    later = NOW + 3 * 86400
    iptv.channels[cid]["name"] = "[TV4Play] (18/12) 18:50 Timrå - Rögle"
    sport.time.time = lambda: later  # (put back with the fixture)
    sport._cache["key"] = None
    for _ in range(30):
        sport.note_minute(cid, later)
    assert [t["name"] for t in sport.learned()["teams"].values()] == ["Timrå"]
    sport.api_set_sport(sport.SportIn(forget=["all"]))
    assert sport.learned() == {"teams": {}, "leagues": {}, "shows": {}}


def test_a_programme_watched_before_shows_when_it_is_on(tv):
    a, b = tv([("Sweden - Nationella", "SE: TV4 HD"), ("Sweden - Nationella", "SE: Kanal 5 HD")])
    iptv.guide[a] = [[NOW - 1200, NOW + 1800, "Efter fem", ""], [NOW + 86400, NOW + 90000, "Efter fem", ""]]
    iptv.guide[b] = [[NOW - 1200, NOW + 1800, "Annat", ""]]
    for _ in range(10):
        sport.note_minute(a, NOW)
    assert [(x["title"], x["where"], x["live"]) for x in sport.usual(NOW)] == [("Efter fem", "TV4", True)]
    assert sport.usual(NOW + 3 * 3600) == []
    iptv.prefs["learn"] = False
    assert sport.usual(NOW) == []


# ---- pictures

def _team(name, sport="Ice Hockey", **more):
    return {"strTeam": name, "strSport": sport, "strGender": "Male", "strBadge": f"https://pics/{name}.png"} | more


def test_the_right_team_is_picked():
    pick = lambda teams, names, s="Ice Hockey": (sport_pics._pick(teams, s, names) or {}).get("strTeam")
    assert pick([_team("Skellefteå", "Soccer")], ["Skellefteå"]) is None  # the football club
    assert pick([_team("Skellefteå", "Soccer"), _team("Skellefteå AIK")], ["Skellefteå"]) == "Skellefteå AIK"
    assert pick([_team("Barcelona B", "Soccer"), _team("Barcelona", "Soccer")], ["Barcelona"], "Soccer") == "Barcelona"
    assert pick([_team("Arsenal Women", "Soccer", strGender="Female")], ["Arsenal"], "Soccer") is None
    assert pick([_team("Boston College"), _team("Boston Bruins")], ["Boston Bruins", "Boston"]) == "Boston Bruins"


def test_a_team_is_looked_up_once_and_then_has_its_badge(tv):
    tv([])
    assert sport_pics.badge("Ishockey", "frolunda", "Frölunda") is None
    sport_pics.badge("Ishockey", "frolunda", "Frölunda")
    assert len(sport_pics._queue) == 1
    k = sport_pics._queue.pop()[0]
    sport_pics._known[k] = {"name": "Frölunda", "at": NOW, "badge": "https://pics/b.png"}
    assert sport_pics.badge("Ishockey", "frolunda", "Frölunda") == f"/api/iptv/team/{k}/badge"
    assert not sport_pics._queue


def test_countries_have_flags_and_need_no_lookup(tv):
    tv([])
    assert sport_pics.badge("Handboll", "sverige", "Sverige") and not sport_pics._queue


def test_matches_keep_their_photo_and_do_not_share_one(tv):
    tv([])
    rows = [(f"m{i}", "Ishockey") for i in range(10)]
    first = sport_pics.photos(rows)
    assert len(set(first.values())) == 10
    assert sport_pics.photos(rows[3:] + [("new", "Fotboll")]).items() >= {m: first[m] for m, _ in rows[3:]}.items()
    assert sport_pics.photos([("x", "no such sport")]) == {}


def test_every_sport_has_photos():
    shown = sport.sport_world.SHOWN
    assert all(sport_pics.PHOTOS.get(k) or sport_pics.PHOTOS.get(shown.get(k) or v[0]) for k, v in sport.LEAGUES.items())


def _list(*teams):
    return {"sports": [{"leagues": [{"teams": [{"team": {"displayName": a, "shortDisplayName": b, "location": c, "logos": [{"href": f"https://a.espncdn.com/i/{n}.png"}]}}
                                                for n, (a, b, c) in enumerate(teams)]}]}]}


def test_a_league_of_logos_is_known_without_asking_about_each_team(tv):
    tv([])
    sport_teams._lists.update({
        "soccer/eng.1": {"at": NOW, "teams": sport_teams.parse(_list(("Everton", "Everton", "Everton"), ("Newcastle United", "Newcastle", "Newcastle")))},
        "basketball/nba": {"at": NOW, "teams": sport_teams.parse(_list(("Los Angeles Lakers", "Lakers", "Los Angeles"), ("LA Clippers", "Clippers", "Los Angeles")))}})
    assert sport_pics.badge("Fotboll", "newcastle united", "Newcastle Utd", "cup") and not sport_pics._queue
    assert "/i/1.png" in sport_teams.logo("pl", "Fotboll", ["Newcastle United"])
    assert sport_teams.logo("nba", "Basket", ["Lakers"]) and sport_teams.logo("nba", "Basket", ["Los Angeles"]) is None  # (two teams)
    assert sport_teams.logo("libertadores", "Fotboll", ["Everton"]) is None  # (Chile's, not Liverpool's)


def test_the_home_ground_is_looked_up_after_the_badges(tv, monkeypatch):
    tv([])
    assert sport_pics.ground("Fotboll", "sunderland", "Sunderland") is None and sport_pics.ground("Ishockey", "frolunda", "Frölunda") is None
    sport_pics.badge("Fotboll", "horoya", "Horoya")
    sport_pics.ground("Fotboll", "paris", "Paris")
    sport_pics.badge("Fotboll", "roubaix", "Roubaix")
    assert [len(q) for q in sport_pics._queue] == [4, 3, 3, 4]  # (the first may be being looked up already)
    sport_pics.ground("Fotboll", "sunderland", "Sunderland")
    assert len(sport_pics._queue) == 4
    base = "https://r2.thesportsdb.com/"
    monkeypatch.setattr(sport_pics, "_ask", lambda what, **p: {"venues": [{"strThumb": base + "street", "strFanart1": base + "pitch"}]})
    monkeypatch.setattr(sport_pics.net, "get", lambda url, **p: type("R", (), {"status_code": 200, "content": url.encode()})())
    monkeypatch.setattr(sport_pics, "_green", lambda b: 0.3 if b"pitch" in b else 0.01)
    got = sport_pics._ground("Fotboll", ["Sunderland"], {"badge": "x", "venue": "1"})
    assert got["pic"] == base + "pitch" and "badge" not in got
    k = sport_pics.key("Fotboll", "sunderland")
    sport_pics._known[k] = {"name": "Sunderland", "at": NOW, "badge": "x"} | got | {"pic_at": sport_pics.time.time()}
    assert sport_pics.ground("Fotboll", "sunderland", "Sunderland") == f"/api/iptv/photo/team-{k}"


def test_every_country_we_know_has_a_flag():
    assert {sport.team_id("ih-landslag", n) for n in sport.NATIONS} <= set(sport_pics.FLAGS)


def test_an_unknown_picture_is_not_found(tv):
    from fastapi import HTTPException
    tv([])
    for serve in (sport_pics.api_badge, sport_pics.api_photo):
        with pytest.raises(HTTPException):
            serve("../../secrets")


def test_bandy_is_not_innebandy_nor_basketball():
    def of(a, b, service="Expressen"):
        return sport.LEAGUES[sport.league_of(service, f"{a} – {b}", a, b, NOW)][0]
    assert of("Villa Lidköping", "IFK Vänersborg") == "Bandy"
    assert of("Uppsala", "Hammarby") == "Bandy"  # a visiting team that isn't in our list
    assert of("Jämtland", "Uppsala") == "Basket"
    assert of("Storvreta", "Pixbo", "Innebandy") == "Innebandy"
    assert not set(sport_pics.PHOTOS["Bandy"]) & set(sport_pics.PHOTOS["Innebandy"])


def test_the_row_says_so_when_none_of_yours_play(monkeypatch):
    seen = []
    monkeypatch.setattr(sport, "_big", lambda now, ahead: seen.append(ahead) or [])
    monkeypatch.setattr(sport, "current", lambda: [{"start": sport.time.time() + 60}, {"start": sport.time.time() + 20 * 3600}])
    monkeypatch.setattr(sport, "usual", lambda: [])
    monkeypatch.setitem(sport.iptv.prefs, "matches", True)
    assert sport.api_matches() == {"matches": [], "usual": [], "others": 1}
    assert seen == [sport.AHEAD, 24 * 3600]  # nothing soon: the next day's are looked for


def test_a_match_only_on_a_list_that_is_away_is_not_suggested(monkeypatch):
    now = sport.time.time()
    monkeypatch.setattr(sport.iptv, "away", lambda sid: sid == "a")
    monkeypatch.setattr(sport.iptv, "list_of", lambda cid: cid[0])
    assert not sport._playable(now - 60, ["a1", "a2"], now) and not sport._playable(now + 600, ["a1"], now)
    assert sport._playable(now - 60, ["a1", "b1"], now)        # another list has it
    assert sport._playable(now + 3600, ["a1"], now)            # later on: the list can be free by then
    monkeypatch.setattr(sport.iptv, "look", lambda: None)
    monkeypatch.setattr(sport.iptv, "all_away", lambda: ("a",))
    monkeypatch.setattr(sport, "_big", lambda now, ahead: [])
    monkeypatch.setattr(sport, "usual", lambda: [])
    monkeypatch.setattr(sport, "current", lambda: [{"start": now}])
    monkeypatch.setitem(sport.iptv.prefs, "matches", True)
    assert sport.api_matches() == {"matches": [], "usual": [], "others": 0, "away": ("a",)}  # ("yours don't play" isn't known)
