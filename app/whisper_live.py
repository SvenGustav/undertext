"""Near-real-time Swedish -> English subtitles with faster-whisper.

ffmpeg reads the episode's HLS audio from a start position and pipes 16 kHz
mono PCM. Audio is cut into chunks at quiet points (so sentences are rarely
split) and each chunk goes through Whisper's built-in "translate" task.
On the GPU this runs several times faster than playback, so the transcriber
stays ahead of the viewer. If the viewer seeks outside what has been
transcribed, the transcriber restarts at the new position.
"""
import contextlib
import glob
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urljoin

import numpy as np

from . import config, disk, loose, net

log = logging.getLogger("whisper")
SR = 16000
AHEAD_LIMIT = 600   # stay at most 10 minutes ahead of the viewer
IDLE_STOP = 300     # stop when no player has asked for 5 minutes
SAVE_EVERY = 20     # what was heard is written to disk this often while listening
RETRY_AFTER = 20.0  # seconds before a failed transcriber is started again

# Whisper works through 30 s at a time however short the piece it is given. On a weak computer (config.LIGHT) that is
# most of the work, so it gets pieces that nearly fill it, searches less widely and reads each once. That took 1.4 to
# 2.5 times less work on four minutes from two places in a programme, and the English was no worse (chrF 61.1 against
# 60.1, and 46.3 against 42.7).
PIECES = (22, 29) if config.LIGHT else (12, 24)  # seconds: cut at the quietest place between these
BEAM = 2 if config.LIGHT else 5
# A live channel can't wait for that much sound: its pieces are 4-9 s, and each cost as much as 30. On a 2012 laptop a
# football match took 16 s of work for every 6 s of talk, so no line was ever there in time. There Whisper is given
# the piece and this much silence after it instead of the whole 30 s: 60 s of talk then took 17 s, and the English was
# as good (chrF 59.6 against 58.1, and 43.5 against 41.2). With 1 s it lost its place and wrote the same words over and over (49.4).
ROOM = 3.0  # seconds

# Make the pip-installed CUDA/cuDNN DLLs visible to CTranslate2 on Windows.
for _d in glob.glob(os.path.join(sys.prefix, "Lib", "site-packages", "nvidia", "*", "bin")):
    os.add_dll_directory(_d)
    os.environ["PATH"] = _d + os.pathsep + os.environ["PATH"]

# Phrases Whisper tends to invent over silence or music (learned from subtitle credits on YouTube etc.).
_HALLUCINATION = re.compile(
    r"amara\.org|subtitles? (by|made by|created by)|translated by|thanks? (you )?for watching|"
    r"please subscribe|svensktextning|textning|undertexter|tack för att (?:du|ni) (?:har )?titta|^(\.\.\.|you)$",
    re.IGNORECASE,
)


class _Turns:
    """Whisper and the translators use the graphics card (or processor) one at a time. Text goes before sound: it takes a
    moment, and a piece of sound up to 25 s on a weak computer. With an ordinary lock Whisper, which asks for the next
    piece at once, kept nearly every turn: on 27 Dec 2026 an episode got 48 lines of English in three minutes, beside
    Whisper that went on hearing the film left before it."""

    def __init__(self) -> None:
        self._free, self._busy, self._texts = threading.Condition(), False, 0

    def _take(self, text: bool) -> None:
        with self._free:
            self._texts += text
            try:
                while self._busy or (self._texts and not text):
                    self._free.wait()
                self._busy = True
            finally:
                self._texts -= text

    def __enter__(self) -> None:
        self._take(False)

    def __exit__(self, *_) -> None:
        with self._free:
            self._busy = False
            self._free.notify_all()

    @contextlib.contextmanager
    def text(self):
        self._take(True)
        try:
            yield
        finally:
            self.__exit__()


_model = None
_model_lock = threading.Lock()
_gpu_lock = _Turns()
model_status = {"state": "not loaded", "error": None}


def only_the_sound(model) -> None:
    """Have `model` read the sound there is and ROOM after it, not the silence that fills it up to 30 s."""
    whole = model.encode

    def encode(features):
        used = np.flatnonzero(features.reshape(-1, features.shape[-1]).any(axis=0))  # (what is filled up is all zeros)
        frames = (int(used[-1]) + 1 if len(used) else 0) + int(ROOM * 100)
        return whole(np.ascontiguousarray(features[..., : frames + frames % 2]))
    model.encode = encode


def get_model():
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel

            model_status["state"] = "loading"
            t = time.time()
            try:
                _model = WhisperModel(config.WHISPER_MODEL, device=config.WHISPER_DEVICE, compute_type=config.WHISPER_COMPUTE_TYPE,
                                      cpu_threads=config.WHISPER_THREADS)
            except Exception as e:  # fall back to CPU so it still works without CUDA
                log.warning("GPU model load failed (%s); falling back to CPU 'small'", e)
                _model = WhisperModel("small", device="cpu", compute_type="int8")
                model_status["error"] = f"GPU unavailable, using CPU small model: {e}"
            if config.LIGHT or model_status["error"]:
                only_the_sound(_model)
            # Warm-up: the first call loads the voice-activity model and GPU kernels (~20 s).
            try:
                list(_model.transcribe(np.zeros(SR, dtype=np.float32), language="sv", task="translate", vad_filter=True)[0])
            except Exception as e:
                log.warning("warm-up failed: %s", e)
            model_status["state"] = "ready"
            log.info("Whisper model ready in %.1fs", time.time() - t)
        return _model


def preload() -> None:
    if config.LIGHT:
        return  # (its memory is taken only once a programme needs it)
    threading.Thread(target=get_model, daemon=True).start()


def _quietest_cut(buf: np.ndarray, lo: float, hi: float) -> int:
    """Index of the quietest 0.3 s window between lo and hi seconds."""
    win = int(0.3 * SR)
    a, b = int(lo * SR), min(int(hi * SR), len(buf)) - win
    if b <= a:
        return min(len(buf), int(hi * SR))
    frames = buf[a : b + win][: ((b + win - a) // win) * win].reshape(-1, win)
    i = int(np.argmin((frames**2).mean(axis=1)))
    return a + i * win + win // 2


def _split_long(seg_start: float, seg_end: float, text: str, max_len: float = 6.5) -> list[dict]:
    """Break long segments into readable cues, splitting text proportionally."""
    dur = seg_end - seg_start
    if dur <= max_len or len(text) < 60:
        return [{"s": seg_start, "e": seg_end, "t": text}]
    parts = max(2, int(np.ceil(dur / max_len)))
    words = text.split()
    per = max(1, int(np.ceil(len(words) / parts)))
    groups = [" ".join(words[i : i + per]) for i in range(0, len(words), per)]
    step = dur / len(groups)
    return [{"s": seg_start + i * step, "e": seg_start + (i + 1) * step, "t": g} for i, g in enumerate(groups)]


MIN_SPEECH_FOR_LANGUAGE = 2.5  # seconds; on silence or music Whisper confidently answers "nn"


def detect(chunk: np.ndarray) -> dict[str, float]:
    """Which language is spoken in `chunk`: {language: probability}; empty when there is too
    little speech to tell (then it must not vote: silence comes out as Nynorsk, 0.69)."""
    from faster_whisper.vad import VadOptions, collect_chunks, get_speech_timestamps

    stamps = get_speech_timestamps(chunk, VadOptions(min_silence_duration_ms=300))
    if sum(t["end"] - t["start"] for t in stamps) < MIN_SPEECH_FOR_LANGUAGE * SR:
        return {}
    speech = np.concatenate(collect_chunks(chunk, stamps)[0]) if stamps else chunk
    model = get_model()
    try:
        with _gpu_lock:
            _, _, probs = model.detect_language(speech)
    except Exception:
        return {}
    return dict(probs or [])


class LanguageGuess:
    """The language a live channel is speaking. Starts as Swedish and only changes when several
    chunks in a row clearly agree: a short Swedish chunk is easily taken for Norwegian, and
    Whisper told the wrong language writes nonsense."""

    def __init__(self, default: str = "sv", keep: float = 0.6, switch: float = 0.6) -> None:
        self.default, self.keep, self.switch = default, keep, switch
        self.avg: dict[str, float] = {default: 1.0}

    def add(self, probs: dict[str, float]) -> None:
        if not probs:
            return
        for lang in set(self.avg) | set(probs):
            self.avg[lang] = self.keep * self.avg.get(lang, 0.0) + (1 - self.keep) * probs.get(lang, 0.0)
        self.avg = {k: v for k, v in self.avg.items() if v > 0.01 or k == self.default}

    @property
    def current(self) -> str:
        lang = max(self.avg, key=self.avg.get)
        return lang if lang == self.default or self.avg[lang] >= self.switch else self.default


def _not_heard(speech: list[tuple], heard: list[dict], pad: float = 0.6, least: float = 1.2) -> list[tuple]:
    """Where there is speech and no line, in s."""
    out = []
    for a, b in speech:
        for c in heard:
            if c["e"] + pad <= a or c["s"] - pad >= b:
                continue
            if c["s"] - pad - a >= least:
                out.append((a, c["s"] - pad))
            a = max(a, c["e"] + pad)
        if b - a >= least:
            out.append((a, b))
    return out


def _by_tiny(chunk: np.ndarray, offset: float, quick: bool, task: str) -> list[dict] | None:
    """Swedish speech by TinyASR, and opus-mt for its English (tiny_ear.py). Whisper is given the stretches where
    something was said and TinyASR wrote nothing, and those in another language. None: Whisper is to do it all."""
    from . import tiny_ear, translators
    if not tiny_ear.on() or (task == "translate" and not translators.available()):
        return None
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    speech = [(t["start"] / SR, t["end"] / SR) for t in get_speech_timestamps(chunk, VadOptions(min_silence_duration_ms=300))]
    if not speech:
        return []
    heard = tiny_ear.hear(chunk)
    if heard is None:
        return None
    turns: list[list[float]] = []  # some 8 s at a time: an interview changes language with every answer
    for a, b in speech:
        if turns and b - turns[-1][0] <= 8 and a - turns[-1][1] < 1.5:
            turns[-1][1] = b
        else:
            turns.append([a, b])
    other = [(a, b) for a, b in turns if b - a >= MIN_SPEECH_FOR_LANGUAGE and tiny_ear.foreign(chunk[int(a * SR):int(b * SR)])]
    heard = [c for c in heard if not any(a <= (c["s"] + c["e"]) / 2 <= b for a, b in other)]
    left: list[list[float]] = []
    for a, b in sorted(other + _not_heard([x for x in speech if not any(a <= x[0] and x[1] <= b for a, b in other)], heard)):
        if left and a - left[-1][1] < 1.0:
            left[-1][1] = max(b, left[-1][1])
        else:
            left.append([a, b])
    new = [{"s": offset + c["s"], "e": offset + c["e"], "t": c["t"]} for c in heard]
    if new and task == "translate":
        new = translators.run("opus", new)
    for a, b in left:
        a, b = max(0.0, a - 0.2), min(len(chunk) / SR, b + 0.2)
        new += _by_whisper(chunk[int(a * SR):int(b * SR)], offset + a, "sv", quick, task)
    return sorted((c for c in new if c["t"].strip()), key=lambda c: c["s"])


def translate(chunk: np.ndarray, offset: float, language: str | None = "sv", quick: bool = False, task: str = "translate") -> list[dict]:
    """Speech in `chunk` as cues timed from `offset`: in English, or (task "transcribe") in the words that are said."""
    got = _by_tiny(chunk, offset, quick, task) if language == "sv" else None
    return _by_whisper(chunk, offset, language, quick, task) if got is None else got


def _by_whisper(chunk: np.ndarray, offset: float, language: str | None = "sv", quick: bool = False, task: str = "translate") -> list[dict]:
    """Speech in `chunk` (Swedish unless told otherwise) -> English cues, timed from `offset`.
    task "transcribe": the words as they are said, in their own language.
    quick: for a live channel, where the lines have to be there before the picture is. Whisper reads a stretch it
    is unsure of again and again, up to six times (song is the usual case: 7 s of a Christmas concert took 19.5 s,
    the lines ran out and the TV stopped the picture to wait for them). Live it reads once, and what it was
    unsure of is left out."""
    model = get_model()
    with _gpu_lock:
        segments, _ = model.transcribe(
            chunk,
            language=language,
            task=task,
            beam_size=BEAM,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
            **({"temperature": 0.0} if quick or config.LIGHT else {}),
            # (nobody says more than some 8 word pieces a second: what goes on longer is the same words over and over)
            **({"max_new_tokens": 20 + int(len(chunk) / SR * 8)} if quick and config.LIGHT else {}),
        )
        new = []
        for seg in segments:
            text = seg.text.strip()
            if not text or _HALLUCINATION.search(text):
                continue
            if (quick or config.LIGHT) and getattr(seg, "compression_ratio", 0) > 2.4:
                continue  # (the same words over and over: a second reading would have been asked for)
            if quick and getattr(seg, "avg_logprob", 0) < -1.2:
                continue  # (a guess)
            new += _split_long(offset + seg.start, offset + min(seg.end, len(chunk) / SR), text)
    return new


def lines(chunk: np.ndarray, offset: float, language: str | None, to: str = "en", quick: bool = False) -> list[dict]:
    """Speech in `chunk` as cues in English, or in Swedish: Swedish speech in the words that are said, any other put into
    English by Whisper and from there into Swedish."""
    if to != "sv":
        return translate(chunk, offset, language, quick=quick)
    if language == "sv":
        return translate(chunk, offset, language, quick=quick, task="transcribe")
    from . import in_swedish
    return in_swedish.at_once(translate(chunk, offset, language, quick=quick)) if in_swedish.available() else []


PIECE = 6.0  # an IPTV film's pieces are 6 s long (iptv_vod.SEG)
_SKIPPED = re.compile(r"(?:Failed to open segment|Segment) (\d+) of playlist")
CACHE_FORMAT = 2  # 2: IPTV films kept on the pieces' clock when a piece is skipped (1 closed the gap: lines too early)


def keep_time(audio_url: str) -> list[str]:
    """ffmpeg's arguments to keep an IPTV film's clock. Its transcriber reads the pieces the player has made and
    skips one that isn't there; without this the audio after it would close up over the gap, and every later
    line would come that much too early (20 s after a few skips). Silence goes in the gap instead."""
    return ["-af", "aresample=async=1:first_pts=0"] if "/iptv/v/" in audio_url else []


def seek(audio_url: str, start: float) -> list[str]:
    """ffmpeg's arguments to start reading at `start` s of the programme. An IPTV film's pieces (iptv_vod) are
    made from wherever the player is, so the first one ffmpeg can read may be from the middle and it would
    count from there: seek by the pieces' own clock instead, on which piece n starts at n * 6 + 1.4 s
    (MPEG-TS's start delay)."""
    if "/iptv/v/" in audio_url:
        return ["-seek_timestamp", "1", "-ss", f"{max(0.0, start) + 1.4:.2f}"]
    return ["-ss", f"{max(0.0, start):.2f}"]


def cut_playlist(text: str, base: str, start: float) -> tuple[str, float] | None:
    """An HLS playlist that begins at the piece playing at `start` s, and how far into that piece `start` is.
    None if it can't be cut safely (a live or master playlist, or pieces given as byte ranges).
    The pieces keep their numbers: without an IV of its own, an encrypted piece is unlocked by its number."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if "#EXT-X-ENDLIST" not in lines or any(ln.startswith(("#EXT-X-BYTERANGE", "#EXT-X-STREAM-INF")) for ln in lines):
        return None
    head, pieces, tags = [], [], []
    number, at, length = 0, 0.0, 0.0
    held: list[str] = []  # the key and the file header in force, in the order they came
    for ln in lines:
        if ln.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            number = int(ln.split(":", 1)[1])
        elif ln.startswith(("#EXT-X-KEY:", "#EXT-X-MAP:")):
            ln = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{urljoin(base, m.group(1))}"', ln)
            held = [h for h in held if h[:11] != ln[:11]] + [ln]
            tags.append(ln)
        elif ln.startswith("#EXTINF:"):
            length = float(ln[8:].split(",", 1)[0])
            tags.append(ln)
        elif ln.startswith(("#EXT-X-VERSION:", "#EXT-X-TARGETDURATION:", "#EXT-X-PLAYLIST-TYPE:")):
            head.append(ln)
        elif ln.startswith("#EXT-X-DISCONTINUITY") and not ln.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
            tags.append(ln)
        elif not ln.startswith("#"):
            pieces.append((at, length, list(held), tags + [urljoin(base, ln)]))
            at, tags = at + length, []
    if not pieces:
        return None
    first = next((i for i, (a, n, _, _) in enumerate(pieces) if start < a + n), len(pieces) - 1)
    a, _, before, own = pieces[first]
    out = ["#EXTM3U"] + head + [f"#EXT-X-MEDIA-SEQUENCE:{number + first}"] + before
    out += [ln for ln in own if ln not in before]
    for _, _, _, own in pieces[first + 1:]:
        out += own
    return "\n".join(out + ["#EXT-X-ENDLIST", ""]), max(0.0, start - a)


def source(audio_url: str, start: float) -> tuple[list[str], str | None]:
    """ffmpeg's arguments to read the programme from `start` s, and a file to delete afterwards (or None).
    Some ffmpeg versions (7.1.5 in Debian 13) never find the place when told to seek in SVT's audio: they read
    piece after piece and give nothing, so a programme started partway in had no English. They are given a
    playlist that begins there instead."""
    if start > 0 and "/iptv/v/" not in audio_url:
        try:
            r = net.get(audio_url, timeout=20, follow_redirects=True)
            r.raise_for_status()
            cut = cut_playlist(r.text, str(r.url), start)
        except Exception as e:  # (ffmpeg's own seek is still worth a try)
            log.info("couldn't cut the playlist (%s): ffmpeg seeks by itself", type(e).__name__)
            cut = None
        if cut:
            fd, path = tempfile.mkstemp(prefix="undertext-", suffix=".m3u8")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(cut[0])
            return ["-protocol_whitelist", "file,http,https,tcp,tls,crypto", "-i", path, "-ss", f"{cut[1]:.3f}"], path
    return seek(audio_url, start) + ["-i", audio_url], None


def _forget(path: str | None) -> None:
    if path:
        try:
            os.unlink(path)
        except OSError:
            pass


def listen(audio_url: str, start: float, seconds: float) -> dict:
    """For the eval page: what Whisper hears in a stretch of the programme (Swedish, written down)
    and what it makes of it in English, timed from the programme's start."""
    read, made = source(audio_url, start)
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"] + read + ["-t", f"{seconds:.2f}",
           "-vn", "-ac", "1", "-ar", str(SR)] + keep_time(audio_url) + ["-f", "f32le", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=90,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    finally:
        _forget(made)
    audio = np.frombuffer(raw[: len(raw) // 4 * 4], dtype=np.float32)
    if len(audio) < SR:
        raise RuntimeError("No audio in that stretch.")
    model = get_model()
    out = {}
    for task in ("transcribe", "translate"):
        with _gpu_lock:
            segments, _ = model.transcribe(audio, language="sv", task=task, beam_size=5, vad_filter=True,
                                           vad_parameters={"min_silence_duration_ms": 300},
                                           condition_on_previous_text=False)
            out[task] = [{"s": round(start + seg.start, 2), "e": round(start + seg.end, 2), "t": seg.text.strip()}
                         for seg in segments if seg.text.strip()]
    return {"heard": out["transcribe"], "english": out["translate"]}


class LiveTranscriber:
    def __init__(self, audio_url: str, cache_file, duration: float | None, language: str | None = "sv", to: str = "en") -> None:
        self.audio_url = audio_url
        self.language = language  # what is spoken (an IPTV film can be Norwegian or English)
        self.to = to              # the language of the lines. In Swedish it matters what is spoken, so the first pieces are asked
        self._guess: LanguageGuess | None = None
        self._told = 0
        self.cache_file = cache_file
        self.duration = duration or 0
        self.cues: list[dict] = []
        self.covered: list[list[float]] = []  # merged [start, end] intervals that are done
        self.head: float | None = None  # position the running worker has reached
        self.worker_start: float | None = None
        self.version = 0
        self.error: str | None = None
        self.failed_at = 0.0
        self.last_pos = 0.0
        self.last_seen = time.time()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._skipped: list[int] = []  # pieces the running worker's ffmpeg skipped (an IPTV film's)
        self._gap_restart = 0.0
        self._saved = time.time()
        self._load_cache()

    # ---- cache ----
    def _load_cache(self) -> None:
        d = disk.read(self.cache_file)  # (a damaged file is heard again, not a job that fails)
        if d:
            cues, covered = (loose.fit(d.get("cues"), [{"s": float, "e": float, "t": str}]), d.get("covered"))
            if cues is None or not all("s" in c and "e" in c and "t" in c for c in cues) or not isinstance(covered, list) or \
                    not all(isinstance(x, list) and len(x) == 2 and all(loose.number(y) is not None for y in x) for x in covered):
                log.info("what was heard before couldn't be read: listening again")
                return
            if "/iptv/v/" in self.audio_url and d.get("format", 1) < CACHE_FORMAT:
                log.info("English for %s made before the clock fix: making it again", self.audio_url.split("/")[-2])
                return
            self.cues, self.covered = d["cues"], d["covered"]
            self.version = 1

    def _save_cache(self) -> None:
        self._saved = time.time()
        disk.keep(self.cache_file, {"cues": self.cues, "covered": self.covered, "format": CACHE_FORMAT})  # (a full disk is no reason to stop listening)

    # ---- coverage ----
    def _is_covered(self, pos: float) -> bool:
        return any(a - 0.5 <= pos <= b for a, b in self.covered)

    def _add_covered(self, a: float, b: float) -> None:
        ivs = sorted(self.covered + [[a, b]])
        merged: list[list[float]] = []
        for s, e in ivs:
            if merged and s <= merged[-1][1] + 0.5:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        self.covered = merged

    def _remove_covered(self, a: float, b: float) -> None:
        out: list[list[float]] = []
        for s, e in self.covered:
            if e <= a or s >= b:
                out.append([s, e])
                continue
            if s < a:
                out.append([s, a])
            if e > b:
                out.append([b, e])
        self.covered = out

    def _uncover_skipped(self, skipped: list[int]) -> None:
        """Pieces ffmpeg skipped are silence here, not done: the player's position there starts them again."""
        for n in skipped:
            self._remove_covered(n * PIECE, (n + 1) * PIECE)

    @property
    def complete(self) -> bool:
        return bool(self.duration) and any(a <= 1 and b >= self.duration - 2 for a, b in self.covered)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ---- control ----
    def ensure(self, pos: float) -> None:
        """Make sure subtitles around `pos` are (being) produced."""
        with self._lock:
            self.last_pos, self.last_seen = pos, time.time()
            if self.complete:
                return
            if not self.running and self.error and time.time() - self.failed_at < RETRY_AFTER:
                return  # it just failed (no audio, ffmpeg): don't start it again on every poll
            # Already transcribed here: keep going from the end of this stretch.
            for a, b in self.covered:
                if a - 0.5 <= pos <= b:
                    if self.running and self.worker_start is not None and a - 0.5 <= self.worker_start <= b + 1:
                        return
                    if self.duration and b >= self.duration - 2:
                        return
                    if self.running and self.head is not None and self.head > pos:
                        return
                    self._restart(b)
                    return
            if self.running and self.head is not None and self.worker_start is not None:
                if self.worker_start <= pos <= self.head + 45:
                    # ...unless the viewer reached a piece it skipped (made now that the player is there)
                    if int(pos // PIECE) not in self._skipped or time.time() - self._gap_restart < 20:
                        return
                    self._gap_restart = time.time()
            self._restart(max(0.0, pos - 1.0))

    def go_on(self, pos: float) -> None:
        """Only to check a subtitle file: any stretch will do, so a slow GPU isn't made to start over each time the
        player gets ahead of it (unless it went far away)."""
        if self.running and self.head is not None and abs(pos - self.head) < 900:
            self.last_pos, self.last_seen = max(pos, self.head), time.time()
        else:
            self.ensure(pos)

    def _signal_stop(self) -> None:
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def stop(self) -> None:
        with self._lock:
            self._signal_stop()
        if self._thread:
            self._thread.join(timeout=5)

    def _restart(self, start: float) -> None:
        # Called with self._lock held: signal the old worker but don't wait for it.
        self._signal_stop()
        self._stop = threading.Event()
        self.error = None
        self.worker_start = self.head = start
        self._thread = threading.Thread(target=self._run, args=(start, self._stop), daemon=True)
        self._thread.start()

    # ---- worker ----
    @property
    def foreign(self) -> bool:
        """Another language than Swedish is spoken, by what was heard."""
        return self._told >= 2 and self._guess is not None and self._guess.current != "sv"

    def _spoken(self, chunk: np.ndarray) -> str | None:
        """The language, from what a list says and the first few pieces with speech in them."""
        if self._told < 4:
            probs = detect(chunk)
            if probs:
                self._told += 1
                if self._guess is None:
                    self._guess = LanguageGuess(self.language or max(probs, key=probs.get))
                self._guess.add(probs)
        return self._guess.current if self._guess else self.language

    def _transcribe(self, chunk: np.ndarray, offset: float, stop: threading.Event, skipped: list[int] | None = None) -> None:
        new = lines(chunk, offset, self._spoken(chunk), self.to) if self.to != "en" else translate(chunk, offset, self.language)
        end = offset + len(chunk) / SR
        with self._lock:
            self.cues = [c for c in self.cues if not (offset <= c["s"] < end)] + new
            self.cues.sort(key=lambda c: c["s"])
            self._add_covered(offset, end)
            self._uncover_skipped(list(skipped or []))
            if not stop.is_set():
                self.head = end
            self.version += 1
            # Kept as it goes, not only when the listening ends: a restart in the middle of a film lost all that
            # was heard, and with it where each line of a subtitle file belongs.
            if self.cues and time.time() - self._saved > SAVE_EVERY:
                try:
                    self._save_cache()
                except OSError as e:
                    log.info("what was heard wasn't kept: %s", e)

    def _run(self, start: float, stop: threading.Event) -> None:
        proc = made = None
        skipped: list[int] = []  # pieces ffmpeg couldn't get (an IPTV film's): silence, so not done
        try:
            get_model()
            read, made = source(self.audio_url, start)
            if stop.is_set():
                return
            cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning"] + read + [
                   "-vn", "-ac", "1", "-ar", str(SR)] + keep_time(self.audio_url) + ["-f", "f32le", "-"]
            self._proc = proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._skipped = skipped
            pieces = bool(keep_time(self.audio_url))

            def watch_errors(err=proc.stderr) -> None:
                for line in iter(err.readline, b""):
                    m = _SKIPPED.search(line.decode("utf-8", "replace")) if pieces else None
                    if m and int(m.group(1)) not in skipped:
                        skipped.append(int(m.group(1)))
            threading.Thread(target=watch_errors, daemon=True).start()
            buf = np.empty(0, dtype=np.float32)
            buf_start = start
            first = True
            while not stop.is_set():
                # Real time, not batch: pause once far enough ahead; give up when nobody is watching.
                while not stop.is_set() and buf_start - self.last_pos > AHEAD_LIMIT and time.time() - self.last_seen < IDLE_STOP:
                    time.sleep(1)
                if time.time() - self.last_seen >= IDLE_STOP:
                    log.info("no viewer for %d s; stopping at %.0f s", IDLE_STOP, buf_start)
                    break
                data = proc.stdout.read(SR * 4 * 2)  # ~2 s of audio
                eof = not data
                if data:
                    buf = np.concatenate([buf, np.frombuffer(data[: len(data) // 4 * 4], dtype=np.float32)])
                # Short first chunk so subtitles appear quickly, longer ones afterwards.
                lo, hi = (3, 8) if first else PIECES
                while not stop.is_set() and (len(buf) >= hi * SR or (eof and len(buf) > SR * 0.5)):
                    cut = len(buf) if (eof and len(buf) < hi * SR) else _quietest_cut(buf, lo, hi)
                    self._transcribe(buf[:cut], buf_start, stop, skipped)
                    buf_start += cut / SR
                    buf = buf[cut:]
                    first = False
                    if stop.is_set():
                        return
                if eof:
                    break
        except Exception as e:  # surfaced to the player
            log.exception("transcriber failed")
            self.error, self.failed_at = str(e), time.time()
        finally:
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()  # (Windows can't delete a file that is still open)
            _forget(made)
            with self._lock:
                if proc:
                    self._uncover_skipped(list(skipped))
                if self.cues:
                    try:
                        self._save_cache()
                    except OSError as e:  # (the file is open elsewhere: the next save has it)
                        log.info("what was heard wasn't kept: %s", e)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "cues": list(self.cues),
                "version": self.version,
                "covered": [list(c) for c in self.covered],
                "head": self.head,
                "running": self.running,
                "complete": self.complete,
                "error": self.error,
                "model": model_status,
            }
