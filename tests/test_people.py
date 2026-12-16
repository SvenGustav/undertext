import pytest

from app import people


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(people, "DB_FILE", tmp_path / "people.db")
    monkeypatch.setattr(people, "_db", None)
    monkeypatch.setattr(people, "_ranked", {"at": 0.0, "n": -1, "jobs": {}})
    yield
    people._con().close()
    people._db = None


FILM = {"credits": {"cast": [{"id": 2, "name": "Björn Kjellman", "character": "Klas", "order": 1, "profile_path": "/b.jpg"},
                             {"id": 1, "name": "Pernilla August", "character": "Anna", "order": 0, "profile_path": "/p.jpg"}],
                    "crew": [{"id": 1, "name": "Pernilla August", "job": "Director"}, {"id": 3, "name": "Ann Prod", "job": "Executive Producer"},
                             {"id": 4, "name": "Lars Ljus", "job": "Gaffer"}]},
        "production_companies": [{"id": 9, "name": "Drakfilm", "logo_path": "/d.png"}]}
SERIES = {"aggregate_credits": {"cast": [{"id": 2, "name": "Björn Kjellman", "roles": [{"character": "Polis"}], "order": 0}],
                                "crew": [{"id": 3, "name": "Ann Prod", "jobs": [{"job": "Producer"}], "total_episode_count": 8}]},
          "created_by": [{"id": 5, "name": "Cay Skapare"}], "networks": [{"id": 9, "name": "SVT1"}], "production_companies": [{"id": 9, "name": "Drakfilm"}]}


def _t(title, score=7, weight=1):
    return {"card": {"title": title}, "score": score, "weight": weight}


def test_people_of_a_title_and_a_persons_titles(db, monkeypatch):
    people.keep("movie", 10, FILM)
    people.keep("tv", 11, SERIES)
    of = people.of("movie:10")
    assert [p["name"] for p in of] == ["Pernilla August", "Björn Kjellman", "Ann Prod", "Drakfilm"]  # not the gaffer
    assert of[0]["sub"] == "Regi, Anna" and of[0]["photo"].endswith("/p.jpg")
    titles = {"movie:10": _t("Filmen"), "tv:11": _t("Serien", 8)}
    monkeypatch.setattr(people, "_bio", lambda pid: {"text": "Skådespelare."})
    b = people.person("p2", titles)
    assert [g["job"] for g in b["groups"]] == ["actor"] and [t["title"] for t in b["groups"][0]["items"]] == ["Serien", "Filmen"]
    assert b["photo"].endswith("/b.jpg")  # the series' answer had no photo: the one known stays
    assert b["groups"][0]["items"][0]["sub"] == "Polis" and b["text"]
    assert people.person("p99", titles) is None
    both = people.person("p1", titles)["groups"]  # acts in and directs the same film: shown once
    assert [(g["job"], len(g["items"])) for g in both] == [("actor", 1)]
    assert {g["title"] for g in people.person("cdrakfilm", titles)["groups"]} == {"Produktionsbolag"}


def test_list_by_job_and_name_counts_only_what_there_is(db):
    people.keep("movie", 10, FILM)
    people.keep("tv", 11, SERIES)
    titles = {"movie:10": _t("Filmen")}  # the series is gone from the list
    got = people.listing(titles, "producer")
    assert [(p["name"], p["sub"]) for p in got["items"]] == [("Ann Prod", "1 titel")]
    assert [p["name"] for p in people.listing(titles, "", "bjorn kj")["items"]] == ["Björn Kjellman"]
    assert people.listing(titles, "creator")["count"] == 0 and people.listing(titles, "", "jellman")["count"] == 0


def test_asked_again_replaces_and_known_is_remembered(db):
    people.keep("movie", 10, FILM)
    people.keep("movie", 10, {})
    assert people.of("movie:10") == [] and people.known() == {"movie:10"}


def test_a_biography_is_asked_for_once(db, monkeypatch):
    people.keep("movie", 10, FILM)
    asked = []

    class Fake:
        enabled = True

        def get(self, path, **kw):
            asked.append(path)
            return {"biography": "", "birthday": "1958-02-13", "translations": {"translations": [{"iso_639_1": "en", "data": {"biography": "An _actor_."}}]}}
    monkeypatch.setattr(people, "tmdb", Fake())
    for _ in range(3):
        p = people.person("p1", {"movie:10": _t("Filmen")})
    assert asked == ["/person/1"] and p["text"] == "An actor." and p["born"] == "1958-02-13"


def test_names_in_other_letters_get_their_english_spelling():
    d = {"credits": {"cast": [{"id": 1, "name": "이정재", "character": "성기훈", "order": 0}, {"id": 2, "name": "Lee Byung-hun", "order": 1}]}}
    assert people.unreadable("movie", d) and not people.unreadable("movie", FILM)
    people.rename("movie", d, {"cast": [{"id": 1, "name": "Lee Jung-jae"}, {"id": 2, "name": "Someone"}]})
    assert [(r[1], r[4]) for r in people.parse("movie", d)] == [("Lee Jung-jae", ""), ("Lee Byung-hun", "")]
