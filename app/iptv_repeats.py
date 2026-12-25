"""A channel whose list sends the same stretch twice: the picture and the sound jump back some seconds and go on.

The timestamps run on as if nothing had happened (25 Dec: 7.7 s sent twice, coded anew each time), so no player can
tell. Heard here instead: the sound of each new piece is looked for in the seconds before it, and what is found is
believed only when the picture was the same there too, and moved. The pieces are those a player has had already:
nothing is asked of the list for this."""
import subprocess
import threading
import time

import numpy as np

SR = 8000
PROBE = 2.0          # s of sound looked for at a time, one such every second
RUN = 3              # so many in a row found the same distance back (4 s of the same)
ALIKE = 0.93         # how alike the sound is (a stretch coded anew: 1.00; other sound: under 0.5)
QUIET = 0.003        # sound below this says nothing
BACK = 25.0          # s looked back
FPS = 10
SAME = 4.0           # the same picture coded anew differs less than this (of 255)
MOVES = 3.0          # and a stretch whose picture changes less than this over a second proves nothing
WINDOW = 300.0       # repeats are counted over this long
ENOUGH = 2           # and with so many the channel is worth leaving
_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def sound(piece: bytes) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-ar", str(SR), "-f", "f32le", "pipe:1"],
                       input=piece, capture_output=True, timeout=20, creationflags=_FLAGS)
    return np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], np.float32)


def pictures(piece: bytes) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-i", "pipe:0", "-map", "0:v:0", "-vf",
                        f"fps={FPS},scale=32:18:flags=area,format=gray", "-f", "rawvideo", "pipe:1"],
                       input=piece, capture_output=True, timeout=20, creationflags=_FLAGS)
    return np.frombuffer(r.stdout[:len(r.stdout) // 576 * 576], np.uint8).reshape(-1, 576).astype(np.int16)


def _find(x: np.ndarray, y: np.ndarray) -> tuple[int, float]:
    """Where in `y` the sound `x` is, and how alike it is there (1: the same)."""
    n = 1 << int(np.ceil(np.log2(len(y) + len(x))))
    hits = np.fft.irfft(np.fft.rfft(y, n) * np.conj(np.fft.rfft(x, n)), n)[:len(y) - len(x) + 1]
    power = np.concatenate([[0.0], np.cumsum(y.astype(np.float64) ** 2)])
    own = np.sqrt(np.maximum(power[len(x):] - power[:-len(x)], 1e-6) * float((x.astype(np.float64) ** 2).sum()))
    q = hits / own
    k = int(q.argmax())
    return k, float(q[k])


def heard_again(new: np.ndarray, before: np.ndarray) -> tuple[float, float, float] | None:
    """(where in `new` it begins, how long it goes on, how far back it was heard), in seconds, or None."""
    whole, base, n = np.concatenate([before, new]), len(before), int(PROBE * SR)
    best: list[tuple[int, int]] = []
    run: list[tuple[int, int]] = []
    for s in range(0, len(new) - n + 1, SR):
        x, lag = whole[base + s:base + s + n], None
        y = whole[max(0, base + s - int(BACK * SR)):base + s]
        if len(y) > n and float(np.sqrt((x ** 2).mean())) > QUIET:
            k, q = _find(x, y)
            if q > ALIKE:
                lag = len(y) - k
        if lag is None:
            run = []
        else:
            run = run + [(s, lag)] if run and abs(run[-1][1] - lag) < SR // 100 else [(s, lag)]
            best = max(best, run, key=len)
    if len(best) < RUN:
        return None
    return best[0][0] / SR, (best[-1][0] - best[0][0]) / SR + PROBE, best[0][1] / SR


def seen_again(new: np.ndarray, before: np.ndarray, at: float, long: float, back: float) -> bool:
    """Whether the picture was the same `back` seconds earlier, all through the stretch, and moved in it."""
    whole, base = np.concatenate([before, new]), len(before)
    a, b, d = base + int(at * FPS) + 1, base + int((at + long) * FPS) - 1, int(round(back * FPS))
    idx = [i for i in range(a, min(b, len(whole))) if i - d - 1 >= 0]
    if len(idx) < FPS * 2:
        return False
    off = [min(np.abs(whole[i] - whole[i - d + j]).mean() for j in (-1, 0, 1)) for i in idx]
    moved = [np.abs(whole[i] - whole[i - FPS]).mean() for i in idx if i >= FPS]
    return float(np.median(off)) < SAME and float(np.mean(moved)) > MOVES


class Watch:
    """One channel's pieces as they come."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.last: list[tuple[int, bytes, np.ndarray]] = []  # (number, the piece, its sound), the newest two
        self.done = -1
        self.times: list[float] = []
        self.used = time.time()

    def piece(self, number: int, data: bytes) -> float:
        """How many seconds back this piece jumps (0: it goes on from the one before)."""
        try:
            new = sound(data)
        except (OSError, subprocess.SubprocessError):
            new = np.empty(0, np.float32)
        near = [p for p in self.last if number - 2 <= p[0] < number]
        self.last, self.done = (near + [(number, data, new)])[-2:], number
        if not near or len(new) < SR * 4:
            return 0.0
        found = heard_again(new, np.concatenate([p[2] for p in near]))
        if not found:
            return 0.0
        try:
            if not seen_again(pictures(data), np.concatenate([pictures(p[1]) for p in near]), *found):
                return 0.0
        except (OSError, subprocess.SubprocessError):
            return 0.0
        self.times.append(time.time())
        return found[2]

    def lately(self) -> int:
        self.times = [t for t in self.times if time.time() - t < WINDOW]
        return len(self.times)
