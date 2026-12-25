"""What is on now in every sport (app/sport_live.py), and the sports and leagues from all over (app/sport_world.py)."""
from datetime import datetime, timezone

import pytest

from app import iptv, iptv_sport as sport, sport_live as live, sport_pics, sport_results, sport_teams, sport_tv

# Sunday 12 July 2026, 15:00 in Sweden (Wimbledon's last day, and the Formula 1 and MotoGP seasons are on)
NOW = datetime(2026, 7, 12, 13, 0, tzinfo=timezone.utc).timestamp()


@pytest.fixture(autouse=True)
def own_folder(monkeypatch, tmp_path):  # (what has been shown is kept on disk: never in the real folder)
    monkeypatch.setattr(iptv, "DIR", tmp_path)
    monkeypatch.setattr(live, "_shown", {"titles": None, "file": None, "saved": 0.0})
    monkeypatch.setattr(live, "_told", {"file": None, "by": {}})
    monkeypatch.setattr(iptv, "answered", {})


@pytest.fixture
def tv(monkeypatch, tmp_path):
    """channels: [(group, name, [(title, description), ...])], each programme on now; -> their ids."""
    monkeypatch.setattr(iptv, "DIR", tmp_path)
    monkeypatch.setattr(iptv, "PREFS_FILE", tmp_path / "prefs.json")
    monkeypatch.setattr(sport_pics, "_known", {})
    monkeypatch.setattr(live, "_shown", {"titles": None, "file": None, "saved": 0.0})
    monkeypatch.setattr(sport_teams, "_state", {"loaded": True, "reading": True})  # (no list is read)
    monkeypatch.setattr(sport_teams, "_lists", {})
    monkeypatch.setattr(sport_pics, "_queue", [])
    monkeypatch.setattr(sport_pics, "_loaded", [True])
    monkeypatch.setattr(sport_pics, "_worker", [None])
    monkeypatch.setattr(live.time, "time", lambda: NOW)
    monkeypatch.setattr(sport_results, "DIR", tmp_path / "results")
    monkeypatch.setattr(sport_results, "_boards", {})
    monkeypatch.setattr(sport_results, "_loaded", [True])
    monkeypatch.setattr(sport_tv, "FILE", tmp_path / "sport_tv.json")
    monkeypatch.setattr(sport_tv, "_state", {"at": 0.0, "events": {}})
    monkeypatch.setattr(sport_tv, "_loaded", [True])
    for d in (iptv.channels, iptv.guide, iptv.prefs):
        monkeypatch.setattr(iptv, next(k for k, v in vars(iptv).items() if v is d), {})

    def fill(rows):
        ids = []
        for i, (group, name, progs) in enumerate(rows):
            cid = f"iptv-{i:010x}"
            iptv.channels[cid] = {"id": cid, "name": name, "group": group, "num": i, "source": "s", "url": "x", "headers": {}}
            iptv.guide[cid] = [[NOW - 600 + 7200 * j, NOW + 6600 + 7200 * j, t, d] for j, (t, d) in enumerate(progs)]
            ids.append(cid)
        iptv._changed()
        live._cache.update(key=None, items=[], at=0.0)
        return ids
    yield fill
    live._cache.update(key=None, items=[], at=0.0)
    iptv._changed()


def key(title, name="SPORT 1", group="Sweden - Sport", desc=""):
    got = live.classify(title, name, group, NOW, desc)
    return got[0] if got else None


def test_the_words_of_every_sport_and_league_are_known():
    assert key("Formula 1: Italian Grand Prix - Race") == "f1"
    assert key("Formula 2: Sprint Race") == "f2f3"
    assert key("Formula E: Berlin E-Prix") == "formulae"
    assert key("MotoGP - GP de Aragón") == "motogp"
    assert key("GP Portogallo: Gara", name="SKY SPORT MOTOGP") == "motogp"  # the title says no more than the channel
    assert key("NASCAR Cup Series: Daytona 500") == "nascar"
    assert key("WRC Rally Sweden: Stage 3") == "wrc"
    assert key("Eredivisie: Ajax - Feyenoord") == "eredivisie"
    assert key("Liga Portugal Betclic: FC Porto – Estrela Amadora") == "primeira"
    assert key("MLS Cup: Inter Miami v LAFC") == "mls"
    assert key("NFL: Detroit Lions at Minnesota Vikings") == "nfl"
    assert key("MLB: Yankees vs Red Sox") == "mlb"
    assert key("Wimbledon: Men's Final") == "tennis-gs"
    assert key("ATP 500 Rotterdam: Quarterfinal") == "tennis"
    assert key("The Masters: Round 3") == "golf-majors"
    assert key("Tour de France: Stage 12") == "cykel-grand"
    assert key("Biathlon World Cup: Sprint 10 km") == "biathlon"
    assert key("UFC Fight Night: Main Card") == "kampsport"
    assert key("Premier League Darts: Night 4") == "dart"
    assert key("Six Nations: Wales v Ireland") == "rugby"


def test_a_channels_own_name_tells_what_a_bare_title_is():
    assert key("Formel 1", name="SKY SPORT F1") == "f1"
    assert key("Las Vegas: Gara 2", name="SKY SPORT F1") == "f1"
    assert key("Turning Point with David Jeremiah", name="WWE") is None  # (a channel of wrestling shows much else)
    assert key("Auto-Arena", name="AUTOMOTOR SPORT") is None


def test_repeats_summaries_and_programmes_about_sport_are_not_on_now():
    for title, desc in [("Premier League Highlights", ""), ("Formula 1: Italian Grand Prix - Race (R)", ""), ("NBA: Lakers at Celtics", "Repeat of Tuesday's game."),
                        ("Tennis: Miami Open Final 2019", ""), ("Fotboll: Premier League, repris", ""), ("Sport News", ""), ("Wimbledon Official Film", ""),
                        ("Skyscraper Live: Formula 1 Bonus On-Board Camera-Lance Stroll", ""), ("NHL: Bruins - Rangers", "Från 2019, återsändning (replay)")]:
        assert key(title, desc=desc) is None, title


def test_a_team_sport_needs_two_teams_to_be_a_match():
    assert key("Premier League: Brighton x Ipswich Town") == "pl"
    assert key("La Liga EA Sports 2026-27 - Rayo Vallecano x Málaga") == "laliga"
    assert key("Arsenal vs Manchester United - English Premier League 2026/2027 - Week 16") == "pl"
    assert key("Premier League Weekly") is None           # a magazine
    assert key("Football Focus") is None
    assert key("Le Havre - Le Mans") != "wec"             # (two clubs, no 24 hour race)
    assert key("Canal Rugby Club - 1re édition") is None  # (no teams: an edition)
    assert live._teams("Arsenal vs Manchester United - English Premier League 2026/2027 - Week 16") == ("Arsenal", "Manchester United")
    assert live._teams("B. München - Werder B., Bundesliga 2026/2027") == ("B. München", "Werder B.")


def test_everything_on_now_is_found_once_with_its_other_channels(tv):
    a, b, c, d, e, f = tv([
        ("Sweden - Sport", "SE: Viaplay Sport 1", [("Premier League: Arsenal - Manchester United", "Live from the Emirates")]),
        ("Arabic - Bein Sports", "AR| BEIN SPORTS 01", [("Arsenal vs Manchester United - English Premier League 2026/2027 - Week 16", "")]),
        ("Italy - Sports", "IT| SKY SPORT MOTOGP", [("GP Portogallo: Gara", "Diretta dal circuito")]),
        ("Italy - Sports", "IT| SKY SPORT F1", [("Formel 1", "")]),
        ("USA - Cinema", "US| TNT WEST", [("Charmed", "")]),
        ("Sweden - Sport", "SE: Eurosport 1", [("Studio: Tour de France", "")]),
    ])
    items = live.current()
    assert sorted(m["key"] for m in items) == ["f1", "motogp", "pl"]
    pl = next(m for m in items if m["key"] == "pl")
    assert [x for x, _ in pl["copies"]] == [a, b] and pl["title"] == "Arsenal – Manchester United"  # the Swedish channel first
    assert next(m for m in items if m["key"] == "motogp")["sure"] and not next(m for m in items if m["key"] == "f1")["sure"]


def test_the_page_has_the_sports_in_order_and_each_with_its_leagues(tv):
    tv([("Sweden - Sport", "SE: Sport 1", [("Formula 1: Italian Grand Prix - Race", "Live")]),
        ("Sweden - Sport", "SE: Sport 2", [("Premier League: Arsenal - Chelsea", "Live")]),
        ("Sweden - Sport", "SE: Sport 3", [("Eredivisie: Ajax - PSV", "Live")]),
        ("Sweden - Sport", "SE: Sport 4", [("Wimbledon: Men's Final", "Live")]),
        ("Sweden - Sport", "SE: Sport 5", [("NHL: Boston Bruins at Florida Panthers", "Live")])])
    d = live.api_live()
    assert [s["name"] for s in d["sports"]] == ["Fotboll", "Motorsport", "Ishockey", "Tennis"] and d["total"] == 5
    assert d["leagues"] == []  # (the leagues are told with a sport asked for, not on the first page)
    first, d = d, live.api_live("tennis")
    assert [(x["sport"], x["league"]) for x in d["leagues"]] == [("Fotboll", "Premier League"), ("Fotboll", "Eredivisie"), ("Motorsport", "Formel 1"),
                                                                 ("Ishockey", "NHL"), ("Tennis", "Grand Slam")]
    f1 = next(x for x in first["items"] if x["key"] == "f1")
    assert f1["sure"] and f1["photo"] in sport_pics.PHOTOS["f1"] and f1["slug"] == "motorsport" and f1["badges"] == []
    assert [x["key"] for x in live.api_live("Fotboll")["items"]] == ["pl", "eredivisie"]


def test_the_first_page_has_a_few_of_each_sport_and_a_sport_has_more(tv, monkeypatch):
    monkeypatch.setattr(live, "PER_SPORT", 3)
    tv([("Sweden - Sport", f"SE: Sport {i}", [(f"Premier League: Team{i} - Other{i}", "Live")]) for i in range(8)])
    assert len(live.api_live()["items"]) == 3 and live.api_live()["sports"][0]["count"] == 8
    assert len(live.api_live("Fotboll")["items"]) == 8


def test_the_leagues_from_all_over_can_be_chosen_on_the_start_page():
    p = sport.prefs_out()
    names = {s["name"]: [x["key"] for x in s["leagues"]] for s in p["sports"]}
    assert {"f1", "motogp", "wrc"} <= set(names["Motorsport"]) and {"nfl", "mls", "eredivisie"} <= set(sum(names.values(), []))
    assert "f1" in sport.DEFAULT and "nfl" not in sport.DEFAULT  # (Formula 1 and MotoGP are in from the start, the rest is chosen)
    assert sport.LEAGUES["f1"][0] == "Motorsport" and sport.LEAGUES["dart"][0] == "Annat"  # (the old ones keep their place)


def test_a_race_on_the_start_page_has_no_teams(tv, monkeypatch):
    monkeypatch.setattr(sport.time, "time", lambda: NOW)
    iptv.channels["x"] = {"id": "x", "name": "[Viaplay SE] (12/07) 15:00 Formula 1: Italian Grand Prix - Race", "group": "Sweden - Viaplay", "num": 1,
                          "source": "s", "url": "x", "headers": {}}
    iptv._changed()
    e = sport._event(iptv.channels["x"], NOW)
    assert e and e["league"] == "f1" and e["a"] == ""
    assert sport._event({**iptv.channels["x"], "name": "[Viaplay SE] (20/12) 15:00 NHL On The Fly"}, NOW) is None  # (a programme about hockey)


def test_a_choice_of_leagues_made_before_gets_the_new_ones_that_are_on_from_the_start(tv):
    tv([])
    iptv.prefs["leagues"] = ["pl", "shl"]  # (ticked when there were no races)
    assert sport.chosen_leagues() == ["pl", "shl", "f1", "motogp"]
    sport.api_set_sport(sport.SportIn(leagues=["pl", "shl"]))  # and when it is saved as it is, it stays so
    assert sport.chosen_leagues() == ["pl", "shl"]


def test_the_groups_of_leagues_from_all_over_are_sport():
    for g in ("USA - Formula 1", "USA - MLS", "Spain - LALIGA TV", "Germany - Sky Bundesliga", "USA - WNBA", "Canada - AHL TV", "Sweden - Barn"):
        assert (iptv.kind_of(g) == "sport") == (g != "Sweden - Barn"), g


def test_a_replay_is_not_live(tv):
    for title in ("ATP Tennis Hoogtepunten", "Boxing: Jake Paul vs. Doumbe: Open Workout", "Liverpool - Tottenham: The Match", "Race Café", "Tomorrows Golf Women",
                  "Premier League Summary: Arsenal - Chelsea", "Wimbledon Memories"):
        assert key(title) is None, title
    assert key("Wimbledon: Men's Final") == "tennis-gs"


def test_a_league_that_is_not_on_this_time_of_year_is_a_repeat(monkeypatch):
    dec = datetime(2026, 12, 21, 13, 0, tzinfo=timezone.utc).timestamp()
    assert live.classify("F1 Abu Dhabi Grand Prix - 2026 - Main Race", "BEIN", "Sports", dec) is None
    assert live.classify("US Open '26: (W) Final", "SUPER SPORT TENNIS", "Sports", dec) is None
    assert live.classify("Formula 1: Abu Dhabi Grand Prix - Race", "BEIN", "Sports", NOW)[0] == "f1"
    assert live.classify("Formel E: Sao Paulo E-Prix", "BEIN", "Sports", dec)[0] == "formulae"


def test_a_match_shown_earlier_on_the_channel_is_shown_again_and_a_short_one_is_a_summary(tv):
    ids = tv([("Sweden - Sport", "SE: Sport 1", [("Premier League: Arsenal - Chelsea", "")]),
              ("Sweden - Sport", "SE: Sport 2", [("Premier League: Everton - Fulham", "")])])
    iptv.guide[ids[0]].insert(0, [NOW - 8 * 3600, NOW - 6 * 3600, "Premier League: Arsenal - Chelsea", ""])  # the same match, earlier today
    iptv.guide[ids[1]][0][1] = iptv.guide[ids[1]][0][0] + 1800  # half an hour: a summary
    iptv._changed()
    live._cache.update(key=None, items=[], at=0.0)
    assert live.current() == []


def test_a_date_before_today_in_the_title_is_a_repeat():
    assert key("Premier League: Arsenal - Chelsea 5/06/26") is None and key("Premier League: Arsenal - Chelsea 5\\/06\\/26") is None
    assert key("Premier League: Arsenal - Chelsea 12/07/26") == "pl" and key("Premier League: Arsenal - Chelsea 14:30") == "pl"


# ---------------------------------------------------------------- the scoreboard says which is on

def _board(monkeypatch, tmp_path, events):
    """events: [(home, away, state, minutes from now to the start)] on the Premier League's board today."""
    from app import sport_results as res
    monkeypatch.setattr(res, "DIR", tmp_path / "res")
    monkeypatch.setattr(res, "_boards", {})
    monkeypatch.setattr(res, "_loaded", [])
    monkeypatch.setattr(res.time, "sleep", lambda s: None)

    def team(n):
        return {"team": {"displayName": n, "shortDisplayName": n.split()[0], "name": n.split()[-1], "location": n.split()[0], "abbreviation": n[:3].upper()}, "score": "2"}
    raw = {"events": [{"id": str(i), "date": datetime.fromtimestamp(NOW + m * 60, timezone.utc).isoformat(),
                       "status": {"displayClock": "67'", "type": {"state": st, "shortDetail": "x"}},
                       "competitions": [{"competitors": [team(a), team(b)]}]} for i, (a, b, st, m) in enumerate(events)]}
    return res, lambda path, day: raw


def test_a_match_the_scoreboard_does_not_know_or_has_over_is_a_repeat(tv, monkeypatch, tmp_path):
    tv([("Sweden - Sport", f"SE: Sport {i}", [(f"Premier League: {a} - {b}", "")])
              for i, (a, b) in enumerate([("Leeds United", "Fulham"), ("Liverpool", "Tottenham Hotspur"), ("Chelsea", "Aston Villa"),
                                           ("Everton", "Brentford"), ("Arsenal", "Wolverhampton Wanderers")])])
    res, fetch = _board(monkeypatch, tmp_path, [("Leeds United", "Fulham", "post", -170), ("Chelsea", "Aston Villa", "in", -40),
                                                ("Everton", "Brentford", "pre", 600), ("Arsenal", "Wolverhampton Wanderers", "pre", 10)])
    assert res.refresh({"pl"}, NOW, fetch) == 2  # (today's board and yesterday's)
    assert res.refresh({"pl"}, NOW, fetch) == 0  # (and not again until they are old)
    out = {m["title"]: m for m in live.find(NOW)}
    assert list(out) == ["Chelsea – Aston Villa", "Arsenal – Wolverhampton Wanderers"]  # over, not played today, tomorrow's: gone
    assert out["Chelsea – Aston Villa"]["result"]["state"] == "in"
    assert out["Arsenal – Wolverhampton Wanderers"]["result"]["state"] == "soon"


def test_a_league_the_scoreboard_does_not_cover_or_cannot_be_read_keeps_the_guides_word(tv, monkeypatch, tmp_path):
    tv([("Sweden - Sport", "SE: Sport 1", [("Premier League: Leeds United - Fulham", "")])])
    res, _ = _board(monkeypatch, tmp_path, [])
    def broken(path, day):
        raise OSError("no network")
    res.refresh({"pl"}, NOW, broken)
    assert [m["title"] for m in live.find(NOW)] == ["Leeds United – Fulham"]


def test_an_event_that_does_not_say_it_is_live_is_left_out_unless_its_sport_has_a_season(tv):
    tv([("Sweden - Sport", "SE: Golf", [("PGA Tour: Final Round", "")]),
        ("Sweden - Sport", "SE: Golf 2", [("Cyclo-Cross World Cup: Koksijde", "")]),
        ("Sweden - Sport", "SE: Golf 3", [("Biathlon World Cup: Sprint 10 km", "Live")]),
        ("Sweden - Sport", "SE: Sport 1", [("Formula 1: Italian Grand Prix - Race", "")])])
    assert sorted(m["key"] for m in live.find(NOW)) == ["biathlon", "f1"]


def test_a_team_written_shorter_is_the_same_match(tv):
    tv([("Sweden - Sport", "SE: Sport 1", [("La Liga: Athletic Bilbao - Real Betis", "")]),
        ("Germany - Sport", "DE: Sport 1", [("Bilbao - Real Betis", "")])])
    assert len(live.find(NOW)) == 1


# ---------------------------------------------------------------- the listing of Swedish television

def _listing(*rows):
    """rows: (title, "HH:MM" today in Sweden, sport, league, [channels]) as the page writes them."""
    return "".join(f'<div id="{i}" data-analytics-element="match_click" data-analytics-position="1" data-analytics-match="{t} | 2026-07-12 {at}" '
                   f'data-analytics-sport="{sport}" data-analytics-league="{league}">' + "".join(f'<img class="match-details-channel-rt" alt="{c}"/>' for c in chs) + "</div>"
                   for i, (t, at, sport, league, chs) in enumerate(rows, 1))


def test_the_listing_adds_what_the_guide_does_not_know_and_opens_the_right_channel(tv):
    ids = tv([("Slovenia - Sport", "SL: Sport 2", [("Primeira Liga: Rio Ave - Benfica", "")]), ("Sweden - Sport", "SE: TV4 Fotboll", []),
              ("Sweden - Sport", "SE: TV4 Hockey", []), ("Sweden - Sport", "SE: V Vinter", [])])
    page = _listing(("Rio Ave FC - Benfica Lissabon", "14:45", "Fotboll", "Portugisiska ligan", ["TV4 Play Sport", "TV4 Fotboll"]),
                    ("HC Fribourg Gotteron - Langnau Tigers", "14:45", "Ishockey", "National League", ["TV4 Hockey"]),
                    ("Slalom (Herr) - Åk 2", "14:30", "Vinterstudio", "Alpina Världscupen", ["V Sport Vinter"]),
                    ("Famalicao - FC Porto", "21:45", "Fotboll", "Portugisiska ligan", ["TV4 Fotboll"]))
    assert sport_tv.refresh(NOW, lambda: page) == 1
    assert sport_tv.refresh(NOW + 3 * 3600, lambda: 1 / 0) == 0  # (the day is set: not read again for hours)
    got = {m["key"]: m for m in live.find(NOW)}
    assert {k: m["title"] for k, m in got.items()} == {"primeira": "Rio Ave – Benfica Lissabon", "hockey-eu": "Fribourg Gotteron – Langnau Tigers",
                                                       "alpint": "Alpina Världscupen: Slalom (Herr), Åk 2"}
    assert got["primeira"]["c"]["id"] == ids[1] and [i for i, _ in got["primeira"]["copies"]] == [ids[1], ids[0]]


def test_a_match_the_listing_has_for_tonight_is_a_repeat_now_and_one_nobody_knows_is_not_said_to_be_live(tv):
    tv([("Sweden - Sport", "SE: Sport 1", [("Primeira Liga: Famalicao - FC Porto", "")]),
        ("Sweden - Sport", "SE: Sport 2", [("Primeira Liga: Braga - Estoril", "")])])
    sport_tv.refresh(NOW, lambda: _listing(("Famalicao - FC Porto", "21:45", "Fotboll", "Portugisiska ligan", ["TV4 Fotboll"])))
    assert [(m["title"], m["sure"]) for m in live.find(NOW)] == [("Braga – Estoril", False)]


def test_a_page_that_cannot_be_read_keeps_what_was_known(tv):
    tv([("Sweden - Sport", "SE: TV4 Hockey", [])])
    sport_tv.refresh(NOW - 5 * 3600, lambda: _listing(("Lugano - Langnau Tigers", "14:45", "Ishockey", "National League", ["TV4 Hockey"])))
    assert sport_tv.refresh(NOW, lambda: "<html>changed</html>") == 1
    assert [m["title"] for m in live.find(NOW)] == ["Lugano – Langnau Tigers"]


def test_two_teams_of_one_city_are_not_the_same():
    clippers = ["LA Clippers", "Clippers", "Clippers", "Los Angeles", "LAC"]
    assert not sport_results._same("Los Angeles Lakers", clippers) and sport_results._same("Los Angeles Clippers", clippers)


def test_no_match_of_a_european_league_starts_in_the_middle_of_the_night():
    at = lambda h, m=0: datetime(2026, 12, 24, h, m).timestamp()  # (by the clock at home)
    assert live._at_night("laliga", at(23, 45)) and live._at_night("hb-eu", at(3)) and live._at_night("asien", at(23, 45)) and live._at_night("volley", at(1, 45))
    assert not live._at_night("laliga", at(22)) and not live._at_night("asien", at(8)) and not live._at_night("nba", at(2))


def test_a_night_repeat_called_live_by_the_guide_is_left_out(monkeypatch):
    start = datetime(2026, 12, 25, 4, 30).timestamp()
    monkeypatch.setattr(live, "_result", lambda f, now: None)
    monkeypatch.setattr(live.sport_tv, "about", lambda *a: None)
    f = {"key": "cup", "a": "Milizac", "b": "PSG", "title": "Milizac – PSG", "start": start, "stop": start + 7200, "sure": True}
    assert live._checked([f], start + 60) == []
    assert live._checked([f | {"kickoff": True}], start + 60) and live._checked([f | {"start": start + 12 * 3600}], start + 12 * 3600 + 60)


DEC25 = datetime(2026, 12, 25, 12, 0).timestamp()


@pytest.mark.parametrize("title, want", [
    ("Košarka: Evroliga: 19. krog: Milano - Paris", ("euroleague", "Milano", "Paris")),
    ("Bilbao Basket vs. Barcelona", ("basket-ovrigt", "Bilbao Basket", "Barcelona")),
    ("Jeździectwo: League of Nations - Barcelona", None),
    ("Prancūzijos futbolo taurė. Milizac - PSG", ("cup", "Milizac", "PSG")),
])
def test_the_sport_a_title_names_is_believed_before_the_clubs(title, want):
    assert live.classify(title, "SPORT KLUB 3 HR", "Europe - EXYU Sports", DEC25) == want


def test_a_match_shown_on_another_channel_hours_before_is_a_repeat(tv):
    a, b = tv([("Sport", "Sport 1", [("x", "")]), ("Sport", "Sport 2", [("x", "")])])
    iptv.guide[a] = [[NOW - 8 * 3600, NOW - 6 * 3600, "Coupe de France: Saint-Pierre Milizac - PSG", ""]]
    iptv.guide[b] = [[NOW - 600, NOW + 6600, "Milizac - PSG", ""]]
    f = {"key": "cup", "a": "Milizac", "b": "PSG", "title": "Milizac – PSG", "start": NOW - 600, "stop": NOW + 6600, "sure": True}
    assert live._checked([dict(f)], NOW) == []
    assert live._checked([f | {"kickoff": True}], NOW)          # (a channel made for the match says when it starts)
    was, iptv.guide[a] = iptv.guide[a], []
    live._shown["titles"] = None
    assert live._checked([dict(f)], NOW) == []                   # (the guide read anew has forgotten it, and the server was started again)
    iptv.guide[a] = was
    live._shown["titles"].clear()
    iptv.guide[a][0][:2] = [NOW - 3 * 3600, NOW - 3600]          # (a guide an hour or two wrong isn't an earlier showing)
    assert live._checked([dict(f)], NOW)
    live._shown["titles"].clear()
    iptv.guide[a] = [[NOW - 8 * 3600, NOW - 6 * 3600, "Coupe de France: Lens - PSG", ""]]
    assert live._checked([dict(f)], NOW)


def test_a_name_in_other_letters_is_not_part_of_every_team():
    assert not live._alike(("", ""), ("lask", "liverpool"))
    assert live._alike(("milizac", "psg"), ("psg", "saint pierre milizac"))


def test_what_may_be_a_repeat_is_not_counted_as_live(monkeypatch):
    c = {"id": "iptv-1", "name": "Sport 1", "group": "Sport", "num": 1}
    m = {"key": "cup", "a": "Milizac", "b": "Lannion", "title": "Milizac – Lannion", "start": NOW, "stop": NOW + 6000, "c": c, "where": "Sport 1"}
    monkeypatch.setattr(live, "current", lambda: [m | {"sure": True}, m | {"sure": False, "title": "Lens – Nice"}])
    d = live.api_live()
    assert (d["total"], d["maybe"], d["sports"][0]["count"], len(d["items"])) == (1, 1, 1, 2)


def test_knicks_and_spurs_play_basketball():
    assert sport.league_of("daznNL", "Knicks - Spurs", "Knicks", "Spurs", DEC25) == "nba"
    assert sport.league_of("x", "Arsenal - Spurs", "Arsenal", "Spurs", DEC25) == "pl"


def test_japans_channels_tell_japans_time_and_unknown_teams_are_left_out():
    c = {"id": "x", "name": "[daznJP] (25/12) 17:20 [Basketball] Kaishi Kokusai v Hokuriku", "group": "Japan - DAZN"}
    e = sport._event(c, DEC25)
    assert not e or e["start"] == datetime(2026, 12, 25, 8, 20, tzinfo=timezone.utc).timestamp()
    assert sport._event(c | {"name": "[daznJP] (25/12) 17:20 [Basketball] 105 Winner v 107 Winner"}, DEC25) is None


@pytest.mark.parametrize("group, name, league, utc", [
    ("United Kingdom - Prime Video", "PRIME UK 09|  Miami Heat vs. Boston Celtics (2026-12-25 11:28:00)", "nba", (11, 28)),
    ("Germany - DAZN", "DAZN DE 03| Texans @ Eagles | NFL Game Pass (2026-12-25 12:15:00)", "nfl", (11, 15)),
    ("USA - ESPN Plus", "US| ESPN+ 002 [Ice Hockey: Union at Yale (2026-12-25 06:00:00)]", None, (11, 0)),
])
def test_events_named_with_a_date_are_read_in_their_services_own_time(group, name, league, utc):
    c, at = {"id": "x", "name": name, "group": group}, datetime(2026, 12, 25, *utc, tzinfo=timezone.utc).timestamp()
    assert sport._dated(c)[2] == at
    if league:
        e = sport._event(c, at + 60)
        assert (e["league"], e["start"]) == (league, at)


def test_a_service_whose_clock_is_unknown_is_not_read():
    assert sport._event({"id": "x", "name": "FLO 1| Miami Heat vs. Boston Celtics (2026-12-25 11:28:00)", "group": "USA - Flo Sport"}, DEC25) is None


def test_the_dated_channels_are_on_the_sport_page_but_not_their_studio(tv):
    ids = tv([("United Kingdom - Prime Video", "PRIME UK 09|  Real Betis vs. Sevilla | La Liga (2026-07-12 12:28:00)", [("", "")]),
              ("United Kingdom - Prime Video", "PRIME UK 10|  La Liga Preview Show: Getafe vs. Elche (2026-07-12 12:28:00)", [("", "")])])
    assert [(m["c"]["id"], m["sure"]) for m in live.find(NOW)] == [(ids[0], True)]


def test_table_tennis_and_small_football_leagues_are_known():
    at = datetime(2026, 12, 25, 11, 8, tzinfo=timezone.utc).timestamp()
    assert sport.league_of("Veikkaus", "Jan Krupnik - Anton Veliiev", "Jan Krupnik", "Anton Veliiev", at) == "bordtennis"
    assert sport.league_of("daznDK", "Sumqayıt FK vs. Sabah FK", "Sumqayıt FK", "Sabah FK", at) == "fotboll-ovrigt"


def test_an_event_channel_that_sends_nothing_is_left_out_and_so_is_its_service_after_three(monkeypatch):
    def chan(i, group="Finland - VeikkausTV", tag="Veikkaus"):
        return {"id": f"iptv-{i}", "name": f"[{tag}] (25/12) 12:03 A{i} - B{i}", "group": group, "url": f"http://list/{i}"}
    cs = [chan(i) for i in range(5)] + [chan(9, "Denmark - DAZN", "daznDK")]
    iptv.answered["http://list/0"] = (NOW, False)
    assert live._silent(cs, NOW) == {"iptv-0"}
    assert live._silent(cs, NOW + 3600) == set()                          # (it may have begun since)
    iptv.answered.update({f"http://list/{i}": (NOW, False) for i in (1, 2)})
    assert live._silent(cs, NOW) == {f"iptv-{i}" for i in range(5)}       # (the other service is left alone)
    iptv.answered.clear()
    live._told["file"] = None                                             # (the server started again)
    assert len(live._silent(cs, NOW + 3600)) == 5
    iptv.answered["http://list/3"] = (NOW + 60, True)
    assert live._silent(cs, NOW + 3600) == set()
    assert "http" not in (iptv.DIR / "silent.json").read_text(encoding="utf-8")  # (an address has the list's login in it)
