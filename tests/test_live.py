"""Offline tests for live-channel subtitles: playlist parsing and wall-clock timing."""
import time

import numpy as np

from app import live_channel as lc
from app.whisper_live import SR

T0 = 1_800_000_000.0  # some wall-clock second


def playlist(first_seq: int, n: int, dur: float = 3.2) -> str:
    lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:4", f"#EXT-X-MEDIA-SEQUENCE:{first_seq}", '#EXT-X-MAP:URI="init.mp4"']
    for i in range(n):
        seq = first_seq + i
        t = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(T0 + (seq - 100) * dur))
        frac = f"{(T0 + (seq - 100) * dur) % 1:.1f}"[1:]
        lines += [f"#EXT-X-PROGRAM-DATE-TIME:{t}{frac}Z", f"#EXTINF:{dur},", f"a-{seq}.mp4"]
    return "\n".join(lines)


def test_parse_media_playlist():
    init, segs = lc.parse_media_playlist(playlist(100, 3), "https://x/l/a.m3u8")
    assert init == "https://x/l/init.mp4"
    assert [s.seq for s in segs] == [100, 101, 102]
    assert segs[0].url == "https://x/l/a-100.mp4"
    assert abs(segs[0].start - T0) < 0.01 and abs(segs[2].start - (T0 + 6.4)) < 0.01


class FakeResp:
    def __init__(self, text="", content=b""):
        self.text, self.content = text, content


def test_live_cues_are_wall_clock(monkeypatch):
    """Cues come out in Unix seconds, matching the segments' PROGRAM-DATE-TIME."""
    state = {"first": 100}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            if url.endswith(".m3u8"):
                state["first"] += 1  # the window slides a segment per refresh
                return FakeResp(text=playlist(state["first"], 8))
            seq = url.rsplit("-", 1)[-1].split(".")[0]
            return FakeResp(content=(seq + ",").encode() if seq.isdigit() else b"")

    def fake_decode(data):  # 3.2 s of audio per fragment
        n = data.count(b",")
        return np.random.default_rng(0).normal(0, 0.1, int(n * 3.2 * SR)).astype(np.float32)

    def fake_translate(chunk, offset, language="sv"):
        return [{"s": offset + 0.5, "e": offset + 2.0, "t": "hello"}]

    monkeypatch.setattr(lc.httpx, "Client", FakeClient)
    monkeypatch.setattr(lc, "live_audio_url", lambda ch: "https://x/l/a.m3u8")
    monkeypatch.setattr(lc, "decode", fake_decode)
    monkeypatch.setattr(lc, "translate", fake_translate)
    monkeypatch.setattr(lc, "detect", lambda chunk: {"sv": 0.9})
    monkeypatch.setattr(lc, "get_model", lambda: None)

    ch = lc.LiveChannel("ch-test")
    viewer = T0 + 4 * 3.2 + 1.0  # inside segment 104
    ch.ensure(viewer)
    deadline = time.time() + 10
    while time.time() < deadline and not (ch.covered and ch.covered[-1][1] > viewer + 20):
        time.sleep(0.05)
    ch.stop()
    snap = ch.snapshot()
    assert snap["error"] is None
    a, b = snap["covered"][0]
    # Starts at the segment the viewer is in, and is one unbroken stretch.
    assert abs(a - (T0 + 4 * 3.2)) < 0.01
    assert len(snap["covered"]) == 1 and b > viewer + 20
    # Every cue sits 0.5 s into a chunk, and chunks tile the stretch without gaps.
    starts = [c["s"] - 0.5 for c in snap["cues"]]
    assert abs(starts[0] - a) < 0.01
    lengths = np.diff(starts)
    assert all(lc.LO - 0.01 <= x <= lc.HI + 0.01 for x in lengths)


def test_locate_finds_broadcast_start():
    """A subtitle file (23.976 fps, shown at 25 fps on TV) placed against three minutes of live
    Whisper lines in wall-clock time, starting from a guess five minutes off. Whisper's English
    only shares some words with the file's."""
    import random
    from app import subtitles as S
    rnd = random.Random(3)
    vocab = [f"word{i}" for i in range(3000)]
    t, prog = 10.0, []
    for i in range(900):
        t += rnd.uniform(0.8, 7.0)
        d = rnd.uniform(1.0, 4.0)
        prog.append({"s": t, "e": t + d, "t": " ".join(rnd.sample(vocab, 6))})
        t += d
    start, scale = 1_797_000_000.0, 25 / 23.976
    live = []
    for c in prog:
        if 3000 < c["s"] * scale < 3180 and rnd.random() > 0.2:
            said = c["t"].split()[:3] + rnd.sample(vocab, 3)  # half the words differ
            live.append({"s": c["s"] * scale + start + rnd.uniform(-0.3, 0.3), "e": c["e"] * scale + start, "t": " ".join(said)})
    r = S.locate(live, prog, start - 300, start + 300)
    assert abs(r["offset"] - start) < 0.5 and r["scale"] == scale and r["ratio"] > 3 and r["lines"] >= 6
    other = [{"s": c["s"], "e": c["e"], "t": " ".join(rnd.sample(vocab, 6))} for c in live]  # another programme
    r = S.locate(other, prog, start - 300, start + 300)
    assert r["ratio"] < 3 or r["lines"] < 6


def test_language_guess_needs_several_clear_chunks():
    from app.whisper_live import LanguageGuess
    g = LanguageGuess()
    g.add({"no": 0.7, "sv": 0.3})  # one short Swedish chunk taken for Norwegian: still Swedish
    assert g.current == "sv"
    for _ in range(3):
        g.add({"fr": 0.95, "sv": 0.02})
    assert g.current == "fr"
    for _ in range(3):
        g.add({"sv": 0.9})
    assert g.current == "sv"
