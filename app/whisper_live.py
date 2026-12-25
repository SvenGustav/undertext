"""Near-real-time Swedish -> English subtitles with faster-whisper.

ffmpeg reads the episode's HLS audio from a start position and pipes 16 kHz
mono PCM. Audio is cut into chunks at quiet points (so sentences are rarely
split) and each chunk goes through Whisper's built-in "translate" task.
On the GPU this runs several times faster than playback, so the transcriber
stays ahead of the viewer. If the viewer seeks outside what has been
transcribed, the transcriber restarts at the new position.
"""
import glob
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time

import numpy as np

from . import config

log = logging.getLogger("whisper")
SR = 16000
AHEAD_LIMIT = 600   # stay at most 10 minutes ahead of the viewer
IDLE_STOP = 300     # stop when no player has asked for 5 minutes
SAVE_EVERY = 20     # what was heard is written to disk this often while listening
RETRY_AFTER = 20.0  # seconds before a failed transcriber is started again

# Make the pip-installed CUDA/cuDNN DLLs visible to CTranslate2 on Windows.
for _d in glob.glob(os.path.join(sys.prefix, "Lib", "site-packages", "nvidia", "*", "bin")):
    os.add_dll_directory(_d)
    os.environ["PATH"] = _d + os.pathsep + os.environ["PATH"]

# Phrases Whisper tends to invent over silence or music (learned from subtitle credits on YouTube etc.).
_HALLUCINATION = re.compile(
    r"amara\.org|subtitles? (by|made by|created by)|translated by|thanks? (you )?for watching|"
    r"please subscribe|svensktextning|textning|undertexter|^(\.\.\.|you)$",
    re.IGNORECASE,
)

_model = None
_model_lock = threading.Lock()
_gpu_lock = threading.Lock()
model_status = {"state": "not loaded", "error": None}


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


def translate(chunk: np.ndarray, offset: float, language: str | None = "sv", quick: bool = False) -> list[dict]:
    """Speech in `chunk` (Swedish unless told otherwise) -> English cues, timed from `offset`.
    quick: for a live channel, where the lines have to be there before the picture is. Whisper reads a stretch it
    is unsure of again and again, up to six times (song is the usual case: 7 s of a Christmas concert took 19.5 s,
    the lines ran out and the TV stopped the picture to wait for them). Live it reads once, and what it was
    unsure of is left out."""
    model = get_model()
    with _gpu_lock:
        segments, _ = model.transcribe(
            chunk,
            language=language,
            task="translate",
            beam_size=5,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
            **({"temperature": 0.0} if quick else {}),
        )
        new = []
        for seg in segments:
            text = seg.text.strip()
            if not text or _HALLUCINATION.search(text):
                continue
            if quick and (getattr(seg, "compression_ratio", 0) > 2.4 or getattr(seg, "avg_logprob", 0) < -1.2):
                continue  # (what a second reading would have been asked for: the same words over and over, or a guess)
            new += _split_long(offset + seg.start, offset + min(seg.end, len(chunk) / SR), text)
    return new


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


def listen(audio_url: str, start: float, seconds: float) -> dict:
    """For the eval page: what Whisper hears in a stretch of the programme (Swedish, written down)
    and what it makes of it in English, timed from the programme's start."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"] + seek(audio_url, start) + ["-t", f"{seconds:.2f}",
           "-i", audio_url, "-vn", "-ac", "1", "-ar", str(SR)] + keep_time(audio_url) + ["-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True, timeout=90,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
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
    def __init__(self, audio_url: str, cache_file, duration: float | None, language: str = "sv") -> None:
        self.audio_url = audio_url
        self.language = language  # what is spoken (an IPTV film can be Norwegian or English)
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
        if self.cache_file.exists():
            try:
                d = json.loads(self.cache_file.read_text(encoding="utf-8"))
                d["cues"], d["covered"]
            except (OSError, ValueError, KeyError, TypeError) as e:  # (a damaged file is heard again, not a job that fails)
                log.info("what was heard before couldn't be read (%s): listening again", type(e).__name__)
                return
            if "/iptv/v/" in self.audio_url and d.get("format", 1) < CACHE_FORMAT:
                log.info("English for %s made before the clock fix: making it again", self.audio_url.split("/")[-2])
                return
            self.cues, self.covered = d["cues"], d["covered"]
            self.version = 1

    def _save_cache(self) -> None:
        self._saved = time.time()
        # (never half a file, if the server stops now; a name of its own, as two listeners can share a file)
        tmp = self.cache_file.with_name(f"{self.cache_file.name}.{id(self):x}.tmp")
        tmp.write_text(json.dumps({"cues": self.cues, "covered": self.covered, "format": CACHE_FORMAT}), encoding="utf-8")
        tmp.replace(self.cache_file)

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
    def _transcribe(self, chunk: np.ndarray, offset: float, stop: threading.Event, skipped: list[int] | None = None) -> None:
        new = translate(chunk, offset, self.language)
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
        proc = None
        skipped: list[int] = []  # pieces ffmpeg couldn't get (an IPTV film's): silence, so not done
        try:
            get_model()
            cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning"] + seek(self.audio_url, start) + [
                   "-i", self.audio_url, "-vn", "-ac", "1", "-ar", str(SR)] + keep_time(self.audio_url) + ["-f", "f32le", "-"]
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
                lo, hi = (3, 8) if first else (12, 24)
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
