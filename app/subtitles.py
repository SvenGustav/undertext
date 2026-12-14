"""Subtitle parsing, VTT output and automatic timing alignment.

A cue is a dict: {"s": start_seconds, "e": end_seconds, "t": text}.
"""
import html
import re

import numpy as np

_TS = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_CUE_LINE = re.compile(_TS + r"\s*-->\s*" + _TS)
_TAG = re.compile(r"<[^>]+>|\{\\[^}]*\}")


def _secs(h, m, s, ms) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


# SVT's WebVTT marks what a cue is with classes: <c.ljud>JUBEL</c> is a sound, <c.sang> lyrics,
# <c.relivemark> a line written live, as it was broadcast (late and rougher than prepared ones).
_KINDS = (("ljud", "sound"), ("ljudskylt", "sound"), ("sang", "song"), ("relivemark", "live"))


def _kind(body: str) -> str | None:
    classes = set(re.findall(r"<c\.([a-zA-Z.]+)>", body))
    classes = {c for cl in classes for c in cl.split(".")}
    for cls, kind in _KINDS:
        if cls in classes:
            # A sound note only when nothing but the note is in the cue.
            if kind == "sound" and _TAG.sub("", re.sub(r"<c\.[a-z.]*ljud[a-z]*>.*?</c>", "", body, flags=re.S | re.I)).strip():
                continue
            return kind
    return None


def parse(text: str) -> list[dict]:
    """Parse SRT or WebVTT into cues. Formatting tags are stripped."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip("\n").split("\n")
        for i, line in enumerate(lines):
            m = _CUE_LINE.search(line)
            if m:
                g = m.groups()
                body = "\n".join(l.strip() for l in lines[i + 1 :] if l.strip())
                kind = _kind(body)
                body = html.unescape(_TAG.sub("", body)).strip()
                if body:
                    cue = {"s": _secs(*g[:4]), "e": _secs(*g[4:]), "t": body}
                    if kind:
                        cue["k"] = kind
                    cues.append(cue)
                break
    cues.sort(key=lambda c: c["s"])
    return cues


def _fmt(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(int(round(t * 1000)), 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def to_vtt(cues: list[dict], offset: float = 0.0) -> str:
    out = ["WEBVTT", ""]
    for c in cues:
        out += [f"{_fmt(c['s'] + offset)} --> {_fmt(c['e'] + offset)}", c["t"], ""]
    return "\n".join(out)


def _speech_track(cues, rate, length, scale=1.0):
    arr = np.zeros(length, dtype=np.float32)
    for c in cues:
        a, b = int(c["s"] * scale * rate), int(c["e"] * scale * rate)
        if b > 0 and a < length:
            arr[max(a, 0) : min(b, length)] = 1.0
    return arr


def align(reference: list[dict], candidate: list[dict], max_shift: float = 120.0) -> dict:
    """Find the time scale and offset that best line `candidate` up with `reference`.

    Both cue lists are turned into "someone is talking" tracks at 10 Hz and
    cross-correlated. Three scales are tried, because a subtitle made for a
    23.976 fps release drifts against a 25 fps broadcast.
    Returns {"scale", "offset", "score"}; apply as t' = t * scale + offset.
    Score is the share of reference speech time covered after alignment.
    """
    if not reference or not candidate:
        return {"scale": 1.0, "offset": 0.0, "score": 0.0}
    rate = 10
    end = max(reference[-1]["e"], candidate[-1]["e"] * 1.05) + max_shift
    n = int(end * rate)
    ref = _speech_track(reference, rate, n)
    ref_total = ref.sum() or 1.0
    size = 1 << int(np.ceil(np.log2(2 * n)))
    ref_f = np.fft.rfft(ref, size)
    best = {"scale": 1.0, "offset": 0.0, "score": -1.0}
    for scale in (1.0, 23.976 / 25.0, 25.0 / 23.976):
        cand = _speech_track(candidate, rate, n, scale)
        corr = np.fft.irfft(ref_f * np.conj(np.fft.rfft(cand, size)), size)
        k = int(max_shift * rate)
        # corr[i] = overlap when candidate is shifted later by i samples.
        lags = np.concatenate([np.arange(0, k + 1), np.arange(-k, 0)])
        vals = np.concatenate([corr[: k + 1], corr[size - k :]])
        i = int(np.argmax(vals))
        score = float(vals[i] / ref_total)
        if score > best["score"]:
            best = {"scale": scale, "offset": lags[i] / rate, "score": score}
    return best


def apply_alignment(cues: list[dict], scale: float, offset: float) -> list[dict]:
    return [{"s": c["s"] * scale + offset, "e": c["e"] * scale + offset, "t": c["t"]} for c in cues]


_STOP = set("""the and you that this was for are with have not but what all were when your can said there each which
she how their will other about out many then them these some her would make like him into time has look two more see way
could people than been who its now did get come may yeah okay just know don't i'm it's that's you're what's got gonna want
well right here they she's he's yes one let's there's can't i'll we're they're i've you've his our from why too very really
""".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower().replace("\u2019", "'")) if len(w) >= 3 and w not in _STOP}


def locate(reference: list[dict], candidate: list[dict], lo: float, hi: float) -> dict:
    """Where does `candidate` (a subtitle file, programme time from 0) sit against `reference`
    (e.g. live Whisper lines in wall-clock seconds)? wall = t * scale + offset, offset in lo..hi.

    Speech timing alone can't tell (in a film full of dialogue the lines fit almost anywhere),
    but the words can: Whisper's English isn't the subtitles' English, yet they share names and
    key words. Every Whisper line votes for the offsets that would put a subtitle line sharing a
    rare word at its time; the votes pile up at the right offset (and the right frame-rate scale).
    Returns {"offset", "scale", "votes", "ratio", "lines"}: ratio compares the winning offset with
    the best one more than 5 s away, lines is how many Whisper lines agree with it."""
    best = {"offset": 0.0, "scale": 1.0, "votes": 0.0, "ratio": 0.0, "lines": 0}
    if not reference or not candidate or hi <= lo:
        return best
    index: dict[str, list[int]] = {}
    for i, c in enumerate(candidate):
        for w in _words(c["t"]):
            index.setdefault(w, []).append(i)
    n = len(candidate)
    idf = {w: np.log(n / len(v)) for w, v in index.items()}
    for scale in (1.0, 25.0 / 23.976, 23.976 / 25.0):
        votes: dict[int, float] = {}
        exact: list[tuple[float, float, int]] = []
        for k, r in enumerate(reference):
            for w in _words(r.get("t", "")):
                for i in index.get(w, ()):
                    off = r["s"] - candidate[i]["s"] * scale
                    if lo <= off <= hi:
                        votes[round(off)] = votes.get(round(off), 0.0) + idf[w]
                        exact.append((off, idf[w], k))
        if not votes:
            continue
        smooth = {b: votes.get(b - 1, 0) + votes.get(b, 0) + votes.get(b + 1, 0) for b in votes}
        top = max(smooth, key=smooth.get)
        if smooth[top] <= best["votes"]:
            continue
        second = max([v for b, v in smooth.items() if abs(b - top) > 5] or [0.0])
        near = [(o, wt, k) for o, wt, k in exact if abs(o - top) <= 2]
        offset = sum(o * wt for o, wt, _ in near) / sum(wt for _, wt, _ in near)
        best = {"offset": float(offset), "scale": scale, "votes": round(float(smooth[top]), 1),
                "ratio": round(float(smooth[top] / max(second, 1.0)), 2), "lines": len({k for _, _, k in near})}
    return best


def refine(reference: list[dict], cues: list[dict], window: float = 120.0, max_shift: float = 5.0) -> list[dict]:
    """Fine-tune already aligned cues section by section.

    One shift for the whole film can't fix a version with a different intro or a cut
    (e.g. right for most of it, 1.6 s late in the first ten minutes). Each 2-minute stretch
    looks for a small extra shift (±5 s) that clearly lines its speech up better with the
    reference; shifts are smoothed and blended between stretches."""
    if not reference or not cues:
        return cues
    rate = 10
    end = max(reference[-1]["e"], cues[-1]["e"]) + max_shift + 1
    n = int(end * rate)
    ref = _speech_track(reference, rate, n)
    cand = _speech_track(cues, rate, n)
    k = int(max_shift * rate)
    centers, shifts = [], []
    t = 0.0
    while t < cues[-1]["e"]:
        a, b = int(t * rate), int(min(t + window, end) * rate)
        seg = cand[a:b]
        if seg.sum() >= 20 * rate:  # needs at least 20 s of speech to judge
            vals = np.full(2 * k + 1, -1.0)
            for j, lag in enumerate(range(-k, k + 1)):
                if a + lag >= 0 and b + lag <= n:
                    vals[j] = float(seg @ ref[a + lag : b + lag])
            i = int(np.argmax(vals))
            gain = vals[i] - vals[k]
            shifts.append((i - k) / rate if gain > max(0.05 * vals[k], 2 * rate) else 0.0)
            centers.append(t + window / 2)
        t += window / 2
    if not any(shifts):
        return cues
    smooth = [float(np.median(shifts[max(0, j - 1) : j + 2])) for j in range(len(shifts))]
    out = []
    for c in cues:
        d = float(np.interp(c["s"], centers, smooth))
        out.append({"s": c["s"] + d, "e": c["e"] + d, "t": c["t"]})
    return out


_SV = {"och", "att", "det", "är", "inte", "jag", "på", "du", "vi", "har", "med", "som", "för", "men", "vad", "kan", "ska", "nu", "här", "så"}
_EN = {"the", "and", "you", "is", "to", "not", "it", "what", "that", "we", "have", "with", "for", "but", "can", "this", "are", "here", "now", "be"}


def looks_swedish(cues) -> bool:
    """True for a file that is really Swedish text (sites label some "SweSub" releases English)."""
    words = re.findall(r"[a-zåäö]+", " ".join(c["t"] for c in cues[:400]).lower())
    sv = sum(w in _SV for w in words)
    en = sum(w in _EN for w in words)
    return sv >= 30 and sv > 2 * en
