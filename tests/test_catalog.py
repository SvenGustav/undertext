"""Ratings and themed rows: telling the right TMDB entry apart, and building the rows."""
import pytest

from app import catalog


@pytest.fixture(autouse=True)
def fresh_theme_cache():
    catalog._themes_cache.clear()


def hit(name, year, votes=0, countries=None, orig=None, kind="tv"):
    d = {"id": hash((name, year)) % 10**6, "vote_count": votes, "origin_country": countries or []}
    if kind == "tv":
        d.update(name=name, original_name=orig or name, first_air_date=f"{year}-01-01" if year else "")
    else:
        d.update(title=name, original_title=orig or name, release_date=f"{year}-05-01" if year else "")
    return d


def test_countries_from_svt_descriptions():
    assert catalog.svt_countries("Svensk-dansk kriminalserie") == {"SE", "DK"}
    assert catalog.svt_countries("Känslofylld brittisk dramaserie") == {"GB"}
    assert catalog.svt_countries("Amerikansk långfilm från 1986") == {"US"}
    assert catalog.svt_countries("Dokumentärserie") == set()


def test_kind_follows_svt_description():
    assert catalog.svt_kind("Single", "Amerikansk långfilm från 2023") == ["movie"]
    assert catalog.svt_kind("TvSeries", "Brittisk kriminalserie") == ["tv"]
    assert catalog.svt_kind("TvSeries", "") == ["tv", "movie"]
    assert catalog.svt_kind("Single", "Dox") == ["movie", "tv"]


def test_years():
    assert catalog.svt_years("2024–2025", "") == (2024, 2025)
    assert catalog.svt_years("", "Svensk långfilm från 1986") == (1986, 1986)
    assert catalog.svt_years("", "") == (None, None)


def test_known_film_beats_obscure_namesake():
    # "Hit Man" (2023) is listed on TMDB under its 2024 release; an unknown 2024 "Hit Man" too.
    cands = [hit("Hit Man", 2024, 1885, kind="movie"), hit("Hit Man", 1972, 16, kind="movie"),
             hit("Hit Man", 2024, 1, kind="movie")]
    got = catalog.pick(cands, "movie", "Hit man", (2023, 2023), {"US"})
    assert got is cands[0]


def test_film_year_must_fit():
    cands = [hit("Doktor Glas", 1942, 6, kind="movie"), hit("Doktor Glas", 2026, 6, kind="movie")]
    assert catalog.pick(cands, "movie", "Doktor Glas", (2026, 2026), {"SE"}) is cands[1]


def test_no_guess_when_unclear():
    cands = [hit("Doktor Glas", 1942, 6, kind="movie"), hit("Doktor Glas", 1989, 5, kind="movie")]
    assert catalog.pick(cands, "movie", "Doktor Glas", (None, None), set()) is None


def test_country_rules_out_namesake():
    cands = [hit("Bron", 2011, 768, ["SE"], "Bron/Broen"), hit("Bron", 2019, 900, ["US"])]
    assert catalog.pick(cands, "tv", "Bron", (None, None), {"SE", "DK"}) is cands[0]


def test_series_cannot_start_after_svts_seasons():
    cands = [hit("Fallet", 2023, 50, ["SE"])]
    assert catalog.pick(cands, "tv", "Fallet", (2017, 2017), {"SE"}) is None


def test_different_title_is_not_a_match():
    assert catalog.pick([hit("Lethal Weapon", 2016, 830)], "tv", "Bron", (None, None), set()) is None


def _entry(title, kind, rating, votes, genres=(), countries=(), keywords=(), byline="", cats=(), year=2015):
    return {"svt": {"title": title, "svt_type": "TvSeries", "byline": byline, "categories": list(cats),
                    "img": ["1", "2"], "id": title},
            "tmdb": {"id": 1, "kind": kind, "rating": rating, "votes": votes, "genres": list(genres),
                     "countries": list(countries), "keywords": list(keywords), "year": year, "language": "sv"}}


def test_themes_rank_by_weighted_rating(monkeypatch):
    items = {f"/noir-{i}": _entry(f"Noir {i}", "tv", 7.0 + i / 10, 200, [catalog.CRIME], ["SE"]) for i in range(7)}
    items["/noir-tiny"] = _entry("Tiny", "tv", 9.9, 3, [catalog.CRIME], ["SE"])        # too few votes
    items["/us-crime"] = _entry("US crime", "tv", 9.0, 900, [catalog.CRIME], ["US"])  # not Nordic
    items["/unrated"] = {"svt": {"title": "x", "img": ["1", "2"]}, "tmdb": None}
    monkeypatch.setattr(catalog, "_items", items)
    rows = {r["theme"]: r for r in catalog.themes()}
    noir = rows["nordic-noir"]
    assert [x["path"] for x in noir["items"]][:2] == ["/noir-6", "/noir-5"]
    assert "/noir-tiny" not in [x["path"] for x in noir["items"]]
    assert "/us-crime" not in [x["path"] for x in noir["items"]]
    assert noir["items"][0]["rating"] == 7.6


def test_small_themes_are_left_out(monkeypatch):
    monkeypatch.setattr(catalog, "_items", {f"/x{i}": _entry(f"X{i}", "tv", 8.0, 200, [catalog.CRIME], ["SE"]) for i in range(3)})
    assert "nordic-noir" not in {r["theme"] for r in catalog.themes()}


def test_annotate_adds_ratings_to_cards(monkeypatch):
    monkeypatch.setattr(catalog, "_items", {"/bron": _entry("Bron", "tv", 8.1, 768), "/few": _entry("Few", "tv", 9.0, 2)})
    d = catalog.annotate({"rows": [{"items": [{"path": "/bron"}, {"path": "/few"}, {"path": "/other"}]}]})
    items = d["rows"][0]["items"]
    assert items[0]["rating"] == 8.1 and "rating" not in items[1] and "rating" not in items[2]


def test_similar_from_the_index(monkeypatch):
    monkeypatch.setattr(catalog.tmdb.__class__, "enabled", property(lambda self: False))
    catalog._recs_cache.clear()
    items = {"/me": _entry("Me", "tv", 8.0, 300, [catalog.CRIME, catalog.DRAMA], ["SE"], ["police", "murder"])}
    items.update({f"/alike{i}": _entry(f"Alike {i}", "tv", 7.0 + i / 10, 200, [catalog.CRIME, catalog.DRAMA], ["SE"], ["police"]) for i in range(3)})
    items["/cartoon"] = _entry("Cartoon", "tv", 9.0, 900, [catalog.ANIMATION, catalog.KIDS], ["US"])
    monkeypatch.setattr(catalog, "_items", items)
    got = [x["path"] for x in catalog.similar("/me")]
    assert got[:3] == ["/alike2", "/alike1", "/alike0"] and "/cartoon" not in got and "/me" not in got


def test_recommended_rows_take_turns(monkeypatch):
    from app import main
    recs = {"/a": [{"path": f"/a{i}", "title": f"A{i}"} for i in range(8)],
            "/b": [{"path": f"/b{i}", "title": f"B{i}"} for i in range(8)]}
    monkeypatch.setattr(main.catalog, "similar", lambda p, n=24: recs.get(p, [])[:n])
    monkeypatch.setattr(main.catalog, "title_of", lambda p: p.strip("/").upper())
    rows = main.browse_recommended("/a,/b")
    assert rows[0]["title"] == "Rekommenderat för dig"
    assert [x["path"] for x in rows[0]["items"][:4]] == ["/a0", "/b0", "/a1", "/b1"]
    assert [r["title"] for r in rows[1:]] == ["Eftersom du såg A", "Eftersom du såg B"]
    assert [r["title"] for r in main.browse_recommended("/a,/nothing")] == ["Eftersom du såg A"]  # not the same row twice


def test_preview_prefers_trailer_then_excerpt(monkeypatch):
    from app import main
    show = {"play": {"video": "ep1", "seconds": 3000},
            "groups": [{"type": "season", "items": [{"video": "ep1", "seconds": 3000, "type": "Episode"}]},
                       {"type": "clips", "items": [{"video": "tr", "seconds": 80, "type": "Trailer"}]}]}
    monkeypatch.setattr(main.browse, "title", lambda p: show)
    assert main.browse_preview("/x") == {"video": "tr", "start": 0, "kind": "trailer"}
    show["groups"].pop()
    assert main.browse_preview("/x") == {"video": "ep1", "start": 600, "kind": "excerpt", "youtube": ""}
    show["play"] = {"video": "nolength", "seconds": None}  # no length given: the page reads it from SVT (and skips live)
    assert main.browse_preview("/x") == {"video": "nolength", "start": None, "kind": "excerpt", "youtube": ""}
    show["play"] = None
    with __import__("pytest").raises(main.HTTPException):
        main.browse_preview("/x")
    # a programme known on TMDB gets its trailer too: what plays when SVT's video can't (copy protection)
    monkeypatch.setitem(main.catalog._items, "/x", {"tmdb": {"kind": "movie", "id": 5}})
    monkeypatch.setattr(main.trailers, "youtube", lambda kind, tid: "yt5" if (kind, tid) == ("movie", 5) else "")
    assert main.browse_preview("/x") == {"video": "", "start": 0, "kind": "youtube", "youtube": "yt5"}


def test_best_trailer():
    from app import trailers
    vids = [{"site": "YouTube", "key": "clip", "type": "Clip"},
            {"site": "YouTube", "key": "teaser", "type": "Teaser", "iso_639_1": "sv"},
            {"site": "YouTube", "key": "en", "type": "Trailer", "iso_639_1": "en", "official": True},
            {"site": "YouTube", "key": "sv", "type": "Trailer", "iso_639_1": "sv"},
            {"site": "Vimeo", "key": "vimeo", "type": "Trailer", "iso_639_1": "sv"}]
    assert trailers.best(vids) == "sv"
    assert trailers.best(vids[:3]) == "en"
    assert trailers.best(vids[:1]) == ""


def test_eval_rows_flag_missing_invented_and_differing_lines():
    from app import evaluate
    sv = [{"s": 10, "e": 12, "t": "Det är fred!"}, {"s": 20, "e": 22, "t": "Ska du ha fest i kväll med alla?"},
          {"s": 30, "e": 32, "t": "Vi ses sen!"}, {"s": 40, "e": 41, "t": "JUBEL"}]
    mt = [{"s": 10, "e": 12, "t": "There's peace!"}, {"s": 20, "e": 22, "t": "Are you having a party tonight with everyone?"},
          {"s": 30, "e": 32, "t": "See you later!"}, {"s": 40, "e": 41, "t": "JUBEL"}]
    whisper = [{"s": 10.2, "e": 12, "t": "It's peace!"}, {"s": 20.1, "e": 22, "t": "I didn't know you were going to the festival tomorrow"},
               {"s": 50, "e": 52, "t": "Thanks for watching."}]
    d = evaluate.build(sv, mt, whisper, [[0, 60]], [], duration=60)
    by = {r["s"]: r for r in d["rows"]}
    assert by[10]["whisper"] == ["It's peace!"] and not by[10]["flags"]
    assert "differs" in by[20]["flags"]
    assert by[30]["flags"] == ["missing"]
    assert by[40]["sound"] and not by[40]["flags"]  # SVT's note about a sound is not speech
    assert by[50]["flags"] == ["invented"]
    assert d["counts"]["missing"] == 1 and d["counts"]["invented"] == 1



def test_sentences_over_several_cues_are_translated_whole():
    from app import translators
    cues = [{"s": 0, "e": 2, "t": "8 poäng:\nBombastiska betar bjuder in i staden–"},
            {"s": 2, "e": 4, "t": "–där Ken Ring byggde resort."},
            {"s": 4, "e": 5, "t": "–Ken, ja.\n–Är han inte från Kenya?"},
            {"s": 5, "e": 6, "t": "JUBEL", "k": "sound"}]
    texts, spans, shape = translators.plan(cues)
    assert texts[0] == "8 poäng: Bombastiska betar bjuder in i staden där Ken Ring byggde resort."
    assert texts[1:] == ["Ken, ja.", "Är han inte från Kenya?", "jubel"]
    english = ["8 points: Bombastic tusks invite you to the city where Ken Ring built a resort.",
               "Ken, yes.", "Isn't he from Kenya?", "cheering"]
    out = translators.rebuild(cues, spans, shape, english)
    assert out[0]["t"].replace("\n", " ").endswith("the city") and out[1]["t"].startswith("where Ken Ring")
    assert out[2]["t"] == "- Ken, yes.\n- Isn't he from Kenya?"
    assert out[3]["t"] == "[cheering]"
