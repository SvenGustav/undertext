"""Real English subtitles on live channels.

When the programme on a channel is also on SVT Play, its subtitle file is found as for any SVT Play
title (OpenSubtitles / SubDL, lined up with SVT Play's own Swedish subtitles when it has them).
What's missing is *when* the broadcast started. The live Whisper already marks when people speak,
in wall-clock time, and roughly what was said, so once it has a few minutes the file is placed where
its lines share the most words with Whisper's (subtitles.locate). Only a clear winner is used; from then on the channel gets the real
subtitles and Whisper can stop. When the programme changes, Whisper takes over again.
"""
import logging
import re
import threading
import time

from . import browse, subtitles

log = logging.getLogger("app.live_subs")

CHECK_EVERY = 20.0    # seconds between attempts to place the programme
MIN_LINES = 6         # Whisper lines that must agree on the placement
GOOD_RATIO = 3.0      # votes for the winning placement vs the best one more than 5 s away
DWELL = 30.0          # seconds on a channel before its programme is looked up (zapping costs no downloads)
RETRY_EVERY = 300.0   # seconds before a failed SVT Play lookup is tried again
DOWNLOADED = ("opensubtitles", "subdl", "translated")  # finished lines, ready to be placed


def _timing(job) -> tuple:
    """What a placement depends on: the subtitle file and its timing, not the wording (Hy-MT3 replaces
    opus-mt's English line by line without moving anything)."""
    c = job.os_cues
    return job.source, job.selected_file, len(c), c[0]["s"] if c else None, c[-1]["e"] if c else None


class LiveSubs:
    def __init__(self, channel: str, make_job) -> None:
        self.channel = channel
        self.make_job = make_job   # (svt_id, hints) -> a main.Job for the programme on SVT Play
        self.prog: dict | None = None
        self.video: tuple[str, dict] | None = None  # the programme's SVT Play video and hints
        self.job = None
        self.placed: dict | None = None
        self.last_try = 0.0
        self.watch_from = 0.0   # since when someone has watched this channel with English on
        self.last_poke = 0.0
        self.retry_at = 0.0
        self.busy = False
        self.note = ""
        self.lock = threading.Lock()

    # ------------------------------------------------------------ called by the live cues endpoint
    def poke(self, whisper_snapshot) -> None:
        """Do the next step in the background, at most every CHECK_EVERY seconds."""
        now = time.time()
        with self.lock:
            if now - self.last_poke > 60:  # nobody here for a while: a new visit
                self.watch_from = now
            self.last_poke = now
            if self.busy or now - self.last_try < CHECK_EVERY or now - self.watch_from < DWELL:
                return
            self.last_try, self.busy = now, True
        threading.Thread(target=self._step, args=(whisper_snapshot,), daemon=True, name=f"live-subs-{self.channel}").start()

    def output(self, pos: float | None = None) -> dict | None:
        """The real subtitles in wall-clock time, if the viewer (at wall-clock `pos`, else now) is
        inside the programme they belong to; else None (use Whisper)."""
        with self.lock:
            p, job, prog = self.placed, self.job, self.prog
        if not p or not job or job.source not in DOWNLOADED or not job.os_cues or p["v"] != _timing(job):
            return None
        t = time.time() if pos is None else pos
        if not p["offset"] - 60 <= t <= p["end"] + 30:  # before the programme began, or after it ended
            return None
        job.view_pos = (t - p["offset"]) / p["scale"]  # where in the programme Hy-MT3 should start
        job.view_at = time.time()
        cues = [{"s": c["s"] * p["scale"] + p["offset"], "e": c["e"] * p["scale"] + p["offset"], "t": c["t"]}
                for c in job.os_cues]
        return {"source": job.source, "cues": cues, "version": f"r{job.os_version}-{p['offset']:.1f}",
                "programme": (prog or {}).get("now", ""), "fit": {k: p[k] for k in ("votes", "ratio", "lines")}}

    def status(self) -> dict:
        return {"programme": (self.prog or {}).get("now", ""), "note": self.note,
                "placed": bool(self.placed), "job": getattr(self.job, "id", None)}

    # ------------------------------------------------------------ background
    def _step(self, whisper_snapshot) -> None:
        try:
            self._check_programme()
            job = self.job
            if self.placed and job is not None and self.placed["v"] != _timing(job):
                self.placed = None  # other subtitles were picked for the programme: place them anew
            if job is None or self.placed:
                return
            if job.status == "error":
                self.note = f"SVT Play lookup failed: {job.message}"
                if time.time() >= self.retry_at and self.video:  # e.g. a network hiccup: try again later
                    self.retry_at = time.time() + RETRY_EVERY
                    self.job = self.make_job(*self.video)
                return
            if job.status != "ready":
                return
            if job.source not in DOWNLOADED or not job.os_cues:
                self.note = "no real subtitles for this programme"
                return
            self._place(job, whisper_snapshot())
        except Exception as e:  # never break the live channel over this
            log.warning("%s: %s", self.channel, e)
            self.note = f"error: {e}"
        finally:
            self.busy = False

    def _check_programme(self) -> None:
        ch = next((c for c in browse.channels() if c["id"] == self.channel), None)
        if not ch:
            return
        if self.prog and self.prog.get("programme_id") == ch.get("programme_id"):
            self.prog = ch  # newer progress reading
            return
        with self.lock:  # a new programme: nothing of the old one applies any more
            self.job, self.placed, self.video = None, None, None
        # Looked up before `prog` is set: if SVT can't be reached, the next step tries again.
        video = programme_video(ch)
        self.prog, self.video, self.retry_at = ch, video, time.time() + RETRY_EVERY
        if video:
            self.note = "looking for subtitles"
            self.job = self.make_job(*video)
            log.info("%s now shows %r: looking for real subtitles", self.channel, ch.get("now"))
        else:
            self.note = "not on SVT Play"

    def _place(self, job, snap: dict) -> None:
        covered = [c for c in snap.get("covered") or [] if c[1] - c[0] > 20]
        if not covered:
            self.note = "waiting for Whisper"
            return
        span = max(covered, key=lambda c: c[1])  # the stretch being watched now
        heard = [c for c in snap.get("cues") or [] if span[0] <= c["s"] <= span[1]]
        dur = (job.info or {}).get("duration") or (job.os_cues[-1]["e"] + 60)
        progress = self.prog.get("progress")
        if progress is not None:
            guess = self.prog["at"] - progress / 100 * dur
            lo, hi = guess - (0.03 * dur + 300), guess + (0.03 * dur + 300)
        else:  # anywhere that leaves the watched stretch inside the programme
            lo, hi = span[1] - dur * 1.05, span[0]
        r = subtitles.locate(heard, job.os_cues, lo, hi)
        self.note = f"{r['lines']} lines agree, {r['ratio']:.1f}x clearer than any other placement"
        if r["lines"] >= MIN_LINES and r["ratio"] >= GOOD_RATIO:
            r["end"] = r["offset"] + job.os_cues[-1]["e"] * r["scale"]
            r["v"] = _timing(job)
            with self.lock:
                self.placed = r
            self.note = "real subtitles on"
            log.info("%s: %r placed (%d lines agree, %.1fx clearer, scale %.4f)",
                     self.channel, self.prog.get("now"), r["lines"], r["ratio"], r["scale"])


_EPISODE = re.compile(r"(?:Säsong\s+(\d+)\D*?)?Avsnitt\s+(\d+)(?:\s*:\s*(.+))?", re.I)


def programme_video(ch: dict) -> tuple[str, dict] | None:
    """The SVT Play video of what a channel shows, with title/season/episode hints. A film links
    straight to its video; an episode only links to its series, so the episode is picked from
    the series page by "Säsong 2 — Avsnitt 2: Angkor Wat"."""
    sid, name = ch.get("svt_id"), ch.get("now", "")
    if not sid:
        return None
    if ch.get("svt_type") != "TvSeries":
        return sid, {"title": name}
    m = _EPISODE.search(ch.get("sub") or "")
    if not m:
        return None
    sn, en, ep_name = (int(m[1]) if m[1] else None), int(m[2]), (m[3] or "").strip().lower()
    hit = next((h for h in browse.search(name) if h.get("id") == sid), None)
    if not hit:
        return None
    show = browse.title(hit["path"])
    eps = [x for g in show.get("groups") or [] for x in g.get("items") or [] if x.get("type") == "Episode" and x.get("video")]
    same = [x for x in eps if x.get("en") == en and (sn is None or x.get("sn") == sn)]
    if len(same) != 1 and ep_name:
        same = [x for x in (same or eps) if ep_name in (x.get("title") or "").lower()]
    if len(same) != 1:
        return None
    x = same[0]
    return x["video"], {"title": show.get("title") or name, "season": x.get("sn") or sn, "episode": en}


_all: dict[str, LiveSubs] = {}
_all_lock = threading.Lock()


def get(channel: str, make_job) -> LiveSubs:
    with _all_lock:
        if channel not in _all:
            _all[channel] = LiveSubs(channel, make_job)
        return _all[channel]
