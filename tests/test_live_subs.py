import pytest
"""Real subtitles on live channels: programme changes, failed lookups, and who sees what."""
import random
import time

from app import live_subs as L


class FakeJob:
    def __init__(self, n=1):
        self.id, self.status, self.source, self.message = f"j{n}", "ready", "opensubtitles", ""
        self.os_cues = [{"s": 10.0 * i, "e": 10.0 * i + 2, "t": f"line {i}"} for i in range(100)]
        self.os_version, self.info = 1, {"duration": 1000}
        self.selected_file, self.view_pos, self.view_at = 1, None, 0.0


def channel(pid, now="Film"):
    return {"id": "ch-svt1", "programme_id": pid, "now": now, "sub": "", "progress": 10, "at": time.time(),
            "svt_id": "v" + pid, "svt_type": "Single"}


def step(live):
    live.last_try = 0
    live.busy = False
    live._step(lambda: {"covered": [], "cues": []})


def test_programme_change_and_failed_lookup(monkeypatch):
    showing = [channel("p1")]
    monkeypatch.setattr(L.browse, "channels", lambda fresh=False: list(showing))
    made = []
    live = L.LiveSubs("ch-svt1", lambda vid, hints: made.append(vid) or FakeJob(len(made)))
    step(live)
    assert made == ["vp1"] and live.job.id == "j1"
    start = time.time() - 50
    live.placed = {"offset": start, "scale": 1.0, "end": start + 992, "votes": 9, "ratio": 5, "lines": 9, "v": L._timing(live.job)}
    assert live.output()["cues"][0]["s"] == start
    assert live.output(pos=start - 120) is None      # a viewer still in the previous programme
    assert live.output(pos=start + 2000) is None     # past its end

    # The next programme starts, and SVT can't be reached for a moment: the old subtitles go at once,
    # and the lookup is tried again on the next step.
    showing[:] = [channel("p2", "Nyheter")]

    def down(ch):
        raise OSError("SVT unreachable")
    monkeypatch.setattr(L, "programme_video", down)
    step(live)
    assert live.output() is None and live.job is None
    monkeypatch.setattr(L, "programme_video", lambda ch: ("v" + ch["programme_id"], {"title": ch["now"]}))
    step(live)
    assert made == ["vp1", "vp2"] and live.prog["now"] == "Nyheter"


def test_errored_programme_job_is_retried(monkeypatch):
    monkeypatch.setattr(L.browse, "channels", lambda fresh=False: [channel("p1")])
    jobs = []

    def make(vid, hints):
        j = FakeJob(len(jobs) + 1)
        j.status = "error" if not jobs else "ready"
        jobs.append(j)
        return j
    live = L.LiveSubs("ch-svt1", make)
    step(live)
    step(live)  # too soon to retry
    assert len(jobs) == 1 and "failed" in live.note
    live.retry_at = 0
    step(live)
    assert len(jobs) == 2 and live.job.status == "ready"


def test_new_pick_for_the_programme_is_placed_again(monkeypatch):
    monkeypatch.setattr(L.browse, "channels", lambda fresh=False: [channel("p1")])
    live = L.LiveSubs("ch-svt1", lambda vid, hints: FakeJob())
    step(live)
    now = time.time()
    live.placed = {"offset": now - 50, "scale": 1.0, "end": now + 900, "votes": 9, "ratio": 5, "lines": 9,
                   "v": L._timing(live.job)}
    assert live.output() and live.job.view_pos == pytest.approx(50, abs=1)  # Hy-MT3 starts here
    # Hy-MT3 rewording opus-mt's lines moves nothing: the placement stays, the new wording goes out.
    live.job.os_cues = [dict(c, t=c["t"].upper()) for c in live.job.os_cues]
    live.job.os_version = 2
    got = live.output()
    assert got and got["cues"][0]["t"] == "LINE 0" and got["version"].startswith("r2")
    live.job.selected_file, live.job.os_version = 2, 3  # someone picked other subtitles for it on SVT Play
    assert live.output() is None
    step(live)
    assert live.placed is None


def test_zapping_looks_nothing_up(monkeypatch):
    started = []
    monkeypatch.setattr(L.threading, "Thread", lambda **k: type("T", (), {"start": lambda self: started.append(1)})())
    live = L.LiveSubs("ch-svt1", lambda vid, hints: FakeJob())
    live.poke(lambda: {})
    assert not started
    live.watch_from -= L.DWELL
    live.poke(lambda: {})
    assert started == [1]


# ---------------------------------------------------------------- programmes the guide names, and advert breaks

def test_guide_names_episodes_and_films(monkeypatch):
    assert L.season_episode("Kausi 19, osa 4. Dokumentaarisessa") == (19, 4)
    assert L.season_episode("Kausi 8, 4/12. Piha") == (8, 4)
    assert L.season_episode("Säsong 2 — Avsnitt 2: Angkor Wat") == (2, 2)
    assert L.season_episode("", "1.3.0/1") == (2, 4)
    assert L.season_episode("S03E07") == (3, 7)
    assert L.season_episode("Episode 251/377 Helstu") == (None, None)
    assert L.season_episode("Season 3, 45 min") == (None, None)
    monkeypatch.setattr(L.iptv_vod_names(), "by_name", {("m", "borg"): "397538"})
    now = time.time()
    film = {"now": "Borg (2017)", "sub": "", "description": "Svensk film om tennis.", "start": now, "end": now + 6600, "more": {}}
    gid, hints = L.guide_programme(film)
    assert gid.startswith("guide-") and hints["tmdb"] == "397538" and hints["year"] == 2017 and not hints["is_series"]
    ep = {"now": "Kotoisa", "sub": "", "description": "Kausi 8, 4/12. Piha", "start": now, "end": now + 1800, "more": {}}
    assert L.guide_programme(ep)[1]["season"] == 8
    news = {"now": "Rapport", "sub": "", "description": "Nyheter.", "start": now, "end": now + 900, "more": {}}
    assert L.guide_programme(news) is None
    short = dict(film, now="Kortfilm", end=now + 900)  # says "film", but a quarter of an hour
    assert L.guide_programme(short) is None


def _words_job():
    j = FakeJob()
    names = ["Anderson", "Bellamy", "Caradoc", "Delphine", "Eustace", "Fenwick", "Gwendolyn", "Hargreave", "Isadora", "Jasper"]
    rnd = random.Random(7)  # (names in no repeating order: a film's dialogue isn't periodic)
    j.os_cues = [{"s": 10.0 * i, "e": 10.0 * i + 2, "t": f"{rnd.choice(names)} {rnd.choice(names)} said zx{i}q"} for i in range(200)]
    return j


def test_advert_break_moves_the_rest_later(monkeypatch):
    t0 = time.time() - 600
    live = L.LiveSubs("iptv-abc1234567", lambda vid, hints: None)
    job = live.job = _words_job()
    live.prog = {"now": "Film"}
    live.placed = {"offset": t0, "scale": 1.0, "end": t0 + 2000, "votes": 9, "ratio": 5, "lines": 9, "v": L._timing(job)}
    now = time.time()
    # Whisper heard the film's lines 120 s later than placed: an advert break of two minutes
    heard = [{"s": t0 + c["s"] + 120, "e": t0 + c["e"] + 120, "t": c["t"]} for c in job.os_cues if now - 110 <= t0 + c["s"] + 120 <= now]
    live._recheck(job, {"cues": heard})
    assert not live.lost_since and live.placed["offset"] == pytest.approx(t0 + 120, abs=2) and len(live.parts) == 1
    out = live.output(pos=now - 5)
    assert out and any(abs(c["s"] - (t0 + 300)) < 1 for c in out["cues"])         # before the break: as placed first
    assert any(abs(c["s"] - (t0 + 520 + 120)) < 1 for c in out["cues"])            # after it: two minutes later
    # adverts now: what is heard fits nothing, and Whisper's own lines show meanwhile
    ads = [{"s": now - 80 + 8 * i, "e": now - 77 + 8 * i, "t": f"buy sparkling detergent offer{i}"} for i in range(10)]
    live._recheck(job, {"cues": ads})
    assert live.lost_since and live.output(pos=now) is None
