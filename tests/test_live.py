"""Offline tests for live-channel subtitles: playlist parsing and wall-clock timing."""
import threading
import time

import numpy as np
import pytest

from app import live_captions as caps
from app import live_channel as lc
from app.whisper_live import SR

T0 = 1_800_000_000.0  # some wall-clock second


@pytest.fixture(autouse=True)
def _no_captions_asked_for(monkeypatch):
    """(No test asks SVT for a channel's captions, or starts the translation models.)"""
    monkeypatch.setattr(caps, "caption_url", lambda channel: None)
    monkeypatch.setattr(caps.hymt, "available", lambda: False)
    monkeypatch.setattr(caps.translators, "available", lambda: True)
    monkeypatch.setattr(caps.translators, "_sentences", lambda texts: ["EN " + t for t in texts])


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
        self.text, self.content, self.status_code = text, content, 200


@pytest.mark.parametrize("breaks, slow", [((), 0), (("105", "107"), 0), ((), 16)])
def test_live_cues_are_wall_clock(monkeypatch, breaks, slow):
    """Cues come out in Unix seconds, matching the segments' PROGRAM-DATE-TIME.
    breaks: pieces that break off once (asked for again). slow: s the picture moves on while a chunk is worked on."""
    state = {"first": 100}
    early = []  # how long before the picture each chunk that was worked on ends

    broken = []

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
            if seq in breaks and seq not in broken:
                broken.append(seq)
                raise lc.httpx.RemoteProtocolError("peer closed connection")
            return FakeResp(content=(seq + ",").encode() if seq.isdigit() else b"")

    def fake_decode(data):  # 3.2 s of audio per fragment
        n = data.count(b",")
        return np.random.default_rng(0).normal(0, 0.1, int(n * 3.2 * SR)).astype(np.float32)

    def fake_translate(chunk, offset, language="sv", quick=False):
        early.append(offset + len(chunk) / SR - ch.last_pos)
        ch.last_pos += slow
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
    assert snap["error"] is None and broken == list(breaks)
    a, b = snap["covered"][0]
    # Starts at the segment the viewer is in, and is one unbroken stretch.
    assert abs(a - (T0 + 4 * 3.2)) < 0.01
    assert early and min(early) > 0  # nothing the picture has already passed is worked on
    if slow:
        assert len(snap["covered"]) > 1  # it left some out, and went on with what is still to come
        return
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


# ---------------------------------------------------------------- SVT's own captions, translated

def vtt(*cues) -> str:
    def stamp(t):
        return "%d:%02d:%02d.%03d" % (t // 3600, t % 3600 // 60, t % 60, round(t % 1 * 1000))
    return "WEBVTT\r\nX-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000\r\n\r\n" + "".join(
        f"{stamp(s)} --> {stamp(e)} align:start position:21% line:14\r\n{t}\r\n\r\n" for s, e, t in cues)


def test_captions_are_read_on_the_broadcasts_clock():
    """A caption's time is on the stream's clock, which starts piece N at (N - 1) x 3.2 s; the playlist says
    the wall-clock time of the piece. A caption that runs over two pieces comes as two parts: it is one line."""
    assert caps.parse(vtt((2773846.4, 2773847.44, "<c.vit>Välkomna\u200b till Rapport!</c>\r\nStatsministern säger"))) == [
        (2773846.4, 2773847.44, "Välkomna till Rapport!\nStatsministern säger")]
    c = caps.Captions("ch-test")
    seq, dur = 500, 3.2
    base = (seq - 1) * dur
    assert c.take(seq, T0, dur, vtt((base + 1.0, base + 3.2, "Välkomna till Rapport!")))
    assert not c.take(seq + 1, T0 + dur, dur, vtt((base + 3.2, base + 4.5, "Välkomna till Rapport!")))   # the rest of it
    assert c.take(seq + 1, T0 + dur, dur, vtt((base + 4.6, base + 6.4, "Statsministern säger")))
    assert [(round(x["s"] - T0, 2), round(x["e"] - T0, 2), x["t"]) for x in c.sv] == [
        (1.0, 4.5, "Välkomna till Rapport!"), (4.6, 6.4, "Statsministern säger")]
    assert c.read_to == T0 + 2 * dur
    # a piece whose times are on some other clock is left alone, and after five of them the captions are not used
    for k in range(5):
        assert not c.take(seq + 2 + k, T0 + 9, dur, vtt((12.0, 13.0, "Fel klocka")))
    assert len(c.sv) == 2 and c.off and not c.flowing(T0 + 5)


def test_captions_are_translated_a_sentence_at_a_time_and_hymt_replaces_opus(monkeypatch):
    c = caps.Captions("ch-test")
    dur, seq = 3.2, 500
    base = (seq - 1) * dur
    c.take(seq, T0, dur, vtt((base + 0.2, base + 1.6, "Statsministern säger"), (base + 1.7, base + 3.2, "att de ska förhandla.")))
    c.translate()
    assert [x["t"] for x in c.cues()] and " ".join(x["t"].replace("\n", " ") for x in c.cues()) == "EN Statsministern säger att de ska förhandla."
    assert c.cues()[0]["s"] == T0 + 0.2                      # the caption's own times
    v = c.version
    asked = []
    monkeypatch.setattr(caps.hymt, "available", lambda: True)
    monkeypatch.setattr(caps.hymt, "skip", lambda t: False)

    def hy(texts, idx, about):
        asked.append((list(idx), about))
        return {u: "The prime minister says that they will negotiate." for u in idx}
    monkeypatch.setattr(caps.hymt, "translate", hy)
    c.about = "Rapport"

    class Once:  # (one round of the loop)
        n = 0

        def wait(self, s):
            self.n += 1
            return self.n > 1
    c.better(Once())
    assert asked == [([0], "Rapport")] and c.version > v
    assert " ".join(x["t"].replace("\n", " ") for x in c.cues()) == "The prime minister says that they will negotiate."
    c.better(Once())
    assert len(asked) == 1                                   # a sentence is asked for once


def test_a_captioned_programme_is_not_listened_to_and_an_uncaptioned_one_is(monkeypatch):
    """Where the programme has SVT's captions, Whisper isn't asked (song took it 20 s for 7 s, and the picture
    was stopped to wait for the lines); 40 s after the last caption it listens again."""
    heard = []
    monkeypatch.setattr(lc, "detect", lambda chunk: {"sv": 0.9})
    monkeypatch.setattr(lc, "translate", lambda chunk, offset, language="sv", quick=False: (heard.append(offset), [{"s": offset + 1, "e": offset + 3, "t": "whisper heard this"}])[1])
    ch = lc.LiveChannel("ch-test")
    stop, dur, seq = threading.Event(), 3.2, 500
    base = (seq - 1) * dur
    chunk = np.zeros(int(6 * SR), dtype=np.float32)
    ch._add(chunk, T0 - 30, stop)                            # before anything is known of its captions
    assert heard == [T0 - 30] and ch.snapshot()["source"] == "whisper"
    ch.caps.take(seq, T0, dur, vtt((base + 0.5, base + 3.0, "Hej och välkomna.")))
    ch.caps.take(seq + 1, T0 + dur, dur, vtt((base + 3.4, base + 6.0, "Nu börjar vi.")))
    ch.caps.translate()
    ch._add(chunk, T0, stop)
    ch._add(chunk, T0 + 6, stop)
    assert heard == [T0 - 30] and ch.covered[-1] == [T0, T0 + 12]   # counted as done, with nothing asked of Whisper
    ch.last_pos = T0 + 2
    snap = ch.snapshot()
    assert snap["source"] == "translated" and [c["t"] for c in snap["cues"]] == ["whisper heard this", "EN Hej och välkomna.", "EN Nu börjar vi."]
    # Whisper's line for what a caption says too is left out
    with ch._lock:
        ch.cues.append({"s": T0 - 1.0, "e": T0 + 0.4, "t": "Hello and welcome"})
    assert "Hello and welcome" not in [c["t"] for c in ch.snapshot()["cues"]]
    # the captions end (another programme): 40 s later Whisper listens again
    for k in range(2, 30):
        ch.caps.take(seq + k, T0 + k * dur, dur, vtt())
    ch._add(chunk, T0 + 30, stop)
    assert heard == [T0 - 30]
    ch._add(chunk, T0 + 60, stop)
    assert heard == [T0 - 30, T0 + 60]
    # and captions that stopped being read speak for nothing
    ch.caps.take(seq + 40, T0 + 40 * dur, dur, vtt((base + 40 * dur + 1, base + 40 * dur + 3, "Ny text.")))
    assert ch.caps.flowing(T0 + 40 * dur + 5) and not ch.caps.flowing(T0 + 40 * dur + 60)


def test_captions_typed_as_it_is_said_are_left_to_whisper():
    """The weather, an interview: the track's line grows a word at a time, late and rough. Those aren't
    translated, and Whisper listens, as it does for SVT Play's own live-written lines."""
    c = caps.Captions("ch-test")
    dur, seq = 3.2, 500
    base = (seq - 1) * dur
    c.take(seq, T0, dur, vtt((base + 0.2, base + 3.0, "Här kommer vädret.")))            # prepared: whole at once
    c.translate()
    assert c.flowing(T0 + 2) and [x["t"] for x in c.cues()] == ["EN Här kommer vädret."]
    c.take(seq + 1, T0 + dur, dur, vtt((base + 3.3, base + 3.6, "slingrar sig upp"), (base + 3.6, base + 4.0, "slingrar sig upp över"),
                                       (base + 4.0, base + 4.4, "slingrar sig upp över hela"), (base + 4.5, base + 4.8, "Norrlandskusten. Det är"),
                                       (base + 4.8, base + 6.4, "Norrlandskusten. Det är fukt")))
    c.translate()
    assert [x.get("typed", False) for x in c.sv] == [False, True, True]
    assert [x["t"] for x in c.cues()] == ["EN Här kommer vädret."]        # the typed ones aren't shown
    assert not c.flowing(T0 + 5) and not c.flowing(T0 + 30)                # Whisper listens
    for k in range(2, 20):
        c.take(seq + k, T0 + k * dur, dur, vtt())
    k = 20
    c.take(seq + k, T0 + k * dur, dur, vtt((base + k * dur + 0.2, base + k * dur + 3.0, "Nu till sporten.")))
    assert c.flowing(T0 + k * dur + 2)                                      # prepared ones again, the typed 40 s gone


def test_captions_that_scroll_up_as_they_are_typed_are_left_to_whisper():
    """Another way of typing live: two lines, and each new caption moves its bottom line to the top."""
    c = caps.Captions("ch-test")
    dur, seq = 3.2, 700
    base = (seq - 1) * dur
    c.take(seq, T0, dur, vtt((base + 0.2, base + 1.5, "Det blåser upp\ni hela landet"),
                             (base + 1.5, base + 3.1, "i hela landet\nunder natten")))
    assert [x.get("typed", False) for x in c.sv] == [True]
    assert not c.flowing(T0 + 1)
    d = caps.Captions("ch-test")                                    # two prepared ones that only share a short line don't count
    d.take(seq, T0, dur, vtt((base + 0.2, base + 1.5, "-Ja.\n-Nej."), (base + 1.5, base + 3.1, "-Nej.\n-Kanske.")))
    assert [x.get("typed", False) for x in d.sv] == [False, False]
