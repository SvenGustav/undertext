"""Swedish subtitles from the sites, for films and episodes SVT has no lines for."""
import json
import threading
import time

import pytest

from app import config, main, subtitles
from tests.test_by_ear import heard, move, script


class Site:
    name, label, enabled = "opensubtitles", "OpenSubtitles", True

    def __init__(self, files):
        self.files, self.downloads, self.asked = files, 0, []

    def search(self, q, season, episode, year, is_series, imdb="", lang="en"):
        self.asked.append(lang)
        return [{"file_id": k, "title": "Klovn", "release": "", "by_id": True} for k in self.files]

    def download(self, file_id):
        self.downloads += 1
        return subtitles.to_vtt(self.files[file_id])


def swedish(cues):
    return [{**c, "t": "sv " + c["t"]} for c in cues]


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(main.translators, "available", lambda: True)
    monkeypatch.setattr(main.translators, "run", lambda engine, cues, context=None: [{**c, "t": c["t"][3:]} for c in cues])
    monkeypatch.setattr(main.subtitles, "looks_swedish", lambda cues: cues[0]["t"].startswith("sv "))
    monkeypatch.setattr(main.catalog, "ids_for", lambda *a, **k: {"imdb": "tt0434695", "titles": []})
    j = main.Job("", svt_id="vod-1-e2-s3")
    j.info = {"svt_id": "vod-1-e2-s3", "title": "Klovn", "is_series": True, "season": 1, "episode": 2, "year": 2005, "duration": 2100}
    j.status, j.view_at = "ready", time.time()
    return j


def use(monkeypatch, site):
    monkeypatch.setattr(main, "PROVIDERS", (site,))
    monkeypatch.setattr(main, "DOWNLOADED", {site.name})
    monkeypatch.setattr(main, "provider_of", lambda f: site)


def look(job):
    st = job.swedish = {"state": "searching", "cues": [], "source": None, "version": 0, "final": False, "running": True}
    main._find_swedish(job, st)
    return st


def test_a_swedish_file_is_placed_by_the_english_that_was_heard_to_fit(job, monkeypatch):
    said = script(1)
    site = Site({7: swedish(move(script(2), 3)), 8: swedish(move(said, 12))})  # another episode's first, then the right one
    use(monkeypatch, site)
    job.source, job.os_cues, job.sync, job.selected_file, job.settled = "opensubtitles", said, {"verified": True}, 5, 5
    st = look(job)
    assert st["state"] == "ready" and st["final"] and not st["running"] and st["source"] == "opensubtitles" and site.asked == ["sv"]
    assert st["cues"][10]["t"].startswith("sv ") and st["cues"][10]["s"] == pytest.approx(said[10]["s"], abs=0.5)
    # kept: the next time nothing is searched or downloaded
    again = main.Job("", svt_id="vod-1-e2-s3")
    again.info, again.status, again.view_at = job.info, "ready", time.time()
    before = (site.downloads, len(site.asked))
    kept = look(again)
    assert kept["state"] == "ready" and len(kept["cues"]) == len(st["cues"])
    assert (site.downloads, len(site.asked)) == before


def test_whisper_alone_is_enough_to_compare_with(job, monkeypatch):
    said = script(3)
    use(monkeypatch, Site({1: swedish(move(said, -6))}))

    class Heard:
        upto = 400

        def snapshot(self):
            self.upto += 800  # more is heard between two looks
            return {"cues": heard(said, 0, self.upto), "covered": [(0, self.upto)], "complete": self.upto > 2400, "version": self.upto}
    monkeypatch.setattr(main, "SV_AGAIN", 0.0)
    job.source, job.transcriber = "whisper", Heard()
    st = look(job)
    assert st["state"] == "ready" and st["final"]  # placed again as more was heard, until all of it was
    assert max(abs(a["s"] - b["s"]) for a, b in zip(st["cues"], said)) < 1.5


def test_another_programmes_swedish_is_never_shown(job, monkeypatch):
    site = Site({1: swedish(script(9)), 2: move(script(1), 5)})  # another programme's; and one that isn't Swedish
    use(monkeypatch, site)
    job.source, job.os_cues, job.sync = "opensubtitles", script(1), {"verified": True}
    assert look(job)["state"] == "nothing"
    assert main.swedish_for(job)["state"] == "nothing" and "cues" not in main.swedish_for(job)


def test_it_waits_for_english_and_gives_up_undecided(job, monkeypatch):
    use(monkeypatch, Site({1: swedish(script(1))}))
    monkeypatch.setattr(main, "SV_WAIT", 0.0)
    look(job)  # no English yet
    assert job.swedish is None and not main._sv_file(job).exists()  # asked again another time


def test_svts_own_swedish_is_left_to_the_player(job):
    job.sv_cues = script(1)[:30]
    assert main.swedish_for(job)["state"] == "svt"
    job.sv_cues, job.svt_id = [], "yt-dQw4w9WgXcQ"  # and only an IPTV film or episode is searched for
    assert main.swedish_for(job)["state"] == "nothing" and job.swedish is None


def test_the_sites_are_asked_for_swedish_under_their_own_names(monkeypatch):
    from app import opensubs, subdl
    seen = {}

    class R:
        status_code = 200
        def json(self):
            return {"data": []}
    monkeypatch.setattr(config, "OPENSUBTITLES_API_KEY", "k")
    monkeypatch.setattr(opensubs.httpx.Client, "get", lambda self, url, params=None, headers=None: seen.update(params) or R())
    opensubs.OpenSubtitles().search("Klovn", 1, 2, None, True, imdb="tt0434695", lang="sv")
    assert seen["languages"] == "sv"
    monkeypatch.setattr(config, "SUBDL_API_KEY", "k")
    s = subdl.SubDL()
    monkeypatch.setattr(s, "_get", lambda path, params: seen.update(params) or {})
    s.search("Klovn", 1, 2, None, True, lang="sv")
    assert seen["languages"] == "SV"


def test_a_site_that_did_not_answer_is_not_no_swedish(job, monkeypatch):
    """"None found" while a site was down isn't written down for twelve hours: it is looked for again in a while."""
    class Down(Site):
        def search(self, *a, **k):
            raise main.OpenSubsError("the site doesn't answer")
    use(monkeypatch, Down({}))
    st = look(job)
    assert st["state"] == "nothing" and not main._sv_file(job).exists()
    assert time.time() < st["again"] <= time.time() + main.SV_LATER
    site = Site({8: swedish(move(script(1), 12))})  # later the site is back
    use(monkeypatch, site)
    job.source, job.os_cues, job.sync, job.swedish = "opensubtitles", script(1), {"verified": True}, st
    st["again"] = time.time() - 1
    monkeypatch.setattr(main.iptv_vod, "is_vod", lambda vid: True)
    assert main.swedish_for(job)["state"] == "searching"
    for _ in range(100):
        if not st["running"]:
            break
        time.sleep(0.05)
    assert st["state"] == "ready" and site.downloads == 1


def test_files_that_could_not_be_fetched_are_not_no_swedish(job, monkeypatch):
    class Spent(Site):
        def download(self, file_id):
            if file_id != 1:
                raise main.OpenSubsError("no downloads left today")
            return super().download(file_id)
    use(monkeypatch, Spent({1: swedish(script(9)), 2: swedish(move(script(1), 5)), 3: swedish(script(8))}))
    monkeypatch.setattr(main, "SV_TRIES", 3)
    job.source, job.os_cues, job.sync = "opensubtitles", script(1), {"verified": True}
    st = look(job)  # one file read (another programme's), two never seen
    assert st["state"] == "nothing" and st["again"] <= time.time() + main.SV_LATER and not main._sv_file(job).exists()


def test_a_file_without_the_episode_is_fetched_once(job, monkeypatch):
    class Pack(Site):
        def download(self, file_id):
            self.downloads += 1
            raise main.BadSubtitleFile("no subtitles for this episode inside")
    site = Pack({4: []})
    use(monkeypatch, site)
    job.source, job.os_cues, job.sync = "opensubtitles", script(1), {"verified": True}
    assert look(job)["state"] == "nothing" and main._sv_file(job).exists()  # (every file was looked at: there is none)
    assert main._sv_english(job, 4) == [] and site.downloads == 1


def _film(n=600, every=9.0):
    """A subtitle file: a line every nine seconds, each with words of its own."""
    return [{"s": 15 + i * every, "e": 15 + i * every + 3, "t": f"lillebror{i} karlsson{i} flies over rooftop{i}"} for i in range(n)]


def test_a_file_for_the_24_frame_version_is_placed_by_the_lengths_when_little_is_heard():
    """The file ends four minutes after the film does, and just before its end when played 4 % faster: it was made
    for the slower version. With only one stretch heard, its lines further on were a second late for every 25 s."""
    from app import subtitles
    slow = 23.976 / 25.0
    cues = _film()
    length = cues[-1]["e"] * slow + 8                       # how long the film is here
    heard = [{"s": c["s"] * slow - 12, "e": c["e"] * slow - 12, "t": c["t"]} for c in cues[18:30]]  # 1.5 min of it
    moved = subtitles.follow(heard, cues, length=length)
    assert moved is not None
    for i in (20, 100, 400, 599):                           # where it was heard, and far beyond
        assert abs(moved[i]["s"] - (cues[i]["s"] * slow - 12)) < 1.5, i
    plain = subtitles.follow(heard, cues)                   # (without the lengths: more and more late further on)
    assert abs(plain[400]["s"] - (cues[400]["s"] * slow - 12)) > 60
    # a file as long as the film is left at its own speed, whatever is heard of it
    same = [{"s": c["s"] - 3, "e": c["e"] - 3, "t": c["t"]} for c in cues[18:30]]
    kept = subtitles.follow(same, cues, length=cues[-1]["e"] + 60)
    assert abs(kept[400]["s"] - (cues[400]["s"] - 3)) < 0.5


def test_what_whisper_hears_is_kept_while_it_listens(tmp_path, monkeypatch):
    """It was written only when the listening ended: a restart in the middle of a film lost it all."""
    import numpy as np
    from app import whisper_live as W
    monkeypatch.setattr(W, "translate", lambda chunk, offset, language: [{"s": offset, "e": offset + 2, "t": "Hello there"}])
    monkeypatch.setattr(W, "SAVE_EVERY", 0)
    f = tmp_path / "whisper.json"
    tr = W.LiveTranscriber("http://x/audio.m3u8", f, 600)
    tr._transcribe(np.zeros(W.SR * 5, dtype=np.float32), 100.0, threading.Event())
    assert json.loads(f.read_text(encoding="utf-8"))["covered"] == [[100.0, 105.0]]
    again = W.LiveTranscriber("http://x/audio.m3u8", f, 600)   # the server started anew
    assert again.cues == tr.cues and again.covered == [[100.0, 105.0]] and not list(tmp_path.glob("*.tmp"))
    for damaged in ("", "{", '{"cues": []}'):                  # a file cut short: heard again, not a job that fails
        f.write_text(damaged, encoding="utf-8")
        assert W.LiveTranscriber("http://x/audio.m3u8", f, 600).cues == []


def test_a_live_channel_is_read_once_and_what_whisper_was_unsure_of_is_left_out(monkeypatch):
    """Song in a live programme: Whisper read 7 s of it again and again for 19.5 s, the lines ran out and the TV
    stopped the picture. Live, a stretch is read once; a film still gets every reading it needs."""
    from types import SimpleNamespace as NS
    from app import whisper_live as W, live_channel
    asked = []

    class Model:
        def transcribe(self, chunk, **kw):
            asked.append(kw)
            return iter([NS(text=" Good evening", start=0.0, end=2.0, compression_ratio=1.2, avg_logprob=-0.3),
                         NS(text=" la la la la la la la la", start=2.0, end=5.0, compression_ratio=3.1, avg_logprob=-0.4),
                         NS(text=" a guess", start=5.0, end=6.0, compression_ratio=1.0, avg_logprob=-1.6)]), None
    monkeypatch.setattr(W, "get_model", lambda: Model())
    chunk = W.np.zeros(W.SR * 7, dtype=W.np.float32)
    live = W.translate(chunk, 100.0, "sv", quick=True)
    assert asked[-1]["temperature"] == 0.0 and [c["t"] for c in live] == ["Good evening"]
    film = W.translate(chunk, 100.0, "sv")
    assert "temperature" not in asked[-1] and len(film) == 3
    # and a channel asks for it that way
    import inspect
    assert "quick=True" in inspect.getsource(live_channel)
