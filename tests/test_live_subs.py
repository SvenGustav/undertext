import pytest
"""Real subtitles on live channels: programme changes, failed lookups, and who sees what."""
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
    monkeypatch.setattr(L.browse, "channels", lambda: list(showing))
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
    monkeypatch.setattr(L.browse, "channels", lambda: [channel("p1")])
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
    monkeypatch.setattr(L.browse, "channels", lambda: [channel("p1")])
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
