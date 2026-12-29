"""Swedish lines made here, for what has none: no text from SVT, none in the film's own file, none at a subtitle site.

A programme's English is always there (a file, SVT's lines translated, or Whisper), so Swedish can be made from it, with
opus-mt-en-sv, the twin of the model that goes the other way (translate.py). Whole sentences are translated and shared
out over the lines again, as for English (translators.py). What is watched now comes first; the rest follows while it
is watched, and all of it is kept beside the programme's other files.
"""
import logging
import re
import threading
import time

from . import disk, translate, translators

log = logging.getLogger("app.in_swedish")

FIRST, BATCH = 8, 32  # sentences at a time: a few to begin with, so that something is there within a second
KEEP_EVERY = 20.0     # seconds between two savings while it goes on
_NOTE = re.compile(r"^[♪♫#\s]+|[♪♫#\s]+$")


def available() -> bool:
    return translate.available("sv")


def _ready(text: str) -> str:
    """An English sentence as the model reads it best: no music signs, and not all in capitals."""
    text = _NOTE.sub("", text)
    return text.capitalize() if len(text) > 4 and text.isupper() else text


def _swedish(texts: list[str]) -> list[str]:
    todo = [i for i, t in enumerate(texts) if any(ch.isalpha() for ch in t)]  # ("..." or "1984" stays as it is)
    out = list(texts)
    for i, sv in zip(todo, translators._sentences([_ready(texts[i]) for i in todo], "sv")):
        out[i] = sv
    return out


def at_once(english: list[dict]) -> list[dict]:
    """A few English lines in Swedish now (a live channel's)."""
    if not english:
        return []
    texts, spans, shape = translators.plan(english)
    return translators.rebuild(english, spans, shape, _swedish(texts), "sv")


class Lines:
    """One programme's English lines in Swedish, as far as they are done."""

    def __init__(self, path) -> None:
        self.path = path
        kept = disk.read(path) or {}
        self.done: dict[str, str] = {k: v for k, v in kept.items() if isinstance(k, str) and isinstance(v, str)}
        self.version = 0
        self._lock = threading.Lock()
        self._busy = False
        self._pos = 0.0  # where the player is
        self._key = None
        self._english: list[dict] = []
        self._plan: tuple = ([], [], [])
        self._made: tuple = (None, [])

    def of(self, english: list[dict], key: str, pos: float | None, wanted) -> tuple[list[dict], str, bool]:
        """(the lines that are done, their version, whether that is all of them). `key` names this English: it changes
        when that does. The rest is made while `wanted()`, from the line at `pos` on."""
        with self._lock:
            if pos is not None:
                self._pos = pos
            if key != self._key:
                self._key, self._english, self._plan = key, english, translators.plan(english)
            texts, spans, shape = self._plan
            missing = [u for u, t in enumerate(texts) if t not in self.done]
            version = f"{key}-{self.version}"
            if self._made[0] != version:
                gone = {i for u in missing for i, _, _ in spans[u]}
                built = translators.rebuild(self._english, spans, shape, [self.done.get(t, "") for t in texts], "sv")
                self._made = (version, [c for i, c in enumerate(built) if i not in gone and c["t"].strip(" –")])
            if missing and not self._busy and available():
                self._busy = True
                threading.Thread(target=self._go, args=(wanted,), daemon=True, name="in-swedish").start()
            return self._made[1], version, not missing

    def _next(self, n: int) -> list[str]:
        with self._lock:
            texts, spans, _ = self._plan
            todo = [(self._english[spans[u][0][0]]["e"] < self._pos - 5, u) for u, t in enumerate(texts) if t not in self.done]
        out: list[str] = []
        for _, u in sorted(todo):
            if texts[u] not in out:
                out.append(texts[u])
            if len(out) == n:
                break
        return out

    def _go(self, wanted) -> None:
        t0 = saved = time.time()
        n, count = FIRST, 0
        try:
            while wanted():
                texts = self._next(n)
                if not texts:
                    break
                got = _swedish(texts)
                with self._lock:
                    self.done.update(zip(texts, got))
                    self.version += 1
                count, n = count + len(texts), BATCH
                if time.time() - saved > KEEP_EVERY:
                    saved = time.time()
                    disk.keep(self.path, self.done)
            if count > FIRST:
                log.info("%s: %d sentences put into Swedish in %.1f s", self.path.parent.name, count, time.time() - t0)
        except Exception as e:  # (the English stays)
            log.warning("%s: no Swedish could be made: %s", self.path.parent.name, e)
        finally:
            if count:
                disk.keep(self.path, self.done)
            self._busy = False
