"""Subtitle parsing, VTT output and automatic timing alignment.

A cue is a dict: {"s": start_seconds, "e": end_seconds, "t": text}.
"""
import html
import re

import numpy as np

_TS = r"(?:(\d{1,3}):)?\s?(\d{1,2})\s?:\s?(\d{1,2})(?:\s?[.,:]\s?(\d{1,3}))?\d*"
_CUE_LINE = re.compile(_TS + r"\s*-{1,2}>\s*" + _TS)
_TAG = re.compile(r"<[^>]+>|\{\\[^}]*\}")
# Some files spell their line breaks out as "\n" (or "\N", from the ASS format) in the middle of a line.
_BREAK = re.compile(r"\s*(?:\\r)?\\[nN]\s*")
_NEVER = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufeff\u200b\u2028\u2029\ud800-\udfff]")  # what no line of text has in it
_ASIDE = re.compile(r"\s*(?:NOTE|STYLE|REGION|WEBVTT)\b")
LONGEST = 48 * 3600  # s: a time past this is a fault


def _secs(h, m, s, ms) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int((ms or "0").ljust(3, "0")) / 1000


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
    text = _NEVER.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    cues, bare = [], None  # (bare: a time with a blank line between it and its text)
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip("\n").split("\n")
        at = [i for i, line in enumerate(lines) if _CUE_LINE.search(line)]
        if not at:
            if bare and not _ASIDE.match(lines[0]):
                _add(cues, bare, [l for l in lines if not l.strip().isdecimal()])
            bare = None
            continue
        bare = None
        for i, end in zip(at, at[1:] + [len(lines)]):  # (several in a block: a file without blank lines between them)
            body = lines[i + 1 : end]
            if end < len(lines) and body and body[-1].strip().isdecimal():
                body = body[:-1]  # the next one's number
            g = _CUE_LINE.search(lines[i]).groups()
            if not _add(cues, g, body) and end == len(lines):
                bare = g
    cues.sort(key=lambda c: c["s"])
    for c, after in zip(cues, cues[1:] + [None]):  # one that ends as it begins, or before: until the next, 3 s at most
        if c["e"] <= c["s"]:
            c["e"] = c["s"] + (min(3.0, after["s"] - c["s"]) if after and after["s"] > c["s"] else 3.0)
    return cues


def _add(cues: list[dict], g: tuple, lines: list[str]) -> bool:
    body = "\n".join(l.strip() for l in lines if l.strip())
    kind = _kind(body)
    body = html.unescape(_TAG.sub("", body)).replace("\\h", " ")
    body = _NEVER.sub("", _BREAK.sub("\n", body)).strip()
    s, e = _secs(*g[:4]), _secs(*g[4:])
    if not body or s > LONGEST:
        return False
    cues.append({"s": s, "e": min(e, LONGEST + 60), "t": body} | ({"k": kind} if kind else {}))
    return True


def decode(data: bytes) -> str:
    """A subtitle file's text, whichever way it was written: UTF-8, Windows' UTF-16, or Western European."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if len(data) > 20 and data[1:20:2].count(0) >= 9:  # (UTF-16 that doesn't say so)
        return data.decode("utf-16-le", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    text = data.decode("utf-8-sig", errors="replace")
    if text.count("\ufffd") <= 2 + len(text) // 5000 and re.search(r"[\u0080-\ufffc]", text):
        return text  # UTF-8 with a damaged letter or two: read as the other, every å would be two wrong ones
    return data.decode("cp1252", errors="replace")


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


STANDS_OUT = 7.0  # (see below)


def same_times(reference: list[dict], candidate: list[dict], max_shift: float = 120.0) -> dict | None:
    """{"scale", "offset"} that puts `candidate` on `reference`, when the two are clearly for the same programme by when
    their lines are spoken, whatever language they are in; None when they aren't. How much of the speech they share says
    little (two files of different films share half of it by chance, and up to 0.82): what tells is how far the best
    place stands out from all other places, in spreads. On this project's kept files (27 Dec 2026) no wrong pair of 248
    came over 5.0, and files for the same version of the same film were at 7.5 to 21.5."""
    if len(reference) < 100 or len(candidate) < 100:
        return None
    rate, best = 10, None
    n = int((max(reference[-1]["e"], candidate[-1]["e"] * 1.05) + max_shift) * rate)
    size, k = 1 << int(np.ceil(np.log2(2 * n))), int(max_shift * rate)
    ref = np.fft.rfft(_speech_track(reference, rate, n), size)
    for scale in (1.0, 23.976 / 25.0, 25.0 / 23.976):
        corr = np.fft.irfft(ref * np.conj(np.fft.rfft(_speech_track(candidate, rate, n, scale), size)), size)
        vals = np.concatenate([corr[size - k:], corr[:k + 1]])
        i = int(np.argmax(vals))
        far = np.concatenate([vals[:max(0, i - 50)], vals[i + 50:]])
        z = float((vals[i] - far.mean()) / (far.std() or 1.0))
        if best is None or z > best[0]:
            best = (z, scale, (i - k) / rate)
    return {"scale": best[1], "offset": best[2]} if best[0] >= STANDS_OUT else None


def apply_alignment(cues: list[dict], scale: float, offset: float) -> list[dict]:
    return [{"s": c["s"] * scale + offset, "e": c["e"] * scale + offset, "t": c["t"]} for c in cues]


_STOP = set("""the and you that this was for are with have not but what all were when your can said there each which
she how their will other about out many then them these some her would make like him into time has look two more see way
could people than been who its now did get come may yeah okay just know don't i'm it's that's you're what's got gonna want
well right here they she's he's yes one let's there's can't i'll we're they're i've you've his our from why too very really
""".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower().replace("\u2019", "'")) if len(w) >= 3 and w not in _STOP}


_indexed: list = []  # (a file's lines, how many, its words -> lines, each word's weight): the last few asked about


def _index(candidate: list[dict]) -> tuple[dict, dict]:
    """A subtitle file's words, and in which of its lines each is. Kept for the last few files: while a film is
    watched its file is placed again at every few seconds Whisper hears, a stretch at a time, and making this
    anew each time was three quarters of that work (0.6 s an hour into a film, with every other answer waiting)."""
    for c, n, index, idf in _indexed:
        if c is candidate and n == len(candidate):
            return index, idf
    index: dict[str, list[int]] = {}
    for i, c in enumerate(candidate):
        for w in _words(c["t"]):
            index.setdefault(w, []).append(i)
    n = len(candidate)
    idf = {w: np.log(n / len(v)) for w, v in index.items()}
    _indexed.append((candidate, n, index, idf))
    del _indexed[:-4]
    return index, idf


def locate(reference: list[dict], candidate: list[dict], lo: float, hi: float, clearly: float = 1.0) -> dict:
    """Where does `candidate` (a subtitle file, programme time from 0) sit against `reference`
    (e.g. live Whisper lines in wall-clock seconds)? wall = t * scale + offset, offset in lo..hi.

    Speech timing alone can't tell (in a film full of dialogue the lines fit almost anywhere),
    but the words can: Whisper's English isn't the subtitles' English, yet they share names and
    key words. Every Whisper line votes for the offsets that would put a subtitle line sharing a
    rare word at its time; the votes pile up at the right offset (and the right frame-rate scale).
    Returns {"offset", "scale", "votes", "ratio", "lines"}: ratio compares the winning offset with
    the best one more than 5 s away, lines is how many Whisper lines agree with it. clearly: how many times the
    votes another frame rate needs (few lines fit several about as well)."""
    best = {"offset": 0.0, "scale": 1.0, "votes": 0.0, "ratio": 0.0, "lines": 0}
    if not reference or not candidate or hi <= lo:
        return best
    index, idf = _index(candidate)
    said = [_words(r.get("t", "")) for r in reference]
    for scale in (1.0, 25.0 / 23.976, 23.976 / 25.0):
        votes: dict[int, float] = {}
        exact: list[tuple[float, float, int]] = []
        for k, r in enumerate(reference):
            for w in said[k]:
                for i in index.get(w, ()):
                    off = r["s"] - candidate[i]["s"] * scale
                    if lo <= off <= hi:
                        votes[round(off)] = votes.get(round(off), 0.0) + idf[w]
                        exact.append((off, idf[w], k))
        if not votes:
            continue
        smooth = {b: votes.get(b - 1, 0) + votes.get(b, 0) + votes.get(b + 1, 0) for b in votes}
        top = max(smooth, key=smooth.get)
        if smooth[top] <= best["votes"] * (clearly if best["scale"] == 1.0 else 1.0):
            continue
        second = max([v for b, v in smooth.items() if abs(b - top) > 5] or [0.0])
        near = [(o, wt, k) for o, wt, k in exact if abs(o - top) <= 2]
        offset = sum(o * wt for o, wt, _ in near) / sum(wt for _, wt, _ in near)
        best = {"offset": float(offset), "scale": scale, "votes": round(float(smooth[top]), 1),
                "ratio": round(float(smooth[top] / max(second, 1.0)), 2), "lines": len({k for _, _, k in near})}
    return best


def fits(reference: list[dict], candidate: list[dict], max_shift: float = 180.0) -> dict | None:
    """Is `candidate` (a subtitle file) what `reference` says (lines in English: heard by Whisper, or translated)?
    locate()'s answer when it is, else None. Measured on saved programmes: with follow(), about nine right files
    in ten are recognised after two minutes, and 3 in 1,000 of other programmes' files get through."""
    if len(reference) < 5:
        return None
    r = locate(reference, candidate, -max_shift, max_shift, clearly=1.25)
    long = reference[-1]["e"] - reference[0]["s"] > 100
    return r if r["lines"] >= max(5 if long else 4, 0.06 * len(reference)) and r["ratio"] >= 2 else None


def follow(heard: list[dict], cues: list[dict], window: float = 180.0, dead: float = 1.0, keep: tuple = (),
           length: float = 0.0) -> list[dict] | None:
    """A subtitle file moved to where its lines are said, by what Whisper has heard so far (any stretches of the
    programme); None when no stretch fits. Each stretch finds its own place, so a file made for another frame rate,
    or for a version with a different intro or a cut, follows along. Whisper's times are rough: a file less than
    `dead` seconds off is left as it is. length: how long the video is, when known (see below)."""
    found, asked = [], 0
    heard = sorted(heard, key=lambda c: c["s"])
    t, end = (heard[0]["s"], heard[-1]["e"]) if heard else (0.0, 0.0)
    whole = fits(heard, cues)  # one shift for all that was heard: the likeliest, where a stretch doesn't clearly say otherwise
    while t < end:
        part = [c for c in heard if t <= c["s"] < t + window]
        r = fits(part, cues)
        if whole and whole["scale"] == 1.0 and part:
            same = locate(part, cues, whole["offset"] - 1.5, whole["offset"] + 1.5, clearly=99)
            if same["scale"] == 1.0 and same["lines"] >= 2 and same["votes"] * 1.5 >= (r["votes"] if r else 0):
                r = same
        asked += len(part) >= 12
        if r:
            mid = (part[0]["s"] + part[-1]["e"]) / 2
            if not found or mid > found[-1][0] + 1:  # (the same lines again, next to a gap)
                found.append((mid, r))
        t += window / 2
    if not found or len(found) < asked / 3:  # (one lucky stretch among many isn't it)
        return None
    at = [t for t, _ in found]

    def shifts(scale: float) -> list[float]:  # what each stretch's answer means at that scale
        return [t - (t - r["offset"]) / r["scale"] * scale for t, r in found]

    def spread(scale: float) -> float:
        x = shifts(scale)
        return float(np.mean(np.abs(np.array(x) - np.median(x))))

    # Another frame rate shows as a shift that grows through the programme. One stretch can't tell (its own answer
    # is as good as a guess, and 4 % off is a minute off by the end): it takes stretches minutes apart to say so.
    scale = 1.0
    if len(found) >= 3 and at[-1] - at[0] >= 150:
        other = min((25.0 / 23.976, 23.976 / 25.0), key=spread)
        same = sum(r["scale"] == other for _, r in found) >= 0.6 * len(found)
        if spread(other) < (0.6 if same else 0.35) * spread(1.0) and spread(1.0) > (1 if same else 2):
            scale = other
    elif length and cues:
        # Too little heard yet to tell by ear, but the lengths can: a file whose last line comes well after the
        # video has ended, and just before its end when played 4 % faster, was made for the 24-frame version of a
        # film shown here at 25. Without this its lines were right only where Whisper had listened, and a second
        # late for every 25 s beyond that: ten seconds late after a restart, until Whisper was ahead again.
        slow, last = 23.976 / 25.0, cues[-1]["e"]
        if last + float(np.median(shifts(1.0))) > length + 20 and last * slow + float(np.median(shifts(slow))) <= length + 2 \
                and spread(slow) <= spread(1.0) + 2.5:  # (two stretches close together, roughly timed, can't say otherwise)
            scale = slow
    shift = shifts(scale)
    # a lone stretch that disagrees with both its neighbours is a mistake
    shift = [float(np.median(shift[max(0, i - 1): i + 2])) if 0 < i < len(shift) - 1 else x for i, x in enumerate(shift)]
    if scale == 1.0:
        shift = [0.0 if abs(x) < dead else x for x in shift]
    out = []
    for c in cues:
        s = c["s"] * scale
        i = min(range(len(at)), key=lambda i: abs(s + shift[i] - at[i]))
        d = shift[i]
        j = i + (1 if s + d > at[i] else -1)
        if 0 <= j < len(at) and abs(shift[j] - d) < 5:  # a slow drift (a jump is a cut)
            d += (shift[j] - d) * (s + d - at[i]) / (at[j] - at[i])
        out.append({"s": s + d, "e": c["e"] * scale + d, "t": c["t"], **{k: c[k] for k in keep if k in c}})
    return sorted((c for c in out if c["e"] > 0), key=lambda c: c["s"])


def gap(reference: list[dict], cues: list[dict], within: float = 15.0) -> tuple[float, int]:
    """How far (typically, in seconds) the file's lines are from the reference lines with the same words, and how
    many such lines there are."""
    index, idf = _index(cues)
    said = [_words(c["t"]) for c in cues]
    off = []
    for r in reference:
        w = _words(r["t"])
        if len(w) < 2:
            continue
        best = None
        for i in {i for x in w for i in index.get(x, ())}:
            d, same = cues[i]["s"] - r["s"], w & said[i]
            if abs(d) < within and len(same) >= 2 and len(same) >= 0.5 * min(len(w), len(said[i])):
                best = max(best or (-1.0, 0.0), (float(sum(idf[x] for x in same)), -abs(d)))
        if best:
            off.append(-best[1])
    return (float(np.median(off)), len(off)) if off else (0.0, 0)


def by_words(reference: list[dict], file_cues: list[dict], placed: list[dict]) -> list[dict]:
    """`placed` (a file lined up by when people talk), or the file lined up by what they say where that is clearly
    nearer. In a film full of talk the wrong shift can cover as much speech as the right one: one was 4 s late to
    begin with and 2 s early at the end, and still scored 0.91."""
    was, n = gap(reference, placed)
    if n < 30 or was < 0.6:
        return placed
    moved = follow(reference, file_cues)
    if not moved:
        return placed
    now, m = gap(reference, moved)
    return moved if m >= 0.9 * n and now < 0.7 * was else placed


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
