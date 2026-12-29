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


def test_svts_own_swedish_comes_first_and_only_a_film_is_searched_for(job, monkeypatch):
    monkeypatch.setattr(main.in_swedish, "available", lambda: False)
    job.sv_cues = script(1)[:30]
    got = main.swedish_for(job)
    assert got["state"] == "ready" and got["source"] == "svt" and got["final"] and len(got["cues"]) == 30
    job.sv_cues, job.svt_id = [], "yt-dQw4w9WgXcQ"  # and only an IPTV film or episode is searched for
    got = main.swedish_for(job)
    assert got["state"] == "nothing" and got["final"] and not got["has"] and job.swedish is None


def test_swedish_is_shown_at_once_beside_english_that_is_still_being_checked(job, monkeypatch):
    """A film that began with music, on a weak computer: choosing "Svenska" did nothing for minutes, until Whisper had
    heard enough to know that the English was right. The Swedish is as right as the English on the screen."""
    said = script(1)
    site = Site({8: swedish(move(said, 12))})
    use(monkeypatch, site)
    monkeypatch.setattr(main.translators, "run", lambda *a: pytest.fail("nothing has to be translated for this"))
    job.source, job.os_cues, job.sync, job.selected_file = "opensubtitles", said, {"verified": False}, 5
    shown = []

    def nap(s):  # it is shown; then the English turns out to be right, and so does the Swedish
        shown.append((dict(job.swedish), main._sv_file(job).exists()))
        job.sync, job.settled = {"verified": True}, 5
    monkeypatch.setattr(main.time, "sleep", nap)
    st = look(job)
    first, kept = shown[0]
    assert first["state"] == "ready" and not first["final"] and not kept
    assert max(abs(a["s"] - b["s"]) for a, b in zip(first["cues"], said)) < 0.5
    assert st["final"] and main._sv_file(job).exists() and site.downloads == 1


def test_swedish_that_went_with_the_wrong_english_is_taken_back(job, monkeypatch):
    other, right = script(4), script(1)
    use(monkeypatch, Site({8: swedish(move(other, 2))}))
    job.source, job.os_cues, job.sync, job.selected_file = "opensubtitles", other, {}, 5
    seen = []

    def nap(s):
        seen.append(job.swedish["state"])
        job.os_cues, job.os_version, job.selected_file, job.settled, job.sync = right, job.os_version + 1, 6, 6, {"verified": True}
    monkeypatch.setattr(main.time, "sleep", nap)
    st = look(job)
    assert seen[0] == "ready" and st["state"] == "nothing" and st["cues"] == [] and st["version"] >= 2


def test_files_of_different_programmes_are_never_taken_for_the_same_by_their_times():
    for a in range(1, 6):
        said = script(a)
        moved = subtitles.apply_alignment(said, 25 / 23.976, 7.0)
        at = subtitles.same_times(said, moved)  # (the faster version of the same)
        assert at and at["scale"] == pytest.approx(23.976 / 25) and abs(at["offset"] + 7 * 23.976 / 25) < 0.3
        assert all(subtitles.same_times(said, script(b)) is None for b in range(6, 12))
    assert subtitles.same_times(script(1)[:40], script(1)) is None  # (too little to tell)


@pytest.fixture
def model(monkeypatch):
    """A stand-in for opus-mt-en-sv."""
    asked = []

    def sentences(texts, to="en"):
        assert to == "sv"
        asked.append(list(texts))
        return ["sv " + t for t in texts]
    monkeypatch.setattr(main.in_swedish, "available", lambda: True)
    monkeypatch.setattr(main.in_swedish.translators, "_sentences", sentences)
    return asked


def wait_for(f, s=5.0):
    end = time.time() + s
    while time.time() < end:
        got = f()
        if got:
            return got
        time.sleep(0.01)
    pytest.fail("it never came")


def lines_of(n):
    return [{"s": 10.0 * i, "e": 10.0 * i + 3, "t": f"This is line number {i}."} for i in range(n)]


def test_swedish_is_made_from_the_english_when_there_is_none(job, model, monkeypatch):
    """Where the viewer is comes first, and it is kept: nothing is translated twice."""
    use(monkeypatch, Site({}))
    job.svt_id = "yt-dQw4w9WgXcQ"
    job.source, job.os_cues, job.sv_at = "opensubtitles", lines_of(90), time.time()
    got = wait_for(lambda: (lambda d: d if d["has"] and d["final"] is False and d.get("cues") else None)(main.swedish_for(job, pos=600.0))
                   or (lambda d: d if d["has"] else None)(main.swedish_for(job)))
    assert got["made"] == "translated" and model[0][0] == "This is line number 60."
    whole = wait_for(lambda: (lambda d: d if len(d.get("cues") or []) == 90 else None)(main.swedish_for(job, pos=600.0)))
    assert whole["cues"][3] == {"s": 30.0, "e": 33.0, "t": "sv This is line number 3."}
    assert "cues" not in main.swedish_for(job, have=whole["version"])  # (sent once)
    wait_for(lambda: not job.made._busy)
    n = len(model)
    job.made = None  # another day
    again = wait_for(lambda: main.swedish_for(job))
    assert len(again["cues"]) == 90 and len(model) == n


def test_swedish_speech_is_written_down_and_not_translated_twice(job, model, monkeypatch):
    asked = []

    class Ear:
        def __init__(self, url, file, duration, language, to):
            assert (language, to) == ("sv", "sv")
            self.running, self.last_seen, self.foreign, self.cues = False, 0.0, False, []

        def ensure(self, pos):
            asked.append(pos)

        def snapshot(self):
            return {"cues": self.cues, "version": len(self.cues), "complete": False, "error": None}
    monkeypatch.setattr(main.whisper_live, "LiveTranscriber", Ear)
    job.svt_id = "Kabc123"  # a programme on SVT Play that has no text
    job.info.update(audio_url="http://x/a.m3u8", language="sv")
    job.source, job.os_cues, job.sv_at = "opensubtitles", lines_of(40), time.time()
    got = main.swedish_for(job, pos=50.0)
    assert not got["has"] and got["own"] and not got["final"] and asked == [50.0]
    job.sv_ear.cues = [{"s": 51.0, "e": 53.0, "t": "Hej på dig"}]
    got = main.swedish_for(job, pos=52.0)
    assert got["has"] and got["made"] == "heard" and got["cues"][0]["t"] == "Hej på dig" and not model
    job.sv_ear.foreign = True  # it was Danish after all: made from the English
    assert wait_for(lambda: main.swedish_for(job, pos=52.0).get("cues"))[0]["t"].startswith("sv ")


def test_a_films_own_text_is_used_unless_it_is_only_its_signs(job, monkeypatch):
    monkeypatch.setattr(main.in_swedish, "available", lambda: False)
    use(monkeypatch, Site({}))
    own = {"cues": [{"s": 20.0 * i, "e": 20.0 * i + 2, "t": "Hej"} for i in range(30)], "version": 3, "spans": [[0.0, 600.0]]}
    monkeypatch.setattr(main.iptv_vod, "own_text", lambda vid, pos=None: own)
    monkeypatch.setattr(main.iptv_vod, "is_vod", lambda vid: True)
    job.source, job.os_cues = "opensubtitles", lines_of(60)
    got = main.swedish_for(job, pos=30.0)
    assert got["source"] == "film" and got["own"] and len(got["cues"]) == 30 and job.swedish is None  # (no site is asked)
    own["cues"] = own["cues"][:5]
    assert main.swedish_for(job, pos=30.0).get("source") != "film"


def test_text_goes_before_sound_when_both_wait():
    """Whisper asked for its next piece at once and kept nearly every turn: an episode's English took five minutes."""
    from app.whisper_live import _Turns
    turns, order, holding = _Turns(), [], threading.Event()

    def sound(name):
        with turns:
            order.append(name)
            holding.set()
            time.sleep(0.15)

    def text():
        with turns.text():
            order.append("text")
    threads = [threading.Thread(target=sound, args=("sound 1",))]
    threads[0].start()
    holding.wait(2)
    for t in (threading.Thread(target=sound, args=("sound 2",)), threading.Thread(target=text)):
        t.start()
        threads.append(t)
        time.sleep(0.03)
    for t in threads:
        t.join(3)
    assert order == ["sound 1", "text", "sound 2"]


def test_a_programme_opened_ends_the_listening_to_the_one_before(job, monkeypatch):
    """Also when the new one has its lines already: Whisper went on hearing the film left for five minutes."""
    class Tr:
        running, last_seen, viewer = True, time.time(), "tv"
        stopped = threading.Event()

        def stop(self):
            self.stopped.set()
    left = main.Job("", svt_id="vod-1-m9")
    left.transcriber = Tr()
    job.source, job.os_cues = "translated", lines_of(5)
    monkeypatch.setattr(main, "jobs", {left.id: left, job.id: job})
    monkeypatch.setattr(main, "get_job", lambda i: job)
    monkeypatch.setattr(main, "listen_along", lambda j: None)
    monkeypatch.setattr(main.live_channel, "channels", {})
    mark = main.lock.who.set("tv")
    try:
        main.api_cues(job.id, pos=10.0)
        assert Tr.stopped.wait(2)
    finally:
        main.lock.who.reset(mark)


def test_a_live_channel_in_swedish(monkeypatch):
    from app import live_channel, whisper_live
    tasks = []
    monkeypatch.setattr(whisper_live, "translate", lambda chunk, offset, language, quick=False, task="translate": tasks.append((language, task)) or [{"s": offset, "e": offset + 1, "t": "x"}])
    monkeypatch.setattr(live_channel, "channels", {})
    monkeypatch.setattr(live_channel, "translate_ready", lambda to: False)
    ch = live_channel.get_channel("ch-svt1", "sv")
    assert ch is not live_channel.get_channel("ch-svt1") and ch.key == "ch-svt1/sv" and ch.caps is None
    whisper_live.lines(None, 5.0, "sv", "sv")
    assert tasks == [("sv", "transcribe")] and "no_model" not in ch.snapshot()
    other = live_channel.LiveChannel("iptv-0123456789", "en", "sv")
    monkeypatch.setattr(main.in_swedish, "available", lambda: False)
    assert other.snapshot()["no_model"] and whisper_live.lines(None, 5.0, "en", "sv") == []


def test_the_sites_are_asked_for_swedish_under_their_own_names(monkeypatch):
    from app import opensubs, subdl
    seen = {}

    class R:
        status_code, content = 200, b'{"data": []}'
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
