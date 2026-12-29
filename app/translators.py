"""SVT's Swedish subtitles -> English subtitles, translated on this PC.

SVT's "Svenska (allt tal)" track is written by people, has every line spoken and exact timing, so
translating it gives better English than Whisper guessing from the audio.

Subtitles split sentences over several cues ("Bombastiska betar bjuder in i staden–" /
"–där Ken Ring byggde resort"); translating cue by cue breaks them. So the translators get whole
sentences, and the English is shared out over the cues again.
"""
import logging
import re

from . import translate

log = logging.getLogger("app.translators")


class TranslateError(Exception):
    pass


# ---------------------------------------------------------------- sentences across cues

_DASH = re.compile(r"^\s*[–—-]\s*")
_END_DASH = re.compile(r"\s*[–—-]\s*$")
_ENDS_SENTENCE = re.compile(r"[.!?…:\"”)\]]\s*$")


def _segments(cue: dict) -> tuple[bool, list[str]]:
    """(dialogue?, pieces): a dialogue cue has one piece per speaker; anything else one piece."""
    lines = [l.strip() for l in cue["t"].split("\n") if l.strip()]
    if len(lines) > 1 and all(_DASH.match(l) for l in lines):
        return True, lines
    return False, [" ".join(lines)]


def _joins(prev: str, cur: str) -> bool:
    """Does `cur` carry on the sentence `prev` started?"""
    if _END_DASH.search(prev) and not prev.rstrip().endswith(("--",)):
        return True
    if prev.rstrip().endswith(("...", "…")) and cur.lstrip().startswith(("...", "…")):
        return True
    body = _DASH.sub("", cur).lstrip(". …")
    return not _ENDS_SENTENCE.search(prev) and bool(body) and body[0].islower()


def _clean(text: str) -> str:
    text = _END_DASH.sub("", _DASH.sub("", text))
    return re.sub(r"^(\.\.\.|…)\s*|\s*(\.\.\.|…)$", "", text).strip()


def plan(cues: list[dict]) -> tuple[list[str], list[list[tuple[int, int, int]]], list[tuple[bool, int]]]:
    """Units of text to translate (whole sentences), and for each the (cue, piece, weight) it covers."""
    texts: list[str] = []
    spans: list[list[tuple[int, int, int]]] = []
    shape: list[tuple[bool, int]] = []
    prev = None  # (raw text, cue index) of the last piece, if it may be carried on
    for i, c in enumerate(cues):
        dialogue, pieces = _segments(c)
        shape.append((dialogue, len(pieces)))
        kind = c.get("k")
        for j, piece in enumerate(pieces):
            clean = _clean(piece)
            weight = max(1, len(clean))
            if kind == "sound":
                texts.append(clean.lower())
                spans.append([(i, j, weight)])
                prev = None
                continue
            if prev is not None and j == 0 and prev[1] == i - 1 and len(spans[-1]) < 4 and _joins(prev[0], piece):
                texts[-1] = f"{texts[-1]} {clean}"
                spans[-1].append((i, j, weight))
            else:
                texts.append(clean)
                spans.append([(i, j, weight)])
            prev = (piece, i) if j == len(pieces) - 1 else None
    return texts, spans, shape


# English words a new clause or phrase starts with: good places to cut a sentence between two cues.
_CLAUSE = set("""and but or so because if when where while which who whom whose that once since until unless
although though as after before then to for with without from in on at by of about into than like""".split())
_CLAUSE_SV = set("""och men eller så för eftersom om när medan där som vars att sedan tills förrän fast även innan efter
till med utan från i på av vid åt genom mot under över mellan än hos""".split())


def _share(text: str, weights: list[int], clause: set[str] = _CLAUSE) -> list[str]:
    """Split `text` into len(weights) parts at word boundaries, sized like the Swedish pieces,
    preferring cuts after punctuation."""
    if len(weights) == 1:
        return [text]
    words = text.split()
    if len(words) < len(weights):
        return [text] + [""] * (len(weights) - 1)
    total, total_w = sum(len(w) + 1 for w in words), sum(weights)
    cuts, acc_w, start = [], 0, 1
    for k in range(len(weights) - 1):
        acc_w += weights[k]
        target = total * acc_w / total_w
        best, best_cost, acc = start, None, 0
        for n in range(1, len(words)):
            acc += len(words[n - 1]) + 1
            if n < start or n > len(words) - (len(weights) - 1 - k):
                continue
            cost = abs(acc - target)
            if re.search(r"[,.;:!?]$", words[n - 1]):
                cost -= total * 0.15
            elif words[n].lower().strip("\"'") in clause:
                cost -= total * 0.10
            if best_cost is None or cost < best_cost:
                best, best_cost = n, cost
        cuts.append(best)
        start = best + 1
    bounds = [0] + cuts + [len(words)]
    return [" ".join(words[a:b]) for a, b in zip(bounds, bounds[1:])]


def rebuild(cues: list[dict], spans, shape, english: list[str], to: str = "en") -> list[dict]:
    parts: dict[tuple[int, int], str] = {}
    for unit, en in zip(spans, english):
        for (i, j, _), piece in zip(unit, _share(en.strip(), [w for _, _, w in unit], _CLAUSE_SV if to == "sv" else _CLAUSE)):
            parts[(i, j)] = piece
    out = []
    for i, (c, (dialogue, n)) in enumerate(zip(cues, shape)):
        got = [parts.get((i, j), "") for j in range(n)]
        if c.get("k") == "sound":
            text = "[" + got[0].strip(" .!") + "]"
        elif dialogue:
            text = "\n".join(("–" if to == "sv" else "- ") + g for g in got)
        else:
            text = translate._wrap(got[0])
            if c.get("k") == "song":
                text = "♪ " + text
        out.append({"s": c["s"], "e": c["e"], "t": text})
    return out


# ---------------------------------------------------------------- the translator
# Helsinki-NLP opus-mt-sv-en on this PC (translate.py loads it). Compared with opus-mt tc-big and
# Meta's NLLB-200 (1.3B) against human English subtitles for the same lines, it was as good or
# better, and the quickest: about 3 s for an hour of TV.


def available() -> bool:
    return translate.available()


def _sentences(texts: list[str], to: str = "en") -> list[str]:
    """One sentence at a time: given two, the model sometimes drops the second."""
    parts, counts = [], []
    for t in texts:
        ss = [x for x in translate._SPLIT.split(t.strip()) if x] or [t]
        parts += ss
        counts.append(len(ss))
    done = translate._translate(parts, to) if to != "en" else translate._translate(parts)
    out, k = [], 0
    for n in counts:
        out.append(" ".join(done[k:k + n]))
        k += n
    return out


def run(engine: str, cues: list[dict], context: dict | None = None) -> list[dict]:
    """SVT's Swedish cues in English, with the same timing. `engine` names the translator; only
    "opus" exists (the name is kept in the cache files)."""
    if engine != "opus" or not available():
        raise TranslateError(f"{engine} isn't set up.")
    texts, spans, shape = plan(cues)
    return rebuild(cues, spans, shape, _sentences(texts))
