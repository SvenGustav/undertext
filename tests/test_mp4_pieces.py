"""MP4 pieces for a TV that unpacks MPEG-TS too slowly (app/iptv.py, "MP4 pieces")."""
import shutil
import subprocess
import threading
import time

import pytest

from app import iptv, iptv_vod

CID = "iptv-00000000aa"


def _media(first: int, n: int = 7, extra: str = "", ext: str = ".ts") -> str:
    lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:12", f"#EXT-X-MEDIA-SEQUENCE:{first}"] + ([extra] if extra else [])
    for k in range(first, first + n):
        lines += ["#EXTINF:12.0,", f"seg{k}{ext}?t=abc"]
    return "\n".join(lines) + "\n"


@pytest.fixture(autouse=True)
def clean():
    iptv._mp4_states.clear(), iptv._mp4_made.clear(), iptv._mp4_bad.clear(), iptv._shared.clear()
    iptv._arriving.clear(), iptv._flow_bad.clear()
    yield


def test_a_playlist_asked_as_mp4_names_mp4_pieces_and_one_header():
    out = iptv.rewrite(CID, _media(40), "https://o.example/x.m3u8", {}, now=1000.0, mp4=True).splitlines()
    pieces = [l for l in out if l and not l.startswith("#")]
    assert len(pieces) == 7 and all(l.startswith(f"/iptv/{CID}/f/") and l.endswith(".mp4?p=index") for l in pieces)
    maps = [i for i, l in enumerate(out) if l.startswith("#EXT-X-MAP:")]
    assert maps == [out.index(f'#EXT-X-MAP:URI="/iptv/{CID}/f/init-index.mp4"')]
    assert maps[0] < next(i for i, l in enumerate(out) if l.startswith("#EXTINF"))
    # the header comes from the piece the player starts with: five target durations from the end
    seed = iptv._mp4_state(CID, "index")["seed"]
    assert seed[0] == "https://o.example/seg42.ts?t=abc"
    # asked the usual way, nothing changes
    plain = iptv.rewrite(CID, _media(40), "https://o.example/x.m3u8", {}, now=1000.0)
    assert "EXT-X-MAP" not in plain and "/f/" not in plain and plain.count(f"/iptv/{CID}/s/") == 7


def test_the_same_piece_keeps_its_name_in_both_forms():
    a = iptv.rewrite(CID, _media(40), "https://o.example/x.m3u8", {}, now=1000.0)
    b = iptv.rewrite(CID, _media(40), "https://o.example/x.m3u8", {}, now=1000.0, mp4=True)
    names = lambda t: [l.split("/")[-1].split(".")[0] for l in t.splitlines() if l and not l.startswith("#")]
    assert names(a) == names(b)  # so the player's MP4 piece and the transcriber's MPEG-TS one are one download


@pytest.mark.parametrize("extra,ext", [('#EXT-X-MAP:URI="init.mp4"', ".m4s"), ('#EXT-X-KEY:METHOD=AES-128,URI="k.key"', ".ts"),
                                       ("", ".m4s"), ("", ".aac")])
def test_pieces_that_arent_plain_mpeg_ts_are_left_as_they_are(extra, ext):
    out = iptv.rewrite(CID, _media(40, extra=extra, ext=ext), "https://o.example/x.m3u8", {}, now=1000.0, mp4=True)
    assert "/f/" not in out and f"/iptv/{CID}/s/" in out


def test_a_master_playlist_passes_the_wish_on():
    master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=5000000\nhd/index.m3u8\n"
    out = iptv.rewrite(CID, master, "https://o.example/m.m3u8", {}, mp4=True).splitlines()
    assert out[-1].startswith(f"/iptv/{CID}/m/") and out[-1].endswith(".m3u8?mp4=1")


def test_a_channel_whose_pieces_couldnt_be_made_gets_mpeg_ts_for_a_while():
    iptv._mp4_failed(CID, RuntimeError("no MP4 came out"))
    assert "/f/" not in iptv.rewrite(CID, _media(40), "https://o.example/x.m3u8", {}, now=1000.0, mp4=True)
    iptv._mp4_bad[CID] -= iptv.MP4_BAD + 1
    assert "/f/" in iptv.rewrite(CID, _media(40), "https://o.example/x.m3u8", {}, now=1000.0, mp4=True)


def test_a_piece_is_sent_without_its_header_unless_that_differs(monkeypatch):
    made = {"a": (b"HEAD-A", b"rest-a"), "b": (b"HEAD-A", b"rest-b"), "c": (b"HEAD-C", b"rest-c")}
    monkeypatch.setattr(iptv, "_as_mp4", lambda key, get, cid="": made[key])
    monkeypatch.setattr(iptv, "mp4_signature", lambda init: init)
    iptv._mp4_state(CID, "index")["seed"] = ("a", None)
    assert iptv.mp4_init(CID, "index") == b"HEAD-A"
    assert iptv.mp4_piece(CID, "index", "b", None) == b"rest-b"
    assert iptv.mp4_piece(CID, "index", "c", None) == b"HEAD-Crest-c"  # (the channel changed its picture)
    assert iptv.mp4_piece(CID, "other", "b", None) == b"HEAD-Arest-b"  # (no shared header known: its own)


def test_a_piece_is_downloaded_and_made_once_for_all_who_ask(monkeypatch):
    calls = {"fetch": 0, "make": 0}

    def fetch(url, headers):
        if url != "u":  # (a piece another test's read-ahead thread is still fetching: not ours to count)
            return b""
        calls["fetch"] += 1
        time.sleep(0.2)
        return b"ts-bytes"

    def make(ts):
        calls["make"] += 1
        time.sleep(0.1)
        return b"head", b"rest"
    monkeypatch.setattr(iptv, "_fetch_bytes", fetch)
    monkeypatch.setattr(iptv, "ts_to_mp4", make)
    got = []
    ts = [threading.Thread(target=lambda: got.append(iptv._as_mp4("u", lambda: iptv._piece_bytes("u", {})))) for _ in range(4)]
    ts.append(threading.Thread(target=lambda: got.append(iptv._piece_bytes("u", {}))))  # (the transcriber, wanting it as it is)
    [t.start() for t in ts], [t.join() for t in ts]
    assert calls == {"fetch": 1, "make": 1}
    assert sorted(map(str, got)) == sorted(map(str, [(b"head", b"rest")] * 4 + [b"ts-bytes"]))


def test_a_film_asked_as_mp4(monkeypatch):
    monkeypatch.setattr(iptv_vod, "play_info", lambda vid, **k: {"duration": 20.5})
    text = iptv_vod.vod_playlist("vod-0a1b2c3d-m1", 1).body.decode().splitlines()
    assert '#EXT-X-MAP:URI="init.mp4"' in text and text.index('#EXT-X-MAP:URI="init.mp4"') < text.index("#EXTINF:6.000,")
    assert [l for l in text if l and not l.startswith("#")] == ["0.ts?mp4=1", "1.ts?mp4=1", "2.ts?mp4=1", "3.ts?mp4=1"]


# ---------------------------------------------------------------- with ffmpeg itself

def _box(b: bytes, *path: bytes) -> bytes:
    for name in path:
        b = next(b[a + 8:e] for kind, a, e in iptv._boxes(b) if kind == name)
    return b


@pytest.fixture(scope="module")
def pieces(tmp_path_factory):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("needs ffmpeg")
    d = tmp_path_factory.mktemp("ts")
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "6", "-c:v", "libx264", "-preset", "ultrafast",
                    "-bf", "2", "-g", "25", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-output_ts_offset", "80000",
                    "-f", "hls", "-hls_time", "2", "-hls_list_size", "0", "-hls_segment_filename", str(d / "s%d.ts"), str(d / "x.m3u8")],
                   check=True)
    return [d / f"s{k}.ts" for k in range(3)]


def _first(path, stream: str, what: str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", f"packet={what}", "-of", "csv=p=0",
                          str(path)], capture_output=True, text=True, check=True).stdout
    return float(out.split()[0].strip(","))


def test_a_piece_becomes_mp4_with_its_own_timestamps(pieces):
    init, rest = iptv.ts_to_mp4(pieces[1].read_bytes())
    assert [k for k, _, _ in iptv._boxes(init)] == [b"ftyp", b"moov"]
    kinds = [k for k, _, _ in iptv._boxes(rest)]
    assert kinds[0] == b"moof" and set(kinds) == {b"moof", b"mdat"}
    assert b"avcC" in init and b"\x05\x80\x80\x80" in init[init.find(b"esds"):]  # the sound's decoder settings are there
    assert b"elst" not in init  # (a browser pays no heed to edit lists: the times must be right without one)
    # the first fragment's decode time is the piece's own first one (track 1 is the picture, on a 90 kHz clock)
    traf = _box(rest, b"moof", b"traf")
    tfdt = _box(traf, b"tfdt")
    when = int.from_bytes(tfdt[4:12], "big") if tfdt[0] == 1 else int.from_bytes(tfdt[4:8], "big")
    assert when / 90000 == pytest.approx(_first(pieces[1], "v:0", "dts_time"), abs=0.001)
    assert when / 90000 > 80000


def test_pieces_of_one_stream_share_a_header(pieces):
    a, b = (iptv.ts_to_mp4(p.read_bytes())[0] for p in pieces[:2])
    assert iptv.mp4_signature(a) == iptv.mp4_signature(b) and len(iptv.mp4_signature(a)) >= 4


def test_an_empty_byte_after_the_pictures_settings_is_not_another_header():
    box = lambda pps: b"\x01M@\x0c\xff\xe1\x00\x03gM@\x01" + len(pps).to_bytes(2, "big") + pps
    init = lambda pps: (len(box(pps)) + 8).to_bytes(4, "big") + b"avcC" + box(pps)
    sig = lambda pps: iptv.mp4_signature(init(pps))
    assert sig(b"h\xce\x0f\xc8") == sig(b"h\xce\x0f\xc8\0") != sig(b"h\xce\x0f\xc9")


def test_another_picture_size_is_another_header(pieces, tmp_path):
    other = tmp_path / "o.ts"
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "1", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-f", "mpegts", str(other)], check=True)
    assert iptv.mp4_signature(iptv.ts_to_mp4(other.read_bytes())[0]) != iptv.mp4_signature(iptv.ts_to_mp4(pieces[0].read_bytes())[0])


def test_sound_that_isnt_aac_is_made_aac(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    f = tmp_path / "mp2.ts"
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "1", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "ac3", "-f", "mpegts", str(f)], check=True)
    init, rest = iptv.ts_to_mp4(f.read_bytes())
    assert b"mp4a" in init and b"ac-3" not in init and rest[4:8] == b"moof"


def test_what_isnt_video_says_so():
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    with pytest.raises(RuntimeError):
        iptv.ts_to_mp4(b"<html>not a stream</html>" * 100)


# ---------------------------------------------------------------- made as it arrives

def _arrive(url: str, data: bytes, step: int = 20000, pause: float = 0.03, fail_at: int = -1) -> "iptv._Flow":
    """A download in progress, as _segs_ahead leaves it."""
    flow = iptv._arriving[url] = iptv._Flow()
    flow.begun = True

    def come():
        for k in range(0, len(data), step):
            if 0 <= fail_at <= k:
                return flow.end(OSError("the provider hung up"))
            flow.add(data[k:k + step])
            time.sleep(pause)
        flow.end()
    threading.Thread(target=come, daemon=True).start()
    return flow


def test_a_piece_still_arriving_is_sent_as_it_is_made(pieces):
    ts = pieces[1].read_bytes()
    whole = iptv.ts_to_mp4(ts)
    _arrive("u1", ts)
    iptv._mp4_state(CID, "index")["seed"] = ("u1", lambda: ts)
    t0 = time.time()
    init = iptv.mp4_init(CID, "index")
    head_at = time.time() - t0
    coming = iptv.mp4_piece_coming(CID, "index", "u1", lambda: ts)
    got, first_at = [], None
    for part in coming:
        first_at = first_at or time.time() - t0
        got.append(part)
    all_at = time.time() - t0
    # the same picture and sound, byte for byte, as made whole (the header, which isn't sent twice, says the same
    # to a decoder: only the bit rates it mentions may differ)
    assert b"".join(got) == whole[1] and iptv.mp4_signature(init) == iptv.mp4_signature(whole[0]) and len(init) == len(whole[0])
    assert head_at < all_at and first_at < all_at          # ... and not held back until the last of them
    # afterwards it is there whole, for anyone who asks again; nothing is made twice
    assert iptv.mp4_piece_coming(CID, "index", "u1", lambda: ts) is None
    assert iptv.mp4_piece(CID, "index", "u1", lambda: 1 / 0) == whole[1]


def test_a_header_without_the_sound_is_not_used(pieces, monkeypatch):
    """Looking at less of the piece before beginning, ffmpeg may miss a track: then the piece is made whole."""
    ts = pieces[1].read_bytes()
    monkeypatch.setattr(iptv, "_MP4_SOON", iptv._MP4_IN[:5] + ["-an"] + iptv._MP4_IN[5:])  # (as if the sound wasn't found)
    _arrive("u6", ts)
    t0 = time.time()
    assert iptv.mp4_piece_coming(CID, "index", "u6", lambda: ts) is None
    assert time.time() - t0 < 6 and CID in iptv._flow_bad  # (seen at once, not after waiting for an ffmpeg nobody reads)
    assert iptv.mp4_piece(CID, "index", "u6", lambda: ts) == b"".join(iptv.ts_to_mp4(ts))


def test_a_piece_that_is_here_already_is_made_whole(pieces, monkeypatch):
    ts = pieces[0].read_bytes()
    flow = iptv._arriving["u2"] = iptv._Flow()
    flow.add(ts), flow.end()  # fetched ahead, and finished
    assert iptv.mp4_piece_coming(CID, "index", "u2", lambda: ts) is None
    assert iptv.mp4_piece(CID, "index", "u2", lambda: ts) == b"".join(iptv.ts_to_mp4(ts))  # (no shared header known: its own)


def test_a_download_that_breaks_off_cuts_the_answer_and_is_made_whole_when_asked_again(pieces):
    ts = pieces[1].read_bytes()
    _arrive("u3", ts, fail_at=len(ts) // 2)
    coming = iptv.mp4_piece_coming(CID, "index", "u3", lambda: ts)
    if coming is not None:  # (the header was there before it broke)
        with pytest.raises(RuntimeError):
            b"".join(coming)
    assert CID not in iptv._flow_bad  # the provider's fault, not this way of making it
    assert iptv._as_mp4("u3", lambda: ts, CID) == iptv.ts_to_mp4(ts)


def test_what_cannot_be_copied_as_it_arrives_is_made_whole_and_remembered(monkeypatch):
    junk = b"<html>not a stream</html>" * 400
    made = []
    monkeypatch.setattr(iptv, "ts_to_mp4", lambda ts: made.append(len(ts)) or (b"HEAD", b"rest"))
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    _arrive("u4", junk, pause=0.005)
    assert iptv.mp4_piece_coming(CID, "index", "u4", lambda: junk) is None
    assert iptv.mp4_piece(CID, "index", "u4", lambda: junk) == b"HEADrest" and made == [len(junk)]
    assert CID in iptv._flow_bad
    _arrive("u5", junk, pause=0.005)
    assert iptv._mp4_flowing("u5", CID, lambda: junk) is None  # the next ones are made whole from the start


def test_a_piece_whose_download_waits_its_turn_is_not_followed(pieces):
    """The second piece fetched ahead begins when the first is here: following it would be waiting twice."""
    ts = pieces[0].read_bytes()
    iptv._arriving["u7"] = iptv._Flow()  # (made when its download was queued; not begun)
    assert iptv._mp4_flowing("u7", CID, lambda: ts) is None
    assert iptv.mp4_piece(CID, "index", "u7", lambda: ts) == b"".join(iptv.ts_to_mp4(ts))


def test_a_provider_that_fails_is_not_taken_for_a_piece_that_cannot_be_mp4(pieces):
    """The download breaks, and so does fetching it again: who waits is told that, not "it can't be made MP4"
    (which would give the TV the format it cannot keep up with for ten minutes)."""
    import httpx
    ts = pieces[1].read_bytes()
    _arrive("u8", ts, fail_at=len(ts) // 2)

    def gone():
        raise httpx.ConnectError("the provider hung up")
    with pytest.raises(httpx.ConnectError):
        iptv._as_mp4("u8", gone, CID)
    assert CID not in iptv._flow_bad and "u8" not in iptv._mp4_made and "u8" not in iptv._arriving


def test_what_was_fetched_ahead_and_never_asked_for_is_let_go():
    old = iptv._arriving["u9"] = iptv._Flow()
    old.add(b"x" * 1000), old.end()
    old.made -= iptv.AHEAD_SEG + 1
    iptv._ahead_seg["u9"] = (time.time() - iptv.AHEAD_SEG - 1, None)
    iptv._arriving["u10"] = iptv._Flow()
    iptv._ahead_swept()
    assert "u9" not in iptv._arriving and "u9" not in iptv._ahead_seg and "u10" in iptv._arriving
