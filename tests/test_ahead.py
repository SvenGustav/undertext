"""Work done ahead: English found before Spela is pressed, and films' first pieces made while idle."""
import time

import pytest

from app import iptv_vod as V, main, translate
from test_pipeline import fake_job, to_srt  # noqa: F401  (the fixture)

FILM, EP = "vod-0123abcd-m42", "vod-0123abcd-e7-s9"


def test_prepared_job_searches_ahead_and_downloads_only_when_played(fake_job):
    job, ref, started, mp = fake_job
    calls = {"search": 0, "download": 0, "resolve": 0}
    resolve = main.svt.resolve

    def search(*a):
        calls["search"] += 1
        return [{"file_id": 1, "release": "Bron.S01E02", "title": "The Bridge", "downloads": 9, "machine_translated": False, "trusted": True}]

    def download(fid):
        calls["download"] += 1
        return to_srt(ref)

    def counted_resolve(*a, **k):
        calls["resolve"] += 1
        return resolve(*a, **k)
    mp.setattr(main.opensubs, "search", search)
    mp.setattr(main.opensubs, "download", download)
    mp.setattr(main.svt, "resolve", counted_resolve)
    job.prepared = time.time()
    main.prepare(job)
    assert job.status == "prepared" and calls == {"search": 1, "download": 0, "resolve": 1}  # nothing spent from a daily limit
    job.prepared = 0.0  # Spela
    main.process(job)
    assert job.source == "opensubtitles" and job.status == "ready" and not started
    assert calls == {"search": 1, "download": 1, "resolve": 1}  # the search and the details made ahead were used


@pytest.mark.skipif(not translate.available(), reason="needs the opus-mt model (tools/setup_models.py opus)")
def test_an_episode_opened_while_it_is_made_ready_has_its_first_lines_at_once(fake_job):
    """The next episode began 8 s after its English was asked for, and none of it was shown until all was made (72 s)."""
    import threading
    from test_pipeline import _full_track
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    gate, begun, n = threading.Event(), threading.Event(), []

    def slow(engine, cues, context=None):
        n.append(len(cues))
        if len(n) == 2:  # the first block is made; the computer is slow with the next
            begun.set()
            gate.wait(10)
        return [{**c, "t": "[en] " + c["t"]} for c in cues]
    mp.setattr(main.translators, "run", slow)
    mp.setattr(main, "jobs", {job.id: job})
    mp.setattr(main, "save_jobs", lambda: None)
    job.svt_id = job.svt_id or "abc1234"
    job.prepared, job.status = time.time(), "prepared"
    t = threading.Thread(target=main.prepare, args=(job,))
    t.start()
    try:
        assert begun.wait(10) and job.os_cues == []  # (nobody has opened it yet)
        main.api_add(main.QueueIn(svt_id=job.svt_id, position=0.0))
        assert job.status == "ready" and len(job.os_cues) == n[0] and job.os_cues[0]["t"].startswith("[en] ")
        version = job.os_version
        gate.set()
        t.join(10)
        assert len(job.os_cues) == len(ref) and job.os_version > version
    finally:
        gate.set()


def test_search_by_hand_is_always_fresh(fake_job):
    job, ref, started, mp = fake_job
    n = []
    mp.setattr(main.opensubs, "search", lambda *a: n.append(1) or [])
    main.process(job)
    main.find_subs(job, auto_pick=False)
    assert len(n) == 1
    main.find_subs(job, auto_pick=False, fresh=True)
    assert len(n) == 2


def test_stale_prepare_is_dropped(fake_job):
    job, ref, started, mp = fake_job
    job.prepared = time.time() - 100
    main.jobs[job.id] = job
    main.prepare(job)
    assert job.id not in main.jobs and job.info is None


def test_wishes_from_fortsatt_titta(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "SHELF_FILE", tmp_path / "ready.json")
    monkeypatch.setattr(V, "_wishes", [])
    V.wish([{"id": FILM, "at": 1197.0}, {"id": EP, "done": True}, {"id": "vod-0123abcd-m5", "done": True},
            {"id": FILM, "at": 5}, {"id": "nonsense"}])
    assert V._wishes == [[FILM, 199], [EP, -1]]  # a film watched to the end: nothing; an episode: the next one


def test_pieces_made_ahead_play_at_once(tmp_path, monkeypatch):
    shelf = tmp_path / "ready"
    (shelf / FILM).mkdir(parents=True)
    for k in range(10, 15):
        (shelf / FILM / f"s{k:05d}.ts").write_bytes(b"piece %d" % k)
    (shelf / FILM / "ready.json").write_text('{"n": 10, "count": 5}')
    monkeypatch.setattr(V, "SHELF_DIR", shelf)
    started = []
    monkeypatch.setattr(V._Run, "start", lambda self, n: started.append(n))
    monkeypatch.setattr(V, "_runs", {})
    try:
        t = time.time()
        f = V.piece(FILM, 11)
        assert time.time() - t < 1 and f.read_bytes() == b"piece 11"
        assert started == [15]  # the encoder starts after them
        assert V.piece(FILM, 14).read_bytes() == b"piece 14"
        r = V._runs[FILM]
        assert V.from_shelf(r, 9) is None and V.from_shelf(r, 15) is None
    finally:
        for r in V._runs.values():
            V.shutil.rmtree(r.dir, ignore_errors=True)


def test_lines_from_where_the_player_starts_are_shown_first(fake_job):
    """opus-mt translates the ~3 minutes the player starts at first and shows them, then the next, and what came before last."""
    from test_pipeline import _full_track
    job, ref, started, mp = fake_job
    _full_track(mp)
    mp.setattr(main.opensubs, "search", lambda *a: [])
    calls, seen = [], []
    run = main.translators.run

    def counted(engine, cues, context=None):
        calls.append((engine, len(cues), cues[0]["s"]))
        if len(calls) == 2:  # the rest is being translated: the player already has the first lines
            for _ in range(300):  # (or has them the moment the search, which goes on beside this, is done)
                if job.os_cues:
                    break
                time.sleep(0.01)
            seen.append((job.source, list(job.os_cues)))
        return run(engine, cues, context)
    mp.setattr(main.translators, "run", counted)
    job.warm_at = 1200.0
    main.process(job)
    first = [c for c in ref if c["e"] >= 1190][:48]
    starts = lambda cues: [c["s"] for c in cues]
    near = lambda a, b: pytest.approx(b, abs=0.01) == a  # (through SRT: to the millisecond)
    assert calls[0][:2] == ("opus", 48) and near(calls[0][2], first[0]["s"]) and near(calls[1][2], [c for c in ref if c["e"] >= 1190][48]["s"])
    assert max(c[1] for c in calls) == 48 and sum(c[1] for c in calls) == len(ref)
    assert seen[0][0] == "translated" and near(starts(seen[0][1]), starts(first))
    assert job.translated_by == "opus" and near(starts(job.os_cues), starts(ref)) and job.os_cues[0]["t"].startswith("[opus]")


@pytest.mark.skipif(not translate.available(), reason="needs the opus-mt model (tools/setup_models.py opus)")
def test_svt_english_shows_while_the_sites_are_searched(fake_job):
    """SVT has every line: opus-mt's English is shown as soon as it is made, not after a slow search."""
    from test_pipeline import _full_track
    job, ref, started, mp = fake_job
    _full_track(mp)
    during = []

    def slow_search(*a):
        for _ in range(100):  # the sites are slow: the translation is done first
            if job.os_cues:
                break
            time.sleep(0.02)
        during.append((job.source, len(job.os_cues)))
        return []
    mp.setattr(main.opensubs, "search", slow_search)
    main.process(job)
    assert during and during[0][0] == "translated" and during[0][1] in (48, len(ref))  # (the first lines, or all)
    assert job.source == "translated" and len(job.os_cues) == len(ref) and not started


def test_a_site_still_wins_over_the_early_translation(fake_job):
    from test_pipeline import _full_track
    job, ref, started, mp = fake_job
    _full_track(mp)

    def slow_search(*a):
        for _ in range(100):
            if job.os_cues:
                break
            time.sleep(0.02)
        return [{"file_id": 1, "release": "Bron.S01E02", "title": "The Bridge", "downloads": 9, "machine_translated": False, "trusted": True}]
    mp.setattr(main.opensubs, "search", slow_search)
    mp.setattr(main.opensubs, "download", lambda fid: to_srt(ref))
    main.process(job)
    time.sleep(0.2)  # (the early translation can't come back over it)
    assert job.source == "opensubtitles" and job.os_cues[0]["t"] == ref[0]["t"]


def test_transcriber_reads_pieces_made_ahead_before_the_player_asks(tmp_path, monkeypatch):
    """Its reader opens the playlist at piece 0 first: pieces behind are refused at once, those made ahead
    are served, even before the player's first piece."""
    shelf = tmp_path / "ready"
    (shelf / FILM).mkdir(parents=True)
    for k in range(10, 15):
        (shelf / FILM / f"s{k:05d}.ts").write_bytes(b"piece %d" % k)
    (shelf / FILM / "ready.json").write_text('{"n": 10, "count": 5}')
    monkeypatch.setattr(V, "SHELF_DIR", shelf)
    monkeypatch.setattr(V._Run, "start", lambda self, n: setattr(self, "first", n))
    monkeypatch.setattr(V, "_runs", {})
    try:
        assert V.piece(FILM, 10, wait=False) is None  # the page opened it ahead: no player yet
        t = time.time()
        try:
            V.follow_piece(FILM, 0)
            raise AssertionError("piece 0 isn't made")
        except V.HTTPException as e:
            assert e.status_code == 404 and time.time() - t < 1
        assert V.follow_piece(FILM, 12).read_bytes() == b"piece 12"
    finally:
        for r in V._runs.values():
            V.shutil.rmtree(r.dir, ignore_errors=True)


def test_transcriber_playlist_starts_where_the_player_is(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "play_info", lambda vid, **k: {"duration": 600.0})
    monkeypatch.setattr(V, "_runs", {})
    full = V.vod_audio_playlist(FILM).body.decode()
    assert "#EXT-X-MEDIA-SEQUENCE:0" in full and "\n0.ts?follow=1" in full
    r = V._runs[FILM] = V._Run(FILM)
    try:
        for k in (40, 41, 42):
            r.path(k).write_bytes(b"x")
        r.at = 42
        text = V.vod_audio_playlist(FILM).body.decode()
        lines = text.split("\n")
        assert "#EXT-X-MEDIA-SEQUENCE:40" in text and "39.ts?follow=1" not in text and text.rstrip().endswith("#EXT-X-ENDLIST")
        k = lines.index("40.ts?follow=1")
        assert lines[k - 1].startswith("#EXTINF:6.000") and lines[k - 2] == "#EXT-X-INDEPENDENT-SEGMENTS"
        assert "99.ts?follow=1" in text
    finally:
        V.shutil.rmtree(r.dir, ignore_errors=True)


def test_transcriber_seeks_by_the_pieces_clock():
    from app import whisper_live as W
    assert W.seek("http://127.0.0.1:8000/iptv/v/vod-x/audio.m3u8", 1496) == ["-seek_timestamp", "1", "-ss", "1497.40"]
    assert W.seek("https://svt.example/audio.m3u8", 12.5) == ["-ss", "12.50"]
