import time

import pytest

from app import main, searches
from app.opensubs import OpenSubsError

EP = {"season": 1, "episode": 2, "year": None, "is_series": True}


class Site:
    name = "site"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    def search(self, *a, **kw):
        self.asked += 1
        got = self.answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got


def test_a_site_is_asked_the_same_thing_once():
    p = Site([{"file_id": 1}], [{"file_id": 2}], [{"file_id": 3}])
    first = main._site_search(p, "Bron", "", EP)
    first[0]["match"] = 1.0  # what the app adds afterwards isn't kept
    assert main._site_search(p, "Bron", "", EP) == [{"file_id": 1}] and p.asked == 1
    assert main._site_search(p, "Bron", "", {**EP, "episode": 3}) == [{"file_id": 2}]  # another episode
    assert main._site_search(p, "Bron", "", EP, fresh=True) == [{"file_id": 3}]  # searched by hand
    assert main._site_search(p, "Bron", "", EP) == [{"file_id": 3}] and p.asked == 3


def test_a_failure_is_not_kept_and_nothing_is_asked_again_sooner(monkeypatch):
    p = Site(OpenSubsError("down"), [], [{"file_id": 1}])
    with pytest.raises(OpenSubsError):
        main._site_search(p, "Bron", "", EP)
    assert main._site_search(p, "Bron", "", EP) == [] and main._site_search(p, "Bron", "", EP) == [] and p.asked == 2
    now = time.time()
    monkeypatch.setattr(searches.time, "time", lambda: now + searches.NOTHING + 1)
    assert main._site_search(p, "Bron", "", EP) == [{"file_id": 1}]
