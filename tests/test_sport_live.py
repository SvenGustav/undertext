"""What is on now in every sport (app/sport_live.py), and the sports and leagues from all over (app/sport_world.py)."""
from datetime import datetime, timezone

import pytest

from app import iptv, iptv_sport as sport, sport_live as live, sport_pics

# Sunday 20 December 2026, 15:00 in Sweden
NOW = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def tv(monkeypatch, tmp_path):
    """channels: [(group, name, [(title, description), ...])], each programme on now; -> their ids."""
    monkeypatch.setattr(iptv, "DIR", tmp_path)
    monkeypatch.setattr(iptv, "PREFS_FILE", tmp_path / "prefs.json")
    monkeypatch.setattr(sport_pics, "_known", {})
    monkeypatch.setattr(sport_pics, "_queue", [])
    monkeypatch.setattr(sport_pics, "_loaded", [True])
    monkeypatch.setattr(sport_pics, "_worker", [None])
    monkeypatch.setattr(live.time, "time", lambda: NOW)
    for d in (iptv.channels, iptv.guide, iptv.prefs):
        monkeypatch.setattr(iptv, next(k for k, v in vars(iptv).items() if v is d), {})

    def fill(rows):
        ids = []
        for i, (group, name, progs) in enumerate(rows):
            cid = f"iptv-{i:010x}"
            iptv.channels[cid] = {"id": cid, "name": name, "group": group, "num": i, "source": "s", "url": "x", "headers": {}}
            iptv.guide[cid] = [[NOW - 600 + 3600 * j, NOW + 3000 + 3600 * j, t, d] for j, (t, d) in enumerate(progs)]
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
        ("Sweden - Sport", "SE: Sport 2", [("Premier League: Arsenal - Chelsea", "")]),
        ("Sweden - Sport", "SE: Sport 3", [("Eredivisie: Ajax - PSV", "")]),
        ("Sweden - Sport", "SE: Sport 4", [("Wimbledon: Men's Final", "Live")]),
        ("Sweden - Sport", "SE: Sport 5", [("NHL: Boston Bruins at Florida Panthers", "")])])
    d = live.api_live()
    assert [s["name"] for s in d["sports"]] == ["Fotboll", "Motorsport", "Ishockey", "Tennis"] and d["total"] == 5
    assert d["leagues"] == []  # (the leagues are told with a sport asked for, not on the first page)
    first, d = d, live.api_live("tennis")
    assert [(x["sport"], x["league"]) for x in d["leagues"]] == [("Fotboll", "Premier League"), ("Fotboll", "Eredivisie"), ("Motorsport", "Formel 1"),
                                                                 ("Ishockey", "NHL"), ("Tennis", "Grand Slam")]
    f1 = next(x for x in first["items"] if x["key"] == "f1")
    assert f1["sure"] and f1["photo"] == "" and f1["slug"] == "motorsport" and f1["badges"] == []
    assert [x["key"] for x in live.api_live("Fotboll")["items"]] == ["pl", "eredivisie"]


def test_the_first_page_has_a_few_of_each_sport_and_a_sport_has_more(tv, monkeypatch):
    monkeypatch.setattr(live, "PER_SPORT", 3)
    tv([("Sweden - Sport", f"SE: Sport {i}", [(f"Premier League: Team{i} - Other{i}", "")]) for i in range(8)])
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
    iptv.channels["x"] = {"id": "x", "name": "[Viaplay SE] (20/12) 15:00 Formula 1: Italian Grand Prix - Race", "group": "Sweden - Viaplay", "num": 1,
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
