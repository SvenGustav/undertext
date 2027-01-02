import pytest

from app import config, tiny_ear, translators, whisper_live as W

S = W.SR


@pytest.fixture
def ear(monkeypatch):
    """Speech at 1-4, 5-9 and 12-16 s; what TinyASR hears and which stretches are foreign are set by the test."""
    import faster_whisper.vad as vad
    d = {"speech": [(1, 4), (5, 9), (12, 16)], "heard": [], "foreign": lambda n: False, "whisper": []}
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *a: [{"start": a * S, "end": b * S} for a, b in d["speech"]])
    monkeypatch.setattr(tiny_ear, "on", lambda: True)
    monkeypatch.setattr(tiny_ear, "hear", lambda chunk: d["heard"])
    monkeypatch.setattr(tiny_ear, "foreign", lambda chunk: d["foreign"](round(len(chunk) / S)))
    monkeypatch.setattr(translators, "available", lambda: True)
    monkeypatch.setattr(translators, "run", lambda engine, cues: [{**c, "t": f"{engine}({c['t']})"} for c in cues])

    def whisper(chunk, offset, language="sv", quick=False, task="translate"):
        d["whisper"].append((round(offset, 1), round(len(chunk) / S, 1)))
        return [{"s": offset, "e": offset + 1, "t": "whisper"}]
    monkeypatch.setattr(W, "_by_whisper", whisper)
    return d


SOUND = W.np.zeros(20 * S, dtype=W.np.float32)


def test_words_become_lines():
    w = lambda t, s, e, **k: {"text": t, "start": s, "end": e} | k
    got = tiny_ear.lines([w("Hej", 0, .3), w("på", .3, .4), w("dig", .4, .6), w(".", .6, .6, join=True), w("Vad", .7, .9), w("gör", 2.5, 2.7), w(" ", 2.7, 2.7), w("du?", 2.7, 3)])
    assert [(c["s"], c["e"], c["t"]) for c in got] == [(0, .6, "Hej på dig."), (.7, .9, "Vad"), (2.5, 3, "gör du?")]
    long = tiny_ear.lines([w("ord", i, i + .9) for i in range(14)])
    assert len(long) == 3 and all(c["e"] - c["s"] <= 6.5 for c in long) and tiny_ear.lines([]) == []


def test_swedish_is_heard_by_tinyasr_and_the_rest_by_whisper(ear):
    ear["heard"] = [{"s": 1.1, "e": 3.9, "t": "Hej."}, {"s": 12.0, "e": 15.8, "t": "Hej då."}]
    got = W.translate(SOUND, 100.0)
    assert [(round(c["s"], 1), c["t"]) for c in got] == [(101.1, "opus(Hej.)"), (104.8, "whisper"), (112.0, "opus(Hej då.)")]
    assert ear["whisper"] == [(104.8, 4.4)]  # (only the stretch that was left out)
    ear["whisper"].clear()
    assert [c["t"] for c in W.translate(SOUND, 0.0, task="transcribe")] == ["Hej.", "whisper", "Hej då."]


def test_another_language_goes_to_whisper_and_what_tinyasr_made_of_it_is_dropped(ear):
    ear["heard"] = [{"s": 1.1, "e": 8.8, "t": "Hej."}, {"s": 12.0, "e": 15.8, "t": "Aj häv ö drim."}]
    ear["foreign"] = lambda seconds: seconds == 4  # (the stretch at 12-16 s: the two before it are one of 8)
    assert [c["t"] for c in W.translate(SOUND, 0.0)] == ["opus(Hej.)", "whisper"] and ear["whisper"] == [(11.8, 4.4)]


def test_whisper_does_it_all_when_tinyasr_cant(ear, monkeypatch):
    ear["heard"] = None
    W.translate(SOUND, 0.0)
    W.translate(SOUND, 0.0, "no")
    monkeypatch.setattr(translators, "available", lambda: False)  # (no opus-mt: no English from Swedish words)
    W.translate(SOUND, 0.0)
    assert ear["whisper"] == [(0.0, 20.0)] * 3
    ear["speech"], ear["whisper"] = [], []
    monkeypatch.setattr(translators, "available", lambda: True)
    assert W.translate(SOUND, 0.0) == [] and not ear["whisper"]  # silence


def test_when_it_is_used(monkeypatch, tmp_path):
    for n in ("LIB", "MODEL", "VAD", "LID"):
        monkeypatch.setattr(tiny_ear, n, tmp_path / n)
    monkeypatch.setattr(tiny_ear, "_broken", False)
    monkeypatch.setattr(config, "LIGHT", True)
    monkeypatch.setattr(config, "TINYASR", "auto")
    assert not tiny_ear.on()  # not installed
    for n in ("LIB", "MODEL", "VAD", "LID"):
        (tmp_path / n).write_bytes(b"not a library")
    assert tiny_ear.on()
    for light, setting, want in ((False, "auto", False), (False, "1", True), (True, "0", False)):
        monkeypatch.setattr(config, "LIGHT", light)
        monkeypatch.setattr(config, "TINYASR", setting)
        assert tiny_ear.on() is want
    monkeypatch.setattr(config, "TINYASR", "1")
    monkeypatch.setattr(tiny_ear, "_ear", None)
    assert tiny_ear.hear(SOUND) is None and not tiny_ear.on()  # one that doesn't load isn't tried again
