"""IPTV channels: the user's own playlists, the programme guide, and the streams passed through this PC.

Modelled on what iptvnator (github.com/4gray/iptvnator, MIT) offers for live TV, rebuilt for this app:

- Playlists: an M3U/M3U8 link or file, or an Xtream Codes account. From M3U: tvg-id, tvg-name,
  tvg-logo, tvg-language, group-title (or #EXTGRP), url-tvg / x-tvg-url in the header, and the
  user agent / referrer from #EXTVLCOPT or Kodi-style "url|User-Agent=…".
- Programme guide: XMLTV (from the playlist header, the Xtream account, or a link given by hand),
  matched to channels by tvg-id, else by name.
- Streams go through this PC (/iptv/…): most providers don't allow a web page on another address
  to read their streams (CORS), Xtream links carry the account's password, and many streams lack
  EXT-X-PROGRAM-DATE-TIME, the wall clock that lines Whisper's subtitles up with the picture
  (see live_channel.py). So playlists are rewritten: every address points back here, and each
  segment gets a wall-clock time. Streams that aren't HLS (a plain MPEG-TS over HTTP) are
  repackaged as HLS by ffmpeg.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel

from . import config

log = logging.getLogger("iptv")

DIR = config.DATA_DIR / "iptv"
SOURCES_FILE = DIR / "sources.json"
# Many providers turn away players they don't know; a desktop browser is let in everywhere.
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
REFRESH_PLAYLIST = 12 * 3600
REFRESH_GUIDE = 6 * 3600
REFRESH_NAMES = 3600  # event channels are renamed for each match ("(15/12) 20:55 Man City - Bradford")
GUIDE_BACK, GUIDE_AHEAD = 3 * 3600, 36 * 3600  # programmes kept around now
CID_RE = re.compile(r"^iptv-[0-9a-f]{10}$")

_lock = threading.RLock()
sources: list[dict] = []
channels: dict[str, dict] = {}         # channel id -> channel
guide: dict[str, list[list]] = {}      # channel id -> [[start, stop, title, description], ...] by start
_busy: set[str] = set()                # sources being refreshed
after_refresh: list = []               # called with a source after its playlist was read (films and series)
PREFS_FILE = DIR / "prefs.json"
prefs: dict = {}                       # {"groups": [...] or missing (the default), "vod": [...] or missing}


# ---------------------------------------------------------------- the list's one connection
# The account allows one connection at a time, and a new one cuts off the one before (a film being made,
# a channel playing elsewhere). So what a player is using comes first, and reading ahead waits for it.
_using: dict[str, float] = {}          # channel or film id -> when a player last asked for it
_last_use = [0.0]                      # when the connection was last used or wanted (reads ahead too)
claims: list = []                      # called with the id whenever it is: work done only while idle gives way


def claim(what: str) -> None:
    _last_use[0] = time.time()
    for f in list(claims):
        try:
            f(what)
        except Exception:
            log.exception("giving way to %s", what)


def idle_for() -> float:
    """Seconds since anything here used (or was about to use) the list's connection."""
    return time.time() - _last_use[0]


def using(what: str) -> None:
    _using[what] = time.time()
    claim(what)


def released(what: str) -> None:
    _using.pop(what, None)


def busy(but: str = "") -> bool:
    """A player (here or on another screen) used the connection for something else in the last 15 s."""
    now = time.time()
    return any(k != but and now - t < 15 for k, t in list(_using.items()))


_channel_ahead = [0.0]  # when a channel was last read ahead (a pointer rests on it: it is about to play)


def channel_ahead() -> bool:
    return time.time() - _channel_ahead[0] < 10


def _leftover(cid: str, request: Request) -> bool:
    """A read of the English transcriber for a channel nobody watches any more, while something else is
    wanted: it gives the connection up (leaving stops it, but a download may still be under way)."""
    return "x-reader" in request.headers and time.time() - _using.get(cid, 0) > 15 and (busy(but=cid) or channel_ahead())


# ---------------------------------------------------------------- playlists

_ATTR = re.compile(r'([\w-]+)=("([^"]*)"|\'([^\']*)\'|[^\s,]+)')
LANGS = {"swedish": "sv", "svenska": "sv", "english": "en", "engelska": "en", "norwegian": "no", "norsk": "no",
         "danish": "da", "dansk": "da", "finnish": "fi", "suomi": "fi", "german": "de", "deutsch": "de",
         "french": "fr", "spanish": "es", "italian": "it", "dutch": "nl", "polish": "pl", "arabic": "ar",
         "turkish": "tr", "portuguese": "pt", "russian": "ru"}


def _attrs(s: str) -> dict[str, str]:
    return {m.group(1).lower(): (m.group(3) if m.group(3) is not None else m.group(4) if m.group(4) is not None else m.group(2))
            for m in _ATTR.finditer(s)}


def _language(value: str) -> str | None:
    v = (value or "").split(",")[0].split(";")[0].strip().lower()
    return LANGS.get(v) or (v if re.fullmatch(r"[a-z]{2}", v) else None)


def parse_m3u(text: str) -> tuple[list[str], list[dict]]:
    """(programme guide links from the header, channels) from an M3U playlist."""
    guides: list[str] = []
    out: list[dict] = []
    info: dict | None = None
    headers: dict[str, str] = {}
    group = ""
    for raw in text.splitlines():
        line = raw.strip().lstrip("﻿")
        if not line:
            continue
        if line.startswith("#EXTM3U"):
            a = _attrs(line)
            for k in ("url-tvg", "x-tvg-url", "tvg-url"):
                guides += [u.strip() for u in (a.get(k) or "").split(",") if u.strip().startswith("http")]
        elif line.startswith("#EXTINF:"):
            body = line[8:]
            attrs = list(_ATTR.finditer(body))
            tail = body[attrs[-1].end():] if attrs else body
            name = tail.split(",", 1)[1].strip() if "," in tail else body.rsplit(",", 1)[-1].strip()
            a = _attrs(body)
            info = {"name": name or a.get("tvg-name") or "?", "tvg_id": a.get("tvg-id", ""), "tvg_name": a.get("tvg-name", ""),
                    "logo": a.get("tvg-logo", ""), "group": a.get("group-title", ""), "lang": _language(a.get("tvg-language", "")),
                    "chno": a.get("tvg-chno", "")}
            headers, group = {}, ""
        elif line.startswith("#EXTGRP:"):
            group = line[8:].strip()
        elif line.startswith("#EXTVLCOPT:"):
            k, _, v = line[11:].partition("=")
            k = k.strip().lower()
            if k == "http-user-agent":
                headers["User-Agent"] = v.strip()
            elif k == "http-referrer":
                headers["Referer"] = v.strip()
            elif k == "http-origin":
                headers["Origin"] = v.strip()
        elif line.startswith("#KODIPROP:") and "license" in line.lower() and info is not None:
            info["drm"] = True
        elif not line.startswith("#") and info is not None:
            url, _, extra = line.partition("|")  # Kodi style: url|User-Agent=...&Referer=...
            for part in extra.split("&") if extra else []:
                k, _, v = part.partition("=")
                if k.lower() in ("user-agent", "referer", "referrer", "origin"):
                    headers[{"user-agent": "User-Agent", "origin": "Origin"}.get(k.lower(), "Referer")] = v
            if url.startswith(("http://", "https://")):
                out.append(info | {"url": url, "headers": dict(headers), "group": info["group"] or group or "Övrigt"})
            info = None
    return guides, out


def _get(url: str, **kw) -> httpx.Response:
    r = httpx.get(url, headers={"User-Agent": UA}, follow_redirects=True, timeout=kw.pop("timeout", 60), **kw)
    r.raise_for_status()
    return r


def _cid(source_id: str, key: str) -> str:
    return "iptv-" + hashlib.sha1(f"{source_id}|{key}".encode()).hexdigest()[:10]


def _load_m3u(src: dict) -> tuple[list[str], list[dict]]:
    if src.get("kind") == "file":
        text = (DIR / f"{src['id']}.m3u").read_text(encoding="utf-8", errors="replace")
    else:
        text = _get(src["url"], timeout=120).text
    guides, items = parse_m3u(text)
    for i, c in enumerate(items):
        c["id"] = _cid(src["id"], c["url"])
        c["num"] = int(c["chno"]) if str(c.get("chno", "")).isdigit() else i + 1
    return guides, items


def _xtream_base(src: dict) -> str:
    s = src["server"].strip().rstrip("/")
    return s if s.startswith(("http://", "https://")) else "http://" + s


def _load_xtream(src: dict) -> tuple[list[str], list[dict]]:
    base, cred = _xtream_base(src), {"username": src["username"], "password": src["password"]}
    me = _get(f"{base}/player_api.php", params=cred).json()
    if not isinstance(me, dict) or str((me.get("user_info") or {}).get("auth")) != "1":
        raise RuntimeError("The Xtream account was not accepted (wrong server, username or password?).")
    cats = {str(c.get("category_id")): c.get("category_name") or "Övrigt"
            for c in _get(f"{base}/player_api.php", params=cred | {"action": "get_live_categories"}).json() or []}
    items = []
    for i, s in enumerate(_get(f"{base}/player_api.php", params=cred | {"action": "get_live_streams"}, timeout=180).json() or []):
        sid = s.get("stream_id")
        if sid is None:
            continue
        items.append({"id": _cid(src["id"], f"xtream:{sid}"), "name": s.get("name") or "?", "logo": s.get("stream_icon") or "",
                      "group": cats.get(str(s.get("category_id")), "Övrigt"), "tvg_id": s.get("epg_channel_id") or "",
                      "tvg_name": s.get("name") or "", "lang": None, "num": s.get("num") or i + 1,
                      "url": f"{base}/live/{src['username']}/{src['password']}/{sid}.m3u8", "headers": {}})
    return [f"{base}/xmltv.php?username={src['username']}&password={src['password']}"], items


def _save_sources() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = SOURCES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sources, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(SOURCES_FILE)


def _source(sid: str) -> dict:
    for s in sources:
        if s["id"] == sid:
            return s
    raise HTTPException(404, "No such playlist.")


def refresh(src: dict, guide_too: bool = True, names_only: bool = False) -> None:
    """Read the playlist again (and the programme guide). names_only: just the channels, between the full
    reads; a failure then changes nothing."""
    if src["id"] in _busy:
        return
    _busy.add(src["id"])
    try:
        loader = _load_xtream if src["kind"] == "xtream" else _load_m3u
        guides, items = loader(src)
        with _lock:
            for cid in [k for k, c in channels.items() if c["source"] == src["id"]]:
                del channels[cid]
            for c in items:
                c["source"] = src["id"]
                channels[c["id"]] = c
            _changed()
            src.update(count=len(items), error=None, guide_urls=guides, names_at=time.time())
            if not names_only:
                src["refreshed"] = time.time()
            (DIR / f"{src['id']}.channels.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            _save_sources()
        log.info("playlist %s: %d channels", src["name"], len(items))
    except Exception as e:
        log.warning("playlist %s failed: %s", src.get("name"), _scrub(str(e), src))
        if names_only:
            src["names_at"] = time.time()  # the next try in an hour
            _busy.discard(src["id"])
            return
        src["error"] = _scrub(str(e), src)
        src.setdefault("refreshed", 0)
        _save_sources()
        _busy.discard(src["id"])
        return
    _busy.discard(src["id"])
    if names_only:
        return
    for hook in after_refresh:
        try:
            hook(src)
        except Exception as e:
            log.warning("after reading %s: %s", src.get("name"), _scrub(str(e), src))
    if guide_too:
        refresh_guide(src)


def _scrub(text: str, src: dict) -> str:
    """No passwords in messages shown in the app."""
    if src.get("password"):
        text = text.replace(src["password"], "•••")
    return re.sub(r"(password=)[^&\s]+", r"\1•••", text)


# ---------------------------------------------------------------- programme guide

def _xmltv_time(s: str) -> float | None:
    s = (s or "").strip()
    m = re.match(r"(\d{14})\s*([+-]\d{4})?", s)
    if not m:
        return None
    dt = datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    if m.group(2):
        dt = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S%z")
    else:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _norm(name: str) -> str:
    name = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", (name or "").lower())
    name = re.sub(r"\b(hd|fhd|uhd|4k|sd|hevc|h265|backup)\b", " ", name)
    return re.sub(r"[^a-z0-9åäöæøü]+", "", name)


def parse_xmltv(f, wanted: list[dict], now: float | None = None) -> dict[str, list[list]]:
    """Programmes for `wanted` channels from an XMLTV file object, within the kept window."""
    now = now or time.time()
    by_id: dict[str, list[str]] = {}
    by_name: dict[str, list[str]] = {}
    for c in wanted:
        if c.get("tvg_id"):
            by_id.setdefault(c["tvg_id"].lower(), []).append(c["id"])
        for n in {_norm(c.get("tvg_name", "")), _norm(c["name"])} - {""}:
            by_name.setdefault(n, []).append(c["id"])
    xml_to_ours: dict[str, list[str]] = {}
    out: dict[str, list[list]] = {}
    try:
        _read_xmltv(f, by_id, by_name, xml_to_ours, out, now)
    except ET.ParseError as e:  # a broken file: keep what was read before the fault
        if not out:
            raise
        log.warning("guide: stopped reading at a fault (%s); keeping %d channels", e, len(out))
    for v in out.values():
        v.sort(key=lambda p: p[0])
    return out


def _read_xmltv(f, by_id, by_name, xml_to_ours, out, now) -> None:
    for _, el in ET.iterparse(f, events=("end",)):
        if el.tag == "channel":
            xid = (el.get("id") or "").lower()
            ours = list(by_id.get(xid, []))
            if not ours:
                for dn in el.findall("display-name"):
                    ours += by_name.get(_norm(dn.text or ""), [])
            if ours:
                xml_to_ours[xid] = sorted(set(ours))
            el.clear()
        elif el.tag == "programme":
            xid = (el.get("channel") or "").lower()
            ours = xml_to_ours.get(xid) or by_id.get(xid)
            if ours:
                a, b = _xmltv_time(el.get("start")), _xmltv_time(el.get("stop"))
                if a and b and b > now - GUIDE_BACK and a < now + GUIDE_AHEAD:
                    title = (el.findtext("title") or "").strip()
                    desc = (el.findtext("desc") or "").strip()[:400]
                    for cid in ours:
                        out.setdefault(cid, []).append([a, b, title, desc])
            el.clear()


def refresh_guide(src: dict) -> None:
    urls = [src["epg_url"]] if src.get("epg_url") else src.get("guide_urls") or []
    if not urls:
        return
    wanted = [c for c in channels.values() if c["source"] == src["id"]]
    got: dict[str, list[list]] = {}
    for url in urls[:3]:
        path = DIR / f"{src['id']}.guide"
        try:
            with httpx.stream("GET", url, headers={"User-Agent": UA}, follow_redirects=True, timeout=180) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_bytes(1 << 16):
                        f.write(chunk)
            with open(path, "rb") as raw:
                head = raw.read(2)
            opener = gzip.open if head == b"\x1f\x8b" else open
            with opener(path, "rb") as f:
                for cid, progs in parse_xmltv(f, wanted).items():
                    got.setdefault(cid, []).extend(progs)
        except Exception as e:
            log.warning("guide for %s failed: %s", src["name"], _scrub(str(e), src))
            src["guide_error"] = _scrub(str(e), src)
        finally:
            path.unlink(missing_ok=True)
    with _lock:
        for cid in [c["id"] for c in wanted]:
            guide.pop(cid, None)
        guide.update(got)
        src.update(guide_count=len(got), guide_refreshed=time.time())
        if got:
            src.pop("guide_error", None)
        (DIR / f"{src['id']}.guide.json").write_text(json.dumps(got), encoding="utf-8")
        _save_sources()
    log.info("guide for %s: %d of %d channels", src["name"], len(got), len(wanted))


def now_next(cid: str, now: float | None = None) -> tuple[list | None, list | None]:
    now = now or time.time()
    progs = guide.get(cid) or []
    for i, p in enumerate(progs):
        if p[0] <= now < p[1]:
            return p, progs[i + 1] if i + 1 < len(progs) else None
        if p[0] > now:
            return None, p
    return None, None


# ---------------------------------------------------------------- startup and upkeep

def start_background() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    if SOURCES_FILE.exists():
        sources[:] = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    if PREFS_FILE.exists():
        prefs.update(json.loads(PREFS_FILE.read_text(encoding="utf-8")))
    for s in sources:
        f = DIR / f"{s['id']}.channels.json"
        if f.exists():
            for c in json.loads(f.read_text(encoding="utf-8")):
                c["source"] = s["id"]
                channels[c["id"]] = c
            _changed()
        g = DIR / f"{s['id']}.guide.json"
        if g.exists():
            guide.update(json.loads(g.read_text(encoding="utf-8")))
    threading.Thread(target=_upkeep, daemon=True, name="iptv-upkeep").start()


_EVENT_NAME = re.compile(r"^\s*\[[^\]]+\]\s*\(\d{1,2}/\d{1,2}\)")


def _has_events(src: dict) -> bool:
    return any(c["source"] == src["id"] and _EVENT_NAME.match(c["name"]) for c in list(channels.values()))


def _upkeep() -> None:
    while True:
        for s in list(sources):
            try:
                if time.time() - (s.get("refreshed") or 0) > REFRESH_PLAYLIST:
                    refresh(s)
                elif time.time() - (s.get("guide_refreshed") or 0) > REFRESH_GUIDE and (s.get("epg_url") or s.get("guide_urls")):
                    refresh_guide(s)
                elif s["kind"] != "file" and time.time() - max(s.get("names_at") or 0, s.get("refreshed") or 0) > REFRESH_NAMES and _has_events(s):
                    refresh(s, names_only=True)
            except Exception:
                log.exception("iptv upkeep")
        _stop_idle_remux()
        time.sleep(60)


# ---------------------------------------------------------------- streams through this PC

_targets: "OrderedDict[str, tuple[str, dict]]" = OrderedDict()  # token -> (upstream address, headers)
_clock: dict[str, dict[int, float]] = {}  # channel -> media sequence number -> wall-clock start
_targets_lock = threading.Lock()


def _token(url: str, headers: dict, key: str | None = None) -> str:
    """A short name for an address here. With `key`, the name comes from the key and points at the newest
    address given for it: some providers give every segment a new address each time the playlist is read."""
    t = hashlib.sha1((key or url).encode()).hexdigest()[:20]
    with _targets_lock:
        _targets[t] = (url, headers)
        _targets.move_to_end(t)
        while len(_targets) > 20000:
            _targets.popitem(last=False)
    return t


def _target(token: str) -> tuple[str, dict]:
    with _targets_lock:
        got = _targets.get(token)
    if not got:
        raise HTTPException(404, "Expired")
    return got


def channel(cid: str) -> dict:
    c = channels.get(cid)
    if not c:
        raise HTTPException(404, "No such channel.")
    return c


def _headers(c_headers: dict) -> dict:
    return {"User-Agent": UA} | (c_headers or {})


_URI_ATTR = re.compile(r'URI="([^"]+)"')


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def rewrite(cid: str, text: str, base: str, headers: dict, now: float | None = None, playlist: str = "index") -> str:
    """A playlist with every address pointing back here; a media playlist also gets wall-clock times.
    A segment is named by its place in the stream (`playlist` and its sequence number), not by the
    provider's address for it, so the player sees the same name on every reload (hls.js stops when the
    same segment number has another address: "media sequence mismatch")."""
    lines = text.splitlines()
    master = any(l.startswith(("#EXT-X-STREAM-INF", "#EXT-X-MEDIA:")) for l in lines)
    out: list[str] = []

    def local(uri: str, kind: str, key: str | None = None) -> str:
        full = urljoin(base, uri)
        path = urlparse(full).path
        ext = ".m3u8" if kind == "m" else (re.search(r"\.(ts|aac|mp4|m4s|m4a|m4v|vtt|webvtt|key|cmf[av]?)$", path) or [""])[0] or ".ts"
        return f"/iptv/{cid}/{kind}/{_token(full, headers, key)}{ext}"

    if master:
        for l in lines:
            if l.startswith("#") and 'URI="' in l:
                l = _URI_ATTR.sub(lambda m: f'URI="{local(m.group(1), "m")}"', l)
            elif l and not l.startswith("#"):
                l = local(l, "m")
            out.append(l)
        return "\n".join(out) + "\n"

    has_pdt = any(l.startswith("#EXT-X-PROGRAM-DATE-TIME") for l in lines)
    if any(re.search(r"\.(vtt|webvtt)(\?|$)", l) for l in lines if l and not l.startswith("#")):
        has_pdt = True  # subtitles: their segments needn't match the video's, leave them as they are
    seq = 0
    segs: list[tuple[int, float]] = []  # (line index of #EXTINF, duration)
    for i, l in enumerate(lines):
        if l.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            seq = int(l.split(":", 1)[1].strip() or 0)
        elif l.startswith("#EXTINF:"):
            segs.append((i, float(l[8:].split(",")[0] or 0)))
    starts: dict[int, float] = {}
    if not has_pdt and segs:
        now = now or time.time()
        known = _clock.setdefault(cid, {})
        rel, t = [], 0.0
        for k, (_, d) in enumerate(segs):
            rel.append(t)
            t += d
        anchor = next(((k, known[seq + k]) for k in range(len(segs)) if seq + k in known), None)
        if anchor is None:  # first sight (or the numbering jumped): the newest segment ends now
            zero = now - t
        else:
            zero = anchor[1] - rel[anchor[0]]
        for k in range(len(segs)):
            known.setdefault(seq + k, zero + rel[k])
            starts[segs[k][0]] = known[seq + k]
        if len(known) > 3000:
            for s in sorted(known)[:-2000]:
                del known[s]
    k = 0
    for i, l in enumerate(lines):
        if i in starts:
            out.append(f"#EXT-X-PROGRAM-DATE-TIME:{_iso(starts[i])}")
        if l.startswith(("#EXT-X-MAP:", "#EXT-X-KEY:", "#EXT-X-SESSION-KEY:")) and 'URI="' in l:
            l = _URI_ATTR.sub(lambda m: f'URI="{local(m.group(1), "s")}"', l)
        elif l and not l.startswith("#"):
            l = local(l, "s", f"{cid}|{playlist}|{seq + k}")
            k += 1
        out.append(l)
    return "\n".join(out) + "\n"


def _fetch_playlist(url: str, headers: dict) -> tuple[str | None, str]:
    """(playlist text, final address), or (None, address) when the address isn't a playlist."""
    with httpx.Client(headers=_headers(headers), follow_redirects=True, timeout=20) as c:
        with c.stream("GET", url) as r:
            if r.status_code >= 400:
                raise HTTPException(502, f"The channel answered {r.status_code}.")
            chunks = r.iter_bytes(4096)
            first = b""
            for chunk in chunks:
                first += chunk
                if len(first) >= 1024:
                    break
            ctype = r.headers.get("content-type", "").lower()
            if not first.lstrip(b"\xef\xbb\xbf \r\n").startswith(b"#EXTM3U") and "mpegurl" not in ctype:
                return None, str(r.url)  # a video stream itself: stop reading it
            body = first + b"".join(chunks)
            return body.decode("utf-8", "replace"), str(r.url)


def audio_playlist_url(cid: str) -> str:
    """For the live transcriber (live_channel.py): an address on this PC for a media playlist of
    the channel with its audio, carrying wall-clock times."""
    c = channel(cid)
    text, final = _fetch_playlist(c["url"], c["headers"])
    local = f"http://127.0.0.1:{config.PORT}"
    if text is None:
        _remux_start(cid)
        return f"{local}/iptv/{cid}/r/index.m3u8"
    if "#EXT-X-STREAM-INF" not in text:
        return f"{local}/iptv/{cid}/m/{_token(final, c['headers'])}.m3u8"
    best = None  # an audio rendition (the default one first), else the smallest variant
    lines = text.splitlines()
    for l in lines:
        if l.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in l:
            m = _URI_ATTR.search(l)
            if m:
                score = 10 + ("DEFAULT=YES" in l)
                if best is None or score > best[0]:
                    best = (score, urljoin(final, m.group(1)))
    if best is None:
        for i, l in enumerate(lines):
            if l.startswith("#EXT-X-STREAM-INF") and i + 1 < len(lines):
                bw = re.search(r"BANDWIDTH=(\d+)", l)
                score = -int(bw.group(1)) if bw else 0
                if best is None or score > best[0]:
                    best = (score, urljoin(final, lines[i + 1].strip()))
    if best is None:
        raise RuntimeError("The channel's playlist has no streams.")
    return f"{local}/iptv/{cid}/m/{_token(best[1], c['headers'])}.m3u8"


# ffmpeg repackaging, for streams that aren't HLS
_remux: dict[str, dict] = {}
_remux_lock = threading.Lock()


def _remux_start(cid: str) -> Path:
    with _remux_lock:
        r = _remux.get(cid)
        if r and r["proc"].poll() is None:
            r["seen"] = time.time()
            return r["dir"]
        if r:  # ffmpeg stopped (the stream ended or failed): clear up, and don't restart in a loop
            del _remux[cid]
            shutil.rmtree(r["dir"], ignore_errors=True)
            if time.time() - r["started"] < 15:
                err = (r["proc"].stderr.read() or b"").decode("utf-8", "replace").strip()[-300:]
                raise HTTPException(502, f"The channel stopped. {err}".strip())
        c = channel(cid)
        d = Path(tempfile.mkdtemp(prefix=f"svt-{cid}-"))
        h = "".join(f"{k}: {v}\r\n" for k, v in c["headers"].items() if k != "User-Agent")
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-user_agent", c["headers"].get("User-Agent", UA)]
        if h:
            cmd += ["-headers", h]
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5", "-i", c["url"],
                "-map", "0:v:0?", "-map", "0:a:0?", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2",
                "-f", "hls", "-hls_time", "4", "-hls_list_size", "30",
                "-hls_flags", "delete_segments+program_date_time+omit_endlist+independent_segments",
                "-hls_segment_filename", str(d / "s%06d.ts"), str(d / "index.m3u8")]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _remux[cid] = {"proc": proc, "dir": d, "seen": time.time(), "started": time.time()}
        log.info("%s: repackaging %s with ffmpeg", cid, c["name"])
        return d


def _stop_idle_remux(idle: float = 90) -> None:
    with _remux_lock:
        for cid, r in list(_remux.items()):
            if time.time() - r["seen"] > idle or r["proc"].poll() is not None:
                if r["proc"].poll() is None:
                    r["proc"].terminate()
                shutil.rmtree(r["dir"], ignore_errors=True)
                del _remux[cid]


def stop_all() -> None:
    _stop_idle_remux(idle=-1)


# ---------------------------------------------------------------- the user's selection

COUNTRY_SV = {"Sweden": "Sverige", "Norway": "Norge", "Denmark": "Danmark", "Finland": "Finland", "Iceland": "Island",
              "United Kingdom": "Storbritannien", "Ireland": "Irland", "USA": "USA", "Germany": "Tyskland",
              "France": "Frankrike", "Spain": "Spanien", "Italy": "Italien", "Netherland": "Nederländerna",
              "Belgium": "Belgien", "Poland": "Polen", "Austria": "Österrike", "Switzerland": "Schweiz",
              "Portugal": "Portugal", "Canada": "Kanada", "Australia": "Australien", "Baltic": "Baltikum"}
UK_SPORT = re.compile(r"(?i)sport|league|championship|red button")
_PREFIX = re.compile(r"^\s*(?:\|[A-Z]{2,3}\|\s*|[A-Z]{2,3}\s*[:|]\s*)")


def country_of(group: str) -> str:
    """"Sweden - Sport" -> "Sweden"; a group without a country part is its own country."""
    return group.split(" - ", 1)[0].strip() if " - " in group else group.strip()


def clean_name(name: str) -> str:
    """"SE: SVT1 HD" -> "SVT1 HD": the country is in the group already."""
    return _PREFIX.sub("", name or "").strip() or (name or "?")


# ---------------------------------------------------------------- copies of one channel

# Big lists carry each channel several times ("SVT 1 FHD", "SVT 1 HD", "SVT 1", "TV4 Fotboll FHD (T2)"):
# other qualities, and spares for when one stream fails or stutters. Kanaler lists each channel once
# (its best copy) and the player switches to another copy by hand or when the stream fails.
_TAG_RE = re.compile(r"(?i)\[[^\]]*\]|\((?:T\d|B|backup|alt|skygo|\d)\)|\b(?:UHD|4K|FHD|HD|SD|HEVC|H\.?26[45]|HDR|P50|P60|50\s?FPS|RAW|SkyGo)\b|\s(?:B|ᴴᴰ|ᶠᴴᴰ)$")
_COUNTRY_END = re.compile(r"(?i)\s+(?:Sweden|Sverige|Norway|Norge|UK)$")
_fam: dict = {"gen": 0, "built": -1, "of": {}, "members": {}}


def _changed() -> None:
    _fam["gen"] += 1


def _strip(name: str) -> tuple[str, list[str]]:
    """"SE: TV4 Fotboll FHD (T2)" -> ("TV4 Fotboll", ["FHD", "(T2)"]): the channel's name, and what marks this copy."""
    n, tags = clean_name(name), []
    while True:
        m = _TAG_RE.search(n)
        if not m:
            break
        tags.append(m.group(0).strip())
        n = (n[:m.start()] + " " + n[m.end():]).strip()
    n = _COUNTRY_END.sub("", re.sub(r"\s+", " ", n)).strip(" -|")
    return (n or clean_name(name)), tags


def copy_tags(name: str) -> tuple[str, list[str]]:
    """The key that copies of one channel share ("tv4 fotboll"), and the marks of this copy."""
    n, tags = _strip(name)
    n = re.sub(r"\bevents\b", "event", re.sub(r"\bpl\b", "premier league", n.lower()))  # "Main Events", "Sky Sport PL"
    return n, tags


def _rank(c: dict, tags: list[str]) -> tuple:
    """Which copy to show and try first: full HD, then HD, then unmarked; spares after; 4K last (heavy)."""
    t = " ".join(tags).upper()
    q = 50 if re.search(r"UHD|4K", t) else 0 if "FHD" in t else 10 if re.search(r"\bHD\b|ᴴᴰ", t) else 30 if "SD" in t else 20
    spare = 40 if "LIVE DURING" in t else 5 if re.search(r"\(T\d\)|\(B\)|\bB$|SKYGO|BACKUP", t) else 0
    return (bool(c.get("drm")), q + spare + (1 if re.search(r"P50|P60|50\s?FPS", t) else 0), c.get("num") or 0)


def _copy_label(tags: list[str]) -> str:
    """["FHD", "[Live During Events Only]"] -> "FHD · evenemang"."""
    out = []
    for t in tags:
        u = t.strip("[]() ").upper()
        out.append("evenemang" if u.startswith("LIVE DURING") else "flera ljud" if u.startswith("MULTI")
                   else "reserv" if u in ("B", "BACKUP", "ALT") else f"reserv {u[1:]}" if re.fullmatch(r"T\d", u)
                   else "SkyGo" if u == "SKYGO" else "50 fps" if u in ("P50", "50FPS", "50 FPS") else t.strip("[]() "))
    return " · ".join(dict.fromkeys(out)) or "Standard"


def families() -> tuple[dict, dict]:
    """({channel id: id of its family's first copy}, {first copy's id: [(id, label), …] in order})."""
    if _fam["built"] == _fam["gen"]:
        return _fam["of"], _fam["members"]
    with _lock:
        gen = _fam["gen"]
        groups: dict[tuple, list] = {}
        for c in channels.values():
            base, tags = copy_tags(c["name"])
            groups.setdefault((c["source"], c.get("group") or "", base or c["id"]), []).append((_rank(c, tags), c["id"], tags))
        of, members = {}, {}
        for fam in groups.values():
            fam.sort()
            first = fam[0][1]
            members[first] = [(cid, _copy_label(tags)) for _, cid, tags in fam]
            for _, cid, _ in fam:
                of[cid] = first
        _fam.update(of=of, members=members, built=gen)
    return of, members


def family_of(cid: str) -> str:
    return families()[0].get(cid, cid)


def default_groups() -> list[str]:
    """Swedish and Norwegian channels, and British sport."""
    groups = {c.get("group") or "Övrigt" for c in channels.values()}
    return sorted(g for g in groups if country_of(g) in ("Sweden", "Norway", "Sverige", "Norge")
                  or (country_of(g) == "United Kingdom" and UK_SPORT.search(g)))


def chosen_groups() -> set[str]:
    g = prefs.get("groups")
    return set(default_groups() if g is None else g)


def save_prefs() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = PREFS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(PREFS_FILE)


# ---------------------------------------------------------------- API

router = APIRouter()


def _public(src: dict) -> dict:
    out = {k: src.get(k) for k in ("id", "name", "kind", "count", "refreshed", "error", "guide_count", "guide_refreshed", "guide_error")}
    if src["kind"] == "xtream":
        out["where"] = f"{urlparse(_xtream_base(src)).hostname} ({src['username']})"
    elif src["kind"] == "url":
        out["where"] = urlparse(src["url"]).hostname
    else:
        out["where"] = "fil"
    out["busy"] = src["id"] in _busy
    out["has_guide"] = bool(src.get("epg_url") or src.get("guide_urls"))
    return out


class SourceIn(BaseModel):
    name: str = ""
    kind: str                 # "url", "file" or "xtream"
    url: str = ""
    content: str = ""         # the playlist itself, for "file"
    server: str = ""
    username: str = ""
    password: str = ""
    epg_url: str = ""


@router.get("/api/iptv/sources")
def api_sources():
    return [_public(s) for s in sources]


@router.post("/api/iptv/sources")
def api_add_source(body: SourceIn):
    src = {"id": uuid.uuid4().hex[:8], "kind": body.kind, "added": time.time(), "epg_url": body.epg_url.strip()}
    if body.kind == "url":
        if not body.url.strip().startswith(("http://", "https://")):
            raise HTTPException(400, "Ange en länk som börjar med http:// eller https://.")
        src["url"] = body.url.strip()
        name = urlparse(src["url"]).hostname or "Spellista"
    elif body.kind == "file":
        if "#EXTINF" not in body.content:
            raise HTTPException(400, "Filen ser inte ut som en M3U-spellista.")
        DIR.mkdir(parents=True, exist_ok=True)
        (DIR / f"{src['id']}.m3u").write_text(body.content, encoding="utf-8")
        name = "Spellista"
    elif body.kind == "xtream":
        if not (body.server.strip() and body.username.strip() and body.password):
            raise HTTPException(400, "Ange server, användarnamn och lösenord.")
        src.update(server=body.server.strip(), username=body.username.strip(), password=body.password)
        name = urlparse(_xtream_base(src)).hostname or "Xtream"
    else:
        raise HTTPException(400, "Unknown kind")
    src["name"] = body.name.strip() or name
    sources.append(src)
    _save_sources()
    refresh(src, guide_too=False)
    if src.get("error"):
        sources.remove(src)
        _save_sources()
        (DIR / f"{src['id']}.m3u").unlink(missing_ok=True)
        raise HTTPException(400, f"Spellistan gick inte att läsa: {src['error']}")
    threading.Thread(target=refresh_guide, args=(src,), daemon=True).start()
    return _public(src)


@router.delete("/api/iptv/sources/{sid}")
def api_delete_source(sid: str):
    src = _source(sid)
    with _lock:
        sources.remove(src)
        for cid in [k for k, c in channels.items() if c["source"] == sid]:
            channels.pop(cid, None)
            guide.pop(cid, None)
        _changed()
        _save_sources()
    for suffix in (".m3u", ".channels.json", ".guide.json"):
        (DIR / f"{sid}{suffix}").unlink(missing_ok=True)
    return {"ok": True}


@router.post("/api/iptv/sources/{sid}/refresh")
def api_refresh_source(sid: str):
    src = _source(sid)
    threading.Thread(target=refresh, args=(src,), daemon=True).start()
    return {"ok": True}


def _guide_id(cid: str) -> str:
    """A channel's own guide, else that of another copy of it."""
    if cid in guide:
        return cid
    of, members = families()
    return next((m for m, _ in members.get(of.get(cid, cid), []) if m in guide), cid)


def _brief(c: dict, now: float) -> dict:
    gid = _guide_id(c["id"])
    cur, nxt = now_next(gid, now)
    copies = families()[1].get(c["id"]) or []
    out = {"id": c["id"], "name": _strip(c["name"])[0], "logo": c.get("logo") or "",
           "group": c.get("group") or "Övrigt", "num": c.get("num"), "source": c["source"], "has_guide": gid in guide}
    if len(copies) > 1:
        out["copies"] = len(copies)
    if c.get("drm"):
        out["drm"] = True
    if cur:
        out["now"] = {"title": cur[2], "s": cur[0], "e": cur[1]}
    if nxt:
        out["next"] = {"title": nxt[2], "s": nxt[0], "e": nxt[1]}
    return out


@router.get("/api/iptv/channels")
def api_channels(source: str = "", pick: int = 0, also: str = "", q: str = "", limit: int = 0):
    """Channels, in playlist order. pick=1: only the chosen groups (plus the ids in `also`, e.g.
    favourites from other groups). q: a search in every channel's name, group and programme."""
    now = time.time()
    order = {s["id"]: i for i, s in enumerate(sources)}
    of, _ = families()
    cs = [c for c in channels.values() if (not source or c["source"] == source) and of.get(c["id"], c["id"]) == c["id"]]
    if pick:
        want, extra = chosen_groups(), {of.get(x, x) for x in also.split(",")} if also else set()
        cs = [c for c in cs if (c.get("group") or "Övrigt") in want or c["id"] in extra]
    if q:
        words = q.lower().split()

        def hay(c):
            cur, _ = now_next(c["id"], now)
            return f"{clean_name(c['name'])} {c.get('group') or ''} {cur[2] if cur else ''}".lower()
        cs = [c for c in cs if all(w in hay(c) for w in words)]
    cs.sort(key=lambda c: (order.get(c["source"], 99), c.get("num") or 0))
    if limit:
        cs = cs[:limit]
    moved = {x: of[x] for x in also.split(",") if x in of and of[x] != x} if also else {}
    return {"sources": [_public(s) for s in sources], "channels": [_brief(c, now) for c in cs], "total": len(channels),
            "custom": prefs.get("groups") is not None, "moved": moved}


@router.get("/api/iptv/prefs")
def api_prefs():
    """What can be chosen (countries and their groups, film and series categories) and what is chosen."""
    count: dict[str, int] = {}
    for c in channels.values():
        g = c.get("group") or "Övrigt"
        count[g] = count.get(g, 0) + 1
    by: dict[str, list] = {}
    for g, n in count.items():
        by.setdefault(country_of(g), []).append({"name": g, "count": n})
    first = ["Sweden", "Norway", "United Kingdom", "Denmark", "Finland"]
    countries = sorted(by.items(), key=lambda kv: (first.index(kv[0]) if kv[0] in first else 99, -sum(x["count"] for x in kv[1])))
    from . import iptv_vod  # noqa: films and series register themselves there
    return {"groups": sorted(chosen_groups()), "custom": prefs.get("groups") is not None,
            "countries": [{"name": k, "label": COUNTRY_SV.get(k, k), "count": sum(x["count"] for x in v),
                           "groups": sorted(v, key=lambda x: x["name"])} for k, v in countries],
            "vod": iptv_vod.chosen_cats(), "vod_cats": iptv_vod.all_cats()}


class PrefsIn(BaseModel):
    groups: list[str] | None = None
    vod: list[str] | None = None
    reset_groups: bool = False
    reset_vod: bool = False


@router.put("/api/iptv/prefs")
def api_set_prefs(body: PrefsIn):
    if body.groups is not None:
        prefs["groups"] = sorted(set(body.groups))
    if body.vod is not None:
        prefs["vod"] = list(dict.fromkeys(body.vod))
    if body.reset_groups:
        prefs.pop("groups", None)
    if body.reset_vod:
        prefs.pop("vod", None)
    save_prefs()
    return api_prefs()


@router.get("/api/iptv/channel/{cid}")
def api_channel(cid: str):
    c = channel(cid)
    out = _brief(c, time.time())
    out["stream"] = f"/iptv/{cid}/index.m3u8"
    out["guide"] = [{"s": p[0], "e": p[1], "title": p[2], "desc": p[3]} for p in guide.get(_guide_id(cid)) or []
                    if p[1] > time.time() - 2 * 3600][:40]
    of, members = families()
    out["family"] = of.get(cid, cid)
    out["copies"] = [{"id": m, "label": label, "drm": bool(channels.get(m, {}).get("drm"))} for m, label in members.get(out["family"], [])]
    from . import iptv_sport  # noqa: it builds on this module
    match = iptv_sport.match_on(cid)
    if match:  # the same match on other services: one to change to when this stream fails
        have = {x["id"] for x in out["copies"]}
        names = dict(match["copies"])
        out["copies"] = [x | {"label": names.get(x["id"], x["label"])} for x in out["copies"]]
        out["copies"] += [{"id": m, "label": label, "drm": False} for m, label in match["copies"] if m not in have and m in channels]
        out["match"] = {"title": match["title"], "where": names.get(cid) or match["label"]}
    return out


def _playlist_response(text: str) -> PlainTextResponse:
    return PlainTextResponse(text, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- read ahead
# When the pointer rests on a channel, its playlist and the pieces the player starts with are fetched then,
# so pressing it shows the picture at once instead of after ~3 s of asking the provider.
_ahead_pl: dict[str, tuple[float, str, str]] = {}   # cid -> (when, playlist text, its final address)
_ahead_seg: dict[str, tuple[float, Future]] = {}    # provider address of a piece -> (when, its bytes)
_ahead_lock = threading.Lock()
_ahead_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="iptv-ahead")
AHEAD_TEXT = 4.0     # a live playlist this fresh is served as it is
AHEAD_ADDR = 25.0    # within this, the provider's final address is asked directly (it lasts ~30-90 s)
AHEAD_SEG = 45.0


def _fetch_bytes(url: str, headers: dict) -> bytes:
    with httpx.Client(headers=_headers(headers), follow_redirects=True, timeout=20) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.content


def warm_channel(cid: str) -> None:
    c = channel(cid)
    if c.get("drm") or busy(but=cid):
        return  # (reading ahead would cut off what is playing)
    _channel_ahead[0] = time.time()  # (a film read ahead gives way to it)
    claim(cid)
    with _ahead_lock:
        hit = _ahead_pl.get(cid)
    if hit and time.time() - hit[0] < AHEAD_TEXT:
        return
    text, final = _fetch_playlist(c["url"], c["headers"])
    if text is None:
        return  # not HLS: it would need ffmpeg and a connection of its own, so it starts when asked
    now = time.time()
    with _ahead_lock:
        _ahead_pl[cid] = (now, text, final)
    _segs_ahead(text, final, c["headers"], now)


_first_ask: dict[str, float] = {}  # playlist (channel or variant) -> when the player last read it


def _starting(key: str) -> bool:
    """The player reads this playlist for the first time in a while (not one of its reloads every few s)."""
    now = time.time()
    with _ahead_lock:
        last = _first_ask.get(key, 0.0)
        _first_ask[key] = now
    return now - last > 30


def _segs_ahead(text: str, final: str, headers: dict, now: float) -> None:
    """Begin fetching the pieces hls.js starts a live playlist with (one after the other)."""
    if "#EXT-X-STREAM-INF" in text:
        return  # which variant the player takes isn't known yet
    with _ahead_lock:
        for u, (t, _) in list(_ahead_seg.items()):
            if now - t > AHEAD_SEG:
                del _ahead_seg[u]
    # The pieces hls.js starts with: liveSyncDurationCount (5) target durations from the end.
    lines = text.splitlines()
    target, segs, dur = 10.0, [], 0.0
    for i, l in enumerate(lines):
        if l.startswith("#EXT-X-TARGETDURATION:"):
            target = float(l.split(":", 1)[1] or 10)
        elif l.startswith("#EXTINF:"):
            dur = float(l[8:].split(",")[0] or 0)
        elif l and not l.startswith("#"):
            segs.append((dur, urljoin(final, l.strip())))
    total = sum(d for d, _ in segs)
    at, k = max(0.0, total - 5 * target), 0
    while k < len(segs) - 1 and at >= segs[k][0]:
        at -= segs[k][0]
        k += 1
    prev: Future | None = None
    for _, u in segs[max(0, k):k + 2]:  # one after the other: the first one is needed first
        with _ahead_lock:
            if u in _ahead_seg:
                continue

            def get(u=u, before=prev):
                if before is not None:
                    before.exception()  # (waits for it; its failure is its own)
                return _fetch_bytes(u, headers)
            prev = _ahead_pool.submit(get)
            _ahead_seg[u] = (now, prev)


@router.post("/api/iptv/warm-channel/{cid}")
def api_warm_channel(cid: str):
    """The pointer rests on a channel: fetch its start now."""
    channel(cid)

    def go():
        try:
            warm_channel(cid)
        except Exception as e:
            log.info("%s: couldn't read ahead: %s", cid, str(e)[:120])
    _ahead_pool.submit(go)
    return {"ok": True}


def _playlist_now(cid: str, c: dict) -> tuple[str | None, str]:
    with _ahead_lock:
        hit = _ahead_pl.get(cid)
    if hit:
        age = time.time() - hit[0]
        if age < AHEAD_TEXT:
            return hit[1], hit[2]
        if age < AHEAD_ADDR:
            try:
                text, final = _fetch_playlist(hit[2], c["headers"])
                if text:
                    return text, final
            except Exception:
                pass  # expired: ask from the start
    return _fetch_playlist(c["url"], c["headers"])


@router.get("/iptv/{cid}/index.m3u8")
def iptv_index(cid: str):
    c = channel(cid)
    using(cid)
    text, final = _playlist_now(cid, c)
    if text is None:  # not HLS: repackage it
        return Response(status_code=307, headers={"Location": f"/iptv/{cid}/r/index.m3u8"})
    if _starting(cid):
        _segs_ahead(text, final, c["headers"], time.time())  # its first pieces start coming while hls.js reads this
    return _playlist_response(rewrite(cid, text, final, c["headers"]))


@router.get("/iptv/{cid}/m/{token}.m3u8")
def iptv_media(cid: str, token: str, request: Request):
    channel(cid)
    if "x-reader" not in request.headers:  # (not the English transcriber: it stops when nobody watches)
        using(cid)
    elif _leftover(cid, request):
        raise HTTPException(503, "Something else is playing.")
    url, headers = _target(token)
    text, final = _fetch_playlist(url, headers)
    if text is None:
        raise HTTPException(502, "Not a playlist")
    if _starting(token):
        _segs_ahead(text, final, headers, time.time())
    return _playlist_response(rewrite(cid, text, final, headers, playlist=token))


_shared: dict[str, dict] = {}  # provider address of a piece -> {"t", "done": Event, "data"}: one download for all


@router.get("/iptv/{cid}/s/{name}")
def iptv_segment(cid: str, name: str, request: Request):
    url, headers = _target(name.split(".")[0])
    if "x-reader" not in request.headers:
        using(cid)
    elif _leftover(cid, request):
        raise HTTPException(503, "Something else is playing.")
    ranged = "range" in request.headers
    ctype = "video/mp2t" if url.split("?")[0].endswith(".ts") else "application/octet-stream"
    with _ahead_lock:
        hit = _ahead_seg.pop(url, None)
    if hit and not ranged and time.time() - hit[0] < AHEAD_SEG:
        try:  # fetched ahead (or still arriving): serve it from memory
            data = hit[1].result(timeout=20)
            with _ahead_lock:
                _shared[url] = {"t": time.time(), "done": threading.Event(), "data": data}
                _shared[url]["done"].set()
            return Response(data, media_type=ctype, headers={"Cache-Control": "no-store"})
        except Exception:
            pass  # ask the provider as usual
    mine = None
    if not ranged:
        # The player and the English transcriber both read each piece: with one connection allowed, two
        # downloads at once would cut each other off. The first downloads it; the other waits for it.
        with _ahead_lock:
            now = time.time()
            for u, e in list(_shared.items()):
                if now - e["t"] > 90:
                    del _shared[u]
            e = _shared.get(url)
            if e is None:
                mine = _shared[url] = {"t": now, "done": threading.Event(), "data": None}
        if mine is None:
            if e["done"].wait(25) and e["data"]:
                return Response(e["data"], media_type=ctype, headers={"Cache-Control": "no-store"})
    client = httpx.Client(headers=_headers(headers), follow_redirects=True, timeout=30)
    try:
        r = client.send(client.build_request("GET", url, headers={"Range": request.headers["range"]} if ranged else None), stream=True)
    except httpx.HTTPError as e:
        client.close()
        if mine:
            mine["done"].set()
        raise HTTPException(502, str(e)[:200])
    if mine and r.status_code != 200:
        mine["done"].set()
        mine = None

    def body():
        got, whole = [], True
        try:
            for chunk in r.iter_bytes(1 << 16):
                if _leftover(cid, request):
                    whole = False
                    break
                if mine:
                    got.append(chunk)
                yield chunk
            if mine and whole:
                mine["data"] = b"".join(got)
        except httpx.HTTPError:
            pass  # cut off by the list (another connection began): the player asks again
        finally:
            r.close()
            client.close()
            if mine:
                mine["done"].set()

    # httpx unpacks gzip'd bodies, so the upstream length only holds for bodies sent as they are.
    passed = ("content-type", "content-range", "accept-ranges") + (() if r.headers.get("content-encoding") else ("content-length",))
    keep = {k: v for k, v in r.headers.items() if k.lower() in passed}
    return StreamingResponse(body(), status_code=r.status_code, headers=keep | {"Cache-Control": "no-store"})


@router.get("/iptv/{cid}/r/{name}")
def iptv_remuxed(cid: str, name: str):
    if not re.fullmatch(r"index\.m3u8|s\d{6}\.ts", name):
        raise HTTPException(404)
    using(cid)
    r = _remux.get(cid)
    # Segments are served from the running copy; only the playlist starts ffmpeg (again).
    d = r["dir"] if r and name != "index.m3u8" else _remux_start(cid)
    f = d / name
    for _ in range(100 if name == "index.m3u8" else 20):  # ffmpeg needs a few seconds for its first segments
        if f.exists() and (name != "index.m3u8" or "#EXTINF" in f.read_text(errors="replace")):
            break
        r = _remux.get(cid)
        if r and r["proc"].poll() is not None and not f.exists():
            raise HTTPException(502, "The channel stopped.")
        time.sleep(0.2)
    else:
        raise HTTPException(504, "The channel didn't start.")
    if name == "index.m3u8":
        return _playlist_response(f.read_text(errors="replace"))
    return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "no-store"})
