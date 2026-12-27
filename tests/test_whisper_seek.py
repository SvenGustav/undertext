"""English for a programme started partway in: ffmpeg gets a playlist that begins there, as some versions never
find the place in SVT's encrypted audio when told to seek."""
import functools
import http.server
import shutil
import subprocess
import threading

import numpy as np
import pytest

from app import whisper_live as W

BASE = "https://svt.example/a/audio.m3u8"
SVT = """#EXTM3U
#EXT-X-VERSION:6
#EXT-X-PLAYLIST-TYPE:VOD
#EXT-X-TARGETDURATION:4
#EXT-X-MEDIA-SEQUENCE:0
#EXT-X-MAP:URI="init.mp4"
#EXTINF:3.84,
#EXT-X-KEY:METHOD=AES-128,URI="https://keys.example/k?s=1"
1.mp4
#EXTINF:3.84,
2.mp4
#EXTINF:3.84,
3.mp4
#EXTINF:1.68,
4.mp4
#EXT-X-ENDLIST
"""


def test_the_cut_playlist_keeps_numbers_key_and_header():
    text, into = W.cut_playlist(SVT, BASE, 8.0)
    lines = text.splitlines()
    assert abs(into - 0.32) < 1e-6
    assert "#EXT-X-MEDIA-SEQUENCE:2" in lines  # (the number unlocks the piece)
    header = lines.index('#EXT-X-MAP:URI="https://svt.example/a/init.mp4"')
    key = lines.index('#EXT-X-KEY:METHOD=AES-128,URI="https://keys.example/k?s=1"')
    assert header < key < lines.index("https://svt.example/a/3.mp4")  # the header isn't encrypted: before the key
    assert [ln for ln in lines if not ln.startswith("#")] == ["https://svt.example/a/3.mp4", "https://svt.example/a/4.mp4"]
    assert lines[-1] == "#EXT-X-ENDLIST"


def test_the_first_piece_has_its_key_once():
    text, into = W.cut_playlist(SVT, BASE, 1.0)
    assert into == 1.0 and text.count("#EXT-X-KEY") == 1 and text.count("#EXT-X-MAP") == 1


def test_past_the_end_is_the_last_piece():
    text, into = W.cut_playlist(SVT, BASE, 100.0)
    assert "4.mp4" in text and "3.mp4" not in text and into > 1.68


def test_what_cannot_be_cut_is_left_alone():
    assert W.cut_playlist(SVT.replace("#EXT-X-ENDLIST\n", ""), BASE, 5) is None
    assert W.cut_playlist(SVT.replace("2.mp4", "#EXT-X-BYTERANGE:100@0\n2.mp4"), BASE, 5) is None


def test_ffmpeg_seeks_itself_when_the_playlist_is_out_of_reach(monkeypatch):
    def fail(*a, **k):
        raise OSError("no network")
    monkeypatch.setattr(W.net, "get", fail)
    assert W.source(BASE, 60.0) == (["-ss", "60.00", "-i", BASE], None)
    assert W.source(BASE, 0.0) == (["-ss", "0.00", "-i", BASE], None)  # from the start nothing is fetched
    film = "http://127.0.0.1:8000/iptv/v/x/audio.m3u8"
    assert W.source(film, 60.0) == (W.seek(film, 60.0) + ["-i", film], None)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_encrypted_audio_is_heard_from_the_middle(tmp_path):
    """Each 4 s has its own tone: started at 9 s, the first tone must be the third, changing at 12 s."""
    (tmp_path / "k.bin").write_bytes(bytes(range(16)))
    tones = "+".join(f"between(t,{4 * i},{4 * i + 3.9999})*sin(2*PI*{400 + 200 * i}*t)" for i in range(5))
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path)))
    url = f"http://127.0.0.1:{server.server_port}/"
    (tmp_path / "info").write_text(f"{url}k.bin\n{(tmp_path / 'k.bin').as_posix()}\n")  # no IV: the number is used
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"aevalsrc='{tones}':d=20:s=48000",
                    "-c:a", "aac", "-f", "hls", "-hls_time", "4", "-hls_playlist_type", "vod", "-hls_key_info_file", "info",
                    "-hls_segment_filename", "p%d.ts", "a.m3u8"], check=True, cwd=tmp_path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    made = None
    try:
        read, made = W.source(url + "a.m3u8", 9.0)
        assert made
        raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error"] + read
                             + ["-vn", "-ac", "1", "-ar", str(W.SR), "-f", "f32le", "-"], capture_output=True, timeout=60).stdout
    finally:
        server.shutdown()
        W._forget(made)
    audio = np.frombuffer(raw, dtype=np.float32)
    assert abs(len(audio) / W.SR - 11) < 0.3

    def tone(t):
        x = audio[int(t * W.SR): int((t + 0.5) * W.SR)]
        return np.fft.rfftfreq(len(x), 1 / W.SR)[int(np.argmax(np.abs(np.fft.rfft(x))))]
    assert abs(tone(2.0) - 800) < 10 and abs(tone(3.3) - 1000) < 10
