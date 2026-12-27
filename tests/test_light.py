import os
import subprocess
import sys

import pytest

from app import config


@pytest.mark.parametrize("setting, nvidia, light", [("auto", False, True), ("auto", True, False), ("", False, True),
                                                    ("1", True, True), ("0", False, False)])
def test_light_is_on_without_an_nvidia_card_unless_decided_by_hand(setting, nvidia, light):
    assert config.is_light(setting, nvidia) is light


def settings(tmp_path, **env):
    out = subprocess.run([sys.executable, "-c", "from app import config as c; print(c.WHISPER_MODEL, c.WHISPER_DEVICE)"],
                         env=os.environ | {"DATA_DIR": str(tmp_path)} | env, capture_output=True, text=True, cwd=config.ROOT)
    return out.stdout.split()


def test_light_takes_the_small_model_but_keeps_one_chosen_by_hand(tmp_path):
    assert settings(tmp_path, LIGHT="1", WHISPER_MODEL="large-v3", WHISPER_DEVICE="cuda") == ["small", "cpu"]
    assert settings(tmp_path, LIGHT="1", WHISPER_MODEL="base") == ["base", "cpu"]
    assert settings(tmp_path, LIGHT="0", WHISPER_MODEL="large-v3", WHISPER_DEVICE="cuda") == ["large-v3", "cuda"]


def test_light_converts_films_on_the_processor_at_720p(monkeypatch, tmp_path):
    from app import iptv_vod
    pr = {"height": 1080, "audio": 0}
    monkeypatch.setattr(iptv_vod, "local_url", lambda vid: "http://x")
    monkeypatch.setattr(config, "LIGHT", True)
    assert {"scale=-2:720", "ultrafast"} <= set(iptv_vod._ffmpeg("v", 0, pr, "libx264", tmp_path))
    monkeypatch.setattr(config, "LIGHT", False)
    assert "-vf" not in iptv_vod._ffmpeg("v", 0, pr, "libx264", tmp_path)


def test_the_real_ffmpeg_is_used_and_not_a_package_managers_launcher(tmp_path):
    real = tmp_path / "chocolatey" / "lib" / "ffmpeg" / "tools" / "ffmpeg" / "bin"
    real.mkdir(parents=True), (real / "ffmpeg.exe").touch()
    assert config.behind_launcher(str(tmp_path / "chocolatey" / "bin" / "ffmpeg.exe")) == real
    assert config.behind_launcher(str(real / "ffmpeg.exe")) is None and config.behind_launcher(None) is None


def test_light_whisper_reads_long_pieces_once_and_drops_loops(monkeypatch):
    from types import SimpleNamespace as NS
    from app import whisper_live as W
    asked = []

    class Model:
        def transcribe(self, chunk, **kw):
            asked.append(kw)
            return iter([NS(text=" Good evening", start=0.0, end=2.0, compression_ratio=1.2, avg_logprob=-1.5),
                         NS(text=" la la la la la la la la", start=2.0, end=5.0, compression_ratio=3.1, avg_logprob=-0.4)]), None
    monkeypatch.setattr(W, "get_model", lambda: Model())
    monkeypatch.setattr(config, "LIGHT", True)
    assert [c["t"] for c in W.translate(W.np.zeros(W.SR * 7, dtype=W.np.float32), 0.0)] == ["Good evening"]
    assert asked[-1]["temperature"] == 0.0


def test_whisper_is_given_the_sound_there_is_and_not_30_seconds():
    from app import whisper_live as W
    seen = []

    class Model:
        def encode(self, features):
            seen.append(features.shape)
            return "read"
    m = Model()
    W.only_the_sound(m)
    f = W.np.zeros((80, 3000), dtype=W.np.float32)
    f[:, :601] = -0.5
    assert m.encode(f) == "read" and m.encode(f[None]) == "read"
    assert m.encode(W.np.ones((80, 3000), dtype=W.np.float32)) == "read" and m.encode(W.np.zeros((80, 3000), dtype=W.np.float32)) == "read"
    assert seen == [(80, 902), (1, 80, 902), (80, 3000), (80, 300)]  # (two frames make one step: always an even number)


def test_a_weak_computer_asks_for_the_language_now_and_then(monkeypatch):
    from app import live_channel as L
    asked = []
    monkeypatch.setattr(L, "detect", lambda chunk: asked.append(1) or {"sv": 0.9})
    monkeypatch.setattr(L, "translate", lambda *a, **k: [])
    for light, want in ((True, 3 + 2), (False, 13)):
        monkeypatch.setattr(config, "LIGHT", light)
        ch = L.LiveChannel("iptv-0123456789", None)
        asked.clear()
        for _ in range(13):
            ch._heard(None, 0.0)
        assert len(asked) == want and ch.language.current == "sv"


def test_live_whisper_stops_when_it_goes_round_in_circles(monkeypatch):
    from app import whisper_live as W
    asked = []

    class Model:
        def transcribe(self, chunk, **kw):
            asked.append(kw.get("max_new_tokens"))
            return iter([]), None
    monkeypatch.setattr(W, "get_model", lambda: Model())
    for light, quick in ((True, True), (True, False), (False, True)):
        monkeypatch.setattr(config, "LIGHT", light)
        W.translate(W.np.zeros(W.SR * 6, dtype=W.np.float32), 0.0, quick=quick)
    assert asked == [68, None, None]


def test_the_pieces_nearly_fill_whispers_30_seconds_on_a_weak_computer(tmp_path):
    for light, want in (("1", "(22, 29) 2"), ("0", "(12, 24) 5")):
        out = subprocess.run([sys.executable, "-c", "from app import whisper_live as w; print(w.PIECES, w.BEAM)"], text=True,
                             env=os.environ | {"DATA_DIR": str(tmp_path), "LIGHT": light}, capture_output=True, cwd=config.ROOT)
        assert out.stdout.strip() == want
