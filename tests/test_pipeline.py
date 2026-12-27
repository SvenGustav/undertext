"""Offline tests: subtitle parsing, auto-sync, and the OpenSubtitles -> Whisper decision.

OpenSubtitles and SVT are faked, so these run without network or API keys:
    .venv\\Scripts\\python -m pytest -q
"""
import random

import pytest

from app import main, subtitles as S

REAL_USE_WHISPER = main.use_whisper


def make_ref(n=400, seed=0):
    rnd = random.Random(seed)
    t, cues = 30.0, []
    for i in range(n):
        t += rnd.uniform(1.0, 9.0)
        d = rnd.uniform(1.2, 4.5)
        cues.append({"s": t, "e": t + d, "t": f"line {i}"})
        t += d
    return cues


def to_srt(cues):
    def ts(x):
        h, r = divmod(int(x * 1000), 3_600_000)
        m, r = divmod(r, 60_000)
        s, ms = divmod(r, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    return "\n".join(f"{i+1}\n{ts(c['s'])} --> {ts(c['e'])}\n<i>{c['t']}</i>\n" for i, c in enumerate(cues))


def test_parse_srt_and_vtt():
    srt = "1\n00:00:01,500 --> 00:00:03,000\n<i>Hello</i> &amp; bye\n\n2\n00:01:02,000 --> 00:01:04,250\nTwo\nlines\n"
    cues = S.parse(srt)
    assert cues == [{"s": 1.5, "e": 3.0, "t": "Hello & bye"}, {"s": 62.0, "e": 64.25, "t": "Two\nlines"}]
    vtt = "WEBVTT\n\nabc\n01:02.000 --> 01:04.000 line:90%\nHej\n"
    assert S.parse(vtt) == [{"s": 62.0, "e": 64.0, "t": "Hej"}]
    assert S.parse(S.to_vtt(cues)) == cues


@pytest.mark.parametrize("scale,offset", [(1.0, 4.2), (25 / 23.976, -17.0), (23.976 / 25, 45.5)])
def test_align_recovers_shift_and_framerate(scale, offset):
    ref = make_ref()
    rnd = random.Random(1)
    cand = [{"s": (c["s"] - offset) / scale, "e": (c["e"] - offset) / scale, "t": c["t"]} for c in ref if rnd.random() > 0.2]
    a = S.align(ref, cand)
    assert a["scale"] == pytest.approx(scale)
    assert a["offset"] == pytest.approx(offset, abs=0.15)
    assert a["score"] > 0.6


def test_refine_fixes_a_cut():
    """A different intro: the first 20 minutes 1.6 s late, the rest right. One shift can't fix
    both; refining section by section does."""
    ref = make_ref(n=700)
    cand = [{"s": c["s"] + (1.6 if c["s"] < 1200 else 0), "e": c["e"] + (1.6 if c["s"] < 1200 else 0), "t": c["t"]} for c in ref]
    out = S.refine(ref, cand)
    early = [o["s"] - r["s"] for o, r in zip(out, ref) if 100 < r["s"] < 1000]
    late = [o["s"] - r["s"] for o, r in zip(out, ref) if r["s"] > 1500]
    assert max(map(abs, early)) < 0.25 and max(map(abs, late)) < 0.25
    assert S.refine(ref, ref) == ref  # already right: unchanged


def test_align_rejects_unrelated():
    assert S.align(make_ref(seed=1), make_ref(seed=2))["score"] < main.GOOD_SYNC


@pytest.fixture
def fake_job(tmp_path, monkeypatch):
    monkeypatch.setattr(main.config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(main, "save_jobs", lambda: None)
    started = []
    monkeypatch.setattr(main, "use_whisper", lambda job, start_at=0.0: (started.append(job), setattr(job, "source", "whisper")))
    ref = make_ref()
    info = {"svt_id": "abc", "title": "Bron", "season": 1, "episode": 2, "year": 2011, "is_series": True,
            "drm": False, "audio_url": "x", "hls_url": "y", "duration": 4000, "sv_subtitle_urls": ["sv"]}
    monkeypatch.setattr(main.svt, "resolve", lambda *a, **k: dict(info))
    monkeypatch.setattr(main.svt, "fetch_text", lambda url: to_srt(ref))
    monkeypatch.setattr(main.catalog, "ids_for", lambda *a: None)  # no TMDB in tests unless a test says so
    monkeypatch.setattr(main.opensubs.__class__, "enabled", property(lambda self: True))
    monkeypatch.setattr(main.subdl.__class__, "enabled", property(lambda self: False))
    monkeypatch.setattr(main.subsource.__class__, "enabled", property(lambda self: False))
    # These tests are about Whisper and the subtitle sites: SVT's track counts as incomplete
    # unless a test says otherwise (see the tests at the end).
    monkeypatch.setattr(main, "svt_track_ok", lambda job: False)
    monkeypatch.setattr(main.hymt, "available", lambda: False)  # no Hy-MT3 pass unless a test says so
    monkeypatch.setattr(main, "_svt_english", lambda job: None)  # (runs the translator; see test_by_ear.py)
    monkeypatch.setattr(main, "_hymt_bg", None)
    job = main.Job("https://www.svtplay.se/video/x/bron/avsnitt-2")
    return job, ref, started, monkeypatch


def test_opensubtitles_preferred_and_synced(fake_job):
    job, ref, started, mp = fake_job
    shifted = [{"s": c["s"] - 8, "e": c["e"] - 8, "t": c["t"]} for c in ref]
    mp.setattr(main.opensubs, "search", lambda *a: [{"file_id": 1, "release": "Bron.Broen.S01E02.720p", "title": "The Bridge", "downloads": 9,
                                                      "machine_translated": False, "trusted": True}])
    mp.setattr(main.opensubs, "download", lambda fid: to_srt(shifted))
    main.process(job)
    assert job.source == "opensubtitles" and job.status == "ready" and not started
    assert job.sync["offset"] == pytest.approx(8, abs=0.15)
    assert job.os_cues[0]["s"] == pytest.approx(ref[0]["s"], abs=0.15)


def test_falls_back_to_whisper_when_subs_dont_match(fake_job):
    job, ref, started, mp = fake_job
    mp.setattr(main.opensubs, "search", lambda *a: [{"file_id": i, "release": "", "title": "Bron", "downloads": 1,
                                                      "machine_translated": False, "trusted": False} for i in (1, 2, 3)])
    downloads = []
    mp.setattr(main.opensubs, "download", lambda fid: downloads.append(fid) or to_srt(make_ref(seed=fid + 10)))
    main.process(job)
    assert started == [job] and job.source == "whisper"
    assert downloads == [1, 2]  # at most two downloads from the daily quota
    assert "don't match" in job.message


def test_falls_back_to_whisper_when_nothing_found(fake_job):
    job, ref, started, mp = fake_job
    mp.setattr(main.opensubs, "search", lambda *a: [])
    main.process(job)
    assert started == [job]
    assert "no English subtitles" in job.message


def test_drm_tries_opensubtitles_but_never_whisper(fake_job):
    job, ref, started, mp = fake_job
    mp.setattr(main, "use_whisper", REAL_USE_WHISPER)
    info = main.svt.resolve("x")
    info["drm"] = True
    mp.setattr(main.svt, "resolve", lambda *a, **k: dict(info))
    searched = []
    mp.setattr(main.opensubs, "search", lambda *a: searched.append(a) or [])
    main.process(job)
    assert searched, "OpenSubtitles should still be searched for copy-protected titles"
    assert job.status == "ready" and job.source is None and job.transcriber is None
    assert "Copy-protected" in job.message


def test_whisper_episode_rechecked_once_a_key_exists(fake_job):
    """An episode Whisper did before a subtitle key was added gets real subtitles next time."""
    job, ref, started, mp = fake_job
    job.source = "whisper"
    mp.setattr(main.opensubs, "search", lambda *a: [{"file_id": 1, "release": "", "title": "Bron", "downloads": 1,
                                                      "machine_translated": False, "trusted": True}])
    mp.setattr(main.opensubs, "download", lambda fid: to_srt(ref))
    main.process(job)
    assert job.source == "opensubtitles" and not started and job.os_tried
    job.source, job.hand_picked = "whisper", True  # chosen by hand afterwards: stays Whisper
    main.process(job)
    assert started == [job]


def test_subdl_used_when_opensubtitles_has_nothing(fake_job):
    job, ref, started, mp = fake_job
    mp.setattr(main.subdl.__class__, "enabled", property(lambda self: True))
    mp.setattr(main.opensubs, "search", lambda *a: [])
    mp.setattr(main.subdl, "search", lambda *a: [{"file_id": "subdl:/subtitle/1-2.zip", "provider": "subdl", "release": "",
                                                   "title": "Bron", "downloads": 0, "machine_translated": False, "trusted": False}])
    mp.setattr(main.subdl, "download", lambda fid: to_srt(ref))
    main.process(job)
    assert job.source == "subdl" and job.status == "ready" and not started
    mp.setitem(main.jobs, job.id, job)
    assert main.api_cues(job.id)["source"] == "subdl"


def test_loose_hits_never_downloaded(fake_job):
    """"Doktor Glas" also finds "Doctor Zhivago": only close titles cost a download."""
    job, ref, started, mp = fake_job
    mp.setattr(main.opensubs, "search", lambda *a: [
        {"file_id": 1, "release": "Bronson.2008.720p", "title": "Bronson", "downloads": 99, "machine_translated": False, "trusted": True},
        {"file_id": 2, "release": "A.Bronx.Tale.1993", "title": "A Bronx Tale", "downloads": 50, "machine_translated": False, "trusted": True},
        {"file_id": 3, "release": "Bron.S01E02.SWEDISH.WEB", "title": "The Bridge", "downloads": 1, "machine_translated": False, "trusted": False}])
    downloads = []
    mp.setattr(main.opensubs, "download", lambda fid: downloads.append(fid) or to_srt(ref))
    main.process(job)
    assert downloads == [3] and job.source == "opensubtitles"


def test_saved_pick_with_wrong_title_is_dropped(fake_job):
    """A file picked before titles were checked ("The Swedish Connection" for "Svenska nyheter")
    is replaced on the next start; a good saved pick, or one chosen by hand, is kept."""
    job, ref, started, mp = fake_job
    wrong = {"file_id": 7, "release": "The.Swedish.Connection.2026", "title": "The Swedish Connection", "downloads": 9,
             "machine_translated": False, "trusted": True}
    right = {"file_id": 8, "release": "Bron.S01E02", "title": "The Bridge", "downloads": 1,
             "machine_translated": False, "trusted": False}
    mp.setattr(main.opensubs, "search", lambda *a: [dict(wrong), dict(right)])
    downloads = []
    mp.setattr(main.opensubs, "download", lambda fid: downloads.append(fid) or to_srt(ref))
    job.source, job.selected_file = "opensubtitles", 7
    main.process(job)
    assert job.selected_file == 8 and downloads == [8]
    main.process(job)  # good pick: kept, no new download (cached)
    assert job.selected_file == 8 and downloads == [8]
    job.selected_file, job.hand_picked = 7, True
    main.process(job)
    assert job.selected_file == 7


def _foreign_job(fake_job, open_share):
    """A job whose SVT "Svenska" track covers `open_share` of the "allt tal" track's speech."""
    job, ref, started, mp = fake_job
    n = int(len(ref) * open_share)
    open_cues = [dict(c, t=f"rad {i}") for i, c in enumerate(ref[:n])]
    info = main.svt.resolve("x")
    info.update(sv_subtitle_urls=["closed", "open"], sv_open_urls=["open"])
    mp.setattr(main.svt, "resolve", lambda *a, **k: dict(info))
    mp.setattr(main.svt, "fetch_text", lambda url: to_srt(open_cues if url == "open" else ref))
    mp.setattr(main.translate, "available", lambda: True)
    mp.setattr(main.translate, "cues", lambda cues: [dict(c, t=c["t"].replace("rad", "line")) for c in cues])
    mp.setattr(main.opensubs, "search", lambda *a: [])
    return job, ref, started, mp


def test_foreign_programme_uses_svts_lines_translated(fake_job):
    job, ref, started, mp = _foreign_job(fake_job, 0.9)
    main.process(job)
    assert job.source == "translated" and not started and job.foreign
    assert job.os_cues[0]["t"] == "line 0" and job.os_cues[0]["s"] == pytest.approx(ref[0]["s"], abs=0.01)


def test_swedish_programme_gets_translated_lines_in_foreign_scenes(fake_job):
    job, ref, started, mp = _foreign_job(fake_job, 0.05)
    main.process(job)
    assert job.source == "whisper" and not job.foreign and len(job.foreign_cues) == int(len(ref) * 0.05)
    a = job.foreign_cues[0]
    whisper = [{"s": a["s"] + 0.2, "e": a["e"], "t": "garbled"}, {"s": ref[-1]["s"], "e": ref[-1]["e"], "t": "fine"}]
    merged = main.with_foreign(job, whisper)
    assert [c["t"] for c in merged if c["t"] in ("garbled", "fine", a["t"])] == [a["t"], "fine"]


def test_bad_file_moves_on_to_the_next_one(fake_job):
    """A season pack without the episode only rules out that file, not the whole site."""
    job, ref, started, mp = fake_job
    mp.setattr(main.opensubs, "search", lambda *a: [
        {"file_id": i, "release": "Bron.S01E02", "title": "The Bridge", "downloads": 1, "machine_translated": False, "trusted": True}
        for i in (1, 2)])

    def download(fid):
        if fid == 1:
            raise main.BadSubtitleFile("no episode inside")
        return to_srt(ref)
    mp.setattr(main.opensubs, "download", download)
    main.process(job)
    assert job.source == "opensubtitles" and job.selected_file == 2 and job.os_tried


def test_site_down_while_searching_is_not_a_failure(fake_job):
    job, ref, started, mp = fake_job
    mp.setattr(main.opensubs, "search", lambda *a: (_ for _ in ()).throw(main.OpenSubsError("OpenSubtitles unreachable")))
    main.process(job)
    assert job.source == "whisper" and started == [job] and not job.os_tried  # asked again next time


def test_failed_hand_pick_is_not_remembered(fake_job):
    job, ref, started, mp = fake_job
    mp.setattr(main.opensubs, "search", lambda *a: [])
    main.process(job)
    mp.setitem(main.jobs, job.id, job)
    mp.setattr(main.opensubs, "download", lambda fid: (_ for _ in ()).throw(main.OpenSubsError("limit")))
    with pytest.raises(main.HTTPException):
        main.api_source(job.id, main.SourceIn(source="opensubtitles", file_id=5))
    assert not job.hand_picked and job.source == "whisper"


def test_whisper_job_becomes_translated_once_it_is_known_to_be_foreign(fake_job):
    """A French programme Whisper handled before the translation model was installed."""
    job, ref, started, mp = _foreign_job(fake_job, 0.9)
    job.source, job.os_tried = "whisper", True
    main.process(job)
    assert job.source == "translated" and not started


def test_jobs_file_is_replaced_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "JOBS_FILE", tmp_path / "jobs.json")
    (tmp_path / "jobs.json").write_text("[" + " " * 5000 + "]", encoding="utf-8")  # longer than what's written next
    monkeypatch.setattr(main, "jobs", {"a": main.Job("https://www.svtplay.se/x", job_id="a")})
    main.save_jobs()
    import json
    assert [d["id"] for d in json.loads((tmp_path / "jobs.json").read_text(encoding="utf-8"))] == ["a"]
    assert not (tmp_path / "jobs.tmp").exists()


def test_searches_by_imdb_id_first(fake_job, monkeypatch):
    """The site knows it as "The Restaurant": the id search finds it, the Swedish title wouldn't."""
    job, ref, started, _ = fake_job
    monkeypatch.setattr(main.catalog, "ids_for", lambda *a: {"kind": "tv", "tmdb": 74731, "imdb": "tt5603140", "titles": ["The Restaurant"]})
    calls = []

    def search(q, season, episode, year, is_series, imdb=""):
        calls.append(imdb or q)
        return [{"file_id": 7, "release": "Var.Tid.Ar.Nu.S01E01", "title": "The Restaurant", "downloads": 1,
                 "machine_translated": False, "trusted": False, "by_id": bool(imdb)}] if imdb else []
    monkeypatch.setattr(main.opensubs, "search", search)
    monkeypatch.setattr(main.opensubs, "download", lambda fid: to_srt(ref))
    main.process(job)
    assert calls[0] == "tt5603140"
    assert job.source == "opensubtitles" and job.selected_file == 7


def test_english_title_counts_as_a_match(fake_job, monkeypatch):
    job, ref, started, _ = fake_job
    monkeypatch.setattr(main.catalog, "ids_for", lambda *a: {"kind": "tv", "tmdb": 1, "imdb": "", "titles": ["Beartown"]})
    monkeypatch.setattr(main.opensubs, "search", lambda q, *a, **k: [{"file_id": 8, "release": "Beartown.S01E02", "title": "Beartown",
                        "downloads": 1, "machine_translated": False, "trusted": False}])
    monkeypatch.setattr(main.opensubs, "download", lambda fid: to_srt(ref))
    main.process(job)
    assert job.source == "opensubtitles" and job.selected_file == 8


def test_swedish_file_labelled_english_is_skipped():
    sv = [{"s": i, "e": i + 1, "t": "Jag vet inte vad du vill, men det är här och nu som vi ska göra det."} for i in range(60)]
    en = [{"s": i, "e": i + 1, "t": "I don't know what you want, but it is here and now that we have to do it."} for i in range(60)]
    assert S.looks_swedish(sv) and not S.looks_swedish(en)


class FakeTranscriber:
    made = []

    def __init__(self, *a):
        self.at, self.stopped = None, False
        FakeTranscriber.made.append(self)

    def ensure(self, pos):
        self.at = pos

    def stop(self):
        self.stopped = True

    running = False


def test_whisper_starts_early_and_stops_when_subs_are_found(fake_job):
    job, ref, started, mp = fake_job
    FakeTranscriber.made = []
    mp.setattr(main.whisper_live, "LiveTranscriber", FakeTranscriber)
    mp.setattr(main.opensubs, "search", lambda *a: [{"file_id": 1, "release": "Bron.S01E02", "title": "The Bridge", "downloads": 9,
                                                      "machine_translated": False, "trusted": True}])
    mp.setattr(main.opensubs, "download", lambda fid: to_srt(ref))
    job.warm_at = 120.0
    main.process(job)
    (t,) = FakeTranscriber.made
    assert t.at == 120.0 and t.stopped and job.source == "opensubtitles"


def test_whisper_started_early_is_kept_when_nothing_is_found(fake_job):
    job, ref, started, mp = fake_job
    FakeTranscriber.made = []
    mp.setattr(main.whisper_live, "LiveTranscriber", FakeTranscriber)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    job.warm_at = 0.0
    main.process(job)
    (t,) = FakeTranscriber.made
    assert t.at == 0.0 and not t.stopped and started == [job] and job.transcriber is t


def test_saved_jobs_dont_start_whisper_early(fake_job):
    job, ref, started, mp = fake_job
    FakeTranscriber.made = []
    mp.setattr(main.whisper_live, "LiveTranscriber", FakeTranscriber)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    main.process(job)  # no warm_at: reprocessed at startup, nobody is watching
    assert FakeTranscriber.made == []



def _full_track(mp, real=True):
    mp.setattr(main, "svt_track_ok", REAL_SVT_TRACK_OK)
    mp.setattr(main.translators, "run", lambda engine, cues, context=None: [
        {"s": c["s"], "e": c["e"], "t": f"[{engine}] {c['t']}"} for c in cues])


REAL_SVT_TRACK_OK = main.svt_track_ok


def test_svt_track_ok_needs_every_line_written_in_advance():
    job = main.Job("x")
    job.info = {"duration": 3000}
    job.sv_cues = [{"s": 30 + i * 10, "e": 33 + i * 10, "t": "Hej"} for i in range(290)]
    assert main.svt_track_ok(job)
    job.sv_cues = job.sv_cues[:100]  # stops a third of the way in: only some scenes
    assert not main.svt_track_ok(job)
    job.sv_cues = [dict(c, k="live") for c in job.sv_cues[:0]] + \
        [{"s": 30 + i * 10, "e": 33 + i * 10, "t": "Hej", "k": "live"} for i in range(290)]
    assert not main.svt_track_ok(job)  # captioned live


def test_svt_translated_beats_whisper(fake_job):
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    main.process(job)
    assert job.source == "translated" and not started and job.translated_by == "opus"
    assert job.os_cues[0]["t"].startswith("[opus]") and len(job.os_cues) == len(ref)


def test_downloaded_english_still_beats_svt_translated(fake_job):
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [{"file_id": 1, "release": "Bron.S01E02", "title": "The Bridge", "downloads": 9,
                                                      "machine_translated": False, "trusted": True}])
    mp.setattr(main.opensubs, "download", lambda fid: to_srt(ref))
    main.process(job)
    assert job.source == "opensubtitles"


def test_failing_translator_falls_back_to_whisper(fake_job):
    job, ref, started, mp = fake_job
    _full_track(mp)

    def boom(*a, **k):
        raise main.TranslateError("no model")
    mp.setattr(main.translators, "run", boom)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    main.process(job)
    assert started == [job]


def _wait_upgrade(job):
    import time
    for _ in range(200):
        if not job.upgrading:
            return
        time.sleep(0.02)
    raise AssertionError("Hy-MT3 pass didn't finish")


def test_hymt_replaces_opus_lines_and_is_kept(fake_job):
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    mp.setattr(main.hymt, "available", lambda: True)
    mp.setitem(main.jobs, job.id, job)
    texts, spans, _ = main.translators.plan(ref)
    asked = []

    def fake(sv, idx, about):
        assert sv == texts  # whole sentences, as opus-mt gets them
        asked.append(list(idx))
        return {u: (None if u == 1 else f"[hymt] {sv[u]}") for u in idx}
    mp.setattr(main.hymt, "translate", fake)
    main.process(job)
    _wait_upgrade(job)
    assert job.translated_by == "hymt3" and job.source == "translated"
    assert job.os_cues[0]["t"].startswith("[hymt]")
    for i, _, _ in spans[1]:  # nothing usable from Hy-MT3: opus-mt's lines stay
        assert job.os_cues[i]["t"].startswith("[opus]")
    assert all(len(c) <= 24 for c in asked) and sum(map(len, asked)) == len(texts)
    # Opened again: Hy-MT3's English straight from the cache, no second pass.
    again = main.Job(job.url)
    mp.setitem(main.jobs, again.id, again)
    asked.clear()
    main.process(again)
    assert again.translated_by == "hymt3" and again.os_cues[0]["t"].startswith("[hymt]") and not asked


def test_hymt_starts_where_the_viewer_is(fake_job):
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    mp.setattr(main.hymt, "available", lambda: True)
    mp.setitem(main.jobs, job.id, job)
    _, spans, _ = main.translators.plan(ref)
    first = []
    mp.setattr(main.hymt, "translate", lambda sv, idx, about: (first.append(idx[0]), {u: "x" for u in idx})[1])
    job.view_pos = ref[len(ref) // 2]["s"]
    main.process(job)
    _wait_upgrade(job)
    assert ref[spans[first[0]][-1][0]]["e"] >= job.view_pos - 5 > ref[0]["e"]


def test_hymt_watched_programme_goes_first(fake_job):
    import time
    job, ref, started, mp = fake_job
    other, third = main.Job("https://www.svtplay.se/video/y/a/1"), main.Job("https://www.svtplay.se/video/z/b/2")
    for j in (job, other, third):
        mp.setitem(main.jobs, j.id, j)
        j.upgrading.add("full")
    mp.setattr(main.live_channel, "channels", {})
    # Nobody watching: one programme at a time, the next once it is done.
    assert main._hymt_may_go(job) and not main._hymt_may_go(other) and main._hymt_may_go(job)
    job.upgrading.clear()
    assert main._hymt_may_go(other) and not main._hymt_may_go(third)
    # Someone watches the third: only it goes.
    third.view_at = time.time()
    assert main._hymt_may_go(third) and not main._hymt_may_go(other)
    # A live channel being followed: the background waits too.
    third.view_at = 0.0
    mp.setattr(main.live_channel, "channels", {"ch-svt1": type("C", (), {"running": True})()})
    assert not main._hymt_may_go(other)


def test_hymt_progress_survives_a_restart(fake_job):
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    mp.setattr(main.hymt, "available", lambda: True)
    mp.setitem(main.jobs, job.id, job)
    texts, _, _ = main.translators.plan(ref)
    asked = []

    def stops_after_one(sv, idx, about):
        if asked:
            raise RuntimeError("server restarted")
        asked.append(list(idx))
        return {u: f"[hymt] {sv[u]}" for u in idx}
    mp.setattr(main.hymt, "translate", stops_after_one)
    main.process(job)
    _wait_upgrade(job)
    assert job.translated_by == "opus" and len(asked[0]) == 24
    again = main.Job(job.url)  # after the restart
    mp.setitem(main.jobs, again.id, again)
    later = []
    mp.setattr(main.hymt, "translate", lambda sv, idx, about: (later.extend(idx), {u: f"[hymt] {sv[u]}" for u in idx})[1])
    main.process(again)
    _wait_upgrade(again)
    assert again.translated_by == "hymt3" and not set(later) & set(asked[0])
    assert len(later) + len(asked[0]) == len(texts) and not list(job.cache.glob("*.part.json"))


def test_hymt_sentence_over_two_cues_is_one_translation():
    sv = [{"s": 0, "e": 2, "t": "Han ska begravas\nföre gudstjänsten i morgon–"},
          {"s": 2, "e": 4, "t": "–så ni måste spänna för\nföre klockan 8."},
          {"s": 5, "e": 6, "t": "–Vem kör?\n–Dra lott."},
          {"s": 7, "e": 8, "t": "(Musik)", "k": "sound"}]
    texts, spans, shape = main.translators.plan(sv)
    assert texts[0] == "Han ska begravas före gudstjänsten i morgon så ni måste spänna för före klockan 8."
    en = ["He'll be buried before the service tomorrow, so you must harness the horse before 8.",
          "Who's driving?", "Draw lots.", None]
    base = [{"s": c["s"], "e": c["e"], "t": f"opus {i}"} for i, c in enumerate(sv)]
    out = [c["t"] for c in main._hymt_merge(sv, base, spans, shape, en)]
    assert "–" not in out[0] + out[1] and out[1].startswith("so ") or out[1].startswith("you ")
    assert " ".join(" ".join(out[:2]).split()) == en[0]
    assert out[2] == "- Who's driving?\n- Draw lots." and out[3] == "opus 3"


def test_hymt_translates_svts_lines_for_foreign_speech(fake_job):
    job, ref, started, mp = _foreign_job(fake_job, 0.9)
    mp.setattr(main.hymt, "available", lambda: True)
    mp.setitem(main.jobs, job.id, job)
    mp.setattr(main.hymt, "translate", lambda sv, idx, about: {u: f"[hymt] {sv[u]}" for u in idx})
    main.process(job)
    _wait_upgrade(job)
    assert job.source == "translated" and job.translated_by == "hymt3" and job.foreign_by == "hymt3"
    assert job.os_cues[0]["t"].startswith("[hymt]") and job.os_cues is job.foreign_cues


def test_hymt_foreign_scenes_under_whisper(fake_job):
    job, ref, started, mp = _foreign_job(fake_job, 0.05)
    mp.setattr(main.hymt, "available", lambda: True)
    mp.setitem(main.jobs, job.id, job)
    mp.setattr(main.hymt, "translate", lambda sv, idx, about: {u: f"[hymt] {sv[u]}" for u in idx})
    main.process(job)
    assert job.source == "whisper"
    before = job.foreign_version
    main.upgrade_translation(job, "foreign")  # what the real use_whisper does
    _wait_upgrade(job)
    assert job.foreign_by == "hymt3" and job.foreign_cues[0]["t"].startswith("[hymt]") and job.foreign_version > before


def test_hymt_failure_keeps_opus(fake_job):
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    mp.setattr(main.hymt, "available", lambda: True)
    mp.setitem(main.jobs, job.id, job)

    def boom(*a):
        raise RuntimeError("Hy-MT3 isn't running")
    mp.setattr(main.hymt, "translate", boom)
    main.process(job)
    _wait_upgrade(job)
    assert job.translated_by == "opus" and job.os_cues[0]["t"].startswith("[opus]")


def test_line_breaks_spelled_out_in_a_file():
    srt = ("1\n00:00:01,000 --> 00:00:03,000\n-Where to?\\n-Home.\n\n"
           "2\n00:00:04,000 --> 00:00:06,000\nOne \\N two\\r\\nthree\\hfour\n\n"
           "3\n00:00:07,000 --> 00:00:09,000\nAn ordinary\nline\n")
    assert [c["t"] for c in S.parse(srt)] == ["-Where to?\n-Home.", "One\ntwo\nthree four", "An ordinary\nline"]
