"""Swedish subtitle text -> English, and English -> Swedish, on this PC.

Helsinki-NLP's opus-mt-sv-en, converted for CTranslate2 (the engine faster-whisper already uses),
lives in data/models/opus-mt-sv-en (74 MB, int8). Used for SVT's own Swedish subtitles of
programmes in a third language: SVT's lines are a careful translation with exact timing, so
translating them on to English beats Whisper guessing from French or Danish audio.
Its twin opus-mt-en-sv goes the other way, for what has no Swedish text of its own (in_swedish.py).
"""
import logging
import re
import threading

from . import config

log = logging.getLogger("app.translate")

MODEL_DIR = config.DATA_DIR / "models" / "opus-mt-sv-en"
TO_SWEDISH = config.DATA_DIR / "models" / "opus-mt-en-sv"
_lock = threading.Lock()
_engines: dict[str, tuple] = {}


def _dir(to: str):
    return TO_SWEDISH if to == "sv" else MODEL_DIR


def available(to: str = "en") -> bool:
    return (_dir(to) / "model.bin").exists()


def _load(to: str = "en"):
    with _lock:
        if to not in _engines:
            import ctranslate2
            import sentencepiece as spm
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            at = _dir(to)
            tr = ctranslate2.Translator(str(at), device=device)
            src = spm.SentencePieceProcessor(model_file=str(at / "source.spm"))
            tgt = spm.SentencePieceProcessor(model_file=str(at / "target.spm"))
            _engines[to] = (tr, src, tgt)
            log.info("Translation model (to %s) loaded on %s", to, device)
        return _engines[to]


_SPLIT = re.compile(r"(?<=[.!?…])\s+(?=[A-ZÅÄÖ0-9–—\"'-])")


def sentences(texts: list[str]) -> list[str]:
    """Translate Swedish text, one item at a time. Items holding several sentences are split
    first: the model sometimes drops a second sentence ("Jag fattar inte... Det är precis rätt!")."""
    parts, counts = [], []
    for t in texts:
        ss = [x for x in _SPLIT.split(t.strip()) if x] or [t]
        parts += ss
        counts.append(len(ss))
    done = _translate(parts)
    out, k = [], 0
    for n in counts:
        out.append(" ".join(done[k:k + n]))
        k += n
    return out


# A light repetition penalty stops loops ("you've got chests, you've got chests, ...") and scored best
# against human subtitles (chrF 48.70 vs 48.53 without; 1.2-1.5 scored lower).
_OPTS = {"beam_size": 4, "max_decoding_length": 256, "repetition_penalty": 1.1}


def _translate(texts: list[str], to: str = "en") -> list[str]:
    if not texts:
        return []
    tr, src, tgt = _load(to)
    from .whisper_live import _gpu_lock  # share the GPU politely with Whisper
    out: list[str] = []
    for i in range(0, len(texts), 64):
        batch = [src.encode(t, out_type=str) + ["</s>"] for t in texts[i:i + 64]]
        with _gpu_lock.text():
            res = tr.translate_batch(batch, **_OPTS)
        out += [tgt.decode([p for p in r.hypotheses[0] if p != "</s>"]) for r in res]
    return out


_DASH = re.compile(r"^\s*[–—-]\s*")


def _wrap(text: str, width: int = 42) -> str:
    """Two lines at most, split near the middle, like broadcast subtitles."""
    if len(text) <= width or "\n" in text:
        return text
    mid = len(text) // 2
    spaces = [m.start() for m in re.finditer(" ", text)]
    if not spaces:
        return text
    cut = min(spaces, key=lambda i: abs(i - mid))
    return text[:cut] + "\n" + text[cut + 1:]


def cues(sv_cues: list[dict]) -> list[dict]:
    """Translate subtitle cues, keeping their timing. Dialogue lines ("–Hej. / –Hej då.")
    are translated one speaker at a time; other cues as one sentence, then rewrapped."""
    pieces: list[str] = []
    plan: list[tuple[bool, int]] = []  # per cue: (dialogue?, number of pieces)
    for c in sv_cues:
        lines = [l.strip() for l in c["t"].split("\n") if l.strip()]
        if len(lines) > 1 and all(_DASH.match(l) for l in lines):
            parts = [_DASH.sub("", l) for l in lines]
            plan.append((True, len(parts)))
        else:
            parts = [" ".join(_DASH.sub("", l) if i == 0 and len(lines) == 1 else l for i, l in enumerate(lines))]
            plan.append((False, 1))
        pieces += parts
    done = sentences(pieces)
    out, k = [], 0
    for c, (dialogue, n) in zip(sv_cues, plan):
        got = done[k:k + n]
        k += n
        text = "\n".join("- " + g for g in got) if dialogue else _wrap(got[0])
        out.append({"s": c["s"], "e": c["e"], "t": text})
    return out
