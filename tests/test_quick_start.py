"""What makes a channel or a film begin at once: pieces in parts, films sent while they are made, no needless waits."""
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest

from app import iptv, iptv_vod as vod

CID = "iptv-00000000aa"
VID = "vod-aaaaaaaa-m1"
ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


@pytest.fixture(autouse=True)
def clean():
    iptv._mp4_states.clear(), iptv._mp4_parts.clear(), iptv._mp4_bad.clear(), iptv._arriving.clear(), iptv._part_way.clear()
    yield


def _live(n: int = 7, first: int = 40) -> str:
    return "\n".join(["#EXTM3U", "#EXT-X-TARGETDURATION:12", f"#EXT-X-MEDIA-SEQUENCE:{first}"]
                     + [x for k in range(first, first + n) for x in ("#EXTINF:12.0,", f"seg{k}.ts?t=abc")]) + "\n"


def test_a_live_playlist_says_which_piece_to_start_with():
    out = iptv.rewrite(CID, _live(), "https://o.example/x.m3u8", {}, now=1000.0)
    at = float(re.search(r"#EXT-X-START:TIME-OFFSET=(-?[\d.]+)", out).group(1))
    assert at % 12 < 0.2 and (at if at >= 0 else 84 + at) == pytest.approx(24, abs=0.2)  # (the start of a piece, never within one)
    assert iptv.start_piece([12.0] * 7, 12) == 2


def test_a_channels_pieces_in_parts_begin_with_a_quarter_of_a_second():
    out = iptv.rewrite(CID, _live(), "https://o.example/x.m3u8", {}, now=1000.0, mp4=2)
    long = [float(x) for x in re.findall(r"#EXTINF:([\d.]+)", out)]
    cuts = len(iptv.part_cuts(12))
    assert long[0] == pytest.approx(0.25) and len(long) == 7 * cuts and sum(long) == pytest.approx(84, abs=0.1)
    assert f"#EXT-X-MEDIA-SEQUENCE:{40 * cuts}\n" in out  # (the same part has the same number at every reload)


def test_a_channel_that_answers_with_nothing_is_asked_again(monkeypatch):
    said = iter(["", "", "#EXTM3U\n"])
    monkeypatch.setattr(iptv, "_ask_playlist", lambda url, h: (next(said), url))
    t = time.time()
    assert iptv._fetch_playlist("https://o.example/x", {})[0] == "#EXTM3U\n" and time.time() - t < 1


def test_a_channel_that_never_sends_is_said_not_to(monkeypatch):
    monkeypatch.setattr(iptv, "_ask_playlist", lambda url, h: ("", url))
    now = [1000.0]
    monkeypatch.setattr(iptv.time, "time", lambda: now[0])
    monkeypatch.setattr(iptv.time, "sleep", lambda s: now.__setitem__(0, now[0] + 5))
    with pytest.raises(iptv.NotSending):
        iptv._fetch_playlist("https://o.example/x", {})


def test_a_films_first_pieces_come_in_parts_from_where_it_starts(monkeypatch):
    monkeypatch.setattr(vod, "play_info", lambda vid, **k: {"duration": 100.0})
    text = vod.vod_playlist(VID, mp4=2, at=30).body.decode()
    assert 'init.mp4?n=5"' in text
    parts = [l for l in text.splitlines() if "mp4=2" in l and not l.endswith("a=0&b=0")]
    assert {l.split(".")[0] for l in parts} == {"5", "6", "7"} and parts[0] == "5.ts?mp4=2&a=0&b=0.25"
    assert sum(float(x) for x in re.findall(r"#EXTINF:([\d.]+)", text)) == pytest.approx(100, abs=0.05)
    assert "\n4.ts?mp4=2&a=0&b=0\n" in text and "\n8.ts?mp4=2&a=0&b=0\n" in text  # (the others whole)
    assert "0.ts?soon=1" in vod.vod_playlist(VID, soon=1).body.decode()


@ffmpeg
def test_a_piece_is_cut_in_parts_as_it_arrives(tmp_path):
    f = tmp_path / "a.ts"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=6", "-f", "lavfi", "-i", "sine=r=48000:d=6",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "150", "-c:a", "aac", str(f)], check=True)
    data, flow = f.read_bytes(), iptv._Flow()
    e = iptv._parts_of("a", CID, None, flow)
    half = len(data) // 2 // 188 * 188
    flow.add(data[:half])
    head = iptv.parts_init(CID, "v", e)
    first = b"".join(iptv.parts_piece(CID, "v", e, 0, 0.5))  # (whole, though half of the piece is still to come)
    assert head[4:8] == b"ftyp" and b"moof" in first and not flow.done
    flow.add(data[half:])
    flow.end()
    rest = [b"".join(iptv.parts_piece(CID, "v", e, a, b)) for a, b in ((0.5, 1), (1, 2), (2, 4), (4, 0))]
    out = tmp_path / "whole.mp4"
    out.write_bytes(head + first + b"".join(rest))
    n = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(out)],
                       capture_output=True, text=True).stdout.strip().strip(",")
    assert n == "150"  # (every picture, once)


class _Runs:
    """A film's encoder that runs for as long as the test says."""
    def __init__(self):
        self.on = True

    def poll(self):
        return None if self.on else 0


@pytest.fixture
def run(monkeypatch):
    r = vod._Run(VID)
    r.proc = _Runs()
    r.known.set()
    monkeypatch.setitem(vod._runs, VID, r)
    yield r
    r.proc.on = False
    shutil.rmtree(r.dir, ignore_errors=True)


def test_a_film_piece_is_read_while_it_is_written_and_gets_its_name(run):
    tmp = run.unfinished(3)
    assert run.flow(3) is None
    with open(tmp, "wb") as fh:
        fh.write(b"one")
        fh.flush()
        flow = run.flow(3)
        got = flow.read()
        assert next(got) == b"one"
        fh.write(b"two")
    tmp.replace(run.path(3))  # (Windows refuses this for a file opened the usual way)
    assert b"".join(got) == b"two"


def test_a_film_piece_cut_short_is_not_taken_for_whole(run):
    run.unfinished(3).write_bytes(b"one")
    flow = run.flow(3)
    run.proc.on = False
    with pytest.raises(RuntimeError):
        list(flow.read())


def test_nothing_made_on_a_wrong_guess_is_sent(run):
    run.unfinished(0).write_bytes(b"one")
    run.known.clear()
    assert run.flow(0) is None  # (its tracks aren't known yet)
    run.known.set()
    run.wrong = True
    assert run.flow(0) is None
    run.wrong = False
    assert run.flow(0) is not None
    assert vod._bad_guess({"audio": 1, "height": 1080, "rate": ""}) and vod._bad_guess({"audio": 0, "height": 2160, "rate": ""})
    assert vod._bad_guess({"audio": 0, "height": 720, "rate": "25"}, False) and not vod._bad_guess({"audio": 1, "height": 2160, "rate": ""}, False)


def _ts(sound: bool) -> bytes:
    head = lambda sid: b"\x47\x41\x00\x10" + b"\0\0\1" + bytes([sid]) + b"\0\0\x80\x80\x05" + b"\x21\0\1\0\1"
    return head(0xE0).ljust(188, b"\xff") + (head(0xC0).ljust(188, b"\xff") if sound else b"")


def test_a_piece_in_a_missing_stretch_still_gets_its_silence(run, monkeypatch):
    run.path(1).write_bytes(_ts(True))
    monkeypatch.setattr(vod, "_silent", lambda r, n: Path(f"quiet{n}"))
    whole = run.path(2)
    flow = iptv._Flow()
    flow.add(_ts(False))

    def later():
        whole.write_bytes(_ts(False))
        flow.end()
    threading.Timer(0.1, later).start()
    monkeypatch.setattr(vod, "piece", lambda vid, n, **k: whole)
    assert vod._with_sound(VID, 2, flow) == Path("quiet2")
    loud = iptv._Flow()
    loud.add(_ts(True))
    assert vod._with_sound(VID, 2, loud) is loud  # (known from its first moments: not waited for)


def test_a_film_opened_again_uses_the_address_it_was_led_to(monkeypatch):
    asked = []

    def answer(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path)
        if req.url.path == "/movie":
            return httpx.Response(302, headers={"location": "https://o.example/file"})
        a = int(req.headers["range"][6:].split("-")[0])
        return httpx.Response(206, content=b"x" * 10, headers={"content-range": f"bytes {a}-{a + 9}/1000000"})
    monkeypatch.setattr(vod, "upstream", lambda vid: ("https://o.example/movie", {"id": "aaaaaaaa"}))
    monkeypatch.setattr(vod.net, "client", lambda **k: httpx.Client(transport=httpx.MockTransport(answer), follow_redirects=True))
    monkeypatch.setattr(vod.iptv, "note_list", lambda *a, **k: None)
    monkeypatch.setattr(vod, "_idx_meta", lambda vid: {})
    for d in (vod._led_to, vod._raw_size, vod._raw_at, vod._head_busy):
        d.clear()

    class Req:
        client = type("C", (), {"host": "127.0.0.1"})()

        def __init__(self, at):
            self.headers = {"range": f"bytes={at}-"}
    r = vod.vod_raw(VID, Req(5))
    assert r.status_code == 206 and asked == ["/movie", "/file"]
    r = vod.vod_raw(VID, Req(500000))  # (a jump in a film just opened: answered before the list is)
    assert r.status_code == 206 and r.headers["content-range"] == "bytes 500000-999999/1000000" and len(asked) == 2


def test_a_read_cut_short_is_broken_off_and_not_ended_as_if_the_film_were_over(monkeypatch):
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * 100
            raise httpx.ReadError("another connection began")
    answer = lambda req: httpx.Response(206, stream=Broken(), headers={"content-range": "bytes 700000-999999/1000000", "content-length": "300000"})
    monkeypatch.setattr(vod, "upstream", lambda vid: ("https://o.example/movie", {"id": "aaaaaaaa"}))
    monkeypatch.setattr(vod.net, "client", lambda **k: httpx.Client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(vod.iptv, "note_list", lambda *a, **k: None)
    monkeypatch.setattr(vod, "_idx_meta", lambda vid: {})
    for d in (vod._led_to, vod._raw_size, vod._raw_at, vod._head_busy):
        d.clear()
    req = type("R", (), {"client": type("C", (), {"host": "127.0.0.1"})(), "headers": {"range": "bytes=700000-"}})()

    async def read(r):
        async for _ in r.body_iterator:
            pass
    import asyncio
    for _ in range(2):  # (the first read of a film, and a jump in one just opened)
        r = vod.vod_raw(VID, req)
        assert r.headers["content-length"] == "300000"
        with pytest.raises(vod._CutShort):
            asyncio.run(read(r))


def test_an_empty_piece_from_an_encoder_that_failed_is_thrown_away(run):
    run.unfinished(0).write_bytes(b"")
    run.unfinished(1).write_bytes(b"G" * 188)
    run._name(type("P", (), {"stdout": [b"s00000.ts.0.tmp\r\n", b"s00001.ts.0.tmp\r\n"]})())
    assert not run.path(0).exists() and run.path(1).exists() and not list(run.dir.glob("*.tmp"))


def test_a_read_cleared_up_while_the_index_is_locked_does_not_wait_for_itself(monkeypatch):
    kept = threading.Event()

    def keep(*a):
        with vod._idx_lock:
            kept.set()
    monkeypatch.setattr(vod, "_idx_keep", keep)
    answer = lambda req: httpx.Response(206, content=b"x" * 300000, headers={"content-range": "bytes 700000-999999/1000000"})
    monkeypatch.setattr(vod, "upstream", lambda vid: ("https://o.example/movie", {"id": "aaaaaaaa"}))
    monkeypatch.setattr(vod.net, "client", lambda **k: httpx.Client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(vod.iptv, "note_list", lambda *a, **k: None)
    monkeypatch.setattr(vod, "_idx_meta", lambda vid: {})
    seen = {}
    monkeypatch.setattr(vod, "StreamingResponse", lambda body, **k: seen.setdefault("body", body))
    vod.vod_raw(VID, type("R", (), {"client": type("C", (), {"host": "127.0.0.1"})(), "headers": {"range": "bytes=700000-"}})())
    body = seen["body"]
    while sum(map(len, [next(body)])) == 65536:
        pass  # (to its end)

    def close():
        with vod._idx_lock:
            body.close()
    t = threading.Thread(target=close, daemon=True)
    t.start()
    t.join(3)
    assert not t.is_alive() and kept.wait(3)


def test_a_film_goes_on_elsewhere_though_the_last_half_piece_is_still_held(run, monkeypatch):
    run.unfinished(3).write_bytes(b"half")
    began = []

    class Proc:
        stdout, stderr = [], []

        def __init__(self, cmd, **k):
            began.append(cmd)

        def poll(self):
            return None
    monkeypatch.setattr(vod, "shelf_yield", lambda *a: None)
    monkeypatch.setattr(vod, "_src", lambda sid: {"id": sid})
    monkeypatch.setattr(vod, "upstream", lambda vid: ("", {}))
    monkeypatch.setattr(vod.subprocess, "Popen", Proc)
    run.proc.on = False
    with open(run.unfinished(3), "rb"):  # (Windows won't have it deleted)
        run.start(3)
    assert began[0][-1].endswith("s%05d.ts.1.tmp") and run.flow(3) is None


def test_leaving_a_film_is_no_error_in_the_log_but_an_encoder_that_dies_is(run):
    import logging

    def said() -> bool:
        with pytest.raises(RuntimeError) as x:
            list(flow.read())
        rec = logging.LogRecord("uvicorn.error", logging.ERROR, "", 0, "Exception in ASGI application", (), (x.type, x.value, x.tb))
        return bool(logging.getLogger("uvicorn.error").filter(rec))
    run.proc.kill = lambda: setattr(run.proc, "on", False)
    run.unfinished(3).write_bytes(b"one")
    flow = run.flow(3)
    run.halt()  # (the viewer left)
    assert not said()
    run.proc = _Runs()
    run.unfinished(4).write_bytes(b"one")
    flow = run.flow(4)
    run.proc.on = False  # (it died)
    assert said()


def test_a_reply_that_breaks_off_does_not_look_whole(monkeypatch):
    """The player takes what ends as it should for the whole piece: half a piece played is a hole in the film."""
    import asyncio
    from app import main
    flow = iptv._Flow()
    flow.add(b"x" * 1000)
    flow.end(RuntimeError("ffmpeg stopped"))
    monkeypatch.setattr(vod, "is_vod", lambda vid: True)
    monkeypatch.setattr(vod, "piece", lambda vid, n, **k: flow)
    monkeypatch.setattr(vod, "_with_sound", lambda vid, n, f: f)
    sent = []

    async def ask(path, query=b""):
        async def receive():
            await asyncio.sleep(3600)

        async def send(m):
            sent.append(m)
        app = main.app.middleware_stack or main.app.build_middleware_stack()
        await app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1", "method": "GET", "scheme": "http", "path": path,
                   "raw_path": path.encode(), "root_path": "", "query_string": query, "headers": [(b"host", b"localhost")],
                   "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000), "state": {}}, receive, send)
    monkeypatch.setattr(main, "last_watch", 0.0)
    with pytest.raises(RuntimeError):
        asyncio.run(ask("/iptv/v/vod-aaaaaaaa-m1/0.ts", b"soon=1"))
    assert b"".join(m.get("body", b"") for m in sent[1:]) == b"x" * 1000 and all(m["more_body"] for m in sent[1:])
    assert main.last_watch > 0  # (the PC stays awake while somebody watches)
    sent.clear()
    asyncio.run(ask("/"))  # the app's own files are asked for anew each time
    assert (b"cache-control", b"no-cache") in sent[0]["headers"]


def test_a_film_read_for_its_subtitles_gives_way_to_a_channel(monkeypatch):
    """After a restart the last jobs come back, and each read its film: a channel pressed then was refused for 16 s."""
    began, killed = [], []

    class Proc:
        returncode = None

        def __init__(self, *a, **k):
            began.append(time.time())

        def poll(self):
            return self.returncode

        def kill(self):
            killed.append(1)
            self.returncode = 1

        def communicate(self):
            return "", ""
    v = "vod-aaaaaaaa-m7"
    monkeypatch.setattr(vod, "_probe_cache", {})
    monkeypatch.setattr(vod, "_runs", {})
    monkeypatch.setattr(vod, "shelf_yield", lambda *a: None)
    monkeypatch.setattr(vod, "_src", lambda sid: {"id": sid})
    monkeypatch.setattr(vod.subprocess, "Popen", Proc)
    monkeypatch.setattr(iptv, "channels", {"iptv-0000000001": {"id": "iptv-0000000001", "source": "aaaaaaaa"}, "iptv-0000000002": {"id": "iptv-0000000002", "source": "bbbbbbbb"}})
    monkeypatch.setattr(iptv, "_channel_ahead", [0.0])
    monkeypatch.setattr(iptv, "_using", {"iptv-0000000001": time.time()})
    vod._read_behind(v, 0.1)
    assert not began  # (a channel plays from its list: it isn't even begun)
    monkeypatch.setattr(iptv, "_using", {"iptv-0000000002": time.time()})  # (the other list's channel is no hindrance)
    threading.Timer(0.3, lambda: iptv._using.update({"iptv-0000000001": time.time()})).start()
    vod._read_behind(v, 1.0)
    assert len(began) == 1 and killed  # (begun, and ended as soon as the channel was pressed)


def test_the_tvs_first_moment_is_made_while_the_marker_rests(monkeypatch):
    """Made first when the TV asked, it cost 65 ms for a channel and 155 ms for a film."""
    made = []
    monkeypatch.setattr(iptv, "_parts_of", lambda key, cid, get, src=None: made.append((key, cid, src)) or {"t": 0.0})
    monkeypatch.setattr(iptv, "_fetch_flow", lambda u, h, f: (f.end(), b"")[1])
    monkeypatch.setattr(iptv, "_ahead_seg", {})
    monkeypatch.setattr(iptv, "busy", lambda **k: False)
    iptv._segs_ahead(_live(), "https://o.example/x.m3u8", {}, time.time(), CID)
    assert not made  # (nobody said that a TV will ask)
    monkeypatch.setattr(iptv, "_ahead_seg", {})
    iptv._segs_ahead(_live(), "https://o.example/x.m3u8", {}, time.time(), CID, parts=CID)
    assert len(made) == 1 and made[0][1] == CID and made[0][2] is iptv._arriving[made[0][0]]  # (the first piece, as it arrives)


def test_a_films_first_moment_is_made_for_the_tv_while_its_page_is_open(run, monkeypatch):
    made = []
    monkeypatch.setattr(vod, "_runs", {VID: run})
    monkeypatch.setattr(vod, "piece", lambda *a, **k: None)
    monkeypatch.setattr(iptv, "_parts_of", lambda key, vid, get, src=None: made.append((key, src)) or {"t": 0.0})
    run.unfinished(0).write_bytes(b"one")
    vod.warm(VID, 0)
    assert not made
    vod.warm(VID, 0, mp4=2)
    assert made == [(vod._parts_key(run, VID, 0), run.flow(0))]
    monkeypatch.setattr(vod, "piece", lambda vid, n, **k: run.flow(n))
    made.clear()
    vod._in_parts(VID, 0)  # (what the TV then asks for is what was made)
    assert made[0][0] == vod._parts_key(run, VID, 0)


def test_the_server_says_when_a_press_may_begin_at_once(monkeypatch):
    """Resting on a channel or film: only when no other screen, dead list or protection stands in the way."""
    c = {"id": CID, "source": "aaaaaaaa", "name": "SVT1", "group": "Sweden"}
    monkeypatch.setattr(iptv, "channels", {CID: c})
    monkeypatch.setattr(iptv, "_not_hls", {})
    monkeypatch.setattr(iptv, "warm_channel", lambda cid, mp4=0: None)
    for said, go in (({}, True), ({"busy": "SVT2"}, False), ({"instead": "x"}, False), ({"drm": True}, False)):
        monkeypatch.setattr(iptv, "api_channel", lambda cid, said=said: said)
        assert iptv.api_warm_channel(CID, mp4=2)["go"] is go
    for name in ("_instead", "_taken", "_other_version"):
        monkeypatch.setattr(vod, name, lambda vid: None)
    monkeypatch.setattr(vod, "warm", lambda *a: None)
    monkeypatch.setattr(iptv, "_using", {})
    assert vod.api_warm(VID, at=0, mp4=2)["go"] is True and vod.api_warm(VID)["go"] is False
    monkeypatch.setattr(vod, "_taken", lambda vid: "vod-bbbbbbbb-m1")
    assert vod.api_warm(VID, at=0)["go"] is False


def test_a_player_that_asks_first_and_says_so_after_asks_the_list_once(monkeypatch):
    c = {"id": CID, "source": "aaaaaaaa", "name": "SVT1", "group": "Sweden", "url": "https://o.example/x", "headers": {}}
    asked = []

    def slow(url, headers):
        asked.append(url)
        time.sleep(0.3)
        return "#EXTM3U\n", url
    monkeypatch.setattr(iptv, "channels", {CID: c})
    for n in ("_ahead_pl", "_ahead_going", "_not_hls", "_pressed"):
        monkeypatch.setattr(iptv, n, {})
    monkeypatch.setattr(iptv, "_fetch_playlist", slow)
    t = threading.Thread(target=iptv._playlist_now, args=(CID, c))
    t.start()
    time.sleep(0.05)
    assert iptv._ahead_begin(CID) is None  # (what the press does: it is being asked for already)
    t.join()
    assert len(asked) == 1 and not iptv._ahead_going


def test_a_piece_that_gave_way_while_resting_is_asked_for_again_at_the_press(monkeypatch):
    """Two pieces are booked when a marker rests; the second gives way when another screen plays. It counted as asked for
    all the same: the press then fetched the one after it, and the player waited 1.9 s for the one it needed."""
    text = "#EXTM3U\n#EXT-X-TARGETDURATION:12\n" + "".join(f"#EXTINF:12.0,\n{i}.ts\n" for i in range(7))
    for n in ("_ahead_seg", "_arriving", "_shared"):
        monkeypatch.setattr(iptv, n, {})
    got, playing = [], [True]
    monkeypatch.setattr(iptv, "busy", lambda but="": playing[0])

    def fetch(u, headers, flow):
        got.append(u)
        flow.end()
        return b"x"
    monkeypatch.setattr(iptv, "_fetch_flow", fetch)
    iptv._segs_ahead(text, "https://o.example/l.m3u8", {}, time.time(), "iptv-x")
    booked = [f for _, f in iptv._ahead_seg.values()]
    assert len(booked) == 2 and all(f.exception(5) for f in booked) and not got
    playing[0] = False
    iptv._segs_ahead(text, "https://o.example/l.m3u8", {}, time.time())
    assert [f.result(5) for _, f in iptv._ahead_seg.values()] == [b"x", b"x"] and len(got) == 2
    iptv._segs_ahead(text, "https://o.example/l.m3u8", {}, time.time())
    assert len(got) == 2  # (what is here isn't asked for twice)


def test_a_film_just_left_stops_when_the_same_screen_opens_a_channel(monkeypatch):
    """Left while it was still starting, a film's encoder began after the word that it was left, and read on for 15 s:
    the channel then opened was cut off again and again."""
    monkeypatch.setattr(iptv, "channels", {CID: {"id": CID, "source": "aaaaaaaa", "name": "SVT1"}})
    halted = []

    class Run:
        vid = VID
        def running(self): return True
        def halt(self): halted.append(1)
    monkeypatch.setattr(vod, "_runs", {VID: Run()})
    monkeypatch.setattr(iptv, "_using", {VID: time.time()})
    monkeypatch.setattr(iptv, "_users", {VID: "10.0.0.1"})
    monkeypatch.setattr(iptv, "_watchers", {VID: {"10.0.0.1": time.time()}})

    def opens(device):
        t = iptv.lock.who.set(device)
        try:
            vod.film_yield(CID)
        finally:
            iptv.lock.who.reset(t)
        n, halted[:] = len(halted), []
        return n
    assert opens("") == 0 and opens("10.0.0.2") == 0  # (not known who, or another screen: it is being watched)
    assert opens("10.0.0.1") == 1
    iptv._watchers[VID]["10.0.0.2"] = time.time()  # (another screen watches the same film)
    assert opens("10.0.0.1") == 0


def test_the_second_piece_isnt_fetched_when_the_first_broke_off(monkeypatch):
    text = "#EXTM3U\n#EXT-X-TARGETDURATION:12\n" + "".join(f"#EXTINF:12.0,\n{i}.ts\n" for i in range(7))
    for n in ("_ahead_seg", "_arriving", "_shared"):
        monkeypatch.setattr(iptv, n, {})
    got = []

    def fetch(u, headers, flow):
        got.append(u)
        e = RuntimeError("cut off")
        flow.end(e)
        raise e
    monkeypatch.setattr(iptv, "_fetch_flow", fetch)
    iptv._segs_ahead(text, "https://o.example/l.m3u8", {}, time.time())
    assert all(f.exception(5) for _, f in iptv._ahead_seg.values()) and len(got) == 1


def test_a_piece_of_a_channel_gone_from_isnt_asked_for_again(monkeypatch):
    monkeypatch.setattr(iptv, "channels", {CID: {"id": CID, "source": "aaaaaaaa", "name": "SVT1"}})
    monkeypatch.setattr(iptv, "_mp4_parts", {})
    for chosen, times in ((CID, 1), ("iptv-another", 0)):
        monkeypatch.setattr(iptv, "_pressed", {"aaaaaaaa": chosen})
        asked, src = [], iptv._Flow()
        src.end(RuntimeError("cut off"))

        def get():
            asked.append(1)
            raise RuntimeError("again")
        e = {"t": time.time(), "frags": iptv._Frags(), "error": None}
        iptv._parts_make("u", CID, e, src, get)
        assert len(asked) == times and e["error"] is not None


def test_an_index_at_the_end_is_read_in_pieces_only_while_they_come_fast(tmp_path, monkeypatch):
    """One list sends the beginning of every answer fast and the rest slowly; the other is no faster in pieces."""
    size, at = 1_000_000, 700_000
    film = bytes(range(256)) * (size // 256 + 1)
    film = (32).to_bytes(4, "big") + b"ftyp" + b"\0" * 24 + (at - 32).to_bytes(4, "big") + b"mdat" + film[40:size]
    asked, slow = [], []

    def answer(req):
        a, b = req.headers["range"][6:].split("-")
        a, b = int(a), min(int(b or size), size - 1)
        asked.append((a, b))
        if slow:
            time.sleep(0.05)
        return httpx.Response(206, content=film[a:b + 1], headers={"content-range": f"bytes {a}-{b}/{size}"})
    monkeypatch.setattr(vod, "IDX_DIR", tmp_path)
    monkeypatch.setattr(vod, "IDX_PIECE", 100_000)
    monkeypatch.setattr(vod, "upstream", lambda vid: ("https://o.example/movie", {"id": "aaaaaaaa"}))
    monkeypatch.setattr(vod.net, "client", lambda **k: httpx.Client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(vod.iptv, "note_list", lambda *a, **k: None)
    kept = []
    monkeypatch.setattr(vod, "_to_keep", type("Q", (), {"put": staticmethod(kept.append)}))

    def read(start):
        import asyncio
        monkeypatch.setattr(vod, "_raw_size", {VID: size})
        monkeypatch.setattr(vod, "_raw_at", {VID: time.time()})
        monkeypatch.setattr(vod, "_head_busy", {})
        asked.clear()
        r = vod.vod_raw(VID, type("R", (), {"client": type("C", (), {"host": "127.0.0.1"})(), "headers": {"range": f"bytes={start}-"}})())

        async def all_():
            return b"".join([x async for x in r.body_iterator])
        return asyncio.run(all_())
    vod._idx_part(VID, 0).write_bytes(film[:50_000])
    assert vod._index_last(VID) == at
    assert read(at) == film[at:] and asked == [(700_000, 799_999), (800_000, 899_999), (900_000, 999_999)]
    assert kept[-1][2] == at and kept[-1][3] == film[at:]
    assert read(at + 5) == film[at + 5:] and len(asked) == 1  # (a jump in the film: as before)
    slow.append(1)
    monkeypatch.setattr(vod, "IDX_SLOW", 0.01)
    assert read(at) == film[at:] and asked == [(700_000, 799_999), (800_000, 999_999)]  # (no faster in pieces: the rest at once)
    monkeypatch.setattr(vod, "IDX_PIECE", 0)
    assert read(at) == film[at:] and len(asked) == 1
