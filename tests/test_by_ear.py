"""Subtitle files checked against what Whisper hears, and episodes the list has no number for."""
import random
import time

import pytest

from app import iptv_vod as V
from app import main, subtitles

WORDS = [a + b for a in ("bar", "kel", "mon", "tir", "sal", "ved", "gro", "pin", "lun", "hask") for b in
         ("den", "ster", "rick", "low", "ton", "mer", "field", "wick", "gate", "ham", "ley", "ford")]


def script(seed: int, n: int = 500, step: float = 4.0) -> list[dict]:
    r = random.Random(seed)
    out, t = [], 5.0
    for _ in range(n):
        out.append({"s": t, "e": t + 2, "t": " ".join(r.choice(WORDS) for _ in range(5))})
        t += step * r.uniform(0.6, 1.4)
    return out


def heard(cues: list[dict], a: float, b: float, seed: int = 1) -> list[dict]:
    """What Whisper makes of it: most words, roughly on time."""
    r = random.Random(seed)
    return [{"s": c["s"] + r.uniform(-.3, .3), "e": c["e"], "t": " ".join(w if r.random() < .7 else "well" for w in c["t"].split())}
            for c in cues if a <= c["s"] < b]


def move(cues, d, scale=1.0):
    return [{"s": c["s"] * scale + d, "e": c["e"] * scale + d, "t": c["t"]} for c in cues]


def test_a_file_is_moved_to_where_its_lines_are_said():
    said = script(1)
    got = subtitles.follow(heard(said, 0, 240), move(said, 12))
    assert got[10]["s"] == pytest.approx(said[10]["s"], abs=0.5)
    # made for another frame rate, and with a minute cut out halfway
    cut = said[250]["s"]
    odd = [c for c in move(said, -8, 25 / 23.976)]
    got = subtitles.follow(heard(said, 0, 9999), odd)
    assert max(abs(a["s"] - b["s"]) for a, b in zip(got, said)) < 2
    version = [c if c["s"] < cut else {**c, "s": c["s"] + 60, "e": c["e"] + 60} for c in said]
    got = {c["t"]: c["s"] for c in subtitles.follow(heard(said, 0, 9999), version)}
    off = [abs(got[c["t"]] - c["s"]) for c in said]
    assert sum(x > 2 for x in off) < 25


def test_a_few_lines_never_change_the_speed():
    """One thin stretch fits several frame rates about as well, and the wrong one is a minute off by the end."""
    said = script(5)
    few = heard(said, 80, 130)
    got = subtitles.follow(few, move(said, 18))
    assert max(abs(a["s"] - b["s"]) for a, b in zip(got, said)) < 2


def test_another_episodes_file_fits_nowhere():
    assert subtitles.follow(heard(script(1), 0, 600), script(2)) is None
    assert subtitles.follow([], script(2)) is None


class Ear:
    """Stands in for the transcriber."""
    def __init__(self, cues, upto, error=None):
        self.cues, self.upto, self.error, self.version = cues, upto, error, 1

    def snapshot(self):
        return {"cues": self.cues, "covered": [[0, self.upto]], "error": self.error, "complete": False, "version": 1}

    def ensure(self, pos): pass
    def stop(self): pass


@pytest.fixture
def film(monkeypatch, tmp_path):
    said = script(1)
    files = {1: script(2), 2: move(said, 12)}
    monkeypatch.setattr(main.config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(main, "save_jobs", lambda: None)
    monkeypatch.setattr(main, "_file_cues", lambda job, f: files[f])
    monkeypatch.setattr(main, "provider_of", lambda f: main.opensubs)
    job = main.Job("", svt_id="vod-0123abcd-e7-s9")
    job.info = {"svt_id": "x", "title": "Klovn", "is_series": True, "season": 1, "episode": 1, "audio_url": "a", "duration": 4000}
    job.candidates = [{"file_id": f, "match": 1.0, "provider": "opensubtitles"} for f in (1, 2)]
    return job, said, files


def test_whisper_until_a_file_says_the_same(film):
    job, said, _ = film
    job.transcriber = Ear(heard(said, 0, 30), 30)
    assert main._pick(job, True)
    assert job.source == "whisper" and job.trial == [1, 2]  # too little heard to tell
    assert job.to_disk()["source"] == "opensubtitles" and job.to_disk()["selected_file"] == 1  # a restart goes on with it
    job.transcriber = Ear(heard(said, 0, 260), 260)
    main._hear(job)
    assert job.source == "opensubtitles" and job.selected_file == 2 and not job.trial and job.sync["verified"]
    assert job.os_cues[10]["s"] == pytest.approx(said[10]["s"], abs=0.5)


def test_no_file_is_better_than_a_wrong_one(film):
    job, said, files = film
    files[2] = script(3)
    job.transcriber = Ear(heard(said, 0, 260), 260)
    main._pick(job, True)
    assert job.source == "whisper" and not job.trial and job.selected_file is None
    assert "don't match" in job.message


def test_a_file_as_long_as_the_video_shows_at_once_but_not_if_it_is_wrong(film):
    job, said, files = film
    job.info["duration"] = files[1][-1]["e"] + 30
    del files[2], job.candidates[1]
    job.transcriber = Ear([], 0)
    main._pick(job, True)
    assert job.source == "opensubtitles" and job.trial == [1] and not job.sync["verified"]
    v = job.os_version
    main._hear(job)
    assert job.os_version == v  # not sent to the player again and again
    job.transcriber = Ear(heard(said, 0, 260), 260)
    main._hear(job)
    assert job.source == "whisper" and job.selected_file is None and not job.trial


def test_where_whisper_cannot_run_the_file_is_used_unchecked(film):
    job, _, _ = film
    job.transcriber = Ear([], 0, error="no GPU")
    main._pick(job, True)
    assert job.source == "opensubtitles" and job.selected_file == 1 and not job.sync["verified"]


def test_a_file_chosen_by_hand_stays_and_is_moved(film):
    job, said, files = film
    main.load_subs(job, 2)
    job.hand_picked = True
    job.transcriber = Ear(heard(said, 0, 200), 200)
    main._hear(job)
    assert job.selected_file == 2 and job.os_cues[5]["s"] == pytest.approx(said[5]["s"], abs=0.5)
    main.load_subs(job, 1)
    before = job.os_cues
    main._hear(job)
    assert job.selected_file == 1 and job.os_cues is before


def test_listening_stops_once_the_file_is_sure(film):
    job, said, files = film
    job.info["duration"] = files[2][-1]["e"] + 30
    job.candidates = job.candidates[1:]
    job.transcriber = Ear(heard(said, 0, 120), 120)
    main._pick(job, True)
    assert job.sync["verified"] and main._unsure(job)  # right, but a cut later on would show only by listening
    job.transcriber = Ear(heard(said, 0, 260), 260)
    main._hear(job)
    assert not main._unsure(job)


def test_svt_lines_are_compared_by_their_words_too(film, monkeypatch):
    job, said, files = film
    job.sv_cues = said
    monkeypatch.setattr(main.translate, "available", lambda: True)
    monkeypatch.setattr(main, "hymt_english", lambda j, c: said)
    files[1] = [{**c, "t": o["t"]} for c, o in zip(said, script(2))]  # timed just like it, about something else
    assert main.load_subs(job, 1) == 0
    assert main.load_subs(job, 2) > 0.9


# ---------------------------------------------------------------- episodes without a number

def series(monkeypatch, eps, runtimes):
    monkeypatch.setitem(V.series, "ser-0123abcd-9", {"src": "0123abcd", "s": "9", "n": "Klovn", "t": "367", "y": "2005", "i": "", "p": "", "g": "", "r": 0, "c": "x"})
    V._info.pop("ser-0123abcd-9", None)
    monkeypatch.setattr(V, "_src", lambda s: {})
    monkeypatch.setattr(V, "_api", lambda *a, **k: {"info": {}, "episodes": eps})
    monkeypatch.setattr(V, "_details", lambda *a: {"seasons": [{"season_number": n, "episode_count": len(r)} for n, r in runtimes.items()]})
    monkeypatch.setattr(V, "_sv", lambda path, **k: {"episodes": [{"episode_number": i + 1, "runtime": m, "name": f"T{path.split('/')[-1]}-{i + 1}"}
                                                                   for i, m in enumerate(runtimes.get(int(path.split("/")[-1]), []))]})
    monkeypatch.setattr(V, "find_poster", lambda *a: "")
    monkeypatch.setattr(V, "_more", lambda *a: [])
    try:
        return V.series_info("ser-0123abcd-9")
    finally:
        V._info.pop("ser-0123abcd-9", None)


def ep(i, n, title, secs, season="1"):
    return {"id": i, "episode_num": n, "title": title, "season": season, "info": {"duration_secs": secs}}


LOOSE = [ep(90, 0, "Klovn - S1 - Klovn S1EP00 (2)", 2121), ep(91, 0, "Klovn - S1 - Klovn S1EP00 (3)", 1872),
         ep(92, 0, "Klovn - S1 - Klovn S1EP00 (4)", 1817), ep(97, 0, "Klovn - S1 - Klovn S1EP00", 2296)]
FIRST = [ep(i, i, f"Klovn - S01E0{i} - Real {i}", 1500 + i) for i in (1, 2, 3, 4)]


def test_unnumbered_episodes_go_to_the_season_their_length_says(monkeypatch):
    d = series(monkeypatch, {"1": LOOSE + FIRST, "10": [ep(1001, 1, "Klovn - S10E01 - Episode 1", 2296, "10"), ep(1002, 2, "Klovn - S10E02", 2121, "10")]},
               {1: [25] * 4, 2: [25] * 4, 10: [38, 35, 31, 30]})
    assert [(s["n"], [e["video"].split("-")[2] for e in s["episodes"]]) for s in d["seasons"]] == [
        (1, ["e1", "e2", "e3", "e4"]), (10, ["e1001", "e1002", "e91", "e92"])]
    assert d["seasons"][1]["episodes"][2]["title"] == "T10-3"
    assert {e["video"].split("-")[2]: e["as"].split("-")[2] for e in d["also"]} == {"e97": "e1001", "e90": "e1002"}


def test_unnumbered_episodes_nothing_fits_are_kept_apart(monkeypatch):
    d = series(monkeypatch, {"1": LOOSE + FIRST}, {1: [25] * 4, 2: [25] * 4})
    assert [s["name"] for s in d["seasons"]] == ["Säsong 1", "Övriga avsnitt"]
    assert len(d["seasons"][0]["episodes"]) == 4 and "T1" not in d["seasons"][1]["episodes"][0]["title"]


def test_a_list_that_never_numbers_is_counted_as_before(monkeypatch):
    d = series(monkeypatch, {"1": [ep(5, 0, "Pilot", 1500), ep(6, 0, "Second", 1500)]}, {1: [25, 25]})
    assert [(e["en"], e["title"]) for e in d["seasons"][0]["episodes"]] == [(1, "T1-1"), (2, "T1-2")]


def test_an_episode_nobody_can_name_is_not_searched(film, monkeypatch):
    job, _, _ = film
    job.info["season"] = job.info["episode"] = None
    monkeypatch.setattr(main, "PROVIDERS", [])
    assert not main.find_subs(job, auto_pick=True) and job.candidates == []


def test_checking_does_not_chase_the_player(tmp_path, monkeypatch):
    from app import whisper_live
    tr = whisper_live.LiveTranscriber("a", tmp_path / "w.json", 2000)
    asked = []
    monkeypatch.setattr(whisper_live.LiveTranscriber, "running", property(lambda self: True))
    monkeypatch.setattr(tr, "ensure", asked.append)
    tr.head = 100.0
    tr.go_on(400)
    assert asked == [] and tr.last_pos == 400
    tr.go_on(1900)
    assert asked == [1900]


def test_a_file_is_placed_by_its_words_where_the_timing_was_wrong():
    import random
    from app import subtitles
    rnd = random.Random(4)
    words = ["w%s" % "".join(rnd.choice("bcdfgklmnprst") + rnd.choice("aeiou") for _ in range(3)) for _ in range(900)]
    said = [{"s": 20.0 + i * 5, "e": 23.0 + i * 5, "t": " ".join(rnd.sample(words, 5))} for i in range(400)]
    file = [{**c, "s": c["s"] + 7, "e": c["e"] + 7} for c in said]          # (the file runs 7 s late)
    wrong = [{**c, "s": c["s"] + 3 - i / 80, "e": c["e"] + 3 - i / 80} for i, c in enumerate(said)]
    assert subtitles.gap(said, wrong)[0] > 0.6
    moved = subtitles.by_words(said, file, wrong)
    assert subtitles.gap(said, moved)[0] < 0.2
    right = [{**c, "s": c["s"] + 0.2} for c in said]
    assert subtitles.by_words(said, file, right) is right                   # (well placed already: left alone)
