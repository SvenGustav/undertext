"""Real English subtitles on live channels.

When the programme on a channel is also on SVT Play, its subtitle file is found as for any SVT Play
title (OpenSubtitles / SubDL, lined up with SVT Play's own Swedish subtitles when it has them).
Otherwise the guide may say which film, or which episode of which series, it is ("Säsong 2, avsnitt 4",
"Kausi 8, 4/12", XMLTV's episode-num); TMDB then says which title that is, and its file is searched the same
way (a "guide-…" job). What's missing is *when* the broadcast started. The live Whisper already marks when people speak,
in wall-clock time, and roughly what was said, so once it has a few minutes the file is placed where
its lines share the most words with Whisper's (subtitles.locate). Only a clear winner is used; from then on the channel gets the real
subtitles. On SVT's channels Whisper can then stop. An IPTV channel may break for adverts, which moves the
rest of the programme later: Whisper keeps listening there, the placement is checked against what it hears,
Whisper's own lines are shown while they disagree (the adverts), and the file is placed again after the
break. When the programme changes, Whisper takes over again.
"""
import hashlib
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
RECHECK = 90.0        # seconds of what Whisper heard last that must still fit the placement (adverts)
FILM_MIN = 70 * 60    # a guide entry this long that says "film" is taken for one
DOWNLOADED = ("opensubtitles", "subdl", "subsource", "translated")  # finished lines, ready to be placed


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
        self.parts: list[dict] = []   # earlier placements in this programme, before an advert break moved it
        self.lost_since = 0.0         # since when what Whisper hears no longer fits (an advert break)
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
            p, job, prog, parts, lost = self.placed, self.job, self.prog, list(self.parts), self.lost_since
        if not p or not job or job.source not in DOWNLOADED or not job.os_cues or p["v"] != _timing(job):
            return None
        t = time.time() if pos is None else pos
        if not p["offset"] - 60 <= t <= p["end"] + 30:  # before the programme began, or after it ended
            return None
        if lost and t >= lost - 5:  # an advert break (or something else on): Whisper's lines meanwhile
            return None
        job.view_pos = (t - p["offset"]) / p["scale"]  # where in the programme Hy-MT3 should start
        job.view_at = time.time()
        cues, upto = [], None
        for q in reversed(parts + [p]):  # each placement for its own stretch of the broadcast
            for c in reversed(job.os_cues):
                s = c["s"] * q["scale"] + q["offset"]
                if upto is not None and s >= upto:
                    continue
                if "since" in q and s < q["since"]:
                    break
                cues.append({"s": s, "e": c["e"] * q["scale"] + q["offset"], "t": c["t"]})
            upto = q.get("since")
            if upto is None:
                break
        cues.reverse()
        return {"source": job.source, "cues": cues, "version": f"r{job.os_version}-{p['offset']:.1f}-{len(parts)}",
                "programme": (prog or {}).get("now", ""), "fit": {k: p[k] for k in ("votes", "ratio", "lines")}}

    def status(self) -> dict:
        return {"programme": (self.prog or {}).get("now", ""), "note": self.note,
                "placed": bool(self.placed), "job": getattr(self.job, "id", None)}

    def keeps_listening(self) -> bool:
        """Whisper goes on while the real subtitles show: an IPTV channel may break for adverts."""
        return self.channel.startswith("iptv-")

    # ------------------------------------------------------------ background
    def _step(self, whisper_snapshot) -> None:
        try:
            self._check_programme()
            job = self.job
            if self.placed and job is not None and self.placed["v"] != _timing(job):
                self.placed, self.parts, self.lost_since = None, [], 0.0  # other subtitles were picked: place them anew
            if job is not None and self.placed and self.keeps_listening():
                self._recheck(job, whisper_snapshot())
                return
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
        ch = iptv_programme(self.channel) if self.channel.startswith("iptv-") else \
            next((c for c in browse.channels(fresh=True) if c["id"] == self.channel), None)  # (what is on NOW decides)
        if not ch:
            return
        if self.prog and self.prog.get("programme_id") == ch.get("programme_id"):
            self.prog = ch  # newer progress reading
            return
        with self.lock:  # a new programme: nothing of the old one applies any more
            self.job, self.placed, self.video, self.parts, self.lost_since = None, None, None, [], 0.0
        # Looked up before `prog` is set: if SVT can't be reached, the next step tries again.
        video = programme_video(ch) or guide_programme(ch)
        self.prog, self.video, self.retry_at = ch, video, time.time() + RETRY_EVERY
        if video:
            self.note = "looking for subtitles"
            self.job = self.make_job(*video)
            log.info("%s now shows %r: looking for real subtitles (%s)", self.channel, ch.get("now"), video[0])
        else:
            self.note = "not a film or an episode the guide names"

    def _place(self, job, snap: dict) -> None:
        covered = [c for c in snap.get("covered") or [] if c[1] - c[0] > 20]
        if not covered:
            self.note = "waiting for Whisper"
            return
        span = max(covered, key=lambda c: c[1])  # the stretch being watched now
        heard = [c for c in snap.get("cues") or [] if span[0] <= c["s"] <= span[1]]
        dur = (job.info or {}).get("duration") or (job.os_cues[-1]["e"] + 60)
        progress = self.prog.get("progress")
        if self.prog.get("start"):  # the guide's start time: channels start late, and adverts push it further
            lo, hi = self.prog["start"] - 600, self.prog["start"] + 900 + 0.3 * max(0.0, span[1] - self.prog["start"])
        elif progress is not None:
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
                self.placed, self.parts, self.lost_since = r, [], 0.0
            self.note = "real subtitles on"
            log.info("%s: %r placed (%d lines agree, %.1fx clearer, scale %.4f)",
                     self.channel, self.prog.get("now"), r["lines"], r["ratio"], r["scale"])


    def _recheck(self, job, snap: dict) -> None:
        """Does what Whisper heard in the last minute and a half still fit the placement? If not, it's an
        advert break (or the channel showed something else): until a new placement is clear, the player gets
        Whisper's lines. The new one only counts lines heard after the old one stopped fitting."""
        p, now = self.placed, time.time()
        heard = [c for c in snap.get("cues") or [] if c["s"] >= now - RECHECK - 30]
        if len(heard) < MIN_LINES:
            return  # quiet (music, a pause, or Whisper only just started again): nothing to go by
        # Words common to every line fit anywhere: it still fits when no placement nearby fits clearly better.
        here = subtitles.locate(heard, job.os_cues, p["offset"] - 4, p["offset"] + 4)
        best = subtitles.locate(heard, job.os_cues, p["offset"] - 60, p["offset"] + 1800)
        if here["lines"] >= 2 and here["votes"] >= 0.6 * best["votes"]:
            if self.lost_since:
                log.info("%s: %r fits again", self.channel, self.prog.get("now"))
            self.lost_since, self.note = 0.0, "real subtitles on"
            return
        if not self.lost_since:
            self.lost_since = heard[0]["s"]
            self.note = "what is heard doesn't fit (adverts?): Whisper meanwhile"
            log.info("%s: %r doesn't fit what is heard now (adverts?)", self.channel, self.prog.get("now"))
        after = [c for c in snap.get("cues") or [] if c["s"] >= self.lost_since]
        r = subtitles.locate(after, job.os_cues, p["offset"] + 5, p["offset"] + 1800)  # adverts only push it later
        if r["lines"] >= MIN_LINES and r["ratio"] >= GOOD_RATIO:
            r["end"] = r["offset"] + job.os_cues[-1]["e"] * r["scale"]
            r["v"], r["since"] = p["v"], self.lost_since
            with self.lock:
                self.parts = (self.parts + [p])[-6:]
                self.placed, self.lost_since = r, 0.0
            self.note = "real subtitles on, placed again after a break"
            log.info("%s: %r placed again, %.0f s later", self.channel, self.prog.get("now"), r["offset"] - p["offset"])


def iptv_programme(channel: str) -> dict | None:
    """What an IPTV channel shows now, by its guide, shaped like browse.channels()' entries."""
    from . import iptv
    cur, _ = iptv.now_next(iptv._guide_id(channel))
    if not cur:
        return None
    a, b, title, desc = cur[:4]
    more = cur[4] if len(cur) > 4 else {}
    return {"id": channel, "now": title, "sub": more.get("sub", ""), "description": desc, "more": more,
            "programme_id": f"{a:.0f}-{title}", "start": a, "end": b, "at": time.time(),
            "progress": max(0.0, min(100.0, (time.time() - a) / max(1.0, b - a) * 100)), "svt_id": ""}


_LABELLED = re.compile(r"(?:säsong|sesong|sæson|season|kausi|staffel|saison|stagione|temporada|seizoen)\s*(\d{1,2})\W{0,4}"
                       r"(?:(?:avsnitt|afsnit|episode|episod|osa|jakso|folge|épisode|episodio|aflevering|del|ep)\.?\s*(\d{1,3})"
                       r"|(\d{1,3})\s*/\s*\d{1,3})", re.I)
_SXE = re.compile(r"\b[Ss](\d{1,2}) ?[Ee](\d{1,3})\b|\b(\d{1,2})x(\d{2,3})\b")
_FILM = re.compile(r"\b(film|movie|elokuva|spillefilm|spielfilm|långfilm|filmi)\b", re.I)
_YEAR = re.compile(r"\b(19[2-9]\d|20[0-4]\d)\b")


def season_episode(text: str, xmltv_ns: str = "") -> tuple[int | None, int | None]:
    """The season and episode a guide entry names, or (None, None)."""
    m = re.match(r"\s*(\d*)\s*\.\s*(\d+)", xmltv_ns or "")  # "1.3.0/1": season 2, episode 4 (counted from 0)
    if m:
        return (int(m[1]) + 1 if m[1] else None), int(m[2]) + 1
    m = _LABELLED.search(text or "")
    if m:
        return int(m[1]), int(m[2] or m[3])
    m = _SXE.search(text or "")
    if m:
        return int(m[1] or m[3]), int(m[2] or m[4])
    return None, None


def iptv_vod_names():
    from . import iptv_vod
    return iptv_vod


def guide_programme(ch: dict) -> tuple[str, dict] | None:
    """A film, or an episode of a series, that the guide names well enough to search its subtitles: a
    ("guide-…" id, hints) pair for a job, else None (news, sport, talk: nothing to find)."""
    from . import iptv_vod
    title = re.sub(r"\s*\((?:\d{4}|[^)]*\b(?:repris|r|new|ny|uusinta)\b[^)]*)\)\s*$", "", ch.get("now") or "", flags=re.I).strip()
    title = re.sub(r"^(?:film|movie|elokuva|premiär|premiere|ny|new)\s*:\s*", "", title, flags=re.I).strip()
    if not title:
        return None
    more = ch.get("more") or {}
    text = " ".join(x for x in (ch.get("sub"), more.get("onscreen"), ch.get("description")) if x)
    sn, en = season_episode(text, more.get("ep", ""))
    length = (ch["end"] - ch["start"]) if ch.get("end") and ch.get("start") else None
    year = int(more["date"][:4]) if (more.get("date") or "")[:4].isdecimal() else None
    if en is not None:
        if sn is None:
            return None  # "Episode 251/377" of a daily show: which season is anyone's guess
        kind = "s"
    else:
        said = _FILM.search(more.get("cat", "")) or _FILM.search(text[:200])
        listed = iptv_vod.by_name.get(("m", title.casefold()))
        if not (said or listed) or (length is not None and length < FILM_MIN):
            return None
        if year is None and (y := _YEAR.search(ch.get("now", "") + " " + text[:300])):
            year = int(y[1])
        kind = "m"
    tmdb = iptv_vod.by_name.get((kind, title.casefold())) or ""
    hints = {"title": title, "season": sn if kind == "s" else None, "episode": en if kind == "s" else None,
             "year": year, "is_series": kind == "s", "tmdb": tmdb, "duration": length}
    key = f"{title.casefold()}|{hints['season']}|{hints['episode']}|{year if kind == 'm' else ''}"
    return "guide-" + hashlib.sha1(key.encode()).hexdigest()[:10], hints


def _only_hit(kind: str, title: str) -> dict | None:
    """TMDB's ids for a title it finds exactly one of, or one of the same name (translations count)."""
    from . import catalog
    from .tmdb import client as tmdb
    hits = tmdb.search(kind, title) if tmdb.enabled else []
    same = [x for x in hits if title.casefold() in ((x.get("name") or x.get("title") or "").casefold(),
                                                    (x.get("original_name") or x.get("original_title") or "").casefold())]
    pick = hits[0] if len(hits) == 1 else same[0] if len(same) == 1 else None
    return catalog.ids_for_tmdb(kind, pick["id"], title) if pick else None


def guide_info(gid: str, hints: dict) -> dict:
    """The `info` of a subtitle job (main.py) for a programme known only from a channel's guide. TMDB must say
    which title it is (else nothing is downloaded): the subtitle sites are searched by its ids."""
    from . import catalog, svt
    title, is_series = hints.get("title") or "", bool(hints.get("is_series"))
    kind = "tv" if is_series else "movie"
    try:
        ids = catalog.ids_for_tmdb(kind, hints["tmdb"], title) if hints.get("tmdb") else \
            catalog.ids_for(title, is_series, hints.get("year"))
        if not ids and " - " in title:  # "Boyz N the Hood - Kulman kundit": the original title, then the local one
            ids = catalog.ids_for(title.split(" - ")[0], is_series, hints.get("year"))
        if not ids:  # a title in another language ("Murha paratiisissa"): TMDB searches its translations too
            ids = catalog.remembered(("only", kind, title.casefold()), lambda: _only_hit(kind, title))
    except Exception as e:
        raise svt.SvtError(f"TMDB can't be asked now: {e}")
    if not ids or ids.get("kind", kind) != kind:
        raise svt.SvtError(f"TMDB doesn't say which {'series' if is_series else 'film'} {title!r} is.")
    return {"svt_id": gid, "url": "", "title": title, "episode_name": "", "is_series": is_series,
            "season": hints.get("season"), "episode": hints.get("episode"), "year": hints.get("year"),
            "duration": None if is_series else hints.get("duration"), "drm": False, "hls_url": "", "audio_url": "",
            "sv_subtitle_urls": [], "sv_open_urls": [], "thumbnail": "", "description": "", "tmdb": ids["tmdb"],
            "language": "", "no_audio": True}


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
    show = browse.title(hit["path"], fresh=True)  # (today's episode isn't on the page kept from this morning)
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
