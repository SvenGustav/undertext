"""Web server: a queue of SVT Play episodes and English subtitles for each.

English sources, in order:
  1. Real English subtitles from OpenSubtitles, SubDL or SubSource, synced to SVT's Swedish subtitle timing.
  2. For a programme in a third language: SVT's own Swedish subtitles, machine-translated.
  3. Whisper running locally, translating the Swedish audio as you watch (with SVT's translated
     lines wherever someone speaks another language).
"""
import hashlib
import contextvars
import copy
import json
import os
import asyncio
import re
from contextlib import asynccontextmanager
from pathlib import Path
import logging
import socket
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
from . import net
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import browse, config, disk, in_swedish, live_channel, loose, subtitles, svt, whisper_live
from .opensubs import BadSubtitleFile, OpenSubsError, client as opensubs
from .subdl import client as subdl
from .subsource import client as subsource
from . import genres, live_subs, people, progress, quick, searches, trailers, translate, youtube
from . import hymt, link
from . import match
from . import catalog
from . import evaluate
from . import translators
from . import brand, lgtv, lock
from .translators import TranslateError
from . import iptv, iptv_sport, iptv_vod, sport_live, sport_pics

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("app")
for _quiet in ("httpx", "httpx2", "huggingface_hub"):
    logging.getLogger(_quiet).setLevel(logging.WARNING)

JOBS_FILE = config.DATA_DIR / "jobs.json"
PROVIDERS = (opensubs, subdl, subsource)  # sites with real English subtitles, in the order they are tried
DOWNLOADED = {p.name for p in PROVIDERS}
TEXT_SOURCES = DOWNLOADED | {"translated"}  # sources that are a finished list of lines (not Whisper)
FOREIGN = 0.5  # "Svenska" lines covering this share of all speech: the programme isn't in Swedish


def provider_of(file_id) -> "object":
    f = str(file_id)
    return subdl if f.startswith("subdl:") else subsource if f.startswith("subsource:") else opensubs


def subs_enabled() -> bool:
    return any(p.enabled for p in PROVIDERS)


BOOT = uuid.uuid4().hex[:4]  # in cue versions: a player never mistakes this run's lines for the last run's
HEARD = 240.0  # seconds Whisper has heard without a match before a subtitle file is taken for another episode's
GOOD_SYNC = 0.45  # share of Swedish speech time an English subtitle must cover to be trusted


class Job:
    def __init__(self, url: str, query: str = "", job_id: str | None = None, created: float | None = None,
                 svt_id: str | None = None, hints: dict | None = None):
        self.id = job_id or uuid.uuid4().hex[:8]
        self.url = url
        self.query = query
        self.svt_id = svt_id
        self.hints = hints or {}
        self.created = created or time.time()
        self.info: dict | None = None
        self.status = "queued"
        self.message = ""
        self.source: str | None = None
        self.candidates: list[dict] = []
        self.selected_file: int | None = None
        self.sync: dict | None = None
        self.os_cues: list[dict] = []
        self.os_version = 0
        self.os_tried = False  # OpenSubtitles was searched (or a source picked by hand): don't search again
        self.trial: list = []     # subtitle files waiting to be checked against what Whisper hears (see check_by_ear)
        self.file_cues: list[dict] = []  # the chosen file's lines at its own times
        self.checking = False
        self.settled = None       # the file that was heard to fit and is as long as the video: nothing more to check
        self.by_ear = True        # (not for a live channel's programme: live_subs.py places the file itself)
        self.hand_picked = False  # the subtitle file was chosen by hand: keep it
        self.sv_cues: list[dict] = []
        self.foreign_cues: list[dict] = []  # SVT's lines for speech that isn't Swedish, in English
        self.foreign_sv: list[dict] = []    # ... and in SVT's Swedish
        self.foreign_by = "opus"            # which translator made foreign_cues
        self.foreign_version = 0
        self.foreign = False                # most of the programme is in another language
        self.transcriber: whisper_live.LiveTranscriber | None = None
        self.translated_by: str | None = None  # which translator made the English from SVT's Swedish
        self.warm_at: float | None = None      # where a player will start; Whisper may start there early
        self.view_pos: float | None = None     # where the player is (Hy-MT3 translates from there first)
        self.view_at = 0.0                     # when a player last asked for this job's cues
        self.upgrading: set[str] = set()       # Hy-MT3 is replacing opus-mt's English: "full", "foreign"
        self.prepared = 0.0                    # made ahead (likely to be played soon), not asked for yet
        self.resolved = 0.0                    # when info and SVT's Swedish lines were fetched
        self.open_cues: list[dict] = []
        self.searched: tuple | None = None     # (what was searched, when): a search is reused for an hour
        self.lock = threading.Lock()
        self.tr_lock = threading.Lock()        # one translation of SVT's lines at a time (a second waits, then reuses it)
        self.tr_first: list[dict] = []         # opus-mt's first lines, from where the player starts, while the rest is done
        self.swedish: dict | None = None       # Swedish from the subtitle sites, for what SVT has no lines for (see swedish_for)
        self.made: in_swedish.Lines | None = None  # its English put into Swedish here
        self.sv_ear: whisper_live.LiveTranscriber | None = None  # Whisper writing down Swedish speech
        self.sv_at = 0.0                       # when a player last asked for Swedish

    @property
    def cache(self):
        d = config.CACHE_DIR / self.info["svt_id"]
        d.mkdir(exist_ok=True)
        return d

    def summary(self) -> dict:
        i = self.info or {}
        return {
            "id": self.id, "svt_id": self.svt_id, "url": self.url, "query": self.query, "status": self.status, "message": self.message,
            "source": self.source, "title": i.get("title"), "episode_name": i.get("episode_name"),
            "season": i.get("season"), "episode": i.get("episode"), "year": i.get("year"),
            "duration": i.get("duration"), "hls_url": i.get("hls_url"), "thumbnail": i.get("thumbnail"), "description": i.get("description"),
            "has_sv_subs": bool(self.sv_cues), "foreign_lines": len(self.foreign_cues), "foreign": self.foreign, "candidates": self.candidates, "selected_file": self.selected_file,
            "sync": self.sync, "opensubtitles_enabled": subs_enabled(),
            "translated_by": self.translated_by, "svt_track": svt_track_ok(self),
        }

    def to_disk(self) -> dict:
        return {"id": self.id, "url": self.url, "query": self.query, "created": self.created,
                "svt_id": self.svt_id, "hints": self.hints,
                "source": provider_of(self.trial[0]).name if self.trial else self.source,
                "selected_file": self.trial[0] if self.trial else self.selected_file, "os_tried": self.os_tried,
                "hand_picked": self.hand_picked}


jobs: dict[str, Job] = {}
jobs_lock = threading.RLock()  # for changes to `jobs`, and for writing jobs.json


def save_jobs() -> None:
    """Write jobs.json in one piece (a new file swapped in), so a crash or two saves at once never
    leave a broken file behind."""
    with jobs_lock:
        data = [j.to_disk() for j in sorted((j for j in jobs.values() if not j.prepared), key=lambda j: -j.created)[:30]]
        disk.keep(JOBS_FILE, data, indent=1)


def add_job(job: "Job") -> None:
    with jobs_lock:
        jobs[job.id] = job


# ---------------------------------------------------------------- pipeline

STILL_THERE = 45.0  # seconds since a player last asked about it: someone is still watching (a player asks every 15 s at least)


def gpu_for(job: "Job | None" = None, channel: str | None = None) -> None:
    """Only what is being watched is translated: Whisper stops for every other episode and channel. But not for
    one that another device is watching right now: the two then take turns at the GPU, a piece at a time
    (whisper_live._gpu_lock), which it is quick enough for. Before, two viewers stopped each other's each time
    their players asked, and neither got lines. (The device that asks has itself moved on from what it had; and
    no more than one other is left going.)"""
    me, now = lock.who.get(), time.time()
    for mine in (job.transcriber, job.sv_ear) if job is not None else (live_channel.channels.get(channel or ""),):
        if mine is not None and (me or not getattr(mine, "viewer", "")):
            mine.viewer = me  # (asked from a thread of the server's own: whose it was stays)
    others = [t for o in list(jobs.values()) if o is not job for t in (o.transcriber, o.sv_ear) if t and t.running]
    others += [ch for name, ch in list(live_channel.channels.items()) if name != channel and ch.running]
    watched = [t for t in others if me and getattr(t, "viewer", "") not in ("", me) and now - getattr(t, "last_seen", 0) < STILL_THERE]
    keep = max(watched, key=lambda t: t.last_seen, default=None)
    for t in others:
        if t is not keep:
            threading.Thread(target=t.stop, daemon=True).start()


def _transcriber(job: Job) -> whisper_live.LiveTranscriber:
    i = job.info
    return whisper_live.LiveTranscriber(i["audio_url"], job.cache / "whisper.json", i.get("duration"), i.get("language") or "sv")


def warm_up_whisper(job: Job) -> None:
    """Start Whisper where the player will start, before knowing whether it is needed: searching the
    subtitle sites takes a few seconds, and by then the first lines are ready. Stopped again if a
    subtitle file is found. Only for a programme a player just asked for, not for saved jobs."""
    at, job.warm_at = job.warm_at, None
    info = job.info
    if config.LIGHT:  # (the search needs the processor too, and most often finds a subtitle file)
        return
    if at is None or info.get("drm") or not info.get("audio_url"):
        return
    if job.transcriber is None:
        job.transcriber = _transcriber(job)
    gpu_for(job=job)
    job.transcriber.ensure(max(0.0, at))
    log.info("job %s: Whisper started early at %.0f s, while subtitles are searched", job.id, at)


def use_whisper(job: Job, start_at: float | None = None) -> None:
    """Make Whisper the source. It only starts transcribing once a player reports a position."""
    info = job.info
    if info.get("drm"):
        job.source = None
        job.status, job.message = "ready", "Copy-protected: Whisper can't hear encrypted audio, and no subtitle site had a match."
        return
    if info.get("no_audio"):  # a guide's programme, or a YouTube video: there's nothing for Whisper to hear here
        job.source = None
        job.status, job.message = "ready", job.message or "No subtitle site had a match."
        return
    if not info.get("audio_url"):
        job.status, job.message = "error", "No audio stream found for Whisper."
        return
    if job.transcriber is None:
        job.transcriber = _transcriber(job)
    if start_at is not None:
        gpu_for(job=job)
    job.source = "whisper"
    job.status, job.message = "ready", "Whisper is translating the Swedish audio as you watch."
    if start_at is not None:
        job.transcriber.ensure(start_at)
    upgrade_translation(job, "foreign")  # SVT's lines for the speech that isn't Swedish


def _keep_text(path: Path, text: str) -> None:
    try:
        disk.write_text(path, text)
    except OSError as e:  # (a full disk is no reason not to show the subtitles that were just fetched)
        log.warning("%s wasn't kept: %s", path.name, e)


def _file_cues(job: Job, file_id) -> list[dict]:
    """One subtitle file's lines, downloaded or kept from before."""
    prov = provider_of(file_id)
    name = f"opensubs_{file_id}.srt" if prov is opensubs else f"{prov.name}_{hashlib.sha1(str(file_id).encode()).hexdigest()[:12]}.srt"
    path = job.cache / name
    try:  # (a file noted as bad a day ago is asked for once more: a site that was unwell may have sent nothing)
        if path.stat().st_size == 0 and time.time() - path.stat().st_mtime > 86400:
            path.unlink()
    except OSError:
        pass
    text = None
    if not path.exists():
        try:
            text = prov.download(file_id)
        except BadSubtitleFile:  # (empty, a broken zip, a season's pack without this episode: mostly it stays that way)
            try:  # so it isn't fetched again today: each fetch counts against a daily limit
                path.write_text("", encoding="utf-8")
            except OSError:
                pass
            raise
        _keep_text(path, text)
    cues = subtitles.parse(text if text is not None else path.read_text(encoding="utf-8", errors="replace"))
    if not cues:
        raise BadSubtitleFile("The subtitle file had no lines in it.")
    if subtitles.looks_swedish(cues):
        raise BadSubtitleFile("The subtitle file was Swedish, not English.")
    return cues


def _svt_english(job: Job) -> list[dict] | None:
    """SVT's lines in English, to compare a file's words with: timing alone can fit a file of another programme
    (people talk about as much everywhere). None when there is nothing to compare with."""
    if len(job.sv_cues) < 20 or not translate.available():
        return None
    try:
        return hymt_english(job, job.sv_cues) or translate_svt(job, "opus")
    except Exception as e:
        log.info("job %s: SVT's lines couldn't be compared with the file: %s", job.id, e)
        return None


def load_subs(job: Job, file_id) -> float:
    """Download (or reuse) one subtitle file, align it to SVT's Swedish timing, and make it active.
    Returns the sync score."""
    cues = job.file_cues = _file_cues(job, file_id)
    if job.sv_cues:
        a = subtitles.align(job.sv_cues, cues)
        cues = subtitles.refine(job.sv_cues, subtitles.apply_alignment(cues, a["scale"], a["offset"]))
        score = round(a["score"], 2)
        ours = _svt_english(job) if score >= GOOD_SYNC else None
        if ours and subtitles.fits(ours, cues) is None:
            log.info("job %s: file %s has other words than SVT's lines: not this programme", job.id, file_id)
            score = 0.0
        elif ours:
            moved = subtitles.by_words(ours, job.file_cues, cues)
            if moved is not cues:
                log.info("job %s: file %s placed by its words instead (%.1f s off -> %.1f s)", job.id, file_id,
                         subtitles.gap(ours, cues)[0], subtitles.gap(ours, moved)[0])
                cues = moved
        job.sync = {"offset": round(a["offset"], 1), "scale": round(a["scale"], 4), "score": score, "verified": True}
    else:
        job.sync = {"offset": 0, "scale": 1, "score": None, "verified": False}
    job.os_cues = cues
    job.os_version += 1
    job.selected_file = file_id
    job.source = provider_of(file_id).name
    return job.sync["score"] if job.sync["score"] is not None else 1.0


# ---------------------------------------------------------------- checking a file by ear
# Without SVT's lines (an IPTV film or episode) nothing says whether a site's file is the right one, or timed
# for this version. So Whisper starts, the file's words are compared with what it hears, and the file takes over
# when they match (one as long as the video is shown meanwhile, and dropped if they don't). Whisper keeps listening
# ahead of the player, and the file is moved to where its lines are said.

def can_hear(job: Job) -> bool:
    return bool(job.by_ear and not job.sv_cues and job.info and job.info.get("audio_url") and not job.info.get("drm"))


def try_by_ear(job: Job, files: list) -> None:
    use_whisper(job)
    job.trial, job.selected_file = list(files), None
    _hear(job)  # (heard before: settled at once)


def _as_long(job: Job, cues: list[dict]) -> bool:
    """Does the file end just before the video does? Another episode's, or another cut's, seldom does."""
    d = job.info.get("duration") or 0
    return bool(d) and -2 <= d - cues[-1]["e"] <= 0.06 * d


def _length(job: Job) -> float:
    """How long the video is, when that is measured (SVT's own, or read from a film's file): what a list or TMDB
    says a film is about ("95 min") is no ground for telling a subtitle file's frame rate by."""
    i = job.info or {}
    return float(i.get("duration") or 0) if i.get("measured", not iptv_vod.is_vod(job.svt_id)) else 0.0


def _hear(job: Job) -> None:
    """Compare the files on trial, or the chosen one, with what Whisper has heard so far. Called with job.lock held."""
    tr = job.transcriber
    if not tr:
        return
    snap = tr.snapshot()
    heard = snap["cues"]
    if not job.trial:
        moved = subtitles.follow(heard, job.file_cues, length=_length(job)) if job.source in DOWNLOADED else None
        if moved and (len(moved) != len(job.os_cues) or any(abs(a["s"] - b["s"]) > 0.3 for a, b in zip(moved, job.os_cues))):
            _show_heard(job, moved)
        if moved and _as_long(job, job.file_cues) and sum(b - a for a, b in snap["covered"]) >= HEARD:
            job.settled = job.selected_file
            tr.stop()  # (the GPU is free for something else)
        return
    while job.trial:
        file_id = job.trial[0]
        try:
            cues = _file_cues(job, file_id)
        except OpenSubsError as e:
            log.info("job %s: %s", job.id, e)
            job.os_tried = job.os_tried and isinstance(e, BadSubtitleFile)  # a download limit: try again another time
            job.trial.pop(0)
            continue
        moved = subtitles.follow(heard, cues, length=_length(job))
        if moved or snap["error"]:  # (Whisper can't run here: the file unchecked is better than nothing)
            job.trial, job.file_cues, job.selected_file, job.source = [], cues, file_id, provider_of(file_id).name
            job.status, job.message = "ready", ""
            _show_heard(job, moved)
            log.info("job %s: file %s %s", job.id, file_id, "says what Whisper hears" if moved else "used unchecked: " + snap["error"])
            break
        if not snap["complete"] and (sum(b - a for a, b in snap["covered"]) < HEARD or len(heard) < 25):
            if job.selected_file != file_id and _as_long(job, cues):
                job.file_cues, job.selected_file, job.source, job.message = cues, file_id, provider_of(file_id).name, ""
                _show_heard(job, None)
            return
        log.info("job %s: file %s isn't what is said: another episode or programme", job.id, file_id)
        job.trial.pop(0)
        job.source, job.selected_file = "whisper", None
        if not job.trial:
            job.message = "The English subtitles found don't match what is said. Using Whisper instead."
    save_jobs()


def _show_heard(job: Job, moved: list[dict] | None) -> None:
    job.os_cues = moved or job.file_cues
    job.sync = {"offset": round(job.os_cues[0]["s"] - job.file_cues[0]["s"], 1), "scale": 1, "score": None, "verified": bool(moved)}
    job.os_version += 1


def _gpu_wanted(job: Job) -> bool:
    """Someone else is watching with Whisper's lines: they need it more."""
    return any(j is not job and j.source == "whisper" and _watched(j) for j in list(jobs.values())) \
        or any(ch.running for ch in list(live_channel.channels.values()))


def _unsure(job: Job) -> bool:
    return bool(job.trial) or (job.source in DOWNLOADED and job.settled != job.selected_file)


def listen_along(job: Job) -> None:
    """A player shows this job: keep checking its subtitle file while it does."""
    if job.checking or not can_hear(job) or not _unsure(job):
        return
    job.checking = True
    me = lock.who.get()

    def go() -> None:
        seen = None
        try:
            while _watched(job) and _unsure(job) and jobs.get(job.id) is job:
                with job.lock:
                    if job.transcriber is None:
                        job.transcriber = _transcriber(job)
                    tr = job.transcriber
                    tr.viewer = me  # (another device's programme doesn't stop it, see gpu_for)
                    if job.source in DOWNLOADED and job.view_pos is not None and not _gpu_wanted(job):  # (as the source, the player steers it)
                        tr.go_on(job.view_pos)
                    now = (tr.version, tr.error, job.selected_file, job.source, len(job.trial))
                    if now != seen:
                        _hear(job)
                        seen = now
                time.sleep(1)
        except Exception:
            log.exception("job %s: checking the subtitles by ear failed", job.id)
        finally:
            job.checking = False
    threading.Thread(target=go, daemon=True, name="by-ear").start()


_sites = ThreadPoolExecutor(max_workers=6, thread_name_prefix="subsites")


def _site_search(p, q: str, imdb: str, i: dict, fresh: bool = False, lang: str = "en") -> list[dict]:
    """One site's hits, from disk when it was asked the same thing lately (not if fresh)."""
    key = [p.name, q, imdb, i["season"], i["episode"], i["year"], i["is_series"]] + ([lang] if lang != "en" else [])
    hits = None if fresh else searches.get(key)
    if hits is None:
        hits = p.search(q, i["season"], i["episode"], i["year"], i["is_series"], **({"imdb": imdb} if imdb else {}),
                        **({"lang": lang} if lang != "en" else {}))
        searches.put(key, hits)
    return hits


def find_subs(job: Job, auto_pick: bool, fresh: bool = False) -> bool:
    """Search every subtitle site that has a key (all at once); with auto_pick, use the first file whose
    timing matches SVT's Swedish subtitles (at most two downloads per site). A search made in the last hour
    (ahead, while the pointer rested on it) is used again unless fresh."""
    i = job.info
    on = [p for p in PROVIDERS if p.enabled]
    names = " or ".join(p.label for p in on)
    query = job.query or i["title"]
    if not fresh and job.searched and job.searched[0] == (query, job.query) and time.time() - job.searched[1] < 3600:
        return _pick(job, auto_pick)
    if iptv_vod.is_vod(job.svt_id) and i["is_series"] and i["episode"] is None and not job.query:
        job.candidates, job.os_tried = [], True
        job.message = "The list doesn't say which episode this is."
        return False
    job.status, job.message = "searching", f"Searching {names}…"
    job.candidates, errors, searched = [], [], True
    # The sites often know a programme by another name ("Vår tid är nu" is "The Restaurant"), and
    # several share names ("The Killing"): TMDB gives its IMDb id and English/original titles, and
    # the id is searched first. A title typed by hand is searched as it is.
    ids = None
    if not job.query:
        try:
            ids = catalog.ids_for_tmdb("tv" if i["is_series"] else "movie", i["tmdb"], i["title"]) if i.get("tmdb") \
                else catalog.ids_for(i["title"], i["is_series"], i["year"])
        except Exception as e:  # TMDB down or no key: titles only
            log.info("TMDB ids for %s: %s", i["title"], e)
    titles = [query] + ((ids or {}).get("titles") or [])
    # "The Color of Money - Revanschen": also try each part, if the whole title finds nothing close
    parts = [] if job.query else [p.strip() for p in re.split(r" [-–:] |: ", query) if len(p.strip()) >= 4 and p.strip() != query]
    tries = ([("", ids["imdb"])] if ids and ids.get("imdb") else []) + [(q, "") for q in titles + parts]
    for q, imdb in tries:
        asked = [(p, _sites.submit(_site_search, p, q, imdb, i, fresh)) for p in on]
        for p, f in asked:
            try:
                found = f.result()
            except OpenSubsError as e:
                errors.append(str(e))
                log.warning("%s", e)
                searched = False
                continue
            for c in found:
                c.setdefault("provider", p.name)
                c["match"] = 1.0 if c.get("by_id") else max(max(match.score(t, c.get("title", ""), c.get("release", "")),
                                                                 match.score(t, c.get("alt_title", ""))) for t in titles)
            job.candidates += found
        if any(c["match"] >= match.GOOD for c in job.candidates):
            break
    if ids:
        log.info("Subtitles for %s: searched by %s; %d close hits", i["title"],
                 "IMDb id " + ids["imdb"] if ids.get("imdb") else "title", sum(c["match"] >= match.GOOD for c in job.candidates))
    # Best title matches first (the sites' own order otherwise); loose hits stay listed for picking by hand.
    job.candidates.sort(key=lambda c: -round(c["match"], 1) if c["match"] >= match.GOOD else 0)
    good = [c for c in job.candidates if c["match"] >= match.GOOD]
    job.os_tried = searched  # a site that failed (network, limit) is asked again next time
    job.searched = ((query, job.query), time.time()) if searched else None
    if good:
        job.message = ""
    elif job.candidates:
        job.message = f"{names} had nothing called \"{query}\"."
    else:
        job.message = " ".join(errors) or f"{names} had no English subtitles for this."
    return _pick(job, auto_pick)


def _pick(job: Job, auto_pick: bool) -> bool:
    good = [c for c in job.candidates if c["match"] >= match.GOOD]
    if not auto_pick or not good:
        return False
    best, tries = None, {}
    if can_hear(job):
        files = []
        for c in good:  # at most two from each site, the one chosen before first
            tries[c["provider"]] = tries.get(c["provider"], 0) + 1
            if tries[c["provider"]] <= 2:
                files.append(c["file_id"])
        files.sort(key=lambda f: f != job.selected_file)
        try_by_ear(job, files)
        return True
    for cand in good:
        p = cand["provider"]
        if tries.get(p, 0) >= 2:  # each download counts against the site's daily limit
            continue
        tries[p] = tries.get(p, 0) + 1
        try:
            score = load_subs(job, cand["file_id"])
        except BadSubtitleFile as e:  # just this file: try the next one
            log.info("%s", e)
            continue
        except OpenSubsError as e:
            job.message = str(e)
            job.os_tried = False  # e.g. the daily download limit: try again another time
            tries[p] = 99
            log.warning("%s", e)
            continue
        if best is None or score > best[0]:
            best = (score, cand["file_id"])
        if score >= GOOD_SYNC:
            break
    if best and best[0] >= GOOD_SYNC:
        if job.selected_file != best[1]:
            load_subs(job, best[1])
        return True
    job.source = None
    if best:
        job.message = "Found English subtitles, but they don't match this version's timing."
    return False


def _speech(cues: list[dict]) -> float:
    return sum(c["e"] - c["s"] for c in cues)


# ---------------------------------------------------------------- Swedish from the subtitle sites
# A film or episode from an IPTV list has no lines from SVT. The same sites have Swedish files for many of them, but
# nothing says whether one is for this version (or this episode at all). So a file is taken only when its words fit
# the English shown: its lines are put into English here (opus-mt), and placed against the English file that was
# heard to fit, or against what Whisper has heard, again as more is heard, like the English file itself. The answer
# is kept beside the programme's other files: the next time it is there from the first second and no site is asked.
SV_TRIES = 2          # files downloaded from each site, at most (they count downloads per day)
SV_WAIT = 900.0       # seconds to wait for English to compare with (it comes as the programme is watched)
SV_AGAIN = 20.0       # seconds between two placings of the file, while more is being heard
SV_LATER = 900.0      # seconds until a search that couldn't be finished (a site down, no downloads left) is made again


def _sv_file(job: Job):
    return job.cache / "swedish.json"


def _sv_reference(job: Job) -> tuple[list[dict], tuple, bool, bool] | None:
    """The English to compare a Swedish file with: (the lines, what they were made from, nothing more will be heard,
    known to be what is said). None while there isn't enough yet. An English file that is shown but not yet heard to fit
    is good enough to show Swedish by: it is as right as what is on the screen. (Waiting for Whisper took minutes, for a
    film that began with music, and a weak computer.)"""
    if job.source in DOWNLOADED and job.os_cues:
        sure = bool((job.sync or {}).get("verified")) and not job.trial
        return job.os_cues, ("file", str(job.selected_file), job.os_version, sure), sure and job.settled == job.selected_file, sure
    if job.trial:
        return None
    tr = job.transcriber
    if tr and job.source == "whisper":
        snap = tr.snapshot()
        if len(snap["cues"]) >= 25 and (snap["complete"] or sum(b - a for a, b in snap["covered"]) >= HEARD):
            return snap["cues"], ("whisper", snap.get("version")), bool(snap["complete"]), True
    return None


def _sv_candidates(job: Job) -> tuple[list[dict], bool]:
    """(the files to try, whether every site answered): with a site down, "none found" isn't "there is none"."""
    i = job.info
    if i["is_series"] and i["episode"] is None:
        return [], True  # (the list doesn't say which episode this is)
    ids, sure = None, True
    try:
        ids = catalog.ids_for_tmdb("tv" if i["is_series"] else "movie", i["tmdb"], i["title"]) if i.get("tmdb") \
            else catalog.ids_for(i["title"], i["is_series"], i["year"])
    except Exception as e:
        log.info("TMDB ids for %s: %s", i["title"], e)
        sure = False  # (searched by the list's own name only)
    titles = [job.query or i["title"]] + ((ids or {}).get("titles") or [])
    tries = ([("", ids["imdb"])] if ids and ids.get("imdb") else []) + [(q, "") for q in titles]
    found: list[dict] = []
    for q, imdb in tries:
        asked = [(p, _sites.submit(_site_search, p, q, imdb, i, False, "sv")) for p in PROVIDERS if p.enabled]
        for p, f in asked:
            try:
                hits = f.result()
            except OpenSubsError as e:
                log.info("Swedish subtitles: %s", e)
                sure = False
                continue
            for c in hits:
                c.setdefault("provider", p.name)
                c["match"] = 1.0 if c.get("by_id") else max(max(match.score(t, c.get("title", ""), c.get("release", "")),
                                                                 match.score(t, c.get("alt_title", ""))) for t in titles)
            found += [c for c in hits if c["match"] >= match.GOOD]
        if found:
            break
    out, n = [], {}
    for c in found:  # a few from each site, in the sites' own order (human-made and popular first)
        n[c["provider"]] = n.get(c["provider"], 0) + 1
        if n[c["provider"]] <= SV_TRIES:
            out.append(c)
    return out, sure


def _sv_kept(job: Job, file_id) -> tuple[Path, Path]:
    """Where a Swedish file is kept: its lines in English, and the file itself."""
    base = f"sv_{provider_of(file_id).name}_{hashlib.sha1(str(file_id).encode()).hexdigest()[:12]}"
    return job.cache / (base + ".json"), job.cache / (base + ".srt")


def _sv_lines(job: Job, file_id) -> list[dict]:
    """One Swedish file's lines; none when the file isn't Swedish."""
    kept, srt = _sv_kept(job, file_id)
    text = None
    if not srt.exists() and disk.cues(kept) == []:
        return []  # (looked at before)
    if not srt.exists():
        try:
            text = provider_of(file_id).download(file_id)
            _keep_text(srt, text)
        except BadSubtitleFile as e:  # (a season's files without this episode, an empty file: not fetched again)
            log.info("job %s: Swedish file %s: %s", job.id, file_id, e)
            disk.keep(kept, [])
            return []
    cues = subtitles.parse(text if text is not None else srt.read_text(encoding="utf-8", errors="replace"))
    return cues if len(cues) >= 20 and subtitles.looks_swedish(cues) else []


def _sv_english(job: Job, file_id) -> list[dict]:
    """The same lines in English, each with its Swedish as "sv" (kept on disk: translating takes a while)."""
    kept, _ = _sv_kept(job, file_id)
    had = disk.cues(kept)
    if had is not None:
        return had
    cues, out = _sv_lines(job, file_id), []
    if cues:
        english = translators.run("opus", cues)
        if len(english) == len(cues):
            out = [{"s": c["s"], "e": c["e"], "t": e["t"], "sv": c["t"]} for e, c in zip(english, cues)]
    disk.keep(kept, out)
    return out


def _find_swedish(job: Job, st: dict) -> None:
    try:
        t0 = time.time()
        while job.info is None or job.status in ("queued", "resolving"):  # (the player asked before the job was looked up)
            if time.time() - t0 > 90:
                return
            time.sleep(0.5)
        saved, chosen, english = _sv_file(job), None, None
        kept = disk.read(saved)
        if kept and not (loose.number(kept.get("at")) is not None and isinstance(kept.get("cues"), list)):
            kept = None

        def nothing() -> None:
            disk.keep(saved, {"at": time.time(), "cues": []})
            st.update(state="nothing", again=time.time() + searches.NOTHING)

        def for_now() -> None:
            """Not known: a site didn't answer, or a file couldn't be fetched (the day's downloads are spent).
            None for a while, and looked for again then (swedish_for), not written down as "there is none"."""
            st.update(state="nothing", again=time.time() + SV_LATER)

        if kept and kept.get("cues"):
            if st["state"] != "ready":
                st.update(state="ready", cues=kept["cues"], source=kept.get("source"), final=bool(kept.get("final")))
                st["version"] += 1
            if st["final"]:
                return
            chosen = kept.get("file")
        elif kept and time.time() - kept.get("at", 0) < searches.NOTHING:
            st.update(state="nothing", again=kept.get("at", 0) + searches.NOTHING)
            return
        files, searched = [chosen], True
        if chosen is None:
            found, searched = _sv_candidates(job)
            files = [c["file_id"] for c in found]
            if not files:
                log.info("job %s: the sites have no Swedish subtitles for it%s", job.id, "" if searched else " (not every site answered)")
                st["cues"] = []
                return nothing() if searched else for_now()
            if not st["cues"]:
                st["state"] = "checking"
        guess = None  # a file shown by its times, beside English that isn't known to be right yet
        seen = None

        def show(cues: list[dict], f, done: bool, sure: bool) -> None:
            old = st["cues"]
            if len(cues) != len(old) or any(abs(a["s"] - b["s"]) > 0.3 or a["t"] != b["t"] for a, b in zip(cues, old)):
                st["cues"] = cues
                st["version"] += 1
            st.update(state="ready", source=provider_of(f).name, final=done)
            if sure:
                disk.keep(saved, {"at": time.time(), "cues": st["cues"], "source": st["source"], "file": f, "final": done})

        def drop() -> None:
            st.update(state="checking", cues=[], source=None, final=False)
            st["version"] += 1

        while _watched(job):
            ref = _sv_reference(job)
            if ref is None or ref[1] == seen:
                if ref and ref[2] and st["state"] == "ready":
                    break  # (all was heard, and the file is placed by it)
                if st["state"] != "ready" and time.time() - t0 > SV_WAIT:
                    return
                time.sleep(3)
                continue
            lines, seen, final, sure = ref
            cues, by, read = None, None, 0
            if seen[0] == "file":  # by when the lines are spoken: at once, and nothing has to be translated for it
                for f in files:
                    try:
                        sv = _sv_lines(job, f)
                    except (OpenSubsError, ValueError) as e:
                        log.info("job %s: Swedish file %s: %s", job.id, f, e)
                        continue
                    at = subtitles.same_times(lines, sv)
                    if at:
                        cues, by = subtitles.refine(lines, subtitles.apply_alignment(sv, at["scale"], at["offset"])), f
                        if f not in (chosen, guess):
                            log.info("job %s: Swedish file %s is spoken when the English is (%+.1f s, x%.3f)%s", job.id, f, at["offset"], at["scale"],
                                     "" if sure else "; the English is still being checked")
                        break
            if cues is None and sure and translators.available():  # by what the lines say
                for f in files:
                    try:
                        english = english if english and f == chosen else _sv_english(job, f)
                    except (OpenSubsError, TranslateError, ValueError) as e:
                        log.info("job %s: Swedish file %s: %s", job.id, f, e)
                        continue
                    read += 1
                    moved = subtitles.follow(lines, english, keep=("sv",)) if english else None
                    if moved:
                        if chosen is None:
                            log.info("job %s: Swedish file %s says what the English does (%d lines)", job.id, f, len(moved))
                        cues, by = [{"s": c["s"], "e": c["e"], "t": c["sv"]} for c in moved], f
                        break
                    if chosen is None:
                        log.info("job %s: Swedish file %s isn't this programme, or isn't Swedish", job.id, f)
            if cues is not None:
                if sure:
                    chosen, guess, files = by, None, [by]
                else:
                    guess = by
                show([{"s": round(c["s"], 2), "e": round(c["e"], 2), "t": c["t"]} for c in cues], by, final, sure)
            elif chosen is None:
                if guess is not None:  # (it went with English that has been given up)
                    log.info("job %s: Swedish file %s doesn't fit what is said after all", job.id, guess)
                    guess = None
                    drop()
                if sure:  # "there is none" only when every site answered and every file was read
                    st["cues"] = []
                    return nothing() if searched and read == len(files) else for_now()
            if final and st["state"] == "ready":
                break
            time.sleep(SV_AGAIN if st["state"] == "ready" else 3)
    except Exception as e:
        log.info("job %s: Swedish subtitles couldn't be looked for: %s", job.id, e)
    finally:
        st["running"] = False
        if st["state"] not in ("ready", "nothing") and job.swedish is st:
            job.swedish = None  # nothing decided: asked again another time


def swedish_for(job: Job, have: str = "", pos: float | None = None) -> dict:
    """Swedish for the player, from the best there is:
      SVT's own lines ("svt": the player mostly has them from SVT);
      the text in an IPTV film's own file ("film");
      a file from the subtitle sites (looked for when a player first asks: someone chose Swedish, not for every programme);
      lines made here ("made": "heard" when Swedish is spoken and Whisper writes it down, else "translated" from the
      English), at once and for as long as nothing better is found.
    {"state": "searching" | "checking" | "ready" | "nothing", "has": are there lines now, "version", "final",
    "cues"?, "made"?, "own"?}. Until "final" the player goes on asking, and goes on telling where it is as for English,
    so the lines follow what is heard; not with "own" (they need no English: pos here is enough)."""
    vod = iptv_vod.is_vod(job.svt_id)
    if not vod and (job.info is None or job.status in ("queued", "resolving")):
        return {"state": "searching", "version": "none", "final": False, "has": False}

    def answer(cues: list[dict], version: str, **more) -> dict:
        return {"version": version, "final": False, "has": True, **more} | ({"cues": cues} if version != have else {})

    if job.sv_cues:
        return answer([{"s": c["s"], "e": c["e"], "t": c["t"]} for c in job.sv_cues], f"svt{BOOT}", state="ready", source="svt", own=True, final=True)

    own = iptv_vod.own_text(job.svt_id, pos) if vod else None
    if own and not _only_signs(job, own):
        return answer(own["cues"], f"f{BOOT}{own['version']}", state="ready", source="film", own=True)
    st = None
    if vod:
        with jobs_lock:
            st = job.swedish
            if st is None:
                st = job.swedish = {"state": "searching", "cues": [], "source": None, "version": 0, "final": False, "running": False}
            if st["state"] == "nothing" and not st["running"] and st.get("again") and time.time() > st["again"]:
                st.update(state="searching", again=0)  # (what wasn't known then may be known now)
            if not st["running"] and (st["state"] == "searching" or (st["state"] == "ready" and not st["final"])):
                st["running"] = True
                threading.Thread(target=_find_swedish, args=(job, st), daemon=True, name="swedish").start()
        if st["state"] == "ready":
            return answer(st["cues"], f"s{BOOT}{st['version']}", state="ready", source=st["source"], final=st["final"])
    state = st["state"] if st else "nothing"
    made = _made_swedish(job, state != "nothing", pos)
    if made and made.get("cues"):
        return answer(made.pop("cues"), made.pop("version"), state=state, **made)
    # (None: there is nothing to make it from, and won't be)
    return {"state": state, "version": "none", "final": made is None and state == "nothing" and job.status in ("ready", "error"), "has": False} | (made or {})


def _only_signs(job: Job, own: dict) -> bool:
    """Is a film's own Swedish text only its signs and foreign lines? Told by the English: far fewer lines in the same
    stretch of the film."""
    whisper = job.source == "whisper" and job.transcriber
    english = job.transcriber.snapshot()["cues"] if whisper else job.os_cues
    n = sum(any(a <= c["s"] < b for a, b in own["spans"]) for c in english)
    return n >= 12 and len(own["cues"]) < n * 0.3


def _made_swedish(job: Job, looking: bool, pos: float | None) -> dict | None:
    """Swedish made here, as far as it is made ("cues" only when there are any); None when it can't be made. looking: the
    sites are still being asked. (Whisper isn't started for Swedish then: it is hearing the English a file is compared with.)"""
    info = job.info or {}
    spoken = iptv_vod.spoken(job.svt_id) if iptv_vod.is_vod(job.svt_id) else info.get("language") or "sv"
    if not looking and info.get("audio_url") and not info.get("drm") and not info.get("no_audio") \
            and (spoken == "sv" or (spoken is None and job.source == "whisper")) and not (job.sv_ear and job.sv_ear.foreign):
        if job.sv_ear is None:
            job.sv_ear = whisper_live.LiveTranscriber(info["audio_url"], job.cache / "whisper-sv.json", info.get("duration"), spoken, to="sv")
        ear = job.sv_ear
        if pos is not None:
            job.view_pos = None  # (the English file isn't followed meanwhile)
            gpu_for(job=job)
            _rest(job.transcriber)
            ear.ensure(pos)
        snap = ear.snapshot()
        if snap["cues"]:
            return {"made": "heard", "own": True, "cues": snap["cues"], "version": f"h{BOOT}{snap['version']}", "final": snap["complete"]}
        if not snap["error"]:
            return {"made": "heard", "own": True}  # (the first lines are on their way)
    if not in_swedish.available():
        return None
    if job.source in TEXT_SOURCES:
        english, key = job.os_cues, f"o{BOOT}{job.os_version}-{job.selected_file}"
    elif job.source == "whisper" and job.transcriber:
        snap = job.transcriber.snapshot()
        english, key = with_foreign(job, snap["cues"]), f"w{BOOT}{snap['version']}-f{job.foreign_version}"
    else:  # (no English, and none on its way: nothing)
        return None if job.status in ("ready", "error") else {}
    if not english:
        return {}
    if job.made is None:
        job.made = in_swedish.Lines(job.cache / "in_swedish.json")
    cues, version, whole = job.made.of(english, key, pos, lambda: time.time() - job.sv_at < 30)
    return {"made": "translated", "cues": cues, "version": "m" + version,
            "final": whole and not looking and job.source in TEXT_SOURCES and not (can_hear(job) and _unsure(job))}


def _rest(t: "whisper_live.LiveTranscriber | None") -> None:
    """The other language's listening ends when nobody has asked for it for a while (two screens may differ)."""
    if t is not None and t.running and time.time() - t.last_seen > 8:
        threading.Thread(target=t.stop, daemon=True).start()


def prepare_foreign(job: Job, open_cues: list[dict]) -> None:
    """SVT's "Svenska" track translates speech that isn't Swedish. Translate those lines to English
    (kept in the job's cache), and tell whether they are most of the programme."""
    job.foreign_cues, job.foreign, job.foreign_sv, job.foreign_by = [], False, [], "opus"
    job.foreign_version += 1
    if not open_cues or not translate.available():
        return
    others = _speech(job.sv_cues) if job.sv_cues is not open_cues else 0.0
    duration = job.info.get("duration") or 0
    if others:
        job.foreign = _speech(open_cues) >= FOREIGN * others
    else:  # no "all speech" track to compare with: most of the running time must be covered
        job.foreign = bool(duration) and _speech(open_cues) >= 0.2 * duration
    better = hymt_english(job, open_cues)
    if better is not None:
        job.foreign_cues, job.foreign_sv, job.foreign_by = better, open_cues, "hymt3"
        return
    key = hashlib.sha1(json.dumps(open_cues, sort_keys=True).encode()).hexdigest()[:12]
    path = job.cache / f"svt_translated_{key}.json"
    had = disk.cues(path)
    if had is not None:
        job.foreign_cues, job.foreign_sv = had, open_cues
        return
    try:
        job.foreign_cues = translate.cues(open_cues)
    except Exception as e:  # no translation is no reason to fail the job
        log.warning("Translating SVT's subtitles failed: %s", e)
        return
    job.foreign_sv = open_cues
    disk.keep(path, job.foreign_cues)


def svt_track_ok(job: Job) -> bool:
    """Does SVT have every line spoken, written in advance? Then translating it beats Whisper."""
    sv = job.sv_cues
    if len(sv) < 20:
        return False
    duration = (job.info or {}).get("duration") or 0
    if duration and (sv[-1]["e"] - sv[0]["s"] < 0.7 * duration or len(sv) / (duration / 60) < 2.0):
        return False  # only some scenes (e.g. the foreign-language ones), or very sparse
    return sum(c.get("k") == "live" for c in sv) < 0.2 * len(sv)  # captioned live: late and rough


def _svt_english_file(job: Job, engine: str):
    # The decoding settings are part of the key, so changing them translates programmes afresh.
    key = hashlib.sha1(json.dumps([job.sv_cues, translate._OPTS], sort_keys=True).encode()).hexdigest()[:12]
    return job.cache / f"svt_en_{engine}_{key}.json"


def svt_english(job: Job, engine: str) -> list[dict] | None:
    """SVT's Swedish lines in English by `engine`, if already made."""
    return disk.cues(_svt_english_file(job, engine))


def translate_svt(job: Job, engine: str) -> list[dict]:
    with job.tr_lock:
        return _translate_svt(job, engine)


def translate_soon(job: Job) -> None:
    """Start opus-mt on SVT's lines now, beside the subtitle sites' search, rather than after it: if no site
    has English, the translation is (nearly) done by then."""
    if job.source is None and svt_track_ok(job) and translate.available() \
            and svt_english(job, "opus") is None and hymt_english(job, job.sv_cues) is None:
        def go():
            try:
                _show_early(job, translate_svt(job, "opus"))
            except Exception as e:  # (use_translated says so if it is needed)
                log.info("job %s: translating ahead failed: %s", job.id, e)
        threading.Thread(target=go, daemon=True, name="opus-ahead").start()


BLOCK = 48  # of SVT's lines at a time, ~3 minutes of a programme


def _translate_svt(job: Job, engine: str) -> list[dict]:
    got = svt_english(job, engine)
    if got is not None:
        return got
    i = job.info or {}
    about = " – ".join(x for x in (i.get("title"), i.get("episode_name")) if x)
    context = {"about": f"The programme: {about}. {i.get('description') or ''}".strip()}
    t = time.time()
    sv = job.sv_cues
    if engine != "opus" or len(sv) < 2 * BLOCK:
        got = translators.run(engine, sv, context)
    else:  # block by block from where the viewer is (who may jump meanwhile), each shown at once
        # (The first 48 lines and then all the rest: on a computer without a graphics card the rest took five minutes,
        #  and whoever went past the first three minutes of the programme had no lines until then.)
        got = [None] * len(sv)
        while None in got:
            pos = job.view_pos or job.warm_at or 0.0
            left = [k for k, c in enumerate(got) if c is None]
            k = next((k for k in left if sv[k]["e"] >= pos - 10), left[0])
            block = []
            while k < len(sv) and got[k] is None and len(block) < BLOCK:
                block.append(k)
                k += 1
            whole = max((n for n, i in enumerate(block, 1) if sv[i]["t"].rstrip(' "”’').endswith((".", "!", "?"))), default=0)
            if whole > BLOCK // 2:
                block = block[:whole]  # (not in the middle of a sentence)
            for k, c in zip(block, translators.run(engine, [sv[k] for k in block], context), strict=True):
                got[k] = c
            job.tr_first = [c for c in got if c is not None]
            _show_first(job)
    job.tr_first = []
    disk.keep(_svt_english_file(job, engine), got)
    log.info("job %s: %d of SVT's lines translated by %s in %.1f s", job.id, len(got), engine, time.time() - t)
    return got


def _show_first(job: Job) -> None:
    """The player is waiting for SVT's lines in English: show the first ones translated while the rest are."""
    _show_early(job, job.tr_first)


def _show_early(job: Job, cues: list[dict]) -> None:
    """opus-mt's English of SVT's lines (the first ones, or all), shown as soon as it is made: also while the
    subtitle sites are still searched (a site's English replaces it if one matches), never over more of it."""
    if job.prepared or not cues:
        return
    searching = job.source is None and job.status == "searching"
    ours = job.source == "translated" and job.translated_by in (None, "opus") and len(job.os_cues) < len(cues)
    if searching or ours:
        job.source = "translated"
        _show_translation(job, list(cues), "opus")


def _show_translation(job: Job, cues: list[dict], engine: str) -> None:
    job.os_cues, job.translated_by = cues, engine
    job.os_version += 1
    job.status, job.message = "ready", "SVT's Swedish subtitles, translated to English."


def use_translated(job: Job) -> None:
    """SVT's own Swedish lines in English: the whole track when SVT has every line, else (a programme
    in another language) the lines for the foreign speech."""
    if job.transcriber:
        job.transcriber.stop()
    job.source, job.selected_file = "translated", None
    job.sync = None
    if not svt_track_ok(job):
        _show_translation(job, job.foreign_cues, job.foreign_by)
        upgrade_translation(job, "foreign")
        return
    better = hymt_english(job, job.sv_cues)
    if better is not None:
        _show_translation(job, better, "hymt3")
        return
    job.os_cues, job.translated_by = [], None
    _show_first(job)  # (translated ahead, beside the search: its first lines may be done already)
    _show_translation(job, translate_svt(job, "opus"), "opus")
    upgrade_translation(job, "full")


# ---------------------------------------------------------------- Hy-MT3, the better second pass

_hymt_turn = threading.Lock()  # one GPU: programmes take turns, a chunk at a time
WATCHED = 30.0  # seconds since a player last asked for a job's cues: it is being watched


_hymt_bg: Job | None = None  # the one programme translated while nobody watches anything
_hymt_bg_lock = threading.Lock()


def _watched(job: Job) -> bool:
    return time.time() - job.view_at < WATCHED


def _hymt_may_go(job: Job) -> bool:
    """The programme being watched goes first. The others (e.g. every saved programme after a restart)
    only while nothing is watched, so Whisper and opus-mt have the GPU, and one at a time, so each is
    finished and kept rather than all crawling along together."""
    global _hymt_bg
    if _watched(job):
        return True
    if any(_watched(j) for j in list(jobs.values()) if j is not job) or \
            any(ch.running for ch in list(live_channel.channels.values())):
        return False
    with _hymt_bg_lock:
        if _hymt_bg is None or _hymt_bg is job or not _hymt_bg.upgrading:
            _hymt_bg = job
            return True
    return False


def _hymt_file(job: Job, src: list[dict]):
    # opus-mt's lines fill the gaps, so its settings are part of the key, as is the shaping of Hy-MT3's.
    key = hashlib.sha1(json.dumps([src, translate._OPTS, hymt.VERSION], sort_keys=True).encode()).hexdigest()[:12]
    return job.cache / f"en_hymt3_{key}.json"


def hymt_english(job: Job, src: list[dict]) -> list[dict] | None:
    """Hy-MT3's English for these Swedish cues, if already made."""
    if not src:
        return None
    got = disk.cues(_hymt_file(job, src))
    return got if got is not None and len(got) == len(src) else None


def _hymt_lines(job: Job, kind: str) -> tuple[list[dict], list[dict]]:
    """(Swedish, English) for the whole track ("full") or the foreign speech ("foreign")."""
    return (job.sv_cues, job.os_cues) if kind == "full" else (job.foreign_sv, job.foreign_cues)


def _hymt_wanted(job: Job, kind: str) -> bool:
    """Is opus-mt's English of these lines on show (so Hy-MT3's would replace it)?"""
    if jobs.get(job.id) is not job:
        return False
    if kind == "full":
        return job.source == "translated" and job.translated_by == "opus" and svt_track_ok(job)
    return job.foreign_by == "opus" and bool(job.foreign_cues) and (
        job.source == "whisper" or (job.source == "translated" and not svt_track_ok(job)))


def _hymt_show(job: Job, kind: str, cues: list[dict], done: bool) -> None:
    if kind == "foreign":
        job.foreign_cues, job.foreign_version = cues, job.foreign_version + 1
        if done:
            job.foreign_by = "hymt3"
    if job.source == "translated" and (kind == "full") == svt_track_ok(job):
        job.os_cues, job.os_version = cues, job.os_version + 1
        if done:
            job.translated_by = "hymt3"


def upgrade_translation(job: Job, kind: str) -> None:
    """Replace opus-mt's English with Hy-MT3's (see hymt.py) in the background, a chunk of sentences at
    a time from where the viewer is, so better lines reach the screen within seconds while the rest follows."""
    src, base = _hymt_lines(job, kind)
    if kind in job.upgrading or not hymt.available() or not src or len(base) != len(src) \
            or not _hymt_wanted(job, kind):
        return
    job.upgrading.add(kind)
    threading.Thread(target=_upgrade, args=(job, kind, src, [dict(c) for c in base]), daemon=True).start()


def _hymt_merge(src, base, spans, shape, english) -> list[dict]:
    """Hy-MT3's sentences shared out over the cues like opus-mt's; a cue keeps opus-mt's line where
    Hy-MT3 has nothing (yet) for a sentence it holds."""
    built = translators.rebuild(src, spans, shape, [e or "" for e in english])
    missing = {i for u, e in enumerate(english) if not e for i, _, _ in spans[u]}
    return [dict(base[i]) if i in missing else built[i] for i in range(len(src))]


def _upgrade(job: Job, kind: str, src: list[dict], base: list[dict]) -> None:
    try:
        # Whole sentences, as opus-mt gets them: a sentence split over two cues is translated as one,
        # with no "–" continuation marks; dialogue one speaker at a time. Sound notes keep opus-mt's.
        texts, spans, shape = translators.plan(src)
        todo = [u for u, x in enumerate(texts) if src[spans[u][0][0]].get("k") != "sound" and not hymt.skip(x)]
        english: list[str | None] = [None] * len(texts)
        part = _hymt_file(job, src).with_suffix(".part.json")  # what is done so far: a restart keeps it
        done = {u: x for u, x in (disk.read(part) or {}).items() if u.isdecimal() and (x is None or isinstance(x, str))}
        for u, text in done.items():
            if int(u) < len(english):
                english[int(u)] = text
        todo = [u for u in todo if str(u) not in done]
        info = job.info or {}
        about = " – ".join(x for x in (info.get("title"), info.get("episode_name")) if x)
        about = f"{about}. {info.get('description') or ''}".strip()
        t, kept = time.time(), 0
        while todo:
            if not _hymt_wanted(job, kind) or _hymt_lines(job, kind)[0] is not src:
                return  # another source was picked, the job is gone, or SVT's lines were fetched anew
            if not _hymt_may_go(job):
                time.sleep(1)
                continue
            pos = job.view_pos or 0.0
            chunk = ([u for u in todo if src[spans[u][-1][0]]["e"] >= pos - 5] or todo)[:24]
            with _hymt_turn:
                got = hymt.translate(texts, chunk, about)
            for u, text in got.items():
                english[u] = done[str(u)] = text
                kept += not text
            todo = [u for u in todo if u not in got]
            disk.keep(part, done)
            if _hymt_wanted(job, kind):
                _hymt_show(job, kind, _hymt_merge(src, base, spans, shape, english), False)
        cues = _hymt_merge(src, base, spans, shape, english)
        disk.keep(_hymt_file(job, src), cues)
        part.unlink(missing_ok=True)
        if _hymt_wanted(job, kind):
            _hymt_show(job, kind, cues, True)
        log.info("job %s: %d sentences (%s) translated by Hy-MT3 in %.1f s (%d kept from opus-mt)",
                 job.id, len(texts), kind, time.time() - t, kept)
    except Exception as e:
        log.warning("job %s: Hy-MT3 stopped (%s); opus-mt's English stays", job.id, e)
    finally:
        job.upgrading.discard(kind)


def with_foreign(job: Job, cues: list[dict]) -> list[dict]:
    """Whisper's lines, with SVT's translated line wherever someone speaks another language
    (Whisper only listens for Swedish)."""
    if not job.foreign_cues:
        return cues
    spans = [(c["s"] - 0.3, c["e"] + 0.3) for c in job.foreign_cues]
    keep = [c for c in cues if not any(a < c["e"] and c["s"] < b for a, b in spans)]
    return sorted(keep + job.foreign_cues, key=lambda c: c["s"])


def _resolve(job: Job) -> None:
    if iptv_vod.is_vod(job.svt_id):  # a film or episode from an IPTV list
        job.status, job.message = "resolving", "Looking up the film…"
        job.info = iptv_vod.job_info(job.svt_id)
    elif (job.svt_id or "").startswith("guide-"):  # a film or episode a channel's guide names
        job.status, job.message = "resolving", "Looking up the programme on TMDB…"
        job.info = live_subs.guide_info(job.svt_id, job.hints)
    elif youtube.is_video(job.svt_id):  # a YouTube video
        job.status, job.message = "resolving", "Looking up the video…"
        job.info = youtube.job_info(job.svt_id, job.hints)
    else:
        job.status, job.message = "resolving", "Looking up the episode on SVT Play…"
        job.info = svt.resolve(job.url, job.svt_id, job.hints)
    job.message = ""
    job.open_cues = []
    for sub_url in job.info.get("sv_subtitle_urls", []):
        try:
            cues = subtitles.parse(svt.fetch_text(sub_url))
        except Exception as e:
            log.warning("Swedish subtitles unavailable: %s", e)
            continue
        if sub_url in job.info.get("sv_open_urls", []):
            job.open_cues = cues
        if len(cues) > len(job.sv_cues):
            job.sv_cues = cues
    job.resolved = time.time()


def prepare(job: Job) -> None:
    """Made ahead: everything that needs no download and no GPU time, so English is there as Spela is
    pressed: the details, SVT's lines, the subtitle sites' search, and opus-mt's English of SVT's lines."""
    with job.lock:
        try:
            if not job.prepared:
                return  # played meanwhile: process() does it all
            if iptv_vod.is_vod(job.svt_id):  # being read ahead just now (warm_up): looking it up needs that
                for _ in range(80):
                    if job.svt_id in iptv_vod._probe_cache or not job.prepared:
                        break
                    time.sleep(0.25)
            if not job.prepared:
                return
            if time.time() - job.prepared > 45 or (iptv_vod.is_vod(job.svt_id) and job.svt_id not in iptv_vod._probe_cache):
                with jobs_lock:
                    if job.prepared and jobs.get(job.id) is job:
                        jobs.pop(job.id)
                return
            t = time.time()
            _resolve(job)
            translate_soon(job)
            if subs_enabled():
                find_subs(job, auto_pick=False)
            prepare_foreign(job, job.open_cues)
            if svt_track_ok(job):
                translate_svt(job, "opus")
            if job.prepared:
                job.status, job.message = "prepared", ""
            log.info("job %s: made ready ahead in %.1f s (%s)", job.id, time.time() - t, (job.info or {}).get("title"))
        except Exception as e:
            log.info("job %s: couldn't be made ready ahead: %s", job.id, e)
            if job.prepared:
                job.status, job.message, job.info, job.resolved = "error", str(e), None, 0.0


def process(job: Job) -> None:
    with job.lock:
        try:
            if job.info is None or time.time() - job.resolved > 1800:  # (fetched ahead minutes ago: still good)
                _resolve(job)
            open_cues = job.open_cues
            if not svt_track_ok(job):  # SVT's own lines will do: Whisper isn't needed
                warm_up_whisper(job)
            else:
                translate_soon(job)
            prepare_foreign(job, open_cues)

            if job.source == "whisper" and (job.os_tried or not subs_enabled()) and \
                    (job.hand_picked or not (job.foreign or svt_track_ok(job))):
                use_whisper(job)
                return
            if job.source == "translated" and job.hand_picked and (job.foreign_cues or svt_track_ok(job)):
                try:
                    use_translated(job)
                    return
                except TranslateError as e:
                    log.warning("job %s: translation failed: %s", job.id, e)
            if job.source in DOWNLOADED and job.selected_file:
                find_subs(job, auto_pick=False)
                mine = next((c for c in job.candidates if c["file_id"] == job.selected_file), None)
                if can_hear(job) and not job.hand_picked:
                    if mine is None and not job.os_tried:  # the sites can't be asked now
                        try_by_ear(job, [job.selected_file])
                        return
                    if mine is None:  # it was found for another episode
                        job.source, job.selected_file = None, None
                elif job.hand_picked or mine is None or mine["match"] >= match.GOOD:  # None: site unreachable
                    try:
                        if load_subs(job, job.selected_file) >= GOOD_SYNC or job.hand_picked:
                            job.status, job.message = "ready", ""
                            return
                        job.source, job.selected_file = None, None  # (its words are another programme's)
                    except OpenSubsError as e:  # not downloaded yet and the site is down: look further
                        log.warning("job %s: saved subtitles unavailable: %s", job.id, e)
                        job.source, job.selected_file = None, None
                elif mine:  # picked automatically before titles were checked, and the title doesn't fit
                    log.info("job %s: dropping %r, its title doesn't match", job.id, mine.get("title"))
                    job.source, job.selected_file = None, None
            if subs_enabled() and find_subs(job, auto_pick=True):
                if job.transcriber and not can_hear(job):  # an episode Whisper did before the key was added
                    job.transcriber.stop()
                job.status, job.message = "ready", job.message if job.source == "whisper" else ""
                return
            if svt_track_ok(job) or job.foreign:  # SVT's own Swedish lines, translated, beat Whisper
                try:
                    use_translated(job)
                    return
                except TranslateError as e:
                    log.warning("job %s: translation failed, Whisper instead: %s", job.id, e)
                    job.message = f"Translating SVT's subtitles failed ({e})."
            reason = job.message
            use_whisper(job)
            if reason and job.source == "whisper":
                job.message = f"{reason} Using Whisper instead."
        except svt.SvtError as e:
            job.status, job.message = "error", str(e)
        except Exception as e:
            log.exception("job %s failed", job.id)
            job.status, job.message = "error", f"Something went wrong: {e}"
        finally:
            save_jobs()


def start(job: Job) -> None:
    # (in the asker's context: which device it is decides whose Whisper may go on beside this one's, see gpu_for)
    threading.Thread(target=contextvars.copy_context().run, args=(process, job), daemon=True).start()


# ---------------------------------------------------------------- web app



class QueueIn(BaseModel):
    url: str = ""
    query: str = ""
    # From the TV app: the video id being played, plus what it knows about the episode.
    svt_id: str | None = None
    title: str | None = None
    season: int | None = None
    episode: int | None = None
    # Where the player will start: Whisper starts there while the subtitle sites are searched.
    position: float | None = None


class SourceIn(BaseModel):
    source: str
    file_id: int | str | None = None
    position: float = 0.0


class SearchIn(BaseModel):
    query: str


def get_job(job_id: str) -> Job:
    job = jobs.get(job_id)
    if not job or progress._hidden(job.svt_id or ""):  # (not there for a device that hasn't entered the lock's code)
        raise HTTPException(404, "Unknown job")
    return job


def check_opensubs() -> None:
    st = opensubs.check()
    if not st["enabled"]:
        log.info("OpenSubtitles: off (no API key in .env).")
    elif st["ok"]:
        who = f"logged in as {st['user']}, {st['remaining_downloads']} downloads left today" if st["logged_in"] else "not logged in (5 downloads a day)"
        log.info("OpenSubtitles: on, %s.%s", who, f" {st['error']}" if st["error"] else "")
    else:
        log.warning("OpenSubtitles: %s", st["error"])
    st = subdl.check()
    if not st["enabled"]:
        log.info("SubDL: off (no API key in .env).")
    else:
        (log.info if st["ok"] else log.warning)("SubDL: %s", "on" if st["ok"] else st["error"])
    st = subsource.check()
    if not st["enabled"]:
        log.info("SubSource: off (no API key in .env).")
    else:
        (log.info if st["ok"] else log.warning)("SubSource: %s", "on" if st["ok"] else st["error"])
    if not subs_enabled():
        log.info("No subtitle site configured, so English comes from Whisper.")


# A start reads the film lists for 8-16 s. A channel that is being watched needs none of that: its playlist and
# pieces are answered as soon as the channels are read, and every other request waits here until the rest is (as
# it waited for the server itself before). So a restart takes a channel off the screen for that much less.
_started = threading.Event()
_started.set()  # (cleared while a start is going on)
_LIVE_PATH = re.compile(r"/iptv/iptv-[0-9a-f]+/")


class _WaitForStart:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not _started.is_set() and not _LIVE_PATH.match(scope.get("path", "")):
            for _ in range(24000):  # (until it is done, as before when the server didn't answer: 20 min at most)
                if _started.is_set():
                    break
                await asyncio.sleep(0.05)
        return await self.app(scope, receive, send)


def on_startup() -> None:
    took, t0 = [], time.time()

    def step(name: str, fn) -> None:  # (what a start waits for, in the log: it has crept up before)
        t = time.time()
        try:
            fn()
        except Exception:  # (a part that can't start is one thing that doesn't work, not a server that isn't there)
            log.exception("The %s couldn't be started: the rest starts without.", name)
        took.append(f"{name} {time.time() - t:.1f}")
    _started.clear()
    step("whisper", whisper_live.preload)
    step("catalogue", catalog.start_background)
    step("channels", iptv.start_background)

    def rest() -> None:
        try:
            _start_rest(step, took, t0)
        except Exception:
            log.exception("The start didn't finish.")
        finally:
            _started.set()
    threading.Thread(target=rest, daemon=True, name="start").start()  # (channels are answered from here on)


def _start_rest(step, took: list, t0: float) -> None:
    step("films", iptv_vod.start)  # before the saved jobs: a job for an IPTV film needs the film list loaded
    threading.Timer(3, _prebuild_home).start()  # so the first visit after a restart doesn't wait ~10 s
    t = time.time()
    saved = [d for d in loose.fit(disk.read(JOBS_FILE, list), [{"id": str, "url": str, "query": str, "created": float, "svt_id": str, "hints": {}, "source": str}]) or []
             if d.get("id") and (d.get("svt_id") or d.get("url"))]
    if saved:
        again = []
        for d in saved:
            job = Job(d.get("url") or "", d.get("query") or "", d["id"], d.get("created"), d.get("svt_id"), d.get("hints"))
            job.source, job.selected_file = d.get("source"), d.get("selected_file")
            job.os_tried = d.get("os_tried", False)
            job.hand_picked = d.get("hand_picked", False)
            add_job(job)
            again.append(job)

        def bring_back() -> None:
            # The newest first, and one after the other: all thirty at once took the start 2-7 s (thirty threads
            # reading their lines back while the server was still starting), for jobs nobody may ask about today.
            # Each is waited for, but not for long: one that translates or listens goes on beside the next.
            for job in again:
                t = threading.Thread(target=process, args=(job,), daemon=True, name="job-again")
                t.start()
                t.join(60 if config.LIGHT else 4)  # (a weak computer does one at a time)
        threading.Thread(target=bring_back, daemon=True, name="jobs-again").start()
    took.append(f"jobs {time.time() - t:.1f}")
    step("genres", genres.start_background)
    quick.later(sport_pics.small_ahead)
    browse.keep_warm()
    threading.Thread(target=check_opensubs, daemon=True).start()
    if sys.platform == "win32":
        threading.Thread(target=keep_awake_loop, daemon=True, name="keep-awake").start()
        threading.Thread(target=first_in_line_loop, daemon=True, name="first-in-line").start()
    log.info("Started in %.1f s (%s)", time.time() - t0, ", ".join(took))
    log.info("Open this in any browser on the home network: %s", lan_url())


@asynccontextmanager
async def lifespan(_app):
    brand.name()  # (settled before anything else is written: a new server is told from a used one by its files)
    on_startup()
    yield
    iptv.stop_all()
    iptv_vod.stop_all()
    hymt.stop()
    genres.stop()
    trailers.flush()


app = FastAPI(title="SVT Sven Gustav: English subtitles", lifespan=lifespan)
app.include_router(iptv.router)
app.include_router(iptv_vod.router)
app.include_router(youtube.router)
app.include_router(iptv_sport.router)
app.include_router(sport_live.router)
app.include_router(sport_pics.router)
app.include_router(brand.router)  # the page itself, with this server's name and logo
app.include_router(lgtv.router)  # /lg/: the web app for old LG TVs
app.include_router(lock.router)
app.include_router(link.router)  # the phone as a remote
app.include_router(progress.router)  # "Fortsätt titta", from one device to the next


@app.exception_handler(httpx.HTTPError)
@app.exception_handler(httpx.InvalidURL)
async def _outside_failed(request: Request, e: Exception):
    """Whatever is asked for that has to be fetched, and can't be just now: said so, and not as a fault in here."""
    log.info("%s: %s: %s", request.url.path[:80], type(e).__name__, str(e)[:120])
    return JSONResponse({"detail": f"Servern fick inget svar utifrån ({type(e).__name__})."}, 502)


@app.exception_handler(UnicodeDecodeError)
async def _not_text(request: Request, e: Exception):
    return JSONResponse({"detail": "What was sent isn't text."}, 400)


class _GzipSome:
    """Compresses the API's answers and the app's own files (the start page's data shrinks from ~330 kB
    to ~50 kB), never video or pictures: those are packed already, and streamed."""
    def __init__(self, app):
        self.app, self.gz = app, GZipMiddleware(app, minimum_size=2048, compresslevel=5)

    async def __call__(self, scope, receive, send):
        p = scope.get("path", "") if scope["type"] == "http" else ""
        if p.startswith("/api/") or p.endswith((".js", ".css", ".html", ".json", ".svg")) or p.endswith("/"):
            return await self.gz(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(_GzipSome)
app.add_middleware(lock.Middleware)  # whether the device asking has entered the parental lock's code
app.add_middleware(_WaitForStart)

# ---------------------------------------------------------------- keep the PC awake while watching

last_watch = 0.0  # last time a player asked for subtitles


class _NoteWatching:
    """Notes when a player asked for something, and has the app's own files asked for anew. Not an
    @app.middleware("http"): that one ends a reply that broke off midway as if it were whole, so half a piece
    of a film was played as a whole one (a hole in it) instead of being asked for again."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        global last_watch
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        p = scope["path"]
        if p.startswith(("/api/jobs/", "/api/live/", "/api/queue", "/iptv/")):
            last_watch = time.time()
        if p.startswith(("/api/", "/svtproxy/", "/iptv/")):
            return await self.app(scope, receive, send)

        async def own(message):
            # The app's own files: always ask whether they changed (a quick 304 if not), so an update
            # reaches the TV at once instead of whenever its browser cache decides.
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).setdefault("Cache-Control", "no-cache")
            await send(message)
        await self.app(scope, receive, own)


app.add_middleware(_NoteWatching)


def keep_awake_loop() -> None:
    """Stop Windows from going to sleep in the middle of an episode (the TV can't wake the PC).
    Only while something was played in the last 10 minutes; the PC's own sleep settings apply otherwise."""
    import ctypes

    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    awake = False
    while True:
        want = time.time() - last_watch < 600
        if want != awake:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0))
            awake = want
        time.sleep(20)


def first_in_line_loop() -> None:
    """While someone watches, this server's work goes before the PC's other programs, and back to its usual place
    two minutes after. Other programs taking every core (test runs, a virtual machine) left the lines for a live
    channel late, the TV's pages slow and a start three minutes long. Its own priority only: nothing else on the
    PC is touched."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    first = False
    while True:
        want = time.time() - last_watch < 120
        if want != first:
            ok = k32.SetPriorityClass(k32.GetCurrentProcess(), 0x8000 if want else 0x20)  # above normal / normal
            log.info("Someone is watching: this server goes first." if want else "Nobody is watching: back in line.") if ok else None
            first = want
        time.sleep(5)


def lan_url() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        ip = "127.0.0.1"
    return f"http://{ip}:{config.PORT}/"


@app.get("/api/info")
def api_info():
    return {"lan_url": lan_url(), "opensubtitles_enabled": subs_enabled(), "opensubtitles": opensubs.status,
            "subdl": subdl.status,
            "subsource": subsource.status,
            "whisper": whisper_live.model_status,
            "whisper_model": config.WHISPER_MODEL, "light": config.LIGHT}


@app.get("/api/queue")
def api_queue():
    with jobs_lock:
        listed = sorted((j for j in jobs.values() if not j.prepared), key=lambda j: -j.created)
    return [j.summary() for j in listed if not progress._hidden(j.svt_id or "")]


def _not_for_this_device(id: str) -> None:
    """A channel or film for adults, asked for by a device that hasn't entered the parental lock's code."""
    c = iptv.channels.get(id or "")
    if progress._hidden(id or ""):
        raise HTTPException(404, "Not found.")


@app.post("/api/queue")
def api_add(body: QueueIn):
    """Get (or start) English subtitles for a video: by the id the TV app plays, or by an svtplay.se link."""
    _not_for_this_device(body.svt_id)
    url = body.url.strip()
    if not body.svt_id and "svtplay.se" not in url:
        raise HTTPException(400, "Paste an svtplay.se link.")
    if body.position is not None:
        gpu_for(job=next((j for j in list(jobs.values()) if body.svt_id and j.svt_id == body.svt_id), None))  # (a player opens it: what it left is heard no more)
    hints = {"title": body.title, "season": body.season, "episode": body.episode}
    for j in list(jobs.values()):
        if (body.svt_id and j.svt_id == body.svt_id) or (not body.svt_id and url and j.url == url):
            j.created = time.time()
            again, j.by_ear = not j.by_ear and j.info and not j.sv_cues, True
            if again and j.source in DOWNLOADED and not j.hand_picked:
                start(j)  # its file was only checked against a live channel
            elif j.prepared:  # made ready ahead: finish it (the search and SVT's English are done)
                with jobs_lock:
                    j.prepared, j.warm_at = 0.0, body.position
                    jobs[j.id] = j  # (in case it was just being forgotten)
                    if j.status == "prepared":
                        j.status, j.message = "searching", ""
                # What is made of its English is shown now, and the rest as it comes. (Opened while it was still being made
                # ready, an episode had no lines until all of them were done: over a minute, on 27 Dec 2026.)
                _show_early(j, j.tr_first or (svt_track_ok(j) and svt_english(j, "opus")) or [])
                start(j)
            elif body.query and body.query != j.query:
                j.query, j.source, j.selected_file = body.query, None, None
                start(j)
            elif j.status == "error":
                start(j)  # try again, e.g. after a network hiccup
            elif body.position is not None and j.source == "whisper" and j.transcriber:
                gpu_for(job=j)  # a head start while the player loads the video
                j.transcriber.ensure(body.position)
            save_jobs()
            return j.summary()
    job = Job(url, body.query, svt_id=body.svt_id, hints=hints)
    job.warm_at = body.position
    add_job(job)
    start(job)
    return job.summary()


_ahead = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ahead")


@app.post("/api/prepare")
def api_prepare(body: QueueIn):
    """Likely to be played soon (the pointer rests on it, its page is open, it is first in "Fortsätt
    titta"): make its English ready ahead, so it shows from the first second."""
    if not body.svt_id:
        raise HTTPException(400)
    if any(j.svt_id == body.svt_id for j in list(jobs.values())):
        return {"ok": True}
    job = Job(body.url.strip(), svt_id=body.svt_id, hints={"title": body.title, "season": body.season, "episode": body.episode})
    job.prepared, job.status = time.time(), "prepared"
    with jobs_lock:
        for k, old in list(jobs.items()):  # made ahead and never played: forgotten after two hours
            if old.prepared and time.time() - old.prepared > 7200:
                jobs.pop(k, None)
        jobs[job.id] = job
    _ahead.submit(prepare, job)
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
def api_delete(job_id: str):
    job = get_job(job_id)
    for t in (job.transcriber, job.sv_ear):
        if t:
            t.stop()
    with jobs_lock:
        jobs.pop(job_id, None)
    save_jobs()
    return {"ok": True}


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str):
    return get_job(job_id).summary()


@app.get("/api/jobs/{job_id}/cues")
def api_cues(job_id: str, pos: float | None = None, have: str = ""):
    """Subtitle cues for the player. `pos` is the playback position, which steers Whisper
    (left out while English isn't the chosen track); `have` is the version the player
    already has, so unchanged cues aren't resent."""
    job = get_job(job_id)
    job.view_at = time.time()
    if pos is not None:
        job.view_pos = pos
        gpu_for(job=job)  # (also with a file's lines: Whisper was left hearing the film before, for five minutes)
        listen_along(job)
    out = {"source": job.source, "status": job.status, "message": job.message,
           "engine": job.translated_by if job.source == "translated" else None}
    if job.source == "whisper" and job.transcriber:
        if pos is not None:
            _rest(job.sv_ear)
            job.transcriber.ensure(pos)
        snap = job.transcriber.snapshot()
        version = f"w{BOOT}{snap['version']}-f{job.foreign_version}"
        out.update({k: snap[k] for k in ("covered", "head", "running", "complete", "error", "model")})
        cues = with_foreign(job, snap["cues"])
    elif job.source in TEXT_SOURCES:
        version, cues = f"o{BOOT}{job.os_version}-{job.selected_file}", job.os_cues
        out["sync"] = job.sync
    else:
        version, cues = "none", []
    out["version"] = version
    if version != have:
        out["cues"] = cues
    return out


@app.get("/api/jobs/{job_id}/swedish")
def api_swedish(job_id: str, have: str = "", pos: float | None = None):
    """Swedish cues for the player (swedish_for says from what)."""
    job = get_job(job_id)
    job.view_at = job.sv_at = time.time()
    return swedish_for(job, have, pos)


@app.post("/api/live/{channel}/leave")
def api_live_leave(channel: str):
    """The player left the channel: stop following it now rather than a minute later (it frees the GPU and,
    for IPTV, the provider's connection). Another viewer's next question starts it again."""
    for ch in (live_channel.channels.get(channel), live_channel.channels.get(channel + "/sv")) if live_channel.CHANNEL_RE.match(channel) else ():
        if ch and ch.running:
            threading.Thread(target=ch.stop, daemon=True).start()
    iptv.left(channel)  # reading ahead may use the connection again
    return {"ok": True}


@app.get("/api/live/{channel}/cues")
def api_live_cues(channel: str, pos: float | None = None, have: str = "", to: str = "en"):
    """English cues for a live channel, in wall-clock Unix seconds. `pos` is the wall-clock
    time of the frame the player shows (left out while English isn't the chosen track).
    to=sv: Swedish, by ear: the words as they are said, or put into Swedish when another language is spoken."""
    if not live_channel.CHANNEL_RE.match(channel):
        raise HTTPException(404, "Unknown channel.")
    _not_for_this_device(channel)
    ch = live_channel.get_channel(channel, "sv" if to == "sv" else "en")
    if pos is not None and abs(pos - time.time()) > 3 * 3600:
        raise HTTPException(400, "pos must be wall-clock Unix seconds.")
    if to == "sv":
        if pos is not None:
            gpu_for(channel=ch.key)
            ch.ensure(pos)
        out = ch.snapshot()
        out["version"] = f"{BOOT}s{out['version']}"
        if out["version"] == have:
            del out["cues"]
        return out
    # Real subtitles (or SVT's translated text) need a subtitle site or the translation model.
    real = live_subs.get(channel, live_job) if subs_enabled() or translate.available() else None
    found = real.output(pos) if real else None
    if found and pos is not None and real.keeps_listening():
        gpu_for(channel=channel)  # Whisper goes on listening, to notice an advert break
        ch.ensure(pos)
    if found:
        # Real subtitles placed on the broadcast clock: Whisper isn't needed (it stops by itself).
        out = {"source": found["source"], "status": "ready", "cues": found["cues"], "version": f"{BOOT}{found['version']}",
               "covered": [], "complete": False, "running": False, "error": None, "programme": found["programme"]}
    else:
        if pos is not None:
            gpu_for(channel=channel)
            ch.ensure(pos)
        out = ch.snapshot()
        out["version"] = f"{BOOT}{out['version']}"
    if real and pos is not None:
        # Only while someone watches with English on: each programme looked up costs subtitle downloads.
        real.poke(ch.snapshot)  # find / place this programme's subtitles, and notice when it changes
    if real:
        out["real"] = real.status()
        if ch.caps is not None:
            ch.caps.about = out["real"].get("programme") or ""  # (what the programme is, for Hy-MT3)
    if out["version"] == have:
        del out["cues"]
    return out


def live_job(svt_id: str, hints: dict) -> Job:
    """The SVT Play job for the programme a channel is showing (found, or started now)."""
    with jobs_lock:
        for j in list(jobs.values()):
            if j.svt_id == svt_id:
                if j.status == "error":
                    start(j)
                return j
        job = Job("", svt_id=svt_id, hints=hints)
        job.by_ear = False
        add_job(job)
    start(job)
    return job


def locked(job: Job):
    """Wait (briefly) for the job's own processing, so a choice made in the player isn't undone by it."""
    if not job.lock.acquire(timeout=20):
        raise HTTPException(409, "Still looking for subtitles, try again in a moment.")
    return job.lock


@app.post("/api/jobs/{job_id}/source")
def api_source(job_id: str, body: SourceIn):
    job = get_job(job_id)
    lock = locked(job)
    try:
        if job.info is None:
            raise HTTPException(409, "Still loading")
        job.trial = []  # chosen by hand: nothing else takes over
        if body.source == "whisper":
            use_whisper(job, body.position)
        elif body.source == "translated":
            if not (job.foreign_cues or svt_track_ok(job)):
                raise HTTPException(404, "SVT has no Swedish lines to translate for this.")
            try:
                use_translated(job)
            except TranslateError as e:
                raise HTTPException(502, str(e))
        elif body.source in DOWNLOADED or body.source == "subtitles":
            file_id = body.file_id or (job.candidates[0]["file_id"] if job.candidates else None)
            if not file_id:
                raise HTTPException(404, "No subtitle site had results for this episode.")
            if job.transcriber:
                job.transcriber.stop()
            load_subs(job, file_id)
            job.status, job.message = "ready", ""
        else:
            raise HTTPException(400, "Unknown source")
        job.os_tried = job.hand_picked = True  # only once the choice worked
    except OpenSubsError as e:
        raise HTTPException(502, str(e))
    finally:
        lock.release()
    save_jobs()
    return job.summary()


@app.post("/api/jobs/{job_id}/search")
def api_search(job_id: str, body: SearchIn):
    job = get_job(job_id)
    lock = locked(job)
    try:
        if job.info is None:
            raise HTTPException(409, "Still loading")
        status = job.status
        job.query = body.query.strip()
        find_subs(job, auto_pick=False, fresh=True)  # the message now tells what the search found
        job.status = status if status not in ("searching", "queued", "resolving") else "ready"
    finally:
        lock.release()
    save_jobs()
    return job.summary()


@app.get("/api/jobs/{job_id}/subs.vtt", response_class=PlainTextResponse)
def api_vtt(job_id: str):
    job = get_job(job_id)
    cues = with_foreign(job, job.transcriber.snapshot()["cues"]) if job.source == "whisper" and job.transcriber else job.os_cues
    return PlainTextResponse(subtitles.to_vtt(cues), media_type="text/vtt")


# ---------------------------------------------------------------- catalogue for the web app

def _browse(fn, *args):
    try:
        # A copy with ratings added (TMDB, see catalog.py); SVT's own answer stays as cached.
        return catalog.annotate(copy.deepcopy(fn(*args)))
    except svt.SvtError as e:
        raise HTTPException(502, str(e))


_home = {"at": 0.0, "body": None}
_home_lock = threading.Lock()


HOME_TV = 40  # cards in a row, for the TV


def _home_part(body: bytes, start: int, n: int) -> dict:
    """A few of the start page's rows, without what the TV doesn't draw. An LG TV from 2017 reads 1 KB of an
    answer in about 15 ms (its own reports say so): the whole page, 350 KB, stopped it for five seconds."""
    kept = _home.get("part")
    if not kept or kept[0] is not body:
        d = json.loads(body)
        lean = [{**r, "items": [{k: v for k, v in c.items() if k != "blur" and v is not None} for c in r["items"][:HOME_TV]]}
                for r in d["rows"]]
        kept = _home["part"] = (body, d.get("hero") or [], lean)
    _, hero, lean = kept
    return {"hero": hero if start <= 0 else [], "rows": lean[max(0, start):max(0, start) + n], "more": max(0, len(lean) - max(0, start) - n)}


@app.get("/api/browse/home")
def browse_home(rows: int = 0, start: int = 0):
    """The start page's rows, kept ready: built again in the background once a minute old, so no visit
    waits for SVT (~1.5 s when its copy expires) or for turning 1,200 cards into JSON (~0.2 s).
    rows, start: only that many rows from there on (the TV asks for a few at a time)."""
    if _home["body"] is None:
        with _home_lock:
            if _home["body"] is None:
                _home["body"], _home["at"] = _home_json(), time.time()
    elif time.time() - _home["at"] > 60 and _home_lock.acquire(blocking=False):
        def again():
            try:
                _home["body"], _home["at"] = _home_json(), time.time()
            except Exception as e:  # keep the last one
                log.info("start page not rebuilt: %s", e)
                _home["at"] = time.time()
            finally:
                _home_lock.release()
        threading.Thread(target=again, name="home", daemon=True).start()
    if rows > 0:
        return _home_part(_home["body"], start, rows)
    return Response(_home["body"], media_type="application/json")


def _prebuild_home() -> None:
    try:
        browse_home()
    except Exception as e:
        log.info("start page not built ahead: %s", e)
    try:
        people.listing(genres.titles(), "", "", 0, 1)  # who matters in it: most of a second, once
    except Exception as e:
        log.info("people not ranked ahead: %s", e)
    try:
        _ao_letters()
    except Exception as e:
        log.info("A–Ö not put together ahead: %s", e)
    try:
        iptv_sport.current()  # today's matches: a channel opened after a start waited 0.1-0.9 s for them
        iptv_sport.keep_fresh()
        sport_live.current()  # (and what is on now in every sport: the Sport page opens at once)
        sport_live.keep_fresh()
        iptv._seek_ids("a", time.time(), 1)  # what a channel search looks in: the first one after a start took 0.1 s
    except Exception as e:
        log.info("matches not put together ahead: %s", e)


def _home_json() -> bytes:
    return json.dumps(_home_rows(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _home_rows() -> dict:
    d = _browse(browse.home)
    # Themed rows ("Nordic noir med högst betyg") between SVT's own: after the 2nd, 4th, 6th and 8th.
    for i, r in enumerate(catalog.themes_for_home(8)):
        d["rows"].insert(min(2 + i * 3, len(d["rows"])), r)
    if genres._built["cats"]:  # very specific categories ("Svenska kriminalserier baserade på böcker"), once worked out
        for i, r in enumerate(genres.for_home(3)):
            d["rows"].insert(min(4 + i * 4, len(d["rows"])), r)
    return d


@app.get("/api/genres")
def genres_list():
    """The very specific categories, with three posters each, for the Kategorier page."""
    return {"categories": genres.listing(), "status": genres.status()}


@app.get("/api/genres/{cid}")
def genres_one(cid: str):
    c = genres.get(cid)
    if not c:
        raise HTTPException(404, "No such category (or not enough titles for it now).")
    return c


@app.get("/api/browse/title")
def browse_title(path: str):
    d = _browse(browse.title, path)
    e = catalog.entry(d.get("path"))
    if e:
        d["rating"], d["votes"] = e["rating"], e["votes"]
    kind, _, tid = (catalog.key_of(d.get("path")) or "").partition(":")
    d["iptv"] = iptv_vod.copy_of(kind, tid)  # (played instead when SVT has no stream for it: not out yet, or gone)
    return d


# ---------------------------------------------------------------- eval page

def _whisper_lines(job: Job) -> tuple[list[dict], list[list[float]]]:
    if job.transcriber:
        snap = job.transcriber.snapshot()
        return snap["cues"], snap["covered"]
    f = job.cache / "whisper.json" if job.info else None
    d = (disk.read(f) if f else None) or {}
    return (d["cues"], d["covered"]) if isinstance(d.get("cues"), list) and isinstance(d.get("covered"), list) else ([], [])


@app.get("/api/eval")
def eval_list():
    """Programmes with English lines to look at, newest first."""
    out = []
    for j in sorted(list(jobs.values()), key=lambda j: -j.created):
        if not j.info or progress._hidden(j.svt_id or ""):
            continue
        w, _ = _whisper_lines(j)
        if not w and j.source not in TEXT_SOURCES:
            continue
        s = j.summary()
        out.append({k: s[k] for k in ("id", "title", "episode_name", "season", "episode", "source", "thumbnail", "duration", "sync")}
                   | {"whisper_lines": len(w), "sv_lines": len(j.sv_cues), "created": j.created})
    return out


@app.get("/api/eval/{job_id}")
def eval_job(job_id: str):
    """SVT's Swedish lines, the same machine-translated, Whisper's English and the file's English, side by side."""
    job = get_job(job_id)
    if not job.info:
        raise HTTPException(409, "The programme hasn't been looked up yet.")
    sv = job.sv_cues
    mt: list[dict] = []
    if sv and translators.available():
        try:
            mt = translate_svt(job, "opus")
        except Exception as e:
            log.warning("eval: translating SVT's lines failed: %s", e)
    whisper, covered = _whisper_lines(job)
    file = job.os_cues if job.source in DOWNLOADED else []
    d = evaluate.build(sv, mt, whisper, covered, file, job.info.get("duration") or 0)
    s = job.summary()
    d["job"] = {k: s[k] for k in ("id", "title", "episode_name", "season", "episode", "source", "thumbnail", "duration", "sync", "selected_file")} \
        | {"svt_id": job.info.get("svt_id"), "covered": covered, "translated_by": job.translated_by, "svt_track": svt_track_ok(job), "can_listen": bool(job.info.get("audio_url")) and not job.info.get("drm")}
    return d


class ListenIn(BaseModel):
    start: float
    seconds: float = 30.0


@app.post("/api/eval/{job_id}/listen")
def eval_listen(job_id: str, body: ListenIn):
    """What Whisper hears in a stretch (Swedish, written down) and the English it makes of it."""
    job = get_job(job_id)
    url = (job.info or {}).get("audio_url")
    if not url or job.info.get("drm"):
        raise HTTPException(409, "No audio Whisper can listen to.")
    try:
        return whisper_live.listen(url, body.start, min(max(body.seconds, 5.0), 60.0))
    except Exception as e:
        raise HTTPException(502, f"Whisper couldn't listen: {e}")


@app.get("/api/browse/preview")
def browse_preview(path: str):
    """What to play, muted, when the pointer rests on a card, and a few words about it."""
    d = _preview(path)
    with catalog._lock:
        t = (catalog._items.get(path) or {}).get("tmdb") or {}
    return {**d, **(genres.about(t["kind"], t["id"]) if t else {})}


def _preview(path: str) -> dict:
    """SVT's trailer if it has one, else a short clip, else the programme itself from a little way in
    (past the opening titles)."""
    try:
        d = browse.title(path)
    except svt.SvtError as e:
        raise HTTPException(404, str(e))
    items = [x for g in d["groups"] for x in g["items"]]
    trailer = next((x for x in items if x.get("type") == "Trailer" and x.get("video")), None)
    if trailer:
        return {"video": trailer["video"], "start": 0, "kind": "trailer"}
    # TMDB's trailer, for when SVT's own video can't be played in the page (copy-protected films) or there is none
    e = catalog._items.get(path) or {}
    t = e.get("tmdb") or {}
    yt = trailers.youtube(t.get("kind"), t.get("id")) if t else ""
    play = d.get("play") or {}
    clip = next((x for g in d["groups"] if g.get("type") == "clips" for x in g["items"]
                 if x.get("video") and 20 <= (x.get("seconds") or 0) <= 600), None)
    if not play.get("video") and clip:
        return {"video": clip["video"], "start": 0, "kind": "clip", "youtube": yt}
    if play.get("video"):  # a little way in, past the opening titles; with no length given here, the page decides
        secs = play.get("seconds") or 0  # from SVT's video answer (and skips live broadcasts)
        start = int(min(900, max(60, secs * 0.2))) if secs > 300 else (0 if secs else None)
        return {"video": play["video"], "start": start, "kind": "excerpt", "youtube": yt}
    if yt:
        return {"video": "", "start": 0, "kind": "youtube", "youtube": yt}
    raise HTTPException(404, "Nothing to preview.")


@app.get("/api/browse/recommended")
def browse_recommended(paths: str = ""):
    """Rows for the start page from what was watched last (programme paths, newest first):
    "Rekommenderat för dig" mixed from all of them, and "Eftersom du såg X" for the two latest."""
    wanted = [p for p in dict.fromkeys(x.strip() for x in paths.split(",")) if p.startswith("/")][:5]
    seen, lists, rows = set(wanted), [], []
    for i, p in enumerate(wanted):
        recs = [x for x in catalog.similar(p, 30) if x["path"] not in seen]
        lists.append(recs)
        if i < 2 and len(recs) >= 6 and catalog.title_of(p):
            rows.append({"id": "eftersom-" + p.strip("/"), "title": f"Eftersom du såg {catalog.title_of(p)}",
                         "style": "wide", "items": recs[:24]})
    # Mixed: take turns between the programmes (newest first), so each one shows.
    best, taken = [], set()
    for rank in range(30):
        for recs in lists:
            if rank < len(recs) and recs[rank]["path"] not in taken:
                taken.add(recs[rank]["path"])
                best.append(recs[rank])
    best = best[:24]
    out = []
    if len(best) >= 6 and sum(1 for recs in lists if recs) > 1:  # (mixed from one programme only, it would be that one's own row again)
        out.append({"id": "for-dig", "title": "Rekommenderat för dig", "style": "wide", "items": best})
    return out + rows


@app.get("/api/browse/categories")
def browse_categories():
    return _browse(browse.categories)


@app.get("/api/people")
def people_list(job: str = "", q: str = "", offset: int = 0, limit: int = 60):
    """Actors, directors, producers …: the best known in what there is to watch first."""
    return people.listing(genres.titles(), job, q[:80], max(0, offset), min(max(1, limit), 120))


@app.get("/api/people/of")
def people_of(path: str = "", id: str = ""):
    """The cast and crew of an SVT programme (path) or a film or series of the lists (id)."""
    kind, tid = "", ""
    _not_for_this_device(id)
    if id in iptv_vod.movies:
        kind, tid = "movie", iptv_vod.film_info(id)["tmdb"]
    elif id in iptv_vod.series:
        kind, tid = "tv", iptv_vod.series_info(id)["tmdb"]
    elif path:
        t = (catalog._items.get(path) or {}).get("tmdb") or {}
        kind, tid = t.get("kind", ""), t.get("id", "")
    if not str(tid).isdecimal():
        return []
    genres.ensure(kind, int(tid))
    return people.of(f"{kind}:{int(tid)}")


@app.get("/api/people/{pid}")
def person_page(pid: str):
    p = people.person(pid, genres.titles())
    if not p:
        raise HTTPException(404, "No such person.")
    return p


@app.get("/api/browse/category-pics")
def browse_category_pics():
    return _browse(browse.category_pics)


@app.get("/api/browse/themes")
def browse_themes(lean: int = 0):
    """The themed rows there are now, for the Kategorier page. lean: their names only (the TV asks for each
    row's programmes as it draws the row)."""
    out, used = [], set()
    for r in catalog.themes():
        # Each tile its own picture: the best-rated programme not already on an earlier tile.
        pick = next((x for x in r["items"] if x["path"] not in used), r["items"][0])
        used.add(pick["path"])
        out.append({"id": r["theme"], "title": r["title"], "count": r["count"], "img": pick.get("img"),
                    "items": [] if lean else r["items"]})
    return out


@app.get("/api/browse/theme/{theme_id}")
def browse_theme(theme_id: str, n: int = 0):
    rows = catalog.themes(full=True, only=theme_id)
    if not rows:
        raise HTTPException(404, "No such theme (or not enough programmes for it yet).")
    return {**rows[0], "items": rows[0]["items"][:n]} if n > 0 else rows[0]


@app.get("/api/browse/category/{cat_id}")
def browse_category(cat_id: str):
    return _browse(browse.category, cat_id)


@app.get("/api/browse/search")
def browse_search(q: str = "", fast: int = 0):
    """fast: the programmes whose name matches, from what is known already (at once); else SVT's own search."""
    if fast:
        return _browse(lambda: [{**x, "img": catalog.picture_of(x["path"])} for x in browse.search_names(q)])
    return _browse(browse.search, q)


@app.get("/api/catalog/status")
def catalog_status():
    return catalog.status()


@app.get("/api/browse/programs")
def browse_programs(request: Request):
    """Every programme A–Ö, each with its picture once the catalogue knows it (kept ready: 3 000 of them)."""
    try:
        groups = browse.programs()
    except svt.SvtError as e:
        raise HTTPException(502, str(e))
    # (One version: the list is renewed each hour and the catalogue fills for a while after a start, and neither
    #  is worth making 3 000 cards anew inside someone's request. Made again behind an answer, every five minutes.)
    return quick.answer(request, ("svt-programs",), bool(groups), lambda: [
        {**g, "items": [{**x, "img": catalog.picture_of(x["path"])} for x in g["items"]]} for g in _browse(browse.programs)], fresh=300, keep=6 * 3600)


_AO_ORDER = "ABCDEFGHIJKLMNOPQRSTUVWXYZÅÄÖ#"
_AO_FOLD = str.maketrans({"É": "E", "È": "E", "Ê": "E", "Ü": "U", "Ú": "U", "Æ": "Ä", "Ø": "Ö"})
_AO_SORT = str.maketrans({"å": "{", "ä": "|", "ö": "}", "é": "e", "è": "e", "ü": "u", "æ": "|", "ø": "}"})  # (å ä ö after z)
_ao = {"at": 0.0, "letters": {}}
_ao_lock = threading.Lock()


def _ao_letters() -> dict[str, list]:
    """Everything A–Ö from SVT Play and the chosen IPTV categories, by first letter, as short rows:
    [title, link, 1 for IPTV, 1 for a series]. Kept for five minutes; after that the list there is is given
    once more while a new one is put together behind it (0.1 s for 9 000 titles, which nobody waits for)."""
    if _ao["letters"]:
        if time.time() - _ao["at"] >= 300 and not _ao.get("making"):
            _ao["making"] = True
            threading.Thread(target=_ao_make, daemon=True).start()
        return _ao["letters"]
    return _ao_make()


def _ao_make() -> dict[str, list]:
    try:
        return _ao_build()
    except Exception as e:
        if not _ao["letters"]:
            raise
        log.info("A–Ö not put together anew: %s", e)
        return _ao["letters"]
    finally:
        _ao["making"] = False


def _ao_build() -> dict[str, list]:
    with _ao_lock:
        if time.time() - _ao["at"] < 300 and _ao["letters"]:
            return _ao["letters"]
        by: dict[str, list] = {}

        def add(title: str, href: str, src: int, kind: str) -> None:
            c = (title or "#")[:1].upper().translate(_AO_FOLD)
            by.setdefault(c if c in _AO_ORDER[:-1] else "#", []).append([title, href, src, 1 if re.search("Series|Show", kind or "") else 0])
        for g in browse.programs():
            for x in g["items"]:
                add(x["title"], "#/titel" + x["path"], 0, x.get("type"))
        try:
            for x in lock.as_locked(iptv_vod.api_ao):  # (kept for every device)
                add(x["title"], x["href"], 1, x.get("type"))
        except Exception as e:  # SVT's list alone
            log.info("A–Ö without the IPTV list: %s", e)
        for items in by.values():
            items.sort(key=lambda t: t[0].lower().translate(_AO_SORT))
        _ao.update(at=time.time(), letters={k: by[k] for k in _AO_ORDER if k in by})
        return _ao["letters"]


@app.get("/api/browse/ao")
def browse_ao(letter: str = ""):
    """A–Ö for the TV, a letter at a time (the two whole lists are 1.7 MB, which it can't read): without a
    letter, each letter with how many it has [SVT series, SVT other, IPTV series, IPTV other]."""
    try:
        letters = _ao_letters()
    except svt.SvtError as e:
        raise HTTPException(502, str(e))
    if letter:
        return {"letter": letter, "items": letters.get(letter, [])}
    return [{"letter": k, "n": [sum(1 for t in v if t[2] == s and t[3] == k2) for s in (0, 1) for k2 in (1, 0)]} for k, v in letters.items()]


@app.get("/api/browse/channels")
def browse_channels():
    return _browse(browse.channels)


@app.get("/svtproxy/{path:path}")
def svtproxy(path: str, request: Request):
    """svtplay.se pages for the app's fallback data path (that site sends no CORS headers)."""
    url = "https://www.svtplay.se/" + path + (f"?{request.url.query}" if request.url.query else "")
    try:
        r = net.get(url, headers=svt.UA, timeout=20, follow_redirects=True)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"svtplay.se unreachable: {e}")
    return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "text/html"))


# The TV app (SVT Sven Gustav, from the LG webOS version) is the front end, served at /.
app.mount("/xbox", StaticFiles(directory=config.STATIC_DIR / "xbox"), name="xbox")
app.mount("/tv", StaticFiles(directory=config.STATIC_DIR / "tv", html=True), name="tv")
app.mount("/", StaticFiles(directory=config.STATIC_DIR / "web", html=True), name="web")
