"""An IPTV film's English keeps the pieces' clock when ffmpeg skips a piece (the transcriber reads the pieces the
player made; a missing one used to close up, putting every later line that much too early)."""
import json
import shutil
import subprocess
import threading

import numpy as np
import pytest

from app import whisper_live

FFMPEG = shutil.which("ffmpeg")


def make_pieces(d, n=5):
    """Pieces of 6 s on the film's clock (piece k starts at k * 6 + 1.4 s: MPEG-TS adds the 1.4), each a different tone."""
    for k in range(n):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency={300 + 100 * k}:duration=6",
                        "-c:a", "aac", "-output_ts_offset", f"{k * 6}", "-f", "mpegts", str(d / f"{k}.ts")], check=True)
    lines = ["#EXTM3U", "#EXT-X-VERSION:6", "#EXT-X-TARGETDURATION:6", "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-MEDIA-SEQUENCE:0"]
    for k in range(n):
        lines += ["#EXTINF:6.000,", f"{k}.ts"]
    (d / "p.m3u8").write_text("\n".join(lines + ["#EXT-X-ENDLIST", ""]))


def read(d, start, keep):
    url = str(d / "p.m3u8")
    cmd = (["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning", "-allowed_extensions", "ALL"]
           + whisper_live.seek("/iptv/v/x/audio.m3u8", start) + ["-i", url, "-vn", "-ac", "1", "-ar", str(whisper_live.SR)]
           + (whisper_live.keep_time("/iptv/v/x/audio.m3u8") if keep else []) + ["-f", "f32le", "-"])
    r = subprocess.run(cmd, capture_output=True, timeout=60)
    skipped = sorted({int(m.group(1)) for m in whisper_live._SKIPPED.finditer(r.stderr.decode("utf-8", "replace"))})
    return np.frombuffer(r.stdout[: len(r.stdout) // 4 * 4], dtype=np.float32), skipped


def tone_at(audio, t):
    """The loudest frequency in the half second from t."""
    sr = whisper_live.SR
    x = audio[int(t * sr): int((t + 0.5) * sr)]
    f = np.abs(np.fft.rfft(x))
    return float(np.fft.rfftfreq(len(x), 1 / sr)[int(np.argmax(f))])


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_a_missing_piece_becomes_silence_and_is_reported(tmp_path):
    make_pieces(tmp_path)
    (tmp_path / "2.ts").unlink()

    closed, _ = read(tmp_path, 0, keep=False)
    assert abs(len(closed) / whisper_live.SR - 24) < 0.5  # the old way: piece 3 heard at 12 s instead of 18 s

    audio, skipped = read(tmp_path, 0, keep=True)
    assert skipped == [2]
    assert abs(len(audio) / whisper_live.SR - 30) < 0.5
    assert abs(tone_at(audio, 6.5) - 400) < 10   # piece 1
    assert np.abs(audio[int(12.3 * 16000): int(17.7 * 16000)]).max() == 0  # piece 2: silence
    assert abs(tone_at(audio, 18.5) - 600) < 10  # piece 3, in its own place
    assert abs(tone_at(audio, 24.5) - 700) < 10


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_a_missing_first_piece_keeps_the_clock(tmp_path):
    make_pieces(tmp_path)
    (tmp_path / "0.ts").unlink()
    audio, skipped = read(tmp_path, 0, keep=True)
    assert skipped == [0]
    assert np.abs(audio[int(0.5 * 16000): int(5.7 * 16000)]).max() == 0  # (ffmpeg puts a 0.3 s scrap first)
    assert abs(tone_at(audio, 6.5) - 400) < 10   # piece 1 at 6 s, not at 0
    assert abs(tone_at(audio, 12.5) - 500) < 10


def test_only_iptv_films_are_padded():
    assert whisper_live.keep_time("http://127.0.0.1:8000/iptv/v/vod-1-m2/audio.m3u8")
    assert whisper_live.keep_time("https://svt-vod.example/abc/audio.m3u8") == []


def transcriber(tmp_path, url="http://127.0.0.1:8000/iptv/v/vod-1-m2/audio.m3u8"):
    return whisper_live.LiveTranscriber(url, tmp_path / "whisper.json", 60.0)


def test_skipped_pieces_are_not_counted_as_done(tmp_path):
    t = transcriber(tmp_path)
    t._add_covered(0, 30)
    t._uncover_skipped([2])
    assert t.covered == [[0, 12.0], [18.0, 30]]
    assert not t._is_covered(15)


def test_the_viewer_reaching_a_skipped_piece_starts_it_again(tmp_path, monkeypatch):
    t = transcriber(tmp_path)
    started = []
    monkeypatch.setattr(t, "_restart", lambda at: started.append(at))
    alive = threading.Event()
    th = threading.Thread(target=alive.wait, daemon=True)
    th.start()
    t._thread, t.worker_start, t.head, t._skipped = th, 0.0, 40.0, [2]
    t.ensure(8.0)
    assert started == []   # ahead of the viewer, nothing skipped there
    t.ensure(14.0)
    assert started == [13.0]
    t.ensure(14.5)
    assert started == [13.0]  # not again at once
    alive.set()


def test_english_made_before_the_fix_is_made_again(tmp_path):
    old = {"cues": [{"s": 1.0, "e": 2.0, "t": "Hi."}], "covered": [[0, 60]]}
    (tmp_path / "whisper.json").write_text(json.dumps(old))
    assert transcriber(tmp_path).cues == []
    assert transcriber(tmp_path, "https://svt-vod.example/abc/audio.m3u8").cues == old["cues"]  # SVT's never had pieces skipped

    t = transcriber(tmp_path)
    t.cues, t.covered = old["cues"], old["covered"]
    t._save_cache()
    assert transcriber(tmp_path).cues == old["cues"]
