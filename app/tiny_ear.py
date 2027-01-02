"""Swedish speech written down by TinyASR, Telegram's small speech model (Apache-2.0), for a computer without a graphics card.

There, Whisper "small" puts Swedish straight into English and often says something else than was said. TinyASR writes the
Swedish words down and opus-mt translates them (translate.py). Measured 2 January 2027 on four minutes each of six SVT
programmes, against SVT's own Swedish lines: of 297 lines 4 said something else, where Whisper small had 21; on a laptop
processor from 2017 it hears some 20 s of sound a second, against 3, in a sixth of the memory. It misses more lines than
Whisper does (24 against 10), and it knows no language but its own six: whisper_live.py gives Whisper what it left out
and the stretches that aren't Scandinavian, which the small language model beside it (tinylid) tells.

The library and its models are made by tools/setup_models.py tinyasr (a Rust compiler is needed: there is no finished
library to download). Without them, or with TINYASR=0, Whisper does it all as before."""
import ctypes as C
import json
import logging
import os
import sys
import threading

import numpy as np

from . import config

log = logging.getLogger("app.tiny")

SR = 16000
DIR = config.DATA_DIR / "models" / "tinyasr"
LIB = DIR / ("tinyasr.dll" if os.name == "nt" else "libtinyasr.dylib" if sys.platform == "darwin" else "libtinyasr.so")
MODEL, VAD, LID = DIR / "nl-sv-no-da-is-af.tzf", DIR / "silero_vad.onnx", DIR / "tinylid.bin"
NEAR = ("sv", "no", "nb", "nn", "da")  # (short Swedish speech is easily taken for its neighbours)

_lock = threading.Lock()
_ear: "_Ear | None" = None
_broken = False


def on() -> bool:
    """TINYASR=1 or 0 decides; otherwise with light settings, where Whisper is the small one. Only when it is installed."""
    s = config.TINYASR
    if _broken or s in ("0", "off", "no", "false") or not (config.LIGHT or s in ("1", "on", "yes", "true")):
        return False
    return all(f.exists() for f in (LIB, MODEL, VAD, LID))


class _Ear:
    def __init__(self) -> None:
        L = self.lib = C.CDLL(str(LIB))
        p, n = C.c_void_p, C.c_size_t
        for name, res, args in (
                ("tinyasr_load_file", p, [C.c_char_p, C.c_char_p, C.c_char_p, n]), ("tinyasr_set_threads", None, [p, C.c_uint32]),
                ("tinyasr_file_new", p, [p, C.c_char_p, C.c_uint32, C.c_char_p, n]), ("tinyasr_file_push", None, [p, p, n]),
                ("tinyasr_file_finish", None, [p]), ("tinyasr_file_next", C.c_char_p, [p]), ("tinyasr_file_free", None, [p]),
                ("tinylid_load", p, [C.c_char_p, n]), ("tinylid_num_languages", C.c_uint32, [p]), ("tinylid_language", C.c_char_p, [p, C.c_uint32]),
                ("tinylid_predict", C.c_int32, [p, p, n, C.c_uint32, C.c_int32, p])):
            f = getattr(L, name)
            f.restype, f.argtypes = res, args
        err = C.create_string_buffer(400)
        self.model = L.tinyasr_load_file(os.fsencode(MODEL), os.fsencode(VAD), err, len(err))
        if not self.model:
            raise RuntimeError(err.value.decode("utf-8", "replace"))
        L.tinyasr_set_threads(self.model, max(1, (os.cpu_count() or 2) - 1))
        data = LID.read_bytes()
        self.lid = L.tinylid_load(data, len(data))
        if not self.lid:
            raise RuntimeError("the language model couldn't be read")
        self.langs = [L.tinylid_language(self.lid, i).decode() for i in range(L.tinylid_num_languages(self.lid))]

    def words(self, sound: np.ndarray) -> list[dict]:
        L, err, out = self.lib, C.create_string_buffer(400), []
        f = L.tinyasr_file_new(self.model, b"sv", 0, err, len(err))
        if not f:
            raise RuntimeError(err.value.decode("utf-8", "replace"))
        try:
            L.tinyasr_file_push(f, sound.ctypes.data, len(sound))
            L.tinyasr_file_finish(f)
            while (got := L.tinyasr_file_next(f)) is not None:
                out += json.loads(got)
        finally:
            L.tinyasr_file_free(f)
        return out

    def languages(self, sound: np.ndarray) -> dict[str, float]:
        probs = np.zeros(len(self.langs), dtype=np.float32)
        if self.lib.tinylid_predict(self.lid, sound.ctypes.data, len(sound), SR, 0, probs.ctypes.data):
            return {}
        return dict(zip(self.langs, probs.tolist()))


def _ask(what: str, sound: np.ndarray):
    """None when the library doesn't work here: it isn't asked again, and Whisper does it all."""
    global _ear, _broken
    sound = np.ascontiguousarray(sound, dtype=np.float32)
    with _lock:
        if _broken:
            return None
        try:
            if _ear is None:
                _ear = _Ear()
                log.info("TinyASR writes down what is said in Swedish")
            return getattr(_ear, what)(sound)
        except Exception as e:
            _broken = True
            log.warning("TinyASR doesn't work here (%s): Whisper listens instead", e)
            return None


def hear(sound: np.ndarray) -> list[dict] | None:
    """The Swedish said, as lines {s, e, t} timed from the start of `sound`. None: it couldn't listen."""
    words = _ask("words", sound)
    return None if words is None else lines(words)


def foreign(sound: np.ndarray) -> bool:
    """Whether another language than the Scandinavian ones is clearly spoken."""
    p = _ask("languages", sound) or {}
    near = sum(v for k, v in p.items() if k in NEAR)
    return near < 0.2 and max((v for k, v in p.items() if k not in NEAR and k != "nospeech"), default=0) > 0.6


def lines(words: list[dict], longest: float = 6.5, pause: float = 0.8) -> list[dict]:
    """Words as lines to read: a new one after a sentence, at a pause, and before one gets too long."""
    out: list[dict] = []
    done = True
    for w in words:
        text = w["text"].strip()
        if not text:
            continue
        last = out[-1] if out else None
        if last and w.get("join"):
            last["t"], last["e"] = last["t"] + text, w["end"]
        elif done or w["start"] - last["e"] > pause or w["end"] - last["s"] > longest:
            out.append({"s": w["start"], "e": w["end"], "t": text})
        else:
            last["t"], last["e"] = f"{last['t']} {text}", w["end"]
        done = out[-1]["t"][-1] in ".?!"
    return out
