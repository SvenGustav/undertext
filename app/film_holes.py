"""Stretches a film's file lacks, read from its own index (the head and tail kept by iptv_vod): nothing is opened on the list.

One film lacked 67 of its 95 minutes, in twelve holes: its file was made so. A hole is a long step in time with next to
no data in it (an index with few entries has long steps too, but the data is there)."""
from __future__ import annotations

import bisect
import statistics

LONG = 30     # seconds: shorter steps are ordinary
THIN = 0.15   # of the film's usual data a second: less than this is a hole


def holes(points: list[tuple[float, int]]) -> list[tuple[float, float]]:
    """(from, to) of each hole, from (seconds, place in the file) in order."""
    steps = [(a, b, (q - p) / (b - a)) for (a, p), (b, q) in zip(points, points[1:]) if b > a]
    if len(steps) < 20:
        return []  # (too little to say what is usual)
    usual = statistics.median(r for _, _, r in steps)
    return [(a, b) for a, b, r in steps if b - a > LONG and r < THIN * usual]


def _vint(d: bytes, i: int, keep: bool = False) -> tuple[int, int]:
    n = 9 - d[i].bit_length()
    if n > 8:
        raise ValueError
    v = int.from_bytes(d[i:i + n], "big")
    return (v if keep else v & ((1 << 7 * n) - 1)), i + n


def _ebml(d: bytes, a: int, b: int):
    while a < b:
        k, i = _vint(d, a, True)
        size, i = _vint(d, i)
        yield k, i, min(i + size, b)
        a = i + size


def _num(d: bytes, a: int, b: int) -> int:
    return int.from_bytes(d[a:b], "big")


def mkv(head: bytes, tail: bytes) -> list[tuple[float, int]]:
    """The picture's entries in an MKV's index ("Cues"), which is at its end, or in the head."""
    video, scale = None, 1_000_000
    seg = next((i for k, i, _ in _ebml(head, 0, len(head)) if k == 0x18538067), None)
    if seg is None:
        return []
    for k, a, b in _ebml(head, seg, len(head)):
        if k == 0x1549A966:
            scale = next((_num(head, x, y) for t, x, y in _ebml(head, a, b) if t == 0x2AD7B1), scale)
        if k == 0x1654AE6B:
            for t, x, y in _ebml(head, a, b):
                e = {q: _num(head, m, n) for q, m, n in _ebml(head, x, y) if q in (0xD7, 0x83)} if t == 0xAE else {}
                if e.get(0x83) == 1 and video is None:
                    video = e.get(0xD7)
        if k == 0x1F43B675:
            break
    for d in (tail, head):
        at = d.find(b"\x1c\x53\xbb\x6b")
        while at >= 0:
            pts = set()
            try:
                _, a, b = next(_ebml(d, at, len(d)))
                for k, x, y in _ebml(d, a, b):
                    if k != 0xBB:
                        continue
                    t = None
                    for q, m, n in _ebml(d, x, y):
                        if q == 0xB3:
                            t = _num(d, m, n) * scale / 1e9
                        elif q == 0xB7:
                            e = {w: _num(d, g, h) for w, g, h in _ebml(d, m, n) if w in (0xF7, 0xF1)}
                            if t is not None and e.get(0xF7) == video and 0xF1 in e:
                                pts.add((t, e[0xF1]))
            except (ValueError, IndexError, StopIteration):
                pass  # (the four bytes by chance, or an index cut off)
            if len(pts) > 20:
                return sorted(pts)
            at = d.find(b"\x1c\x53\xbb\x6b", at + 4)
    return []


def _boxes(d: bytes, a: int, b: int):
    while a + 8 <= b:
        size, i = _num(d, a, a + 4), a + 8
        if size == 1:
            size, i = _num(d, a + 8, a + 16), a + 16
        if size < 8:
            return
        yield d[a + 4:a + 8], i, min(a + size, b)
        a += size


def _box(d: bytes, a: int, b: int, *path: bytes) -> tuple[int, int] | None:
    for name in path:
        a, b = next(((x, y) for k, x, y in _boxes(d, a, b) if k == name), (None, None))
        if a is None:
            return None
    return a, b


def mp4(d: bytes) -> list[tuple[float, float]]:
    """The holes of an MP4: pictures shown for longer than LONG (its "stts" says how long each is)."""
    at = d.find(b"moov")
    while at >= 4:
        for k, a, b in _boxes(d, at - 4, min(len(d), at - 4 + _num(d, at - 4, at))):
            for k2, x, y in _boxes(d, a, b):
                hdlr, mdhd, stts = (_box(d, x, y, b"mdia", *p) if k2 == b"trak" else None for p in ((b"hdlr",), (b"mdhd",), (b"minf", b"stbl", b"stts")))
                if not hdlr or d[hdlr[0] + 8:hdlr[0] + 12] != b"vide" or not mdhd or not stts:
                    continue
                m = mdhd[0] + (20 if d[mdhd[0]] else 12)
                scale, t, out = _num(d, m, m + 4) or 1, 0, []
                for i in range(stts[0] + 8, min(stts[1], stts[0] + 8 + 8 * _num(d, stts[0] + 4, stts[0] + 8)), 8):
                    n, long = _num(d, i, i + 4), _num(d, i + 4, i + 8)
                    if long > LONG * scale and n < 1000:
                        out += [((t + j * long) / scale, (t + (j + 1) * long) / scale) for j in range(n)]
                    t += n * long
                return out
        at = d.find(b"moov", at + 4)
    return []


def of(head: bytes, tail: bytes) -> list[tuple[float, float]]:
    try:
        if head[:4] == b"\x1a\x45\xdf\xa3":
            return holes(mkv(head, tail))
        return mp4(tail) or mp4(head)
    except (ValueError, IndexError):
        return []  # (a head cut off within the part that is needed)


def _chunks(d: bytes, x: int, y: int) -> list[tuple[float, int]]:
    """(time, place in the file) of each chunk of an MP4's track, from its tables."""
    mdhd = _box(d, x, y, b"mdia", b"mdhd")
    stbl = _box(d, x, y, b"mdia", b"minf", b"stbl")
    if not mdhd or not stbl:
        return []
    m = mdhd[0] + (20 if d[mdhd[0]] else 12)
    scale = _num(d, m, m + 4) or 1
    stts, stsc, stco, co64 = (_box(d, *stbl, k) for k in (b"stts", b"stsc", b"stco", b"co64"))
    where = stco or co64
    if not stts or not stsc or not where:
        return []
    step = 4 if stco else 8
    places = [_num(d, i, i + step) for i in range(where[0] + 8, min(where[1], where[0] + 8 + step * _num(d, where[0] + 4, where[0] + 8)), step)]
    runs = [(_num(d, i, i + 4), _num(d, i + 4, i + 8)) for i in range(stsc[0] + 8, stsc[1] - 11, 12)]
    times = [(_num(d, i, i + 4), _num(d, i + 4, i + 8)) for i in range(stts[0] + 8, stts[1] - 7, 8)]
    out, t, at, left, long, run = [], 0, 0, 0, 0, 0
    for c, place in enumerate(places, 1):
        out.append((t / scale, place))
        while run + 1 < len(runs) and runs[run + 1][0] <= c:
            run += 1
        n = runs[run][1] if runs else 1
        while n > 0:
            if not left:
                if at >= len(times):
                    return out
                (left, long), at = times[at], at + 1
                continue
            k = min(n, left)
            t, n, left = t + k * long, n - k, left - k
    return out


def text_far(d: bytes) -> int | None:
    """How far an MP4's text lies from the picture of the same moment, in bytes (nearly all of it is nearer than that);
    None when `d` has no index, or no text in it."""
    at = d.find(b"moov")
    try:
        while at >= 4:
            film, texts = [], []
            for k, a, b in _boxes(d, at - 4, min(len(d), at - 4 + _num(d, at - 4, at))):
                for k2, x, y in _boxes(d, a, b):
                    hdlr = _box(d, x, y, b"mdia", b"hdlr") if k2 == b"trak" else None
                    kind = d[hdlr[0] + 8:hdlr[0] + 12] if hdlr else b""
                    if kind == b"vide" and not film:
                        film = _chunks(d, x, y)
                    elif kind in (b"sbtl", b"text", b"subt"):
                        texts.append(_chunks(d, x, y))
            if film and any(texts):
                when, far = [t for t, _ in film], []
                for t, place in (p for x in texts for p in x):
                    i = min(max(bisect.bisect_right(when, t) - 1, 0), len(film) - 1)
                    far.append(abs(place - film[i][1]))
                return sorted(far)[len(far) * 98 // 100]
            at = d.find(b"moov", at + 4)
    except (ValueError, IndexError):
        pass
    return None
