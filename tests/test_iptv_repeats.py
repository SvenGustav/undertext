"""A channel whose list sends the same seconds twice (app/iptv_repeats.py), and the copy named instead."""
import shutil
import subprocess
import threading
import time

import numpy as np
import pytest

from app import iptv, iptv_repeats as rep

SR = rep.SR


def _speech(seconds: float, seed: int = 1) -> np.ndarray:
    """Sound that never says the same twice: noise that comes and goes."""
    r = np.random.default_rng(seed)
    n = int(seconds * SR)
    loud = np.repeat(r.uniform(0.02, 0.3, n // 800 + 1), 800)[:n]
    return (r.normal(0, 1, n) * loud).astype(np.float32)


def test_sound_that_goes_on_is_no_repeat():
    s = _speech(36)
    assert rep.heard_again(s[24 * SR:], s[:24 * SR]) is None


@pytest.mark.parametrize("into,back,long", [(0, 7.68, 7.68), (3, 11.5, 6.0)])
def test_a_stretch_heard_twice_is_found_with_its_place_and_length(into, back, long):
    before, rest = _speech(19), _speech(12, 2)
    new = rest.copy()
    whole = np.concatenate([before, new])
    a = len(before) + int(into * SR)
    whole[a:a + int(long * SR)] = whole[a - int(back * SR):a - int(back * SR) + int(long * SR)] + np.random.default_rng(3).normal(0, 0.002, int(long * SR))
    at, lasts, was = rep.heard_again(whole[len(before):].astype(np.float32), before)
    assert abs(at - into) <= 1 and lasts >= 4 and abs(was - back) < 0.01


def test_silence_and_a_word_said_again_are_no_repeat():
    assert rep.heard_again(np.zeros(12 * SR, np.float32), np.zeros(19 * SR, np.float32)) is None
    before, new = _speech(19), _speech(12, 2)
    new[SR:SR * 3] = before[SR * 5:SR * 7]  # two seconds: a jingle
    assert rep.heard_again(new, before) is None


def test_the_picture_has_to_agree_and_to_move():
    r = np.random.default_rng(5)
    film = r.integers(0, 255, (300, 576)).astype(np.int16)
    before, again = film[:200], np.concatenate([film[120:200], film[200:240]])
    assert rep.seen_again(again, before, 0.0, 7.0, 8.0)
    assert not rep.seen_again(film[200:300], before, 0.0, 7.0, 8.0)       # the same song over other pictures
    still = np.full((300, 576), 90, np.int16)
    assert not rep.seen_again(still[200:], still[:200], 0.0, 7.0, 8.0)    # a sign with a hum


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_real_pieces_sent_twice_with_new_timestamps(tmp_path):
    def piece(at: float, long: float, stamp: float) -> bytes:
        return subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25", "-f", "lavfi", "-i",
                               "anoisesrc=r=48000:seed=7:a=0.4,volume='0.2+0.8*abs(sin(t*t))':eval=frame", "-ss", str(at), "-t", str(long),
                               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-output_ts_offset", str(stamp), "-f", "mpegts", "pipe:1"],
                              capture_output=True, check=True).stdout
    w = rep.Watch()
    assert w.piece(1, piece(0, 8, 100)) == 0
    assert w.piece(2, piece(8, 8, 108)) == 0
    assert abs(w.piece(3, piece(8, 12, 116)) - 8) < 0.1  # the second one's eight seconds again, and on
    assert w.piece(4, piece(20, 8, 128)) == 0 and w.lately() == 1


@pytest.fixture
def tv4(monkeypatch):
    chs = {k: {"id": k, "name": "TV4", "group": "", "source": s, "url": "u", "headers": {}} for k, s in
           (("iptv-00000000a1", "l1"), ("iptv-00000000a2", "l1"), ("iptv-00000000b1", "l2"))}
    monkeypatch.setattr(iptv, "channels", chs)
    monkeypatch.setattr(iptv, "_repeats", {})
    monkeypatch.setattr(iptv, "_shared", {})
    monkeypatch.setattr(iptv, "_pieces_of", {})
    monkeypatch.setattr(iptv, "api_channel", lambda cid: {"copies": [{"id": k, "label": k[-2:], "drm": False} | ({"down": True} if k in down else {}) for k in chs]})
    down: set = set()
    return down


def _had(numbers) -> None:
    text = "\n".join(["#EXTM3U", "#EXT-X-TARGETDURATION:12", f"#EXT-X-MEDIA-SEQUENCE:{numbers[0]}"] + [f"#EXTINF:12,\np{n}.ts" for n in numbers])
    iptv.rewrite("iptv-00000000a1", text, "https://o.example/x.m3u8", {})
    for n in numbers:
        e = iptv._shared["https://o.example/p%d.ts" % n] = {"t": time.time(), "done": threading.Event(), "data": b"%d" % n}
        e["done"].set()


def test_the_player_is_told_of_another_copy_after_the_second_jump(tv4, monkeypatch):
    seen = []

    def piece(self, number, data):
        seen.append(number)
        self.done = number
        if number in (12, 14):
            self.times.append(time.time())
            return 7.7
        return 0.0
    monkeypatch.setattr(rep.Watch, "piece", piece)
    _had([10, 11, 12, 13])
    assert iptv.api_repeats("iptv-00000000a1") == {"times": 1, "to": None}
    _had([12, 13, 14])
    assert iptv.api_repeats("iptv-00000000a1")["to"]["id"] == "iptv-00000000b1"  # (the other list's)
    assert seen == [10, 11, 12, 13, 14]  # each once
    assert iptv.api_repeats("iptv-00000000a1", tried="iptv-00000000a1,iptv-00000000b1")["to"]["id"] == "iptv-00000000a2"
    tv4.update({"iptv-00000000a2", "iptv-00000000b1"})  # not answering, or playing on another screen
    assert iptv.api_repeats("iptv-00000000a1") == {"times": 2, "to": None}


def test_a_piece_nobody_has_had_is_not_asked_of_the_list(tv4, monkeypatch):
    monkeypatch.setattr(iptv, "_fetch_bytes", lambda *a: pytest.fail("asked the list"))
    _had([10, 11])
    iptv._shared.clear()
    assert iptv.api_repeats("iptv-00000000a1") == {"times": 0, "to": None}
