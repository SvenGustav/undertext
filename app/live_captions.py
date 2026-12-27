"""English from SVT's own captions on its live channels.

SVT's live streams carry a text track, "Svenska (allt tal)". For a programme made in advance it holds its
Swedish subtitles, each one whole and on time. Those are translated here, and Whisper isn't asked at all
(live_channel.py): translating a line of text takes a few ms where Whisper needs seconds of the GPU for the same
speech, the words are the ones that were said, names are spelled right, and song has its lines. A stretch of
song that Whisper needed 20 s for left the lines late, and the TV stopped the picture to wait for them.

For what is said live (an interview, the weather) the track holds captions typed as it goes, by a machine or a
person: a line that grows a word at a time, late and rough ("fukt så det bet"). Those are not used, as SVT
Play's own live-written lines aren't (main.py: "captioned live: late and rough"): Whisper listens there, and
where a programme has no captions at all. A programme found on SVT Play still gets its whole subtitle file
lined up with the broadcast (live_subs.py); this is for the rest, and for the minutes before that is found.

Each piece of the track is a WebVTT file 3.2 s long that holds the part of each caption falling inside it,
timed on the stream's own clock. That clock starts piece N at (N - 1) x its length, as the sound's does
(checked against the time stamps in the sound's own pieces on all five channels), and the playlist says the
wall-clock time of each piece: so every caption gets the wall-clock time the player shows its lines by.

opus-mt's English is there at once; Hy-MT3's replaces it sentence by sentence, as for a programme on SVT Play
(a caption is read some 8 s after its moment in the broadcast, and the picture gets there 10 s later still).
"""
import logging
import re
import threading
import time
from urllib.parse import urljoin

import httpx

from . import hymt, loose, net, svt, translators

log = logging.getLogger("live")

FLOW = 40.0     # s after its last caption that a programme still counts as captioned (a pause in the talk)
WINDOW = 8      # captions translated together: a sentence often runs over two or three of them
KEEP = 20 * 60  # s of captions kept
BEHIND = 15.0   # s the reading may be behind a moment and still speak for it

_CUE = re.compile(r"(\d+):(\d\d):(\d\d)[.,](\d\d\d)[ \t]+-->[ \t]+(\d+):(\d\d):(\d\d)[.,](\d\d\d)[^\n]*\n((?:[^\n]+\n?)+)")
_TAG = re.compile(r"<[^>]+>")
_ENDS = re.compile(r"[.!?…][\"'”)]*\s*$")


def parse(text: str) -> list[tuple[float, float, str]]:
    """(start, end, text) of each caption in a WebVTT piece, on the stream's clock."""
    out = []
    for m in _CUE.finditer(text.replace("\r", "").replace("\x00", "")):
        g = m.groups()
        s = int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2]) + int(g[3]) / 1000
        e = int(g[4]) * 3600 + int(g[5]) * 60 + int(g[6]) + int(g[7]) / 1000
        body = _TAG.sub("", g[8]).replace("​", "").replace("&nbsp;", " ").replace("&amp;", "&")
        body = "\n".join(l.strip() for l in body.split("\n") if l.strip())
        if body and e > s:
            out.append((s, e, body))
    return out


def _rolled(was: str, now: str) -> bool:
    """Two lines where the top one is the bottom one of the caption before: the text scrolls up as it is typed."""
    a, b = was.split("\n"), now.split("\n")
    return len(b) > 1 and len(b[0]) > 8 and b[0] == a[-1]


def caption_url(channel: str) -> str | None:
    """The playlist of the channel's Swedish captions, if its stream has one."""
    with net.client(headers=svt.UA, follow_redirects=True, timeout=20) as c:
        r = c.get(svt.VIDEO_API + channel)
        if r.status_code >= 400:
            return None
        try:
            refs = svt.streams(loose.read(r.content, svt.VIDEO))
        except ValueError:
            return None
        master = refs.get("hls-cmaf-live") or refs.get("hls")
        if not master:
            return None
        found = None
        for line in c.get(master).text.splitlines():
            if line.startswith("#EXT-X-MEDIA") and "TYPE=SUBTITLES" in line:
                uri, lang = re.search(r'URI="([^"]+)"', line), re.search(r'LANGUAGE="([^"]+)"', line)
                if uri and (found is None or (lang and lang.group(1).lower().startswith("sv"))):
                    found = urljoin(master, uri.group(1))
        return found


class Captions:
    def __init__(self, channel: str) -> None:
        self.channel = channel
        self.sv: list[dict] = []   # the captions, in wall-clock time
        self.en: list[dict] = []   # the same ones in English ("" until translated)
        self.read_to = 0.0         # wall-clock end of the last piece read
        self.version = 0
        self.about = ""            # what the programme is, for Hy-MT3
        self.off = ""              # why they aren't used, when they can't be
        self._next: int | None = None
        self._bad = 0
        self._added = 0.0
        self._opus: dict[str, str] = {}
        self._hy: dict[str, str] = {}
        self._hy_down = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------ asked by the channel
    def flowing(self, start: float, end: float | None = None) -> bool:
        """Does the programme have captions around this stretch (so that Whisper needn't listen to it)?"""
        end = start if end is None else end
        with self._lock:
            if self.off or self.read_to < end - BEHIND:
                return False  # (not read that far: nothing is known about it)
            near = [c for c in self.sv[-80:] if c["e"] >= start - FLOW and c["s"] <= end + 2]
            return bool(near) and not any(c.get("typed") for c in near)  # (typed as it goes: Whisper's to do)

    def cues(self) -> list[dict]:
        with self._lock:
            return [dict(e) for c, e in zip(self.sv, self.en) if e["t"] and not c.get("typed")]

    # ------------------------------------------------------------ reading
    def follow(self, stop: threading.Event) -> None:
        from .live_channel import parse_media_playlist
        try:
            if not translators.available():
                self.off = "no translation model"
                return
            url = caption_url(self.channel)
            if not url:
                self.off = "no captions in the stream"
                return
            self.off = ""
            with net.client(headers=svt.UA, follow_redirects=True, timeout=15) as c:
                failed = 0.0
                while not stop.is_set():
                    try:
                        r = c.get(url)
                    except httpx.HTTPError:  # (a moment without network: asked again, for two minutes)
                        failed = failed or time.time()
                        if time.time() - failed > 120:
                            raise
                        stop.wait(2.0)
                        continue
                    _, segs = parse_media_playlist(r.text, url) if r.status_code < 400 else (None, [])
                    added = False
                    for s in segs:
                        if stop.is_set():
                            return
                        if self._next is not None and s.seq < self._next:
                            continue
                        try:
                            body = c.get(s.url)
                        except httpx.HTTPError:
                            failed = failed or time.time()
                            if time.time() - failed > 120:
                                raise
                            break
                        if body.status_code >= 400:
                            break  # (asked for again at the next round)
                        failed = 0.0
                        self._next = s.seq + 1
                        added |= self.take(s.seq, s.start, s.dur, body.content.decode("utf-8", "replace"))
                    if added:
                        self.translate()
                    stop.wait(1.0)
        except Exception as e:  # (Whisper listens instead: flowing() says no once the reading is behind)
            log.warning("%s: its captions stopped being read (%s: %s)", self.channel, type(e).__name__, e)

    def take(self, seq: int, wall: float, dur: float, text: str) -> bool:
        """A piece of the track, numbered `seq`, that starts at wall-clock `wall`. True: it had new captions."""
        base, added = (seq - 1) * dur, False
        found = parse(text)
        if found and not all(base - 0.6 <= s and e <= base + dur + 0.6 for s, e, _ in found):
            self._bad += 1  # not on the clock this was built for: left alone, and Whisper listens as before
            if self._bad == 5:
                self.off = "caption times don't fit the stream's clock"
                log.warning("%s: %s; Whisper listens instead", self.channel, self.off)
            return False
        with self._lock:
            for s, e, t in found:
                s, e = s - base + wall, e - base + wall
                last = self.sv[-1] if self.sv else None
                if last is not None and last["t"] == t and s - last["e"] < 0.6:
                    last["e"] = self.en[-1]["e"] = max(last["e"], e)  # the rest of the one the piece before began
                    self.version += 1
                    continue
                if last is not None and s - last["e"] < 0.6 and (t.startswith(last["t"]) or last["t"].startswith(t) or _rolled(last["t"], t)):
                    # The same line with a word more: typed as it is said. Not one of ours (see the top).
                    last["t"], last["e"], last["typed"] = t, max(last["e"], e), True
                    self.en[-1]["e"], self.en[-1]["t"] = last["e"], ""
                    self.version += 1
                    continue
                if last is not None and s < last["e"]:
                    last["e"] = self.en[-1]["e"] = max(last["s"] + 0.1, s)  # (never two at once)
                self.sv.append({"s": s, "e": e, "t": t})
                self.en.append({"s": s, "e": e, "t": ""})
                added = True
            self.read_to = max(self.read_to, wall + dur)
            if added:
                self._added = time.time()
                old = self.sv[-1]["e"] - KEEP
                while self.sv and self.sv[0]["e"] < old:
                    del self.sv[0], self.en[0]
        return added

    # ------------------------------------------------------------ translating
    def _window(self) -> list[dict]:
        with self._lock:
            return [{"s": c["s"], "e": c["e"], "t": c["t"]} for c in self.sv[-3 * WINDOW:] if not c.get("typed")][-WINDOW:]

    def translate(self) -> None:
        """English for the last captions: Hy-MT3's sentence where it has one, else opus-mt's."""
        win = self._window()
        if not win:
            return
        texts, spans, shape = translators.plan(win)
        new = [t for t in texts if t not in self._opus]
        if new:
            for t, en in zip(new, translators._sentences(new)):
                self._opus[t] = en
        opus = translators.rebuild(win, spans, shape, [self._opus.get(t, "") for t in texts])
        best = [self._hy.get(t) for t in texts]
        built = translators.rebuild(win, spans, shape, [b or "" for b in best])
        missing = {i for u, b in enumerate(best) if not b for i, _, _ in spans[u]}
        out = [opus[i] if i in missing else built[i] for i in range(len(win))]
        with self._lock:
            changed = False
            for w, o in zip(win, out):
                for k in range(len(self.sv) - 1, max(-1, len(self.sv) - 3 * WINDOW), -1):
                    if self.sv[k]["s"] == w["s"]:
                        if self.en[k]["t"] != o["t"]:
                            self.en[k]["t"], changed = o["t"], True
                        break
            if changed:
                self.version += 1
        for cache in (self._opus, self._hy):  # (only the sentences still in the window are asked for again)
            if len(cache) > 400:
                for t in [t for t in cache if t not in texts]:
                    del cache[t]

    def better(self, stop: threading.Event) -> None:
        """Hy-MT3's English, a sentence at a time, once the sentence is whole (its next caption has come, it
        ends as a sentence does, or nothing more came for 3 s)."""
        while not stop.wait(0.5):
            try:
                if self.off or not hymt.available() or time.time() - self._hy_down < 300:
                    continue
                win = self._window()
                if not win:
                    continue
                texts, spans, _ = translators.plan(win)
                whole = bool(_ENDS.search(win[-1]["t"])) or time.time() - self._added > 3
                todo = [u for u, t in enumerate(texts) if t not in self._hy and not hymt.skip(t)
                        and (whole or spans[u][-1][0] < len(win) - 1)]
                if not todo:
                    continue
                got = hymt.translate(texts, todo, self.about or "Swedish television, a live broadcast")
                for u, en in got.items():
                    self._hy[texts[u]] = en or self._opus.get(texts[u], "")  # (nothing usable: opus-mt's stays, and it isn't asked again)
                self.translate()
            except Exception as e:
                self._hy_down = time.time()
                log.info("%s: Hy-MT3 isn't answering (%s); opus-mt's English stays for now", self.channel, type(e).__name__)
