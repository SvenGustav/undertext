"""The app's name and logo: undertext for a new server, sven play where it was used before, and its hat only at Christmas."""
import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import brand, lgtv


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(brand, "FILE", tmp_path / "brand.txt")
    return tmp_path


@pytest.fixture
def web():
    app = FastAPI()
    app.include_router(brand.router)
    return TestClient(app)


def test_a_new_server_is_undertext_and_stays_so(home):
    assert brand.name() == "undertext"
    (home / "catalog.json").write_text("{}")  # what it makes itself later doesn't count
    assert brand.name() == "undertext"


@pytest.mark.parametrize("used", ["catalog.json", "jobs.json", "progress.json"])
def test_a_server_already_in_use_keeps_sven_play(home, used):
    (home / used).write_text("{}")
    assert brand.name() == "sven" and (home / "brand.txt").read_text().strip() == "sven"


def test_the_file_decides(home):
    (home / "brand.txt").write_bytes(b"\xef\xbb\xbfSven\r\n")  # as Notepad may save it
    assert brand.name() == "sven"
    (home / "brand.txt").write_text("something else")
    assert brand.name() == "undertext"


def test_the_hat_goes_after_the_sixth_of_january():
    d = datetime.date
    assert [brand.hat(x) for x in (d(2026, 12, 22), d(2027, 1, 6), d(2027, 1, 7), d(2027, 6, 1), d(2027, 11, 30), d(2027, 12, 1))] == [True, True, False, False, False, True]


def test_the_plain_page_names_only_undertext(home, web):
    page = web.get("/").text
    assert "<title>undertext</title>" in page and "window.BRAND = 'undertext'" in page and "sven play" not in page
    assert web.get("/manifest.json").json()["name"] == "undertext"
    assert web.get("/brand/logo.png").content == (brand.WEB / "brand" / "logo.png").read_bytes()
    assert web.head("/").status_code == 200


def test_sven_plays_page_and_pictures(home, web, monkeypatch):
    (home / "brand.txt").write_text("sven")
    logos = brand.WEB / "brand" / "sven"
    seen = []
    for hat, file in ((True, "logo-hat.png"), (False, "logo.png")):
        monkeypatch.setattr(brand, "hat", lambda day=None, h=hat: h)
        page = web.get("/").text
        assert "<title>sven play</title>" in page and "window.BRAND = 'sven play'" in page and 'alt="sven play – Start"' in page
        assert web.get("/brand/logo.png").content == (logos / file).read_bytes()
        seen.append(lgtv.lg_version()["v"])
    assert seen[0] != seen[1]  # the TV's page loads itself anew when the hat goes
    assert web.get("/manifest.json").json()["short_name"] == "sven play"
    assert web.get("/brand/favicon.png").content == (logos / "favicon.png").read_bytes()


def test_only_the_pictures_are_given_out(home, web):
    for bad in ("nothing.png", "..%5Cindex.html", "..%2Findex.html", "sven", "Logo.PNG"):
        assert web.get("/brand/" + bad).status_code == 404
