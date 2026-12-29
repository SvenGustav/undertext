"""English subtitles for SVT's live channels (SVT1, SVT2, SVT24, SVT Barn, Kunskapskanalen).

The channel's Swedish audio playlist is followed like a player would: every
second the playlist is re-read, new 3.2 s segments are fetched and decoded,
and short chunks (4-9 s, cut at quiet points) go through Whisper's translate
task. Every segment carries EXT-X-PROGRAM-DATE-TIME, so cue times are wall-clock
(Unix seconds). The player knows the wall-clock time of the frame it shows
(hls.js `playingDate`), which lines the two up regardless of how far behind
the live edge each one is.

The viewer runs ~15 s behind the live edge, and a chunk is translated about
1-2 s after its audio appears, so subtitles are normally ready in time.
"""
import bisect
import logging
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx
from . import net
import numpy as np

from . import config, loose, svt
from .live_captions import Captions
from .translate import available as translate_ready
from .whisper_live import SR, LanguageGuess, _quietest_cut, detect, get_model, lines, model_status, translate

log = logging.getLogger("live")

CHANNEL_RE = re.compile(r"^(ch-[a-z0-9]+|iptv-[0-9a-f]{10})$")  # SVT's channels, and IPTV ones (iptv.py)
IDLE_STOP = 60     # stop a minute after the last player asked
KEEP = 20 * 60     # keep the last 20 minutes of cues
BROKE_MAX = 60     # s of pieces that break off, one after another, before it gives up for a while
LO, HI = 4.0, 9.0  # chunk length range in seconds
SURE, AGAIN = 3, 5  # a weak computer: once this many chunks have said which language it is, only every fifth is asked


@dataclass
class Segment:
    seq: int
    start: float  # Unix seconds
    dur: float
    url: str


def parse_media_playlist(text: str, base: str) -> tuple[str | None, list[Segment]]:
    """(init segment URL, segments with wall-clock start) from an HLS media playlist."""
    init = None
    seq = 0
    pdt = dur = None
    out: list[Segment] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            seq = loose.whole(line.split(":", 1)[1].strip(), seq)
        elif line.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', line)
            try:
                init = urljoin(base, m.group(1)) if m else None
            except ValueError:
                init = None
        elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            try:
                pdt = _parse_time(line.split(":", 1)[1])
            except (ValueError, OverflowError, OSError):  # (not a time: counted on from the piece before)
                pdt = None
        elif line.startswith("#EXTINF:"):
            dur = loose.number(line.split(":", 1)[1].split(",")[0])
        elif line and not line.startswith("#"):
            if pdt is None and out:
                pdt = out[-1].start + out[-1].dur
            if pdt is not None and dur is not None:
                try:
                    out.append(Segment(seq, pdt, float(dur), urljoin(base, line)))
                except ValueError:  # (not an address)
                    pass
            seq += 1
            pdt = dur = None
    return init, out


def _parse_time(s: str) -> float:
    from datetime import datetime

    s = s.strip().replace("Z", "+00:00")
    return datetime.fromisoformat(s).timestamp()


def live_audio_url(channel: str) -> str:
    if channel.startswith("iptv-"):
        from . import iptv
        return iptv.audio_playlist_url(channel)
    with net.client(headers=svt.UA, follow_redirects=True, timeout=20) as c:
        r = c.get(svt.VIDEO_API + channel)
        if r.status_code >= 400:
            raise svt.SvtError(f"SVT has no channel {channel}.")
        try:
            refs = svt.streams(loose.read(r.content, svt.VIDEO))
        except ValueError:
            raise svt.SvtError("SVT's answer about the channel couldn't be read.")
        master = refs.get("hls-cmaf-live") or refs.get("hls")
        if not master:
            raise svt.SvtError("No HLS stream for this channel.")
        audio = svt._audio_playlist(master, c.get(master).text)
        if not audio:
            raise svt.SvtError("No Swedish audio track found for this channel.")
        return audio


def decode(data: bytes) -> np.ndarray:
    """fMP4 (init + fragments) -> 16 kHz mono float32."""
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
         "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        input=data, capture_output=True, timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return np.frombuffer(r.stdout[: len(r.stdout) // 4 * 4], dtype=np.float32)


class LiveChannel:
    def __init__(self, channel: str, language: str | None = "sv", to: str = "en") -> None:
        self.channel = channel
        self.to = to  # the language of its lines (English and Swedish are two of these, and only the one that is watched runs)
        self.key = channel if to == "en" else f"{channel}/{to}"
        self.cues: list[dict] = []
        self.version = 0
        self.covered: list[list[float]] = []  # one stretch per worker run, Unix seconds
        self.error: str | None = None
        self.failed_at = 0.0
        # Swedish (SVT) until the channel clearly speaks something else. None: not known (an IPTV
        # channel without tvg-language), so the first speech heard decides.
        self.language: LanguageGuess | None = LanguageGuess(language) if language else None
        self._told = self._since = 0         # chunks that said which language it is, and chunks since one was asked
        self.run_from: float | None = None   # where the current run was asked to start
        self.run_cov: list[float] | None = None  # the stretch the current run has covered so far
        self.last_pos = 0.0
        self.last_seen = time.time()
        # SVT's own captions of the programme, translated (live_captions.py). Where a programme has them Whisper
        # isn't asked. (A list's channel has none in its stream.)
        self.caps: Captions | None = Captions(channel) if channel.startswith("ch-") and to == "en" else None
        self.captioned = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def ensure(self, pos: float) -> None:
        """The viewer is at wall-clock `pos`: make sure subtitles are being produced from there."""
        with self._lock:
            self.last_pos, self.last_seen = pos, time.time()
            if not self.running and self.error and time.time() - self.failed_at < 20:
                return  # it just failed: don't start it again on every poll
            if self.running and self.run_from is not None:
                cov = self.run_cov
                if cov is None:  # this run has nothing yet: give it time
                    if self.run_from - 2 <= pos <= self.run_from + 90:
                        return
                # Inside (or just past) what this run covers, or behind it but no further back than
                # the run asked for: SVT's audio playlist only reaches ~30 s back, so a viewer held
                # further back can't be caught up by starting again (that only loops).
                elif min(cov[0], self.run_from) - 2 <= pos <= cov[1] + 60:
                    return
            self._start(pos - 1.0)

    def _start(self, start: float) -> None:
        self._stop.set()
        self._stop = threading.Event()
        self.error = None
        self.run_from, self.run_cov = start, None
        self._thread = threading.Thread(target=self._run, args=(start, self._stop), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _add(self, chunk: np.ndarray, start: float, stop: threading.Event) -> None:
        end = start + len(chunk) / SR
        captioned = self.caps is not None and self.caps.flowing(start, end)
        if captioned != self.captioned:
            self.captioned = captioned
            log.info("%s: %s", self.channel, "the programme has SVT's subtitles: they are translated, and Whisper rests"
                     if captioned else "no prepared subtitles here: Whisper listens")
        if captioned:
            new = []
        else:
            new = self._heard(chunk, start)
        with self._lock:
            if stop.is_set():
                return
            keep_from = end - KEEP
            self.cues = [c for c in self.cues if c["e"] > keep_from and not (start <= c["s"] < end)] + new
            self.cues.sort(key=lambda c: c["s"])
            if self.covered and abs(self.covered[-1][1] - start) < 1.0:
                self.covered[-1][1] = end
            else:
                self.covered.append([start, end])
            self.run_cov = self.covered[-1]
            self.covered = [c for c in self.covered if c[1] > keep_from]
            self.version += 1

    def _heard(self, chunk: np.ndarray, start: float) -> list[dict]:
        probs = {}
        if not config.LIGHT or self._told < SURE or self._since >= AGAIN - 1:  # (it costs as much as reading the chunk)
            probs = detect(chunk)
            self._told, self._since = self._told + bool(probs), 0
        else:
            self._since += 1
        if self.language is None and probs:
            self.language = LanguageGuess(max(probs, key=probs.get))
            log.info("%s: speaking %s", self.channel, self.language.default)
        if self.language is not None:
            lang = self.language.current
            self.language.add(probs)
            if self.language.current != lang:
                log.info("%s: now speaking %s", self.channel, self.language.current)
        lang = self.language.current if self.language else None
        return translate(chunk, start, lang, quick=True) if self.to == "en" else lines(chunk, start, lang, self.to, quick=True)

    def _run(self, start: float, stop: threading.Event) -> None:
        try:
            if self.caps is not None:  # (first: its captions need no model, and are there within a second or two)
                threading.Thread(target=self.caps.follow, args=(stop,), daemon=True, name=f"captions-{self.channel}").start()
                threading.Thread(target=self.caps.better, args=(stop,), daemon=True, name=f"captions-hymt-{self.channel}").start()
            get_model()
            audio_url = live_audio_url(self.channel)
            log.info("%s: following %s from %s", self.channel, audio_url, time.strftime("%X", time.localtime(start)))
            init = b""
            complained = broke = 0.0
            next_seq: int | None = None
            buf = np.empty(0, dtype=np.float32)
            buf_start: float | None = None
            # (X-Reader: an IPTV channel's own reads, iptv.py, don't count as a player using its connection)
            mark = {"X-Reader": "transcriber"} if self.channel.startswith("iptv-") else {}  # (only to this PC, never to SVT)
            with net.client(headers=svt.UA | mark, follow_redirects=True, timeout=15) as c:
                while not stop.is_set():
                    if time.time() - self.last_seen > IDLE_STOP:
                        log.info("%s: no viewer for %d s, stopping", self.channel, IDLE_STOP)
                        break
                    try:
                        r = c.get(audio_url)
                    except httpx.HTTPError as e:  # (a moment without network: the channel is followed again when it is back)
                        broke = broke or time.time()
                        if time.time() - broke > BROKE_MAX:
                            raise
                        log.info("%s: the playlist wasn't read (%s), asked for again", self.channel, type(e).__name__)
                        stop.wait(1.0)
                        continue
                    if r.status_code >= 400:  # (said, not just waited out: a playlist that stopped answering looked like silence)
                        if time.time() - complained > 30:
                            complained = time.time()
                            log.warning("%s: the audio playlist answered %d", self.channel, r.status_code)
                        time.sleep(2)
                        continue
                    init_url, segs = parse_media_playlist(r.text, audio_url)
                    if not segs:
                        time.sleep(1)
                        continue
                    if not init and init_url:
                        try:
                            got_init = c.get(init_url)
                        except httpx.HTTPError:
                            stop.wait(1.0)
                            continue
                        if got_init.status_code >= 400:
                            stop.wait(1.0)
                            continue
                        init = got_init.content
                    if next_seq is None:
                        later = [s for s in segs if s.start + s.dur > start]
                        next_seq = later[0].seq if later else segs[-1].seq
                    new = [s for s in segs if s.seq >= next_seq][:6]
                    if not new:
                        time.sleep(1)
                        continue
                    got = []
                    try:
                        for s in new:  # (one by one: leaving the channel stops it between pieces)
                            if stop.is_set():
                                break
                            got.append(c.get(s.url).content)
                    except httpx.HTTPError as e:  # (a piece that broke off: the list's connection was needed for something else)
                        broke = broke or time.time()
                        if time.time() - broke > BROKE_MAX:
                            raise
                        log.info("%s: a piece broke off (%s), asked for again", self.channel, type(e).__name__)
                        stop.wait(1.0)
                        continue
                    broke = 0.0
                    if stop.is_set():
                        break
                    pcm = decode(init + b"".join(got))
                    next_seq = new[-1].seq + 1
                    t0 = new[0].start
                    if buf_start is None or abs(buf_start + len(buf) / SR - t0) > 1.0:
                        # First audio, or a gap (fell out of the window): start a new stretch.
                        if buf_start is not None and len(buf) > SR:
                            self._add(buf, buf_start, stop)
                        buf, buf_start = np.empty(0, dtype=np.float32), t0
                    buf = np.concatenate([buf, pcm])
                    while not stop.is_set() and len(buf) >= (LO + 2) * SR:
                        cut = _quietest_cut(buf, LO, min(HI, len(buf) / SR))
                        # (A chunk the picture has already passed is no use to anyone: a computer that has fallen
                        #  behind leaves it, or it would be late with every line from then on.)
                        if buf_start + cut / SR > self.last_pos:
                            self._add(buf[:cut], buf_start, stop)
                        buf_start += cut / SR
                        buf = buf[cut:]
        except Exception as e:  # surfaced to the player
            log.exception("%s: live transcriber failed", self.channel)
            self.error, self.failed_at = str(e), time.time()

    def snapshot(self) -> dict:
        caps = self.caps.cues() if self.caps is not None else []
        shown = bool(caps) and self.caps.flowing(self.last_pos or time.time())
        with self._lock:
            cues = list(self.cues)
            if caps:
                # (Whisper's line for what a caption says too: the first seconds of a captioned programme, heard
                #  before its captions had been seen. A caption comes a little after the words.)
                starts = [c["s"] for c in caps]
                cues = [w for w in cues if not any(w["s"] - 3 <= s <= w["e"] + 8 for s in starts[bisect.bisect_left(starts, w["s"] - 3):][:1])]
                cues = sorted(cues + caps, key=lambda c: c["s"])
            return {
                "source": "translated" if shown else "whisper",  # ("translated": SVT's text in English, as for a programme on SVT Play)
                "status": "error" if self.error else "ready",
                "cues": cues,
                "version": f"l{self.version}" + (f"c{self.caps.version}" if self.caps is not None else ""),
                "covered": [list(c) for c in self.covered],
                "running": self.running,
                "error": self.error,
                "model": model_status,
                "language": self.language.current if self.language else None,
            } | ({"no_model": True} if self.to == "sv" and self.language and self.language.current != "sv" and not translate_ready("sv") else {})


channels: dict[str, LiveChannel] = {}
_channels_lock = threading.Lock()


def get_channel(channel: str, to: str = "en") -> LiveChannel:
    key = channel if to == "en" else f"{channel}/{to}"
    with _channels_lock:
        ch = channels.get(key)
        if ch is None:
            language = "sv"
            if channel.startswith("iptv-"):
                from . import iptv
                language = (iptv.channels.get(channel) or {}).get("lang")
            ch = channels[key] = LiveChannel(channel, language) if to == "en" else LiveChannel(channel, language, to)
        return ch


def stop_all(except_channel: str | None = None) -> None:
    for name, ch in list(channels.items()):
        if name != except_channel and ch.running:
            ch.stop()
