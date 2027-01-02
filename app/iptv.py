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

import contextvars
import functools
import gzip
import zlib
import hashlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
import time
import uuid
import xml.etree.ElementTree as ET
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from . import net
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel

from . import config, disk, iptv_repeats, kept, lock, loose, quick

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


_users: dict[str, str] = {}             # channel or film id -> the address of the device that asked for it
_watchers: dict[str, dict[str, float]] = {}  # channel or film id -> {a device watching it: when it last asked}
# Whose turn a list's one connection is: what was started on it last, and by which device. While that is being
# watched, another screen's player that still asks for something else from the list is told so (409) instead of
# being let in: before, each of the two took the connection back with every piece it asked for, and neither played.
_held: dict[str, tuple[str, str]] = {}  # list id -> (the channel or film, the device that started it)
_turn_lock = threading.Lock()
taken_hooks: list = []                  # called with the id when a device takes a list over: what else reads it stops


def lost(what: str) -> str:
    """What another screen is playing from this one's list, when that screen has the list's turn ("" otherwise)."""
    held = _held.get(list_of(what))
    if not held or held[0] == what:
        return ""
    if held[1] == lock.who.get() and not watched_by_others(held[0]):
        return ""  # the same device changing channel: its own turn (unless another screen is watching that with it)
    return held[0] if time.time() - _using.get(held[0], 0) < 15 else ""


def take(what: str) -> None:
    """The device asking chose to play this, whatever else its list is playing (it was asked "Spela här?")."""
    sid = list_of(what)
    if not sid:
        return
    now, me = time.time(), lock.who.get()
    with _turn_lock:
        _held[sid] = (what, me)
        _using[what], _users[what] = now, me  # (its turn from now, before its first piece is asked for)
        _watchers.setdefault(what, {})[me] = now
    for f in list(taken_hooks):
        try:
            f(what)
        except Exception:
            log.exception("taking the list over for %s", what)


def using(what: str) -> None:
    """A player asks for a piece of this. Answered 409 when another screen has its list's turn."""
    now, me, sid = time.time(), lock.who.get(), list_of(what)
    with _turn_lock:  # (asked and noted in one go: a piece asked for just as another screen takes the list doesn't take it back)
        other = lost(what)
        if not other:
            held = _held.get(sid)
            _using[what] = now
            _users[what] = me
            _watchers.setdefault(what, {})[me] = now
            if len(_watchers) > 300:  # (what nobody has asked for in a minute)
                for k in [k for k, w in list(_watchers.items()) if all(now - t > 60 for t in w.values())]:
                    _watchers.pop(k, None)
            if sid and (not held or held[0] != what or not watched_by_others(what)):
                _held[sid] = (what, me)  # the list was free, or this device moved on to this: its turn
    if other:
        raise HTTPException(409, f"Listan används på en annan skärm ({name_of(other)}).")
    claim(what)


def watched_by_others(what: str) -> bool:
    """Whether a device other than the one asking is watching it too (two screens on one film or channel share
    its connection)."""
    now, me = time.time(), lock.who.get()
    return any(d != me and now - t < 15 for d, t in list(_watchers.get(what, {}).items()))


def released(what: str) -> None:
    """The device asking left it. It stays in use while another screen is watching the same thing."""
    _watchers.get(what, {}).pop(lock.who.get(), None)
    if watched_by_others(what):
        return
    _watchers.pop(what, None)
    _using.pop(what, None)
    _users.pop(what, None)
    sid = list_of(what)
    if _held.get(sid, ("",))[0] == what:
        _held.pop(sid, None)


def busy(but: str = "") -> bool:
    """A player (here or on another screen) used the connection for something else in the last 15 s."""
    now = time.time()
    return any(k != but and now - t < 15 for k, t in list(_using.items()))


def list_of(what: str) -> str:
    """The list a channel, film or episode comes from."""
    c = channels.get(what)
    if c:
        return c["source"]
    m = re.match(r"(?:vod|ser)-([0-9a-f]{8})-", what or "")
    return m.group(1) if m else ""


def used_by(sid: str, but=()) -> str:
    """What another screen played from this list in the last 15 s (a film's or a channel's id), "" when nothing:
    the list has one connection, and opening one more thing from it would cut that off. What the device asking
    played itself doesn't count: it is leaving that (zapping) and the word of it may be a moment behind."""
    now, me = time.time(), lock.who.get()
    for k, t in list(_using.items()):
        if now - t < 15 and k not in but and list_of(k) == sid:
            w = _watchers.get(k)  # (every screen on it, not only the one that asked last: two may share a channel)
            if any(d != me and now - at < 15 for d, at in list(w.items())) if w else not (me and _users.get(k) == me):
                return k
    return ""


def in_use(sid: str, but=()) -> bool:
    return bool(used_by(sid, but))


def name_of(what: str) -> str:
    """What to call a channel, film or episode that is playing somewhere."""
    c = channels.get(what)
    if c:
        return _strip(c["name"])[0]
    from . import iptv_vod  # noqa: films and series register themselves there
    return iptv_vod.name_of(what)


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


_PLAIN_URL = re.compile(r"https?://[\w.-]+(?::\d{1,5})?(?:[/?#][!-~]*)?", re.A)


def _good_url(url: str) -> bool:
    """An address that can be asked for (one that can't would fail in the middle of something else)."""
    if _PLAIN_URL.fullmatch(url):
        return True
    if not url.startswith(("http://", "https://")):
        return False
    try:
        return bool(httpx.URL(url).host)
    except (httpx.InvalidURL, ValueError, TypeError):
        return False


def parse_m3u(text: str) -> tuple[list[str], list[dict]]:
    """(programme guide links from the header, channels) from an M3U playlist."""
    guides: list[str] = []
    out: list[dict] = []
    info: dict | None = None
    headers: dict[str, str] = {}
    group = ""
    for raw in loose.text(text).splitlines():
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
            if _good_url(url):
                out.append(info | {"url": url, "headers": dict(headers), "group": info["group"] or group or "Övrigt"})
            info = None
    return guides, out


def _get(url: str, **kw) -> httpx.Response:
    r = net.get(url, headers={"User-Agent": UA}, follow_redirects=True, timeout=kw.pop("timeout", 60), **kw)
    r.raise_for_status()
    return r


def _json(url: str, shape, **kw):
    """A list's answer (see loose.py); httpx.DecodingError when it isn't one: an error page, half an answer."""
    r = _get(url, **kw)
    try:
        return loose.read(r.content, shape)
    except ValueError as e:
        raise httpx.DecodingError(f"The list's answer couldn't be read ({str(e)[:60]}).") from None


def _names(cats) -> dict[str, str]:
    return {str(c.get("category_id")): loose.text(c.get("category_name")) or "Övrigt" for c in cats or [] if isinstance(c, dict)}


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
        c["num"] = loose.whole(c.get("chno")) or i + 1
    return guides, items


def _xtream_base(src: dict) -> str:
    s = src["server"].strip().rstrip("/")
    return s if s.startswith(("http://", "https://")) else "http://" + s


_LIVE = {"stream_id": loose.ID, "name": str, "stream_icon": str, "epg_channel_id": str, "num": int}


def _load_xtream(src: dict) -> tuple[list[str], list[dict]]:
    base, cred = _xtream_base(src), {"username": src["username"], "password": src["password"]}
    me = _json(f"{base}/player_api.php", loose.ANY, params=cred)
    if str(((loose.fit(me, {"user_info": {"auth": loose.ANY}}) or {}).get("user_info") or {}).get("auth")) not in ("1", "True"):
        raise RuntimeError("The Xtream account was not accepted (wrong server, username or password?).")
    cats = _names(_json(f"{base}/player_api.php", [{}], params=cred | {"action": "get_live_categories"}))
    items = []
    for i, s in enumerate(_json(f"{base}/player_api.php", [_LIVE], params=cred | {"action": "get_live_streams"}, timeout=180)):
        sid = s.get("stream_id")
        if sid is None or sid == "":
            continue
        items.append({"id": _cid(src["id"], f"xtream:{sid}"), "name": s.get("name") or "?", "logo": s.get("stream_icon") or "",
                      "group": cats.get(str(s.get("category_id")), "Övrigt"), "tvg_id": s.get("epg_channel_id") or "",
                      "tvg_name": s.get("name") or "", "lang": None, "num": s.get("num") or i + 1,
                      "url": f"{base}/live/{src['username']}/{src['password']}/{sid}.m3u8", "headers": {}})
    return [f"{base}/xmltv.php?username={src['username']}&password={src['password']}"], items


def _save_sources() -> None:
    disk.write(SOURCES_FILE, sources, indent=1)


def _source(sid: str) -> dict:
    for s in sources:
        if s["id"] == sid:
            return s
    raise HTTPException(404, "No such playlist.")


def _chosen_renamed() -> None:
    """Groups chosen under the name a list gave them ("EU | SWEDEN SPORT") stay chosen under the tidy one."""
    g = prefs.get("groups")
    if g and any(_BAR_GROUP.match(x) and " - " not in x for x in g):
        names = _country_names("")
        prefs["groups"] = sorted({tidy_group(x, names) for x in g})
        save_prefs()


def refresh(src: dict, guide_too: bool = True, names_only: bool = False) -> None:
    """Read the playlist again (and the programme guide). names_only: just the channels, between the full
    reads; a failure then changes nothing."""
    if src["id"] in _busy:
        return
    _busy.add(src["id"])
    try:
        loader = _load_xtream if src["kind"] == "xtream" else _load_m3u
        guides, items = loader(src)
        had = [c for c in list(channels.values()) if c["source"] == src["id"]]
        if had and not items:  # (a list that is being changed, or has lost its head for an hour)
            raise RuntimeError("The list came without channels: the ones from before are kept.")
        if had and all(c["group"] == "Övrigt" for c in items) and len({c.get("group") for c in had}) > 1:
            raise RuntimeError("The list came without its groups: the channels from before are kept.")
        with _fam_making:  # (who asks for the families meanwhile gets them as they were)
            with _lock:
                items = _tidy(items, src["id"])
                for cid in [k for k, c in channels.items() if c["source"] == src["id"]]:
                    del channels[cid]
                for c in items:
                    c["source"] = src["id"]
                    channels[c["id"]] = c
                _changed()
                src.update(count=len(items), error=None, guide_urls=guides, names_at=time.time())
                if not names_only:
                    src["refreshed"] = time.time()
                disk.keep(DIR / f"{src['id']}.channels.json", items)
                _save_sources()
            _make_families()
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
    m = re.match(r"(\d{12})(\d{2})?\d*\s*([+-]\d{2}:?\d{2})?", (s or "").strip(), re.A)  # (the seconds may be left out)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + (m.group(2) or "00") + (m.group(3) or "+0000"), "%Y%m%d%H%M%S%z").timestamp()
    except (ValueError, OverflowError, OSError):  # (the 31st of February)
        return None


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
    except LookupError as e:  # (in letters of a kind nobody knows)
        raise ValueError(f"The guide can't be read: {e}") from None
    except (ET.ParseError, ValueError, EOFError, zlib.error) as e:  # a broken file: keep what was read before the fault
        if not out:
            raise
        log.warning("guide: stopped reading at a fault (%s); keeping %d channels", e, len(out))
    for v in out.values():
        v.sort(key=lambda p: p[0])
        for p, after in zip(v, v[1:] + [None]):  # (without an end, which the format allows: until the next begins)
            if p[1] is None:
                p[1] = after[0] if after and p[0] < after[0] < p[0] + 6 * 3600 else p[0] + 3600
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
                if a and (b is None or b > a) and (b or a + 3600) > now - GUIDE_BACK and a < now + GUIDE_AHEAD:
                    title = (el.findtext("title") or "").strip()
                    desc = (el.findtext("desc") or "").strip()[:400]
                    # What says which film or episode it is (for finding its subtitles, live_subs.py)
                    more = {k: v for k, v in (
                        ("sub", (el.findtext("sub-title") or "").strip()[:200]),
                        ("date", (el.findtext("date") or "").strip()[:8]),
                        ("cat", " / ".join((c.text or "").strip() for c in el.findall("category"))[:120]),
                        ("ep", next(((e.text or "").strip() for e in el.findall("episode-num") if e.get("system") == "xmltv_ns"), "")),
                        ("onscreen", next(((e.text or "").strip()[:40] for e in el.findall("episode-num") if e.get("system") != "xmltv_ns"), "")),
                    ) if v}
                    for cid in ours:
                        out.setdefault(cid, []).append([a, b, title, desc] + ([more] if more else []))
            el.clear()


def refresh_guide(src: dict) -> None:
    urls = [src["epg_url"]] if src.get("epg_url") else src.get("guide_urls") or []
    if not urls:
        return
    wanted = [c for c in channels.values() if c["source"] == src["id"]]
    got: dict[str, list[list]] = {}
    failed = False
    for url in urls[:3]:
        path = DIR / f"{src['id']}.guide"
        try:
            with net.stream("GET", url, headers={"User-Agent": UA}, follow_redirects=True, timeout=180) as r:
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
            failed = True
        finally:
            path.unlink(missing_ok=True)
    with _lock:
        if got and not failed:  # (a guide that couldn't be read, or was empty: the one from before stays)
            for cid in [c["id"] for c in wanted]:
                guide.pop(cid, None)
        guide.update(got)
        src.update(guide_count=len(got), guide_refreshed=time.time())
        if got:
            src.pop("guide_error", None)
        if got:
            mine = {c["id"] for c in wanted}
            disk.keep(DIR / f"{src['id']}.guide.json", {cid: v for cid, v in guide.items() if cid in mine})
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

_VOD_CAT = re.compile(r"[ms]:.")  # "m:Movies: Swedish": a category of films (or series)
_KEPT = {"id": str, "name": str, "url": str, "group": str, "logo": str, "tvg_id": str, "tvg_name": str, "num": int, "headers": {}}


def start_background() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    sources[:] = [s for s in loose.fit(disk.read(SOURCES_FILE, list), [{"id": str, "name": str, "kind": str, "url": str, "server": str, "username": str,
                                                                        "password": str, "epg_url": str, "guide_urls": [str], "refreshed": float,
                                                                        "guide_refreshed": float, "names_at": float}]) or []
                  if s.get("id") and (s.get("kind") == "file" or s.get("url") or (s.get("server") and s.get("username") and s.get("password")))]
    prefs.update(loose.fit(disk.read(PREFS_FILE) or {}, {k: [str] for k in ("groups", "kinds", "skip", "vod")} | {"sport": {}}))
    if "vod" in prefs:
        prefs["vod"] = [k for k in prefs["vod"] if _VOD_CAT.match(k)]
    for s in sources:
        s.setdefault("name", "Spellista")
        try:  # (one list's damaged file: that list is read again, and the others start as usual)
            got = [c for c in loose.fit(disk.read(DIR / f"{s['id']}.channels.json", list), [_KEPT]) or [] if all(k in c for k in ("id", "name", "url", "group"))]
            for c in _tidy(got, s["id"]):
                c["source"] = s["id"]
                channels[c["id"]] = c
            if not got:
                s["refreshed"] = 0
            _changed()
            for cid, progs in (disk.read(DIR / f"{s['id']}.guide.json") or {}).items():
                if not isinstance(progs, list):
                    continue
                guide[cid] = [p for p in progs if isinstance(p, list) and len(p) >= 4 and isinstance(p[0], (int, float)) and isinstance(p[1], (int, float)) and isinstance(p[2], str)
                              and isinstance(p[3] or "", str)]
        except Exception:
            log.exception("playlist %s: what was kept of it couldn't be read", s["name"])
            s["refreshed"] = 0
    try:
        _chosen_renamed()
    except Exception:
        log.exception("the chosen groups weren't renamed")
    threading.Thread(target=_upkeep, daemon=True, name="iptv-upkeep").start()


_EVENT_NAME = re.compile(r"^\s*\[[^\]]+\]\s*\(\d{1,2}/\d{1,2}\)")


def _has_events(src: dict) -> bool:
    return any(c["source"] == src["id"] and _EVENT_NAME.match(c["name"]) for c in list(channels.values()))


def _upkeep() -> None:
    try:  # (made before the first page asks) and the chosen channels once, as a page asks for them: the first to open Kanaler after a start doesn't wait
        families()
        if channels:
            api_channels(pick=1)
            _seek_again("x", time.time())
    except Exception as e:
        log.info("the channel list wasn't made ahead: %s", e)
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
        try:
            _stop_idle_remux()
        except Exception:
            log.exception("iptv upkeep")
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


def start_piece(durations: list[float], target: float) -> int:
    """The piece a live channel starts with: the one five target durations from the end (as the player reckons)."""
    at, k = max(0.0, sum(durations) - 5 * target), 0
    while k < len(durations) - 1 and at >= durations[k]:
        at -= durations[k]
        k += 1
    return k


_pieces_of: dict[str, tuple[str, list[tuple[int, str]]]] = {}  # channel -> (playlist, [(a piece's number, its address)]) as last read


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _joined(base: str, uri: str) -> str:
    try:
        return urljoin(base, uri)
    except ValueError:  # (not an address: asked for as it stands, and answered with an error, that one piece only)
        return base


def rewrite(cid: str, text: str, base: str, headers: dict, now: float | None = None, playlist: str = "index",
            mp4: int = 0) -> str:
    """A playlist with every address pointing back here; a media playlist also gets wall-clock times.
    A segment is named by its place in the stream (`playlist` and its sequence number), not by the
    provider's address for it, so the player sees the same name on every reload (hls.js stops when the
    same segment number has another address: "media sequence mismatch").
    With `mp4`, MPEG-TS pieces are named as MP4 ones, which this PC makes of them (see "MP4 pieces"); with mp4=2
    each in parts, short ones first (see "MP4 pieces in parts").
    A live playlist also says where to start: at the beginning of a piece, the one _segs_ahead has begun to fetch."""
    lines = text.splitlines()
    master = any(l.startswith(("#EXT-X-STREAM-INF", "#EXT-X-MEDIA:")) for l in lines)
    out: list[str] = []
    parts = mp4 == 2
    mp4 = int(mp4) if mp4 and mp4_wanted(cid) else 0

    def local(uri: str, kind: str, key: str | None = None) -> str:
        full = _joined(base, uri)
        path = urlparse(full).path
        ext = ".m3u8" if kind == "m" else (re.search(r"\.(ts|aac|mp4|m4s|m4a|m4v|vtt|webvtt|key|cmf[av]?)$", path) or [""])[0] or ".ts"
        return f"/iptv/{cid}/{kind}/{_token(full, headers, key)}{ext}"

    if master:
        q = f"?mp4={int(mp4)}" if mp4 else ""
        for l in lines:
            if l.startswith("#") and 'URI="' in l:
                l = _URI_ATTR.sub(lambda m: f'URI="{local(m.group(1), "m")}{q}"', l)
            elif l and not l.startswith("#"):
                l = local(l, "m") + q
            out.append(l)
        return "\n".join(out) + "\n"

    has_pdt = any(l.startswith("#EXT-X-PROGRAM-DATE-TIME") for l in lines)
    if any(re.search(r"\.(vtt|webvtt)(\?|$)", l) for l in lines if l and not l.startswith("#")):
        has_pdt = True  # subtitles: their segments needn't match the video's, leave them as they are
    seq = 0
    segs: list[tuple[int, float]] = []  # (line index of #EXTINF, duration)
    for i, l in enumerate(lines):
        if l.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            seq = max(0, loose.whole(l.split(":", 1)[1].strip(), 0))
        elif l.startswith("#EXTINF:"):
            segs.append((i, max(0.0, float(loose.number(l[8:].split(",")[0], 0)))))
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
    # As MP4: only plain MPEG-TS pieces (not ones already MP4, encrypted, or parts of one long file).
    uris = [l.strip() for l in lines if l and not l.startswith("#")]
    mp4 = bool(mp4 and segs and uris and not any(l.startswith(("#EXT-X-MAP:", "#EXT-X-BYTERANGE:")) or
                                                  (l.startswith("#EXT-X-KEY:") and "METHOD=NONE" not in l) for l in lines)
               and all(re.search(r"\.(m4s|mp4|m4v|m4a|cmf[av]?|aac|vtt|webvtt)$", urlparse(_joined(base, u)).path) is None for u in uris))
    target = next((float(loose.number(l.split(":", 1)[1]) or 10) for l in lines if l.startswith("#EXT-X-TARGETDURATION:")), 10.0)
    first = start_piece([d for _, d in segs][:len(uris)], target)
    live = bool(segs) and not any(l.startswith(("#EXT-X-ENDLIST", "#EXT-X-START", "#EXT-X-PLAYLIST-TYPE:VOD")) for l in lines)
    cut = [0.0]
    if mp4:  # the piece the player starts with gives the header all the pieces share
        seed = _joined(base, uris[first])
        st = _mp4_state(cid, playlist)
        st["seed"] = (seed, lambda: _piece_bytes(seed, headers))
        if parts:  # (as many for every piece, and as many as last time: the pieces are numbered by it)
            cut = st.setdefault("cut", part_cuts(target))
    if live and playlist != "audio" and not re.search(r"\.(vtt|webvtt|aac|m4a)(\?|$)", uris[0] if uris else ""):
        _pieces_of[cid] = (playlist, [(seq + n, _joined(base, u)) for n, u in enumerate(uris)])
    def long_said(before: list[str]) -> bool:  # (a piece without its length can't be cut in parts)
        for x in reversed(before):
            if x.startswith("#EXTINF:"):
                return True
            if x and not x.startswith("#"):
                return False
        return False

    k = 0
    for i, l in enumerate(lines):
        if live and i == segs[0][0]:
            # (a little inside it: exactly on the edge, the player may take the piece before)
            out.append(f"#EXT-X-START:TIME-OFFSET=-{sum(d for _, d in segs[first:]) - 0.02:.3f}")
        if mp4 and i == segs[0][0]:
            out.append(f'#EXT-X-MAP:URI="/iptv/{cid}/f/init-{playlist}.mp4"')
        if i in starts:
            out.append(f"#EXT-X-PROGRAM-DATE-TIME:{_iso(starts[i])}")
        if len(cut) > 1 and l.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            l = f"#EXT-X-MEDIA-SEQUENCE:{seq * len(cut)}"
        if l.startswith(("#EXT-X-MAP:", "#EXT-X-KEY:", "#EXT-X-SESSION-KEY:")) and 'URI="' in l:
            l = _URI_ATTR.sub(lambda m: f'URI="{local(m.group(1), "s")}"', l)
        elif l and not l.startswith("#"):
            if mp4 and len(cut) > 1 and k < len(segs) and long_said(out):
                name = f"/iptv/{cid}/f/{_token(_joined(base, l), headers, f'{cid}|{playlist}|{seq + k}')}.mp4?p={playlist}"
                long, tags = segs[k][1], []
                while out and not out[-1].startswith("#EXTINF:"):
                    tags.append(out.pop())  # (what stood between its length and its address)
                out.pop()
                out += tags[::-1]
                for j, a in enumerate(cut):
                    b = cut[j + 1] if j + 1 < len(cut) else 1.0
                    out += [f"#EXTINF:{(b - a) * long:.3f},", f"{name}&a={a * long:.3f}&b={b * long if b < 1 else 0:.3f}"]
                k += 1
                continue
            if mp4:
                l = f"/iptv/{cid}/f/{_token(_joined(base, l), headers, f'{cid}|{playlist}|{seq + k}')}.mp4?p={playlist}"
            else:
                l = local(l, "s", f"{cid}|{playlist}|{seq + k}")
            k += 1
        out.append(l)
    return "\n".join(out) + "\n"


class NotSending(HTTPException):
    """The list answers, but has nothing of the channel (an event channel between events)."""

    def __init__(self) -> None:
        super().__init__(502, "The channel isn't sending anything now.")


answered: dict[str, tuple[float, bool]] = {}  # a channel's address -> when it was last asked, and whether it had anything (the Sport page: app/sport_live.py)


def _fetch_playlist(url: str, headers: dict) -> tuple[str | None, str]:
    """(playlist text, final address), or (None, address) when the address isn't a playlist.
    A channel nobody is watching is started by its list when it is asked for: the question then hangs for 11 s and
    gets an empty answer (or a line of text), and one asked right after it gets the playlist 2-3 s later. That empty
    answer was taken for "a video stream itself", which began the repackaging: several seconds more. (Measured
    21 December 2026 on both lists: 12.4-13.8 s until such a channel gives anything, however it is asked.)"""
    until = time.time() + 20
    while True:
        try:
            text, final = _ask_playlist(url, headers)
        except HTTPException as e:
            if re.search(r"answered 40[347]", str(e.detail)):
                answered[url] = (time.time(), False)
            raise
        if text != "":
            answered[url] = (time.time(), True)
            return text, final
        if time.time() > until:
            answered[url] = (time.time(), False)
            raise NotSending()
        time.sleep(0.2)


def _ask_playlist(url: str, headers: dict) -> tuple[str | None, str]:
    """The same, asked once; "" when the answer is empty or a message, not video."""
    with net.client(headers=_headers(headers), follow_redirects=True, timeout=20) as c:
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
                if not first or (first[:1] != b"\x47" and ctype.startswith("text/")):
                    return "", str(r.url)
                return None, str(r.url)  # a video stream itself: stop reading it
            body = first + b"".join(chunks)
            return body.decode("utf-8", "replace"), str(r.url)


def audio_playlist_url(cid: str) -> str:
    """For the live transcriber (live_channel.py): an address on this PC for a media playlist of
    the channel with its audio, carrying wall-clock times."""
    c = channel(cid)
    hit = _seen_pl.get(cid)
    text, final = (hit[1], hit[2]) if hit and time.time() - hit[0] < SEEN_FOR else _fetch_playlist(c["url"], c["headers"])
    local = f"http://127.0.0.1:{config.PORT}"
    if text is None:
        _remux_start(cid)
        return f"{local}/iptv/{cid}/r/index.m3u8"
    return f"{local}/iptv/{cid}/a.m3u8"


# The address the provider's playlist ends up at stops answering after about a minute (509) while the player's own
# reloads, each asked from the start, go on working. The transcriber used to follow that one address: its text
# stopped a minute into every channel, and the player then held the picture to wait for it. Now it reads what the
# player's reloads fetched, so it asks the provider for no playlist of its own while someone watches.
_seen_pl: dict[str, tuple[float, str, str]] = {}  # channel -> (when, its playlist as last read, the address that gave it)
SEEN_FOR = 12.0


def _audio_variant(text: str, final: str) -> str:
    """From a master playlist: the address of an audio rendition (the default one first), else of the smallest variant."""
    best = None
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
    return best[1]


# ---------------------------------------------------------------- MP4 pieces
# An old TV's browser unpacks MPEG-TS in script, and far slower than the stream plays: the LG TV needed 24 s for
# each 12 s piece of a 1080p channel, so the picture stopped again and again. Asked with ?mp4=1, a playlist names
# its pieces /iptv/<channel>/f/<name>.mp4, and this PC repackages each one as fragmented MP4 (picture and sound
# untouched), which the TV hands to its decoder as it is, like SVT's own streams.
# The pieces share one header (EXT-X-MAP), made from the piece the player starts with. A piece whose own header
# says something else (the channel changed its picture size) is sent with that header in front of it.
MP4_KEEP = 45.0     # a made piece is kept this long (the player asks twice when a download breaks)
MP4_BAD = 600.0     # a channel whose pieces couldn't be made is given as MPEG-TS for this long
_mp4_made: dict[str, dict] = {}    # what it was made of (an address or a file) -> {"t", "done": Event, "out": (header, rest)}
_mp4_states: dict[tuple[str, str], dict] = {}  # (channel, playlist) -> {"seed": (what the header is made of, how to get it), "sig"}
_mp4_bad: dict[str, float] = {}    # channel -> when a piece of it couldn't be made
_mp4_lock = threading.Lock()
# (delay_moov: the header is written once the first packets are known, or it lacks the sound's decoder settings;
#  the rest keeps each piece's own timestamps, which line the pieces up one after the other.)
_FFMPEG_MP4 = _END_MP4 = ["-avoid_negative_ts", "disabled", "-use_editlist", "0", "-f", "mp4",
               "-movflags", "+frag_keyframe+delay_moov+default_base_moof+frag_discont+skip_trailer", "pipe:1"]


_MP4_IN = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-copyts", "-i", "pipe:0", "-map", "0:v:0?", "-map", "0:a:0?"]
_MP4_COPY = ["-c", "copy", "-bsf:a", "aac_adtstoasc"]
# Made as it arrives, ffmpeg looks at the first megabyte before it begins, not the first five (most of a piece:
# nothing came out until half of it or more was here). What comes out is the same, byte for byte, but for the
# bit rates the header mentions; a header that then lacks the sound is not used (the piece is made whole).
_MP4_SOON = _MP4_IN[:5] + ["-probesize", "1000000"] + _MP4_IN[5:]
# In parts: looking at 300 KB is nearly always enough, and what comes out is cut every quarter of a second: the first
# of it is there after 60-80 ms of a piece's download, not 210-320. When the header doesn't come out right, the next
# way is tried on the same bytes, and the channel's other pieces begin with the way that worked.
_FFMPEG_PARTS = ["-frag_duration", "250000", "-flush_packets", "1"] + _FFMPEG_MP4
_MP4_AAC = ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2"]
_PART_WAYS = [_MP4_IN[:5] + ["-probesize", "300000", "-analyzeduration", "500000"] + _MP4_IN[5:] + _MP4_COPY + _FFMPEG_PARTS,
              _MP4_SOON + _MP4_COPY + _FFMPEG_PARTS,
              _MP4_SOON + _MP4_AAC + _FFMPEG_PARTS]
_part_way: dict[str, int] = {}  # channel or film -> the first of these that worked


class Left(RuntimeError):
    """What was being sent was stopped on purpose, because its viewer went elsewhere: broken off, but no fault."""


class _Flow:
    """Bytes that are still arriving, for any number of readers, each from the beginning."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []
        self.done, self.error = False, None
        self.made, self.begun = time.time(), False  # (begun: its download is no longer waiting for its turn)
        self.cond = threading.Condition()

    def add(self, b: bytes) -> None:
        if b:
            with self.cond:
                self.parts.append(b)
                self.cond.notify_all()

    def end(self, error: BaseException | None = None) -> None:
        with self.cond:
            if not self.done:
                self.done, self.error = True, error
            self.cond.notify_all()

    def read(self, wait: float = 25.0):
        i = 0
        while True:
            with self.cond:
                while i >= len(self.parts) and not self.done:
                    if not self.cond.wait(wait):
                        raise TimeoutError("nothing more arrived")
                new, i = self.parts[i:], len(self.parts)
                if not new:
                    if isinstance(self.error, Left):
                        raise Left(str(self.error))
                    if self.error is not None:
                        raise RuntimeError(f"it broke off: {self.error}")
                    return
            yield b"".join(new)


# A piece that is still arriving from the provider (a channel just started: its first pieces, see _segs_ahead) is
# made MP4 as it arrives and sent on as it is made. Made whole first, a TV waited for the download (2 s for a
# 1080p piece of 8 MB), then for ffmpeg, and only then began receiving the 8 MB over its own slow link (3-4 s).
_arriving: dict[str, _Flow] = {}    # provider address of a piece being fetched ahead -> its bytes so far
_flow_bad: dict[str, float] = {}    # channel -> when making a piece as it arrived failed (made whole for a while)


def _mp4_flowing(key: str, cid: str, get) -> dict | None:
    """The piece's entry in _mp4_made when it is being (or was) made as it arrives; None when it isn't arriving
    now (it is here already, or nobody fetched it ahead): then it is made whole, as before."""
    with _mp4_lock:
        e = _mp4_made.get(key)
        if e is not None:
            return e if e.get("flow") is not None else None
        if time.time() - _flow_bad.get(cid, 0.0) < MP4_BAD:
            return None
        src = _arriving.get(key)
        if src is None or src.done or not src.begun:  # (not begun: it waits behind another piece, and so would this)
            return None
        e = _mp4_made[key] = {"t": time.time(), "done": threading.Event(), "out": None,
                              "flow": _Flow(), "head": threading.Event(), "init": None, "failed": False}
    threading.Thread(target=_mp4_follow, args=(key, cid, e, src, get), daemon=True, name="mp4-flow").start()
    return e


def _mp4_follow(key: str, cid: str, e: dict, src: _Flow, get) -> None:
    flow, buf, proc, ok, bad, fed = e["flow"], bytearray(), None, False, False, {"lost": False}
    try:
        proc = subprocess.Popen(_MP4_SOON + _MP4_COPY + _FFMPEG_MP4, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def feed() -> None:
            try:
                for chunk in src.read():
                    proc.stdin.write(chunk)
                    proc.stdin.flush()  # (Python 3.14 holds back 128 KB otherwise: ffmpeg would wait for the next of it)
                proc.stdin.close()
            except Exception as x:
                fed["lost"] = src.error is not None or isinstance(x, (TimeoutError, RuntimeError))  # the download's fault
                proc.kill()  # (the download broke off, or ffmpeg ended: either way what came out isn't the piece)
        threading.Thread(target=feed, daemon=True, name="mp4-feed").start()
        while True:
            b = proc.stdout.read1(1 << 16)
            if not b:
                break
            if e["init"] is not None:
                flow.add(b)
                continue
            buf += b  # the header ends where the first fragment begins
            whole = bytes(buf)
            cut = next((a for kind, a, _ in _boxes(whole) if kind == b"moof"), None)
            if cut is not None:
                if not any(kind == b"moov" for kind, _, _ in _boxes(whole, 0, cut)) or whole[:cut].count(b"trak") < 2:
                    bad = True  # (no header, or one without picture or sound)
                    proc.kill()  # (at once: it would write on into a pipe nobody reads, and be waited for)
                    break
                e["init"] = whole[:cut]
                flow.add(whole[cut:])
                e["head"].set()
        ok = not bad and proc.wait(timeout=15) == 0 and e["init"] is not None and src.done and src.error is None
    except Exception as x:
        log.info("%s: a piece made as it arrived: %s", cid, type(x).__name__)
    with _mp4_lock:
        if _arriving.get(key) is src:
            del _arriving[key]  # (followed to its end: what it held is in the answer now)
    if ok:
        e["out"] = (e["init"], b"".join(flow.parts))
        flow.end()
    else:
        if proc is not None and proc.poll() is None:
            proc.kill()
        e["failed"] = True
        flow.end(RuntimeError("the piece wasn't made"))  # (who was being sent it is cut off, and asks again)
        if not fed["lost"] and src.error is None:  # the piece came (or was coming): ffmpeg couldn't copy it this way
            _flow_bad[cid] = time.time()            # (sound that isn't AAC, a header without the sound)
        try:
            e["out"] = ts_to_mp4(get())  # whole, as before
        except Exception as x:
            e["error"] = x  # (told to who waits as what it is: a provider that didn't answer says nothing about MP4)
            log.info("%s: a piece made whole after that: %s", cid, type(x).__name__)
            with _mp4_lock:
                if _mp4_made.get(key) is e:
                    del _mp4_made[key]
    e["head"].set()
    e["done"].set()


# ---------------------------------------------------------------- MP4 pieces in parts
# A TV can show nothing of a piece until it has all of it, and a channel's pieces are 10-12 s long: 5-9 MB, 3-4 s over
# its Wi-Fi, before the first picture. Asked with ?mp4=2, a playlist gives each piece as several: a quarter of a second,
# another, half a second, one, two, and so on. The picture starts after the first of them, and the later ones are long enough
# not to keep the TV busy. Each part is sent as soon as ffmpeg has made it, while the piece is still arriving here.
def part_cuts(target: float) -> list[float]:
    """Where a piece is cut, as shares of its length. target: how long the playlist says a piece can be."""
    if target >= 9:
        return [0.0, 1 / 48, 1 / 24, 1 / 12, 1 / 6, 1 / 3, 1 / 2, 3 / 4]
    if target >= 5:
        return [0.0, 1 / 24, 1 / 12, 1 / 6, 1 / 3, 2 / 3]
    return [0.0, 1 / 4] if target >= 2 else [0.0]


def _clocks(init: bytes) -> tuple[dict[int, int], int]:
    """({track: ticks a second}, the picture's track) from an MP4 header."""
    clocks, picture = {}, 0
    for kind, a, b in _boxes(init):
        if kind != b"moov":
            continue
        for k2, a2, b2 in _boxes(init, a + 8, b):
            if k2 != b"trak":
                continue
            tid = scale = 0
            video = False
            for k3, a3, b3 in _boxes(init, a2 + 8, b2):
                if k3 == b"tkhd":
                    at = a3 + (28 if init[a3 + 8] == 1 else 20)
                    tid = int.from_bytes(init[at:at + 4], "big")
                elif k3 == b"mdia":
                    for k4, a4, _ in _boxes(init, a3 + 8, b3):
                        if k4 == b"mdhd":
                            at = a4 + (28 if init[a4 + 8] == 1 else 20)
                            scale = int.from_bytes(init[at:at + 4], "big")
                        elif k4 == b"hdlr":
                            video = init[a4 + 16:a4 + 20] == b"vide"
            clocks[tid] = scale or 1
            if video:
                picture = tid
    return clocks, picture


def _starts_at(moof: bytes, clocks: dict[int, int], picture: int) -> float | None:
    """When a fragment begins, in seconds: its picture's first frame (or its sound's, without a picture)."""
    best = None
    for kind, a, b in _boxes(moof):
        if kind != b"moof":
            continue
        for k2, a2, b2 in _boxes(moof, a + 8, b):
            if k2 != b"traf":
                continue
            tid, at = 0, None
            for k3, a3, _ in _boxes(moof, a2 + 8, b2):
                if k3 == b"tfhd":
                    tid = int.from_bytes(moof[a3 + 12:a3 + 16], "big")
                elif k3 == b"tfdt":
                    at = int.from_bytes(moof[a3 + 12:a3 + (20 if moof[a3 + 8] == 1 else 16)], "big")
            if at is not None and tid in clocks and (best is None or tid == picture):
                best = at / clocks[tid]
    return best


class _Frags:
    """A piece's fragments as they are made: when each begins (from the piece's own beginning) and its bytes."""
    NEAR = 0.12  # (a fragment beginning this close before a cut belongs after it)

    def __init__(self) -> None:
        self.init: bytes | None = None
        self.items: list[tuple[float, bytes]] = []
        self.done, self.failed = False, False
        self.cond = threading.Condition()
        self._buf, self._clocks, self._zero = bytearray(), ({}, 0), None

    def head(self, init: bytes) -> None:
        self._clocks = _clocks(init)
        with self.cond:
            self.init = init
            self.cond.notify_all()

    def add(self, b: bytes) -> None:
        self._buf += b
        while True:
            end, kind_was = 0, b""
            whole = bytes(self._buf)
            for kind, _, e in _boxes(whole):
                end = e
                if kind == b"mdat":
                    kind_was = kind
                    break
            if kind_was != b"mdat":
                return
            one = whole[:end]
            del self._buf[:end]
            t = _starts_at(one, *self._clocks)
            if self._zero is None:
                self._zero = t or 0.0
            at = (t - self._zero) if t is not None else (self.items[-1][0] if self.items else 0.0)
            with self.cond:
                self.items.append((at, one))
                self.cond.notify_all()

    def end(self, ok: bool = True) -> None:
        with self.cond:
            self.done, self.failed = True, self.failed or not ok
            self.cond.notify_all()

    def part(self, a: float, b: float, wait: float = 25.0):
        """The fragments that begin from a to b (b = 0: to the piece's end), as they come."""
        lo, hi, i, gave = (a - self.NEAR) if a else float("-inf"), (b - self.NEAR) if b else float("inf"), 0, 0
        while True:
            with self.cond:
                while i >= len(self.items) and not self.done:
                    if not self.cond.wait(wait):
                        raise TimeoutError("nothing more arrived")
                new, i, over = self.items[i:], len(self.items), self.done
            if not new and over:
                if self.failed:
                    raise RuntimeError("the piece wasn't made")
                if not gave and self.items:  # (a piece shorter than its playlist said: the player gets the last of it
                    yield self.items[-1][1]  #  again, which changes nothing; an empty answer is an error to it)
                return
            for at, one in new:
                if at >= hi:
                    if not gave:  # (nothing begins in here: the fragment before, again)
                        before = [x for t, x in self.items if t < hi]
                        yield before[-1] if before else one
                    return
                if at >= lo:
                    gave += 1
                    yield one


_mp4_parts: dict[str, dict] = {}  # what it is made of -> {"t", "frags": _Frags, "error"}


def _parts_of(key: str, cid: str, get, src: _Flow | None = None) -> dict:
    """The piece's fragments, being made from now if nobody asked for them before: from its download if that is under
    way (`src`, or _arriving), else from what `get()` gives."""
    now = time.time()
    with _mp4_lock:
        for k, e in list(_mp4_parts.items()):
            if now - e["t"] > MP4_KEEP and e["frags"].done:
                del _mp4_parts[k]
        e = _mp4_parts.get(key)
        if e is not None:
            return e
        src = src or _arriving.get(key)
        if src is not None and src.done and src.error is not None:
            src = None
        e = _mp4_parts[key] = {"t": now, "frags": _Frags(), "error": None}
    threading.Thread(target=_parts_make, args=(key, cid, e, src, get), daemon=True, name="mp4-parts").start()
    return e


def _gone_on(cid: str) -> bool:
    """Whether another channel of its list was chosen since: a piece of this one that broke off isn't asked for again then
    (that cut off the one now starting: 3 s instead of 1)."""
    c = channels.get(cid)
    return bool(c) and _pressed.get(c["source"], cid) != cid


def _parts_make(key: str, cid: str, e: dict, src: _Flow | None, get) -> None:
    frags, ok = e["frags"], False
    for again in (False, True):
        if src is None:
            src = _Flow()

            def fill(flow=src) -> None:
                try:
                    flow.add(get())
                    flow.end()
                except BaseException as x:
                    flow.end(x)
            threading.Thread(target=fill, daemon=True, name="mp4-get").start()
        for way in range(_part_way.get(cid, 0), len(_PART_WAYS)):
            ok = _parts_run(cid, _PART_WAYS[way], src, frags)
            if ok or frags.init is not None or src.error is not None:
                if frags.init is not None:
                    _part_way[cid] = way
                break
        if ok or frags.init is not None or src.error is None or again or _gone_on(cid):
            break
        src = None  # the download ahead broke off before anything was made of it: asked for anew
    if not ok:
        e["error"] = src.error if src is not None else None
        with _mp4_lock:
            if _mp4_parts.get(key) is e:
                del _mp4_parts[key]  # (asked again, it is tried again)
    with _mp4_lock:
        if src is not None and _arriving.get(key) is src and src.done:
            del _arriving[key]
    frags.end(ok)


def _parts_run(cid: str, cmd: list[str], src: _Flow, frags: _Frags) -> bool:
    """One ffmpeg on the bytes of `src`, from their beginning. False with frags.init None: nothing came out."""
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def feed() -> None:
            try:
                for chunk in src.read():
                    proc.stdin.write(chunk)
                    proc.stdin.flush()  # (Python 3.14 holds back 128 KB otherwise: ffmpeg would wait for the next of it)
                proc.stdin.close()
            except Exception:
                proc.kill()  # (the download broke off, or ffmpeg ended)
        threading.Thread(target=feed, daemon=True, name="mp4-feed").start()
        buf = bytearray()
        while True:
            b = proc.stdout.read1(1 << 16)
            if not b:
                break
            if frags.init is not None:
                frags.add(b)
                continue
            buf += b
            whole = bytes(buf)
            cut = next((a for kind, a, _ in _boxes_begun(whole) if kind == b"moof"), None)
            if cut is not None:
                if not any(kind == b"moov" for kind, _, _ in _boxes(whole, 0, cut)) or whole[:cut].count(b"trak") < 2:
                    proc.kill()  # (a header without the picture or the sound: another way)
                    return False
                frags.head(whole[:cut])
                frags.add(whole[cut:])
        return proc.wait(timeout=15) == 0 and frags.init is not None and src.done and src.error is None
    except Exception as x:
        log.info("%s: a piece made in parts: %s", cid, type(x).__name__)
        return False
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()


def _boxes_begun(b: bytes):
    """As _boxes, and the last one also when only its beginning is here."""
    at = 0
    for kind, a, e in _boxes(b):
        yield kind, a, e
        at = e
    if at + 8 <= len(b):
        yield b[at + 4:at + 8], at, len(b)


def parts_init(cid: str, playlist: str, e: dict) -> bytes:
    """The header of a piece being made in parts, as soon as it is known; it is the one the playlist's pieces share."""
    f = e["frags"]
    with f.cond:
        f.cond.wait_for(lambda: f.init is not None or f.done, 25)
    if f.init is None:
        raise e["error"] if isinstance(e["error"], (httpx.HTTPError, HTTPException)) else RuntimeError("the piece wasn't made")
    _mp4_state(cid, playlist)["sig"] = mp4_signature(f.init)
    return f.init


def parts_piece(cid: str, playlist: str, e: dict, a: float, b: float):
    """(the bytes of one part, as they are made). The piece's own header comes first when it isn't the shared one."""
    f = e["frags"]
    with f.cond:
        f.cond.wait_for(lambda: f.init is not None or f.done, 25)
    if f.init is None:
        raise e["error"] if isinstance(e["error"], (httpx.HTTPError, HTTPException)) else RuntimeError("the piece wasn't made")
    own = b"" if a or _mp4_state(cid, playlist).get("sig") == mp4_signature(f.init) else f.init
    gen = f.part(a, b)
    first = next(gen)  # (nothing at all: an error to say now, not in the middle of an answer)

    def body():
        yield own + first
        yield from gen
    return body()


def mp4_wanted(cid: str) -> bool:
    return time.time() - _mp4_bad.get(cid, 0.0) > MP4_BAD


def _mp4_state(cid: str, playlist: str) -> dict:
    with _mp4_lock:
        return _mp4_states.setdefault((cid, playlist), {})


def _boxes(b: bytes, start: int = 0, end: int | None = None):
    """(type, start, end) of each box in a stretch of an MP4 file."""
    end = len(b) if end is None else end
    while start + 8 <= end:
        size, kind = int.from_bytes(b[start:start + 4], "big"), b[start + 4:start + 8]
        if size == 1 and start + 16 <= end:
            size = int.from_bytes(b[start + 8:start + 16], "big")
        elif size == 0:
            size = end - start
        if size < 8 or start + size > end:
            return
        yield kind, start, start + size
        start += size


def ts_to_mp4(ts: bytes) -> tuple[bytes, bytes]:
    """An MPEG-TS piece as fragmented MP4, keeping its own timestamps: (the header, the fragments).
    The picture and the sound are copied as they are; sound that isn't AAC (which MP4 in a browser needs) is made AAC."""
    err = b""
    for codecs in (_MP4_COPY, ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2"]):
        try:
            r = subprocess.run(_MP4_IN + codecs + _FFMPEG_MP4, input=ts, capture_output=True, timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError("ffmpeg took too long")
        out, err = r.stdout, r.stderr
        cut = next((a for kind, a, _ in _boxes(out) if kind == b"moof"), 0)
        if r.returncode == 0 and cut and any(kind == b"moov" for kind, _, _ in _boxes(out, 0, cut)):
            return out[:cut], out[cut:]
    raise RuntimeError(err.decode("utf-8", "replace").strip()[-200:] or "no MP4 came out")


def _avc_plain(box: bytes) -> bytes:
    """The picture's settings without the empty bytes that some ffmpeg versions leave after them in one piece and not in the next."""
    out, k = bytearray(box[:5]), 5
    try:
        for mask in (0x1F, 0xFF):  # (the sequence's sets, then the picture's)
            count = box[k]
            out.append(count)
            k += 1
            for _ in range(count & mask):
                size = int.from_bytes(box[k:k + 2], "big")
                one = box[k + 2:k + 2 + size].rstrip(b"\0")
                out += len(one).to_bytes(2, "big") + one
                k += 2 + size
        return bytes(out) + box[k:]
    except IndexError:
        return box


def mp4_signature(init: bytes) -> tuple:
    """What a decoder is set up with by an MP4 header: two pieces with the same signature can share one header.
    (Whole headers differ from piece to piece in the bit rates they mention.)"""
    sig = []
    for name in (b"avcC", b"hvcC", b"esds", b"dac3", b"dec3", b"mdhd"):
        at = init.find(name)
        while at >= 4:
            size = int.from_bytes(init[at - 4:at], "big")
            box = init[at + 4:at - 4 + size]
            if name == b"esds":  # only the decoder's own settings (after tag 5), not the bit rates before them
                k = box.rfind(b"\x05\x80\x80\x80")
                box = box[k:] if k >= 0 else box[-8:]
            elif name == b"avcC":
                box = _avc_plain(box)
            elif name == b"mdhd":  # the track's clock (after the dates, which are 4 or 8 bytes each)
                box = box[20:24] if box[:1] == b"\x01" else box[12:16]
            sig.append((name, bytes(box)))
            at = init.find(name, at + 4)
    return tuple(sig)


def _piece_bytes(url: str, headers: dict) -> bytes:
    """A whole piece from the provider, downloaded once however many ask for it at the same time
    (the player, the English transcriber): the list allows one connection."""
    mine = fut = None
    with _ahead_lock:
        now = time.time()
        for u, e in list(_shared.items()):
            if now - e["t"] > 90:
                del _shared[u]
        e = _shared.get(url)
        if e is None:
            mine = _shared[url] = {"t": now, "done": threading.Event(), "data": None}
            hit = _ahead_seg.pop(url, None)
            if hit and now - hit[0] < AHEAD_SEG:
                fut = hit[1]
    if mine is None:
        if e["done"].wait(25) and e["data"]:
            return e["data"]
        return _fetch_bytes(url, headers)  # (the other download broke off)
    try:
        if fut is not None:
            try:
                mine["data"] = fut.result(timeout=20)  # fetched ahead (or still arriving)
            except Exception:
                pass
        if mine["data"] is None:
            mine["data"] = _fetch_bytes(url, headers)
        return mine["data"]
    finally:
        mine["done"].set()


def _as_mp4(key: str, get, cid: str = "") -> tuple[bytes, bytes]:
    """(header, fragments) of the piece `get()` gives, made once for all who ask."""
    e = _mp4_flowing(key, cid, get)
    if e is not None:  # being made as it arrives
        if e["done"].wait(40) and e["out"]:
            return e["out"]
        if isinstance(e.get("error"), (httpx.HTTPError, HTTPException)):
            raise e["error"]
        if not e["done"].is_set():
            raise HTTPException(504, "The piece didn't come.")
        raise RuntimeError("the piece wasn't made")
    with _mp4_lock:
        now = time.time()
        for k, e in list(_mp4_made.items()):
            if now - e["t"] > MP4_KEEP:
                del _mp4_made[k]
        e = _mp4_made.get(key)
        mine = None
        if e is None:
            mine = e = _mp4_made[key] = {"t": now, "done": threading.Event(), "out": None}
    if mine is None:
        if e["done"].wait(40) and e["out"]:
            return e["out"]
        raise RuntimeError("the piece wasn't made")
    try:
        mine["out"] = ts_to_mp4(get())
        return mine["out"]
    except Exception:
        with _mp4_lock:
            _mp4_made.pop(key, None)  # (asked again, it is tried again)
        raise
    finally:
        mine["done"].set()


def _mp4_failed(cid: str, e: Exception) -> HTTPException:
    if not isinstance(e, (httpx.HTTPError, HTTPException)):  # (the provider not answering says nothing about MP4)
        if mp4_wanted(cid):
            log.warning("%s: a piece couldn't be made MP4 (%s): MPEG-TS for the next %d minutes", cid, str(e)[:160], MP4_BAD // 60)
        _mp4_bad[cid] = time.time()
    return HTTPException(502, "The piece couldn't be made MP4.")


def mp4_init(cid: str, playlist: str) -> bytes:
    """The header the playlist's pieces share: that of the piece the player starts with."""
    st = _mp4_state(cid, playlist)
    seed = st.get("seed")
    if not seed:
        raise HTTPException(404, "Expired")
    e = _mp4_flowing(seed[0], cid, seed[1])
    if e is not None and e["head"].wait(25) and e["init"] and not e["failed"]:
        init = e["init"]  # (known as soon as its first second is here: the rest of the piece isn't waited for)
    else:
        init, _ = _as_mp4(seed[0], seed[1], cid)
    st["sig"] = mp4_signature(init)
    return init


def mp4_piece_coming(cid: str, playlist: str, key: str, get):
    """The piece as mp4_piece gives it, in parts as they are made, when it is still arriving; else None."""
    e = _mp4_flowing(key, cid, get)
    if e is None or e["done"].is_set() or not e["head"].wait(25) or not e["init"] or e["failed"]:
        return None
    first = b"" if _mp4_state(cid, playlist).get("sig") == mp4_signature(e["init"]) else e["init"]

    def parts():
        if first:
            yield first
        yield from e["flow"].read()
    return parts()


def mp4_piece(cid: str, playlist: str, key: str, get) -> bytes:
    """A piece as MP4 for a playlist that names a shared header: without its own, unless that one differs."""
    init, rest = _as_mp4(key, get, cid)
    st = _mp4_state(cid, playlist)
    return rest if st.get("sig") == mp4_signature(init) else init + rest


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


def _remux_yield(what: str) -> None:
    """A screen took the list over: a channel being repackaged from it for another screen stops reading."""
    sid = list_of(what)
    with _remux_lock:
        for cid in [k for k in _remux if k != what and list_of(k) == sid]:
            r = _remux.pop(cid)
            if r["proc"].poll() is None:
                r["proc"].terminate()
            shutil.rmtree(r["dir"], ignore_errors=True)


taken_hooks.append(_remux_yield)


def left(cid: str) -> None:
    """The device asking left the channel: it is free for the next thing at once. A channel that had to be
    repackaged held the list's connection for a minute and a half after its player was gone."""
    released(cid)
    if watched_by_others(cid):
        return
    with _remux_lock:
        r = _remux.pop(cid, None)
    if r:
        if r["proc"].poll() is None:
            r["proc"].terminate()
        shutil.rmtree(r["dir"], ignore_errors=True)


def stop_all() -> None:
    _stop_idle_remux(idle=-1)


# ---------------------------------------------------------------- the user's selection

COUNTRY_SV = {"Sweden": "Sverige", "Norway": "Norge", "Denmark": "Danmark", "Finland": "Finland", "Iceland": "Island",
              "United Kingdom": "Storbritannien", "Ireland": "Irland", "USA": "USA", "Germany": "Tyskland",
              "France": "Frankrike", "Spain": "Spanien", "Italy": "Italien", "Netherland": "Nederländerna",
              "Belgium": "Belgien", "Poland": "Polen", "Austria": "Österrike", "Switzerland": "Schweiz",
              "Portugal": "Portugal", "Canada": "Kanada", "Australia": "Australien", "Baltic": "Baltikum"}
UK_SPORT = re.compile(r"(?i)sport|league|championship|red button")
_PREFIX = re.compile(r"^\s*(?:\|[A-Z]{2,3}\|\s*|[A-Z]{2,3}\s*:\s*|[A-Z0-9][A-Z0-9/-]{1,9}\s*\|\s*)")  # "SE: ", "|UK| ", "SW| ", "24/7-AR| "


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
_TAG_RE = re.compile(r"(?i)\[[^\]]*\]|\((?:T\d|B|backup|alt|skygo|\d)\)|\b(?:UHD|4K|FHD|HD|SD|HEVC|H\.?26[45]|HDR|P50|P60|50\s?FPS|RAW|SkyGo)\b|\s(?:B|BK\d?|ᴴᴰ|ᶠᴴᴰ)$")
_SPARE = re.compile(r"\(T\d\)|\(B\)|\bB$|SKYGO|BACKUP|\bBK\d?\b")
_EVENT_ONLY = re.compile(r"(?i)^(?:LIVE DURING|EVENTS? ONLY|LIVE[- ]EVENTS?|NO EVENT)")
_COUNTRY_END = re.compile(r"(?i)\s+(?:Sweden|Sverige|Norway|Norge|UK)$")
_fam: dict = {"gen": 0, "built": -1, "of": {}, "members": {}, "spread": {}}


def _changed() -> None:
    _fam["gen"] += 1
    _kinds_of.clear()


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
    return (bool(c.get("drm")), _mark_rank(tags), c.get("num") or 0)


def _mark_rank(tags) -> int:
    t = " ".join(tags).upper()
    # (HEVC after everything else: an old TV's browser can't show it)
    q = 60 if re.search(r"HEVC|H\.?265", t) else 50 if re.search(r"UHD|4K", t) else 0 if "FHD" in t else 10 if re.search(r"\bHD\b|ᴴᴰ", t) else 30 if "SD" in t else 20
    spare = 40 if any(_EVENT_ONLY.match(x.strip("[]() ")) for x in tags) else 5 if _SPARE.search(t) else 0
    return q + spare + (1 if re.search(r"P50|P60|50\s?FPS", t) else 0)


def _copy_label(tags: list[str]) -> str:
    """["FHD", "[Live During Events Only]"] -> "FHD · evenemang"."""
    out = []
    for t in tags:
        u = t.strip("[]() ").upper()
        out.append("evenemang" if _EVENT_ONLY.match(u) else "flera ljud" if u.startswith("MULTI")
                   else "reserv" if u in ("B", "BK", "BACKUP", "ALT") else f"reserv {u[-1]}" if re.fullmatch(r"T\d|BK\d", u)
                   else "SkyGo" if u == "SKYGO" else "50 fps" if u in ("P50", "50FPS", "50 FPS") else t.strip("[]() "))
    return " · ".join(dict.fromkeys(out)) or "Standard"


# ---------------------------------------------------------------- one channel on several lists

# With two lists (two providers), a channel that both carry is one channel with copies from both: Kanaler shows
# it once, and the player's change of copy (by hand, or when a stream fails) goes from one list to the other.
# Lists name things differently ("SE: SVT1 FHD" in "Sweden - Nationella", "SW| SVT 1 HD" in "EU | SWEDEN"), so
# across lists a channel is its country and its name without spaces, marks and each list's own spelling. One
# whose country isn't told is joined only when its name is in a single country on the other lists ("Eurosport 1"
# is in several: it stays by itself). What the names alone don't settle, the guide id both lists give it may.
_LAND_WORDS = {
    "se": "se sw swe sv sweden sverige swedish svenska svensk", "no": "no nor norway norge norwegian norsk",
    "dk": "dk den dnk denmark danmark danish dansk", "fi": "fi fin finland suomi finnish", "is": "is isl ic iceland icelandic",
    "uk": "uk gb gbr eng england britain british", "ie": "ie irl ireland irish", "us": "us usa america american",
    "de": "de ger deu germany deutschland german", "fr": "fr fra france french", "es": "es esp spain spanish españa",
    "it": "it ita italy italia italian", "nl": "nl ned nld netherland netherlands nederland holland dutch",
    "be": "be bel belgium belgique belgie", "pl": "pl pol poland polska polish", "pt": "pt por portugal portuguese",
    "at": "at aut austria österreich", "ch": "ch che sh switzerland schweiz suisse swiss",
    "tr": "tr tur turkey türkiye turkiye turkish", "ca": "ca can canada", "au": "au aus australia", "nz": "nz",
    "gr": "gr gre grc greece greek", "al": "al alb albania albanie", "bg": "bg bgr bulgaria", "cz": "cz cze czech czechia",
    "sk": "sk svk slovakia", "hu": "hu hun hungary", "ro": "ro rou romania", "rs": "rs srb serbia srbija",
    "hr": "hr hrv cro croatia hrvatska", "si": "si svn slo slovenia", "ba": "ba bih bosnia", "mk": "mk mkd macedonia makedonia",
    "ua": "ua ukr ukraine", "ru": "ru rus russia", "ee": "ee est estonia", "lv": "lv lva latvia", "lt": "lt ltu lithuania",
    "il": "il isr israel hebrew", "in": "in ind india indian", "pk": "pk pak pakistan", "br": "br bra brazil brasil",
    "mx": "mx mex mexico", "ag": "arg argentina", "co": "col colombia", "cl": "chile", "pe": "peru", "cy": "cy cyp cyprus",
    "mt": "mt mlt malta", "ge": "geo georgia", "am": "arm armenia", "az": "aze azerbaijan", "ir": "irn iran",
    "jp": "jp jpn japan", "cn": "china", "kr": "korea", "th": "th tha thailand", "vn": "vn vietnam", "ph": "ph philippines",
    "id": "indonesia", "my": "malaysia", "bd": "bd bangladesh", "eg": "egy egypt", "ma": "morocco maroc", "za": "za"}
_LAND_OF = {w: land for land, words in _LAND_WORDS.items() for w in words.split()} | {
    "united kingdom": "uk", "united states": "us", "new zealand": "nz", "south africa": "za"}
_NAME_LAND = re.compile(r"^\s*(?:\|([A-Z]{2,3})\||\[([A-Z]{2,3})\]|([A-Z]{2,3})\s*[:|])")
_GROUP_LAND = re.compile(r"^\s*[\[|(]?([A-Za-z]{2,3})[\]|)]?\s*(?:[:|/-]|$)")


def _land(c: dict) -> str:
    """The country a channel belongs to ("se"): the one its group is named for ("Sweden - Sport"), else the
    "SE: …" in its name, else what the group starts with; "" if none tells. (The group first: a list's own
    two letters can mean another country on the next list, "SW" is Sweden on one and Switzerland on another.)"""
    g = (c.get("group") or "").strip()
    whole = country_of(g).lower()
    if whole in _LAND_OF and (len(whole) > 3 or " - " in g):
        return _LAND_OF[whole]
    m = _NAME_LAND.match(c.get("name") or "")
    if m and next(x for x in m.groups() if x).lower() in _LAND_OF:
        return _LAND_OF[next(x for x in m.groups() if x).lower()]
    if whole in _LAND_OF:
        return _LAND_OF[whole]
    m = _GROUP_LAND.match(g)
    if m and m.group(1).lower() in _LAND_OF:
        return _LAND_OF[m.group(1).lower()]
    first = (re.findall(r"[^\W_]+", whole) or [""])[0]
    return _LAND_OF.get(first, "") if len(first) >= 4 else ""  # "Sweden Sport", not "No signal"


# A list that names its groups "EU | SWEDEN CINEMA" gets them as "Sweden - Cinema": one country for the choosing
# of groups and Kanaler's side list, and "EU | SWEDEN SPORT" is then the "Sweden - Sport" another list has.
_REGION = {"EU": "Europe", "AM": "America", "AR": "Arabic", "AF": "Africa", "AS": "Asia"}
_LAND_NAME = {"se": "Sweden", "no": "Norway", "dk": "Denmark", "fi": "Finland", "is": "Iceland", "uk": "United Kingdom",
              "ie": "Ireland", "us": "USA", "de": "Germany", "fr": "France", "es": "Spain", "it": "Italy", "nl": "Netherland",
              "be": "Belgium", "pl": "Poland", "at": "Austria", "ch": "Switzerland", "pt": "Portugal", "ca": "Canada",
              "au": "Australia", "tr": "Türkiye", "nz": "New Zealand", "za": "South Africa"}
_BAR_GROUP = re.compile(r"^\s*([A-Za-z0-9/]{2,5})\s*\|\s*(\S.*?)\s*$")


_SHORT = set("PPV UK USA EFL EPL TNT NBC NFL NBA NHL MLB UFC WWE DAZN ESPN UEFA FIFA EXYU DSTV HBO BBC ITV TV FPS HD FHD UHD VIP MTV RTL PDC".split())


def _words_case(words: list[str]) -> str:
    """"SVENSK HOCKEY PPV" -> "Svensk Hockey PPV": what a list shouts is written as a name, short forms kept."""
    return " ".join(w if w in _SHORT or any(x.isdecimal() for x in w) or not w.isupper() else w.capitalize() for w in words)


def tidy_group(group: str, names: dict | None = None) -> str:
    """"EU | SWEDEN CINEMA" -> "Sweden - Cinema"; a group in any other form stays as it is. `names`: what the
    other lists call a country ({"nl": "Netherland"}), so that one country isn't there under two names."""
    m = _BAR_GROUP.match(group or "")
    if not m or " - " in group:
        return group
    region, rest = m.group(1).upper(), m.group(2)
    words = rest.split()
    low = [w.lower().strip("()[]") for w in words]
    hit = next(((i, 2) for i in range(len(low) - 1) if " ".join(low[i:i + 2]) in _LAND_OF), None) or next(
        ((i, 1) for i, w in enumerate(low) if w in _LAND_OF and (len(w) >= 4 or w in ("uk", "usa"))), None)
    if hit:
        land = _LAND_OF[" ".join(low[hit[0]:hit[0] + hit[1]])]
        words = words[:hit[0]] + words[hit[0] + hit[1]:]
    elif region.lower() in _LAND_OF and region not in _REGION:
        land = _LAND_OF[region.lower()]
    else:
        area = _REGION.get(region, region)
        if len(words) > 1 and words[0].lower() == area.lower():
            words = words[1:]  # "AF | AFRICA SPORT"
        return f"{area} - {_words_case(words)}"
    country = (names or {}).get(land) or _LAND_NAME.get(land) or next(w for w in _LAND_WORDS[land].split() if len(w) >= 4).capitalize()
    return f"{country} - {_words_case(words)}" if words else country


def _country_names(but: str) -> dict:
    """What the lists other than `but` call each country in their "Country - Kind" groups."""
    out = {}
    for g in {c.get("group") or "" for c in channels.values() if c.get("source") != but}:
        if " - " in g and country_of(g).lower() in _LAND_OF:
            out.setdefault(_LAND_OF[country_of(g).lower()], country_of(g))
    return out


# Rows that are no channel: "✦●✦ |SW| SPORTS ✦●✦", "===== Sweden =====".
_DIVIDER = re.compile(r"[✦●★☆■◆♦▬═]{2,}|^\s*[#=*~_-]{3,}.*[#=*~_-]{3,}\s*$|^[\W_]*$")


def _tidy(items: list[dict], sid: str) -> list[dict]:
    """A list's channels as they are kept: without the divider rows, their groups in one form."""
    names, done = _country_names(sid), {}
    out = []
    for c in items:
        if _DIVIDER.search(c.get("name") or ""):
            continue
        g = c.get("group") or ""
        if g not in done:
            done[g] = tidy_group(g, names)
        if done[g] != g:
            c["group"] = done[g]
        if lock.adult_channel(c.get("name") or "", done[g]):
            c["x18"] = True  # for adults: behind the parental lock
        else:
            c.pop("x18", None)
        out.append(c)
    return out


# One channel under each list's own spelling. Words first, then the name written together.
_WORD_AS = {"sports": "sport", "movies": "movie", "films": "film", "documentaries": "documentary", "junior": "jr", "jnr": "jr",
            "xtra": "extra", "docu": "documentary", "geo": "geographic", "nat": "national"}
_NORDIC = {"se", "no", "dk", "fi"}
_KEY_AS = [(None, re.compile(r"^(?:id)?(?:investigationdiscovery|discoveryinvestigation)$|^discoveryid$"), "investigationdiscovery"),
           (None, re.compile(r"^(?:sky)?history2$"), "h2"),
           (None, re.compile(r"^skymovie"), "skycinema"),
           (None, re.compile(r"^skysportnfl(?:action)?$"), "skysportaction"),
           # Viaplay's channels: "Viasat Sport Premium", "Viaplay Sport Premium" and "V Sport Premium" are one
           (_NORDIC, re.compile(r"^(?:viasat|viaplay)(?=sport|film|serie|fotboll|football|motor|golf|vinter|ultra|hockey|fight|crime|classic)"), "v"),
           (_NORDIC, re.compile(r"^vsport(?=vinter|ultra|motor|golf|fotboll|football)"), "v"),
           (_NORDIC, re.compile(r"^vfootball"), "vfotboll"),
           (_NORDIC, re.compile(r"^vsport$"), "vsport1"),
           (_NORDIC, re.compile(r"^aljazeeraenglish$"), "aljazeera"),
           (_NORDIC, re.compile(r"^dwenglish$"), "dw"),
           ({"se"}, re.compile(r"^svtbarnkanalen$"), "svtbarn"),
           ({"se"}, re.compile(r"^svtkunskapskanalen$"), "kunskapskanalen"),
           ({"se"}, re.compile(r"^svt24b$"), "svt24"),
           ({"se"}, re.compile(r"^sjuan7$"), "sjuan"),
           ({"se"}, re.compile(r"^tv4sportlive"), "tv4live"),
           ({"se"}, re.compile(r"^dagensindustri$"), "di"),
           ({"no"}, re.compile(r"^eurosportn$"), "eurosport"),
           ({"no"}, re.compile(r"^max$"), "rex")]
_PLAIN = str.maketrans({"ø": "o", "æ": "ae", "ß": "ss", "đ": "d", "ł": "l"})


def _words(base: str, land: str) -> list[str]:
    """"TV 4 Fakta Sverige" -> ["tv", "4", "fakta"]: a name's words, plain letters, without what only some lists add."""
    plain = "".join(ch for ch in unicodedata.normalize("NFKD", base.lower().translate(_PLAIN)) if not unicodedata.combining(ch))
    words = [_WORD_AS.get(w, w) for w in re.findall(r"[^\W_]+", plain.replace("&", " and ").replace("+", " plus "))]
    while len(words) > 1 and (words[-1] in ("tv", "channel") or (land and _LAND_OF.get(words[-1]) == land)):  # "Eurosport 1 SE", "Axess TV"
        if "".join(words[:-1]).isdecimal():
            break  # "24 TV"
        words.pop()
    return words


def _tight(base: str, land: str) -> str:
    """"tv4 fakta" and "TV 4 Fakta" -> "tv4fakta"; "" for a name too short to tell a channel by."""
    key = "".join(_words(base, land))
    for lands, rx, to in _KEY_AS:
        if lands is None or land in lands:
            key = rx.sub(to, key)
    return key if len(key) >= (2 if land else 3) and not key.isdecimal() else ""


@functools.lru_cache(maxsize=200_000)
def _told(name: str, group: str) -> tuple:
    """What a channel's name and group tell: (the name its copies share, this copy's marks, its country, the name
    as every list would spell it, where this copy comes among them). Kept: the lists are read again every hour
    and nearly all of it is the same."""
    base, tags = copy_tags(name)
    land = _land({"name": name, "group": group})
    return base, tuple(tags), land, _tight(base, land), _mark_rank(tags)


def _says(a: list[str], b: list[str]) -> bool:
    """Whether the shorter name says nothing the longer doesn't ("Sjuan" and "Sjuan 7", "SVT Barn" and "SVT
    Barnkanalen"), numbers agreeing where both have them ("TV4 Live 1" isn't "TV4 Sport Live 2")."""
    small, big = sorted((a, b), key=len)
    na, nb = {w for w in a if w.isdecimal()}, {w for w in b if w.isdecimal()}
    if not small or (na and nb and na != nb):
        return False
    return all(any(x == y or (min(len(x), len(y)) >= 3 and not x.isdecimal() and (x.startswith(y) or y.startswith(x))) for y in big) for x in small)


def _across(fams: list[dict], order: dict, chs: dict) -> list[dict]:
    """Join the families that are one channel on different lists. Each list's own families stay as they are."""
    fams.sort(key=lambda f: order.get(f["first"], 99))  # (stable: every list in its own order, the first list first)
    out, heads, named, loose = [], {}, {}, []
    for f in fams:
        land, key = f["land"], f["key"]
        if not key:
            out.append(f)
        elif not land:
            loose.append((f, key))
        elif (land, key) not in heads:
            heads[(land, key)] = f
            named.setdefault(key, []).append(f)
            out.append(f)
        elif f["first"] == heads[(land, key)]["first"]:
            out.append(f)  # twice on one list (in two groups): two channels, as before
        else:  # (another list's, in however many of its groups: all of them copies of the one channel)
            heads[(land, key)]["src"].add(f["first"])
            heads[(land, key)]["parts"] += f["parts"]
    for f, key in loose:
        found = named.get(key) or []
        if len(found) == 1 and f["first"] != found[0]["first"]:
            found[0]["src"].add(f["first"])
            found[0]["parts"] += f["parts"]
        else:
            out.append(f)
    return _by_guide_id(out, chs)


def _by_guide_id(fams: list[dict], chs: dict) -> list[dict]:
    """Join what is left alone and has one guide id on two lists ("sjuan.se": "Sjuan 7" and "Sjuan"), when one
    name says all the other does. The id alone isn't enough: lists put a wrong one on a channel now and then."""
    by: dict[str, list] = {}
    for f in fams:
        for t in {(chs[cid].get("tvg_id") or "").strip().lower() for part in f["parts"] for _, cid, _ in part} - {""}:
            by.setdefault(t, []).append(f)
    gone = set()
    for fs in by.values():
        if not 2 <= len(fs) <= 4:
            continue  # (an id on many channels tells nothing)
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                if id(a) in gone or id(b) in gone or b["first"] in a["src"] or (a["land"] and b["land"] and a["land"] != b["land"]):
                    continue
                if _says(_words(a["base"], a["land"]), _words(b["base"], b["land"])):
                    a["src"] |= b["src"]
                    a["parts"] += b["parts"]
                    gone.add(id(b))
    return [f for f in fams if id(f) not in gone]


_fam_making = threading.Lock()


def families() -> tuple[dict, dict]:
    """({channel id: id of its family's first copy}, {first copy's id: [(id, label), …] in order}). While they
    are being made again after a list was read, whoever asks gets them as they were: nobody waits for it."""
    if _fam["built"] != _fam["gen"] and _fam_making.acquire(blocking=False):
        try:
            if _fam["built"] != _fam["gen"]:
                _make_families()
        finally:
            _fam_making.release()
    return _fam["of"], _fam["members"]


def _make_families() -> None:
    with _lock:
        gen, chs, srcs = _fam["gen"], dict(channels), list(sources)
    groups: dict[tuple, list] = {}
    for c in chs.values():
        base, tags, land, same, mark = _told(c["name"], c.get("group") or "")
        # (within a group, one channel under two spellings is one too: "V Sport Premium", "Viaplay Sport Premium")
        groups.setdefault((c["source"], c.get("group") or "", land, same or base or c["id"]), []).append(
            ((bool(c.get("drm")), mark, c.get("num") or 0), c["id"], tags, base, same))
    fams = []
    for (sid, _, land, _), fam in groups.items():
        fam.sort()
        fams.append({"first": sid, "src": {sid}, "base": fam[0][3], "land": land, "key": fam[0][4], "parts": [[x[:3] for x in fam]]})
    if len(srcs) > 1:
        fams = _across(fams, {s["id"]: i for i, s in enumerate(srcs)}, chs)
    names = {s["id"]: s.get("name") or "" for s in srcs}
    of, members, spread = {}, {}, {}
    for f in fams:
        # One list's copies in their order; with several lists they take turns (the first list's best, the
        # second list's best, …): when a stream fails, the next one tried comes from another provider.
        rows = sorted((r[0], j, i, cid, tags) for i, part in enumerate(f["parts"]) for j, (r, cid, tags) in enumerate(part))
        first, many = rows[0][3], len(f["src"]) > 1
        members[first] = [(cid, " · ".join(x for x in (_copy_label(tags) if tags else "", names.get(chs[cid]["source"], "")) if x)
                           or "Standard" if many else _copy_label(tags)) for _, _, _, cid, tags in rows]
        for _, _, _, cid, _ in rows:
            of[cid] = first
        if many:
            spread[first] = set(f["src"])
    _fam.update(of=of, members=members, spread=spread, built=gen)


# ---------------------------------------------------------------- a list in use somewhere else

# "One screen at a time": 458 is what a list answers when its connection is in use. When nothing here is using it, that
# is somewhere this server doesn't see (another app, another home). The list is there, so this isn't "down": the viewer
# is told what it is, another list's copy is played where there is one, and nothing is read ahead from it meanwhile.
_IN_USE = re.compile(r"answered (?:429|456|458)\b")
FULL_FOR = 20.0      # s a refusal is believed: whoever presses after that is let through to try
COUNT_EVERY = 45.0   # s between two looks at a list's own count of its connections
COUNT_FOR = 120.0    # s that count is believed
MISCOUNT_FOR = 600.0  # s it isn't asked, when the list gave a stream though its count said it wouldn't
_full: dict[str, float] = {}     # list -> until when it is taken to be in use elsewhere, because it refused a stream
_counted: dict[str, float] = {}  # list -> the same, by its own count (only what is suggested and which copy goes by this)
_looked: dict[str, float] = {}   # list -> when its count was last asked for
_ours: dict[str, float] = {}     # list -> when it last gave this server a stream
reading: list = []               # called with a list's id: whether a film of it is being read here now


def ours(sid: str, within: float = 30.0) -> bool:
    """Whether the connection a list counts can be this server's own, in use or left a moment ago."""
    if any(f(sid) for f in list(reading)):
        _ours[sid] = time.time()
    return time.time() - _ours.get(sid, 0.0) < within


def note_full(sid: str) -> None:
    if sid:
        if not full(sid):
            log.warning("playlist %s is in use somewhere else", next((s.get("name") for s in sources if s["id"] == sid), sid))
        _full[sid] = time.time() + FULL_FOR


def opened(sid: str) -> None:
    """The list gave a stream: it is free, or this server has it."""
    now = time.time()
    _ours[sid] = now
    _full.pop(sid, None)
    if _counted.pop(sid, 0.0) > now:
        _looked[sid] = now + MISCOUNT_FOR


def _refused_ahead(cid: str, e: Exception) -> None:
    """A read ahead failed: when the list said that it is in use, and not by this server, that is noted."""
    sid = list_of(cid)
    if _IN_USE.search(str(getattr(e, "detail", ""))) and not ours(sid):
        note_full(sid)


def full(sid: str) -> bool:
    """It refused a stream just now because it is in use somewhere else."""
    return _full.get(sid, 0.0) > time.time()


def away(sid: str) -> bool:
    """Nothing can be played from this list just now: it isn't answering, or it is in use somewhere else."""
    return down(sid) or full(sid) or _counted.get(sid, 0.0) > time.time()


def all_away() -> tuple:
    return tuple(s["id"] for s in sources if away(s["id"]))


def _count(src: dict) -> None:
    sid = src["id"]
    try:
        r = _get(f"{_xtream_base(src)}/player_api.php", params={"username": src["username"], "password": src["password"]}, timeout=8)
        u = loose.read(r.content)["user_info"]
        used, most = int(u["active_cons"]), int(u["max_connections"])
    except Exception as e:  # (said by its kind only: the address has the password in it)
        log.info("playlist %s: its connections weren't told (%s)", src.get("name"), type(e).__name__)
        return
    if used >= most > 0 and not ours(sid, 60):
        _counted[sid] = time.time() + COUNT_FOR
    else:
        _counted.pop(sid, None)


def look(wait: float = 0.6) -> None:
    """Ask the lists how many of their connections are in use, for what the start page suggests. Behind the answer,
    but the first time in a while it is waited for a moment: otherwise what can't play is shown, and then taken away."""
    now, begun, old = time.time(), [], False
    for s in list(sources):
        last = _looked.get(s["id"], 0.0)
        if s.get("kind") != "xtream" or now - last < COUNT_EVERY:
            continue
        _looked[s["id"]], old = now, old or now - last > COUNT_FOR
        t = threading.Thread(target=_count, args=(s,), daemon=True, name="iptv-count")
        t.start()
        begun.append(t)
    for t in begun if old else []:
        t.join(max(0.0, now + wait - time.time()))


# ---------------------------------------------------------------- a list that isn't answering

# What a player is told to skip while another list has the channel. A list counts as down when two of its
# channels in a row failed (or the same one twice without any connection), until one of them answers again;
# after five minutes one stream is let through to try it.
DOWN_FOR = 300.0
_health: dict[str, dict] = {}  # list id -> {"bad": {channel id: when}, "hard": times no connection, "until", "tripped"}


def _note(cid: str, ok: bool, hard: bool = False) -> None:
    c = channels.get(cid)
    if c:
        note_list(c["source"], cid, ok, hard)


def note_list(sid: str, cid: str, ok: bool, hard: bool = False) -> None:
    """A list answered (or didn't) for `cid`: a channel, a film, or its catalogue."""
    now = time.time()
    h = _health.setdefault(sid, {"bad": {}, "hard": 0, "until": 0.0, "tripped": False})
    if ok:
        opened(sid)
        if h["tripped"]:
            log.info("playlist %s answers again", next((s.get("name") for s in sources if s["id"] == sid), sid))
        if h["tripped"] or h["bad"] or h["hard"]:
            h.update(bad={}, hard=0, until=0.0, tripped=False)
        return
    h["bad"] = {k: t for k, t in h["bad"].items() if now - t < 600} | {cid: now}
    if hard:  # (two with no connection count together only within ten minutes, like two channels)
        h["hard"] = (h["hard"] if now - h.get("hard_at", 0.0) < 600 else 0) + 1
        h["hard_at"] = now
    if h["tripped"] or len(h["bad"]) >= 2 or h["hard"] >= 2:
        if now >= h["until"]:
            log.warning("playlist %s isn't answering: for %d min its channels play from another list where there is one",
                        next((s.get("name") for s in sources if s["id"] == sid), sid), DOWN_FOR // 60)
        h.update(tripped=True, until=now + DOWN_FOR)


def down(sid: str) -> bool:
    h = _health.get(sid)
    return bool(h and time.time() < h["until"])


def _for_event(c: dict) -> bool:
    """A channel made for one event, with its start in its name."""
    name = c.get("name") or ""
    return bool(_EVENT_NAME.match(name) or re.search(r"\b20\d\d-\d\d-\d\d \d\d:\d\d:\d\d\)?\]?\s*$", name))


def _asked(cid: str, fetch):
    """Ask a channel's list for something, noting whether it answered. 429: the list is in use somewhere else."""
    sid, tries = list_of(cid), 0
    while True:
        if full(sid):  # (the player's next asks cost the list nothing)
            raise HTTPException(429, "Its list is in use elsewhere.")
        try:
            out = fetch()
            break
        except NotSending:
            raise  # (the list is there: it is the channel that is silent)
        except (HTTPException, httpx.HTTPError) as e:
            if not _IN_USE.search(str(getattr(e, "detail", ""))):
                _not_given(cid, e)
                raise
        tries += 1
        if tries < 3 and ours(sid):  # (what this home played a moment ago can still be counted)
            time.sleep(2)
        else:
            note_full(sid)
    _note(cid, True)
    return out


def _not_given(cid: str, e: Exception) -> None:
    if "answered 407" in str(getattr(e, "detail", "")) and _for_event(channels.get(cid) or {}):
        return  # (no pictures from that match, which most of them never have: two such had the whole list left alone for five minutes)
    _note(cid, False, hard=isinstance(e, httpx.TransportError))


def family_of(cid: str) -> str:
    return families()[0].get(cid, cid)


def default_groups() -> list[str]:
    """Swedish and Norwegian channels, and British sport."""
    groups = {c.get("group") or "Övrigt" for c in channels.values()}
    return sorted(g for g in groups if country_of(g) in ("Sweden", "Norway", "Sverige", "Norge")
                  or (country_of(g) == "United Kingdom" and UK_SPORT.search(g)))


# One set of categories for every list. Each list names its groups its own way ("Sweden - Barn", "EU | SWEDEN
# KIDS"): a group is a country and one of these kinds, so "Sverige: Barn" can be chosen once, for every list.
KINDS = [("allmant", "Allmänt"), ("sport", "Sport"), ("film", "Film och serier"), ("barn", "Barn"), ("nyheter", "Nyheter"),
         ("dok", "Dokumentär och livsstil"), ("musik", "Musik"), ("underh", "Underhållning"), ("regional", "Regionalt"),
         ("radio", "Radio"), ("vuxet", "Vuxet"), ("ovrigt", "Tjänster och övrigt")]
_KIND_RULES = [(k, re.compile(rx, re.I)) for k, rx in (
    ("sport", r"sport|spor\b|deport|desporto|urheilu|dazn|espn|bein|\bflo\b|ppv|event|hockey|\bn[hb]l\b|\bnba\b|\bnfl\b|ncaa|\bmi?lb\b|\bf1\b|motogp"
              r"|\bufc\b|uefa|\befl\b|league|\bliga|ligue|championship|bandy|handboll|padel|fanseat|red button|veikkaus|leijonat|victory\+|\bbtn\b"
              r"|triller|golf|tennis|fight|boxing|\bwwe\b|racing|cricket|rugby|football|fotboll|soccer|\bsbl\b|\bess play|ettan|allsvenskan|viaplay"
              r"|tv2 play|play tv2|tv4 play|telia play|direktesport|\btod\b|liiga|ligaen|matsi|\becb\b|spfl|gaago|matchroom|\bpdc\b|dart"
              r"|laliga|bundesliga|\bmls\b|\bwnba\b|\bahl\b|formula|nascar|indycar|rally|wrestling|cycling|biathlon|motor"),
    ("barn", r"kids|\bbarn|\bbørn|enfant|children|infantil|kinder|lapset|dzieci|bambini|cartoon|junior|jeunesse|çocuk"),
    ("film", r"cinema|\bcine\b|movie|film|sinema|κινηματογραφος|serie|dizi|elokuva|sarjat|\bhbo\b|netflix|blackbox|box office|\bkino"),
    ("nyheter", r"news|nyhet|nyhed|uutiset|notici|nachricht|actualit|haber|\binfo\b"),
    ("dok", r"docu|dokument|livsstil|lifestyle|discovery|nature|wissen|culture|kultur|histor|belgesel"),
    ("radio", r"radio"),
    ("musik", r"musi[ickq]|müzik|muzyka"),
    ("underh", r"entert|viihde|entart|underh|divertis|entreten|unterhalt|rozrywk|variety|\bshow"),
    ("regional", r"regional|lokal|local|autonómic|vlaanderen|wallonie"),
    ("allmant", r"^$|general|kansallis|gjeneral|nation|nasjon|\bfta\b|\bgeral\b|^(?:u?hd|fhd|4k|sd)$|terrestr|public"))]
_FLAG_AS = {"uk": "gb", "ag": "ar"}  # (our own short names for two countries)
_kinds_of: dict[str, str] = {}       # group -> "Country|kind", for every group there is (emptied when the lists change)


def kind_of(group: str) -> str:
    """"Sweden - Barn" and "Sweden - Kids" -> "barn"; "Sweden" -> "allmant"; a service's own name -> "ovrigt"."""
    if lock.adult_group(group):
        return "vuxet"
    rest = group.split(" - ", 1)[1].strip() if " - " in group else ""
    return next((k for k, rx in _KIND_RULES if rx.search(rest)), "ovrigt")


def flag_of(country: str) -> str:
    """The two letters of a country's flag ("Sweden" -> "se"), "" for what isn't a country ("VIP", "Arabic")."""
    code = _LAND_OF.get(country.lower(), "")
    return _FLAG_AS.get(code, code)


def _group_kinds() -> dict[str, str]:
    if not _kinds_of:
        for g in {c.get("group") or "Övrigt" for c in list(channels.values())}:
            _kinds_of[g] = f"{country_of(g)}|{kind_of(g)}"
    return _kinds_of


def chosen_groups() -> set[str]:
    """The groups Kanaler shows: those picked one by one, and every group of a chosen country's kind
    ("Sweden|sport"), whichever list it comes from, but for those taken out of it by hand."""
    g = prefs.get("groups")
    out = set(default_groups() if g is None else g)
    kinds = prefs.get("kinds")
    if kinds:
        want = set(kinds)
        out |= {name for name, ck in _group_kinds().items() if ck in want}
    return out - set(prefs.get("skip") or ())


def save_prefs() -> None:
    disk.write(PREFS_FILE, prefs, indent=1)


# ---------------------------------------------------------------- API

async def _guard(request: Request) -> None:
    """A channel for adults isn't there for a device that hasn't entered the code: not its page, not its stream."""
    c = channels.get(request.path_params.get("cid") or "")
    if c and lock.hidden(c.get("x18")):
        raise HTTPException(404, "No such channel.")


router = APIRouter(dependencies=[Depends(_guard)])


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
    if away(src["id"]) and not down(src["id"]):
        out["full"] = True  # (in use somewhere else)
    if len(sources) > 1:
        families()
        out["shared"] = sum(1 for on in _fam["spread"].values() if src["id"] in on)  # channels another list has too
        out["down"] = down(src["id"])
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
        disk.write_text(DIR / f"{src['id']}.m3u", body.content)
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
        _health.pop(sid, None)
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


@functools.lru_cache(maxsize=100_000)
def _short(name: str) -> str:
    return _strip(name)[0]


def _brief(c: dict, now: float) -> dict:
    gid = _guide_id(c["id"])
    cur, nxt = now_next(gid, now)
    copies = families()[1].get(c["id"]) or []
    out = {"id": c["id"], "name": _short(c["name"]), "logo": logo_of(c),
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


_picked: dict = {}  # (the lists and the choice, which list, the device's own extra channels) -> the ids of its list
_seek = {"at": None, "gen": None, "plain": [], "ids": [], "index": None}
_seek_lock = threading.Lock()


def _seek_ids(q: str, now: float, most: int = 0) -> list[str] | None:
    """The channels whose name, group or programme now holds every word of q (None: q has no words), in the
    lists' order. One search in one text: made again each minute, as the programmes are part of it.
    most: no more than that many (a single letter is in 60 000 names: the first of them are what is shown)."""
    words = quick.fold(q).split()
    if not words:
        return None
    with _seek_lock:
        gen = (_fam["gen"], id(channels), len(channels))
        if _seek["gen"] != gen:
            order = {s["id"]: i for i, s in enumerate(sources)}
            _seek.update(gen=gen, plain=[(c["id"], quick.fold(f"{clean_name(c['name'])} {c.get('group') or ''}"))
                                         for c in sorted(list(channels.values()), key=lambda c: (order.get(c["source"], 99), c.get("num") or 0))])
        at = (gen, len(guide), int(now // 60))
        if _seek["at"] != at and _seek["index"] is not None and _seek["at"][0] == gen and not _seek.get("making") and not _seek_now.get():
            _seek["making"] = True  # only the minute is new: the last minute's answers, and this one's is made behind it
            quick.later(_seek_again, q, now)
        elif _seek["at"] != at:
            of, on, lines = families()[0], {}, []
            for gid in list(guide):  # a channel's own programme, else that of another copy of it
                cur = now_next(gid, now)[0]
                if cur:
                    on[gid] = t = quick.fold(cur[2])
                    on.setdefault("fam " + of.get(gid, gid), t)
            for cid, s in _seek["plain"]:
                t = on.get(cid) or on.get("fam " + of.get(cid, cid))
                lines.append(f"{s} {t}" if t else s)
            _seek.update(at=at, ids=[r[0] for r in _seek["plain"]], index=quick.Index(lines), making=False)
        ids, index = _seek["ids"], _seek["index"]
    return [ids[i] for i in index.find(words, most)]


_seek_now: contextvars.ContextVar[bool] = contextvars.ContextVar("seek_now", default=False)


def _seek_again(q: str, now: float) -> None:
    mark = _seek_now.set(True)
    try:
        _seek_ids(q, now)
    except Exception:
        log.exception("the channel search could not be made again")
        _seek["making"] = False
    finally:
        _seek_now.reset(mark)


def _list_ver() -> tuple:
    """What the channel lists are made from: the lists as read and joined, their order, and what is chosen."""
    return (_fam["gen"], _fam["built"], tuple(s["id"] for s in sources), json.dumps(prefs, sort_keys=True, default=str), len(guide))


@router.get("/api/iptv/channels")
def _channels(request: Request, source: str = "", pick: int = 0, also: str = "", q: str = "", limit: int = 0):
    if q:  # (a search is quick as it is, and is asked once)
        return api_channels(source, pick, also, q, limit)
    # (the page sends its favourites and last channels in the order they were played: the same ones are the same list)
    also = ",".join(sorted({x for x in also.split(",") if x}))
    if _seek["gen"] != (_fam["gen"], id(channels), len(channels)) and not _seek.get("making"):
        _seek["making"] = True  # the list is being looked at: what a search in it needs is made meanwhile
        quick.later(_seek_again, "x", time.time())
    return quick.answer(request, ("channels", source, pick, also, limit, lock.is_open()), _list_ver(),
                        lambda: api_channels(source, pick, also, "", limit), fresh=15,
                        keep=quick.WARM_FOR if pick else 120, warm=60 if pick else 0, ver=_list_ver,
                        owner=(lock.who.get(), source, limit) if pick else None)  # (it says what is on now: the chosen channels are kept at hand)


def api_channels(source: str = "", pick: int = 0, also: str = "", q: str = "", limit: int = 0):
    """Channels, in playlist order. pick=1: only the chosen groups (plus the ids in `also`, e.g.
    favourites from other groups). q: a search in every channel's name, group and programme."""
    now = time.time()
    order = {s["id"]: i for i, s in enumerate(sources)}
    of, _ = families()
    most = limit * 8 if q and limit and not pick else 0  # (a search shows its first `limit`: no need to find them all)
    found = _seek_ids(q, now, most) if q else None  # (None also for a search with no word in it, " " or "´": every channel)
    memo = None if q else (_list_ver(), source, pick, also, lock.is_open())
    kept = _picked.get(memo) if memo else None

    def fits(c):
        return (not source or c["source"] == source) and of.get(c["id"], c["id"]) == c["id"] and not lock.hidden(c.get("x18"))
    base_memo = (memo[0], source, pick, "", memo[4]) if memo and pick else None
    base = _picked.get(base_memo) if base_memo and kept is None else None
    if kept is not None:  # (which channels the list holds changes only with the lists and the choice: not looked through again)
        cs = [channels[x] for x in kept if x in channels]
    elif base is not None:
        cs = []  # (the chosen ones are known: see below)
    else:
        cs = [c for c in (channels.values() if found is None else [channels[x] for x in found if x in channels]) if fits(c)]
        if most and found is not None and len(found) >= most and len(cs) < limit:  # (too few of the first were shown ones: all of them, then)
            cs = [c for c in [channels[x] for x in _seek_ids(q, now) if x in channels] if fits(c)]
    if pick and kept is None:
        # The chosen groups' channels are the same for every device; a device's favourites and last channels are
        # added to them. So a channel played for the first time doesn't mean going through all 60 000 again.
        if base is None:
            want, spread = chosen_groups(), _fam["spread"]

            def wanted(c):  # (a channel on two lists: chosen if either list's group is)
                return (c.get("group") or "Övrigt") in want or (
                    c["id"] in spread and any((channels[m].get("group") or "Övrigt") in want for m, _ in families()[1][c["id"]] if m in channels))
            chosen = [c for c in cs if wanted(c)]
            if base_memo and also:
                if len(_picked) >= 12:
                    _picked.pop(next(iter(_picked)))
                _picked[base_memo] = [c["id"] for c in chosen]
        else:
            chosen = [channels[x] for x in base if x in channels]
        have = {c["id"] for c in chosen}
        extra = {of.get(x, x) for x in also.split(",")} if also else set()
        cs = chosen + [channels[x] for x in extra if x in channels and x not in have and fits(channels[x])]
    cs.sort(key=lambda c: (order.get(c["source"], 99), c.get("num") or 0))
    if memo and kept is None:
        if len(_picked) >= 12:
            _picked.pop(next(iter(_picked)))
        _picked[memo] = [c["id"] for c in cs]
    if limit:
        cs = cs[:limit]
    moved = {x: of[x] for x in also.split(",") if x in of and of[x] != x} if also else {}
    shown = [_brief(c, now) for c in cs]
    return {"sources": [_public(s) for s in sources], "channels": shown, "total": len(channels),
            "custom": prefs.get("groups") is not None or bool(prefs.get("kinds")), "moved": moved,
            "flags": {k: f for k in {country_of(c["group"]) for c in shown} for f in [flag_of(k)] if f}}


# ---------------------------------------------------------------- channel logos, from this PC
# A list's logos lie on a couple of dozen servers of others, some of them gone: every device asked each of them,
# each time. Now a logo is fetched once (the first to ask for it is sent to where it lies, as before, while it is
# fetched), kept in data/iptv/logos and served from here; one that can't be had is not asked for again that day.

LOGOS = DIR / "logos"
_LOGO_KINDS = ((b"\x89PNG", "png", "image/png"), (b"\xff\xd8", "jpg", "image/jpeg"), (b"GIF8", "gif", "image/gif"), (b"RIFF", "webp", "image/webp"))
_logo_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="logo")
_logo_at: dict[str, tuple[Path, str]] = {}  # a logo's mark -> (its file, its kind)
_no_logo: dict[str, float] = {}             # -> when it couldn't be had
_logo_asked: set[str] = set()


@functools.lru_cache(maxsize=100_000)
def _logo_mark(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:20]


def logo_of(c: dict) -> str:
    """Where the app gets a channel's logo: from here ("" without one)."""
    url = c.get("logo") or ""
    if not url.startswith(("http://", "https://")):
        return ""
    mark = _logo_mark(url)
    if time.time() - _no_logo.get(mark, 0) < 86400:
        return ""  # asked for and not there (a day ago at most): the app draws the channel's name, and doesn't ask again
    return f"/api/iptv/logo/{c['id']}?v={mark[:6]}"


def _logo_find(mark: str) -> tuple[Path, str] | None:
    for _, ext, kind in _LOGO_KINDS + ((b"", "svg", "image/svg+xml"),):
        f = LOGOS / f"{mark}.{ext}"
        if f.exists():
            _logo_at[mark] = (f, kind)
            return _logo_at[mark]
    return None


def _logo_gone(mark: str) -> bool:
    if mark not in _no_logo:
        hit = kept.get("nologo:" + mark)
        _no_logo[mark] = hit[0] if hit else 0.0
    return time.time() - _no_logo[mark] < 86400


def _logo_fetch(url: str, mark: str) -> None:
    try:
        data, until = b"", time.monotonic() + 15
        with net.stream("GET", url, timeout=8, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as r:
            r.raise_for_status()
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > 1_500_000:
                    raise ValueError("too big for a logo")
                if time.monotonic() > until:  # (a host sending a few bytes now and then would hold a fetcher for hours)
                    raise ValueError("too slow for a logo")
        kind = next(((ext, k) for magic, ext, k in _LOGO_KINDS if data.startswith(magic)), None)
        if not kind and b"<svg" in data[:800].lower():
            kind = ("svg", "image/svg+xml")
        if not kind:
            raise ValueError("not a picture")
        LOGOS.mkdir(parents=True, exist_ok=True)
        f = LOGOS / f"{mark}.{kind[0]}"
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(f)
        _logo_at[mark] = (f, kind[1])
    except Exception:  # gone, slow, or no picture: the channel is shown by its name
        _no_logo[mark] = time.time()
        kept.put("nologo:" + mark, 1)
    finally:
        _logo_asked.discard(mark)


@router.get("/api/iptv/logo/{cid}")
def api_logo(cid: str):
    c = channels.get(cid)
    url = (c or {}).get("logo") or ""
    if not c or lock.hidden(c.get("x18")) or not url.startswith(("http://", "https://")):
        raise HTTPException(404)
    mark = _logo_mark(url)
    hit = _logo_at.get(mark) or _logo_find(mark)
    if hit:  # (shown as a picture only, never as a page of this site)
        return FileResponse(hit[0], media_type=hit[1], headers={"Cache-Control": "public, max-age=604800", "X-Content-Type-Options": "nosniff",
                                                                "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"})
    if _logo_gone(mark):  # (the browser keeps the "no" too: it doesn't ask again each time the channels are shown)
        raise HTTPException(404, headers={"Cache-Control": "public, max-age=43200"})
    if mark not in _logo_asked:
        _logo_asked.add(mark)
        _logo_pool.submit(_logo_fetch, url, mark)
    return RedirectResponse(url, 307, headers={"Cache-Control": "no-store"})


FLAGS = DIR / "flags"
_no_flag: dict[str, float] = {}  # code -> when asking for it failed


@router.get("/api/iptv/flag/{code}")
def api_flag(code: str):
    """A country's flag as a small picture: fetched once from flagcdn.com (only the two letters are sent) and kept."""
    if not re.fullmatch(r"[a-z]{2}", code):
        raise HTTPException(404)
    f = FLAGS / f"{code}.png"
    if not f.exists():
        if time.time() - _no_flag.get(code, 0) < 3600:
            raise HTTPException(404)
        try:
            r = net.get(f"https://flagcdn.com/w80/{code}.png", timeout=10, follow_redirects=True)
            r.raise_for_status()
            FLAGS.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(r.content)
            tmp.replace(f)
        except (httpx.HTTPError, OSError):
            _no_flag[code] = time.time()
            raise HTTPException(404)
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "public, max-age=2592000"})


_countries: dict = {"for": None, "list": []}


def _prefs_countries() -> list[dict]:
    """The countries and their groups, with how many channels each has: counted once for the lists as they are
    (62 000 channels take 50 ms to count, each time the chooser was opened)."""
    mark = (_fam["gen"], id(channels), len(channels), tuple(s["id"] for s in sources), lock.is_open())
    if _countries["for"] == mark:
        return _countries["list"]
    count: dict[str, int] = {}
    order, where = {s["id"]: i for i, s in enumerate(sources)}, {}
    for c in channels.values():
        if lock.hidden(c.get("x18")):
            continue
        g = c.get("group") or "Övrigt"
        count[g] = count.get(g, 0) + 1
        where.setdefault(g, set()).add(order.get(c["source"], 0))
    by: dict[str, list] = {}
    for g, n in count.items():  # ("lists": which of the lists have the group, when there are several)
        by.setdefault(country_of(g), []).append({"name": g, "count": n, "kind": kind_of(g), "lists": sorted(where[g])})
    first = ["Sweden", "Norway", "United Kingdom", "Denmark", "Finland"]
    countries = sorted(by.items(), key=lambda kv: (first.index(kv[0]) if kv[0] in first else 99, not flag_of(kv[0]), -sum(x["count"] for x in kv[1])))
    out = [{"name": k, "label": COUNTRY_SV.get(k, k), "flag": flag_of(k), "count": sum(x["count"] for x in v),
            "groups": sorted(v, key=lambda x: x["name"])} for k, v in countries]
    _countries.update({"for": mark, "list": out})
    return out


@router.get("/api/iptv/prefs")
def api_prefs():
    """What can be chosen (countries and their groups, film and series categories) and what is chosen."""
    from . import iptv_vod  # noqa: films and series register themselves there
    custom = prefs.get("groups") is not None
    return {"groups": sorted(prefs["groups"] if custom else default_groups()), "custom": custom,
            "kinds": sorted(prefs.get("kinds") or []), "skip": sorted(prefs.get("skip") or []),
            "kind_names": [{"key": k, "label": label} for k, label in KINDS], "lists": [s.get("name") or "" for s in sources],
            "countries": _prefs_countries(),
            "vod": iptv_vod.chosen_cats(shown=True), "vod_cats": iptv_vod.all_cats()}


class PrefsIn(BaseModel):
    groups: list[str] | None = None
    kinds: list[str] | None = None   # "Sweden|sport": every group of that kind in that country
    skip: list[str] | None = None    # groups left out of a chosen kind
    vod: list[str] | None = None
    reset_groups: bool = False
    reset_vod: bool = False


@router.put("/api/iptv/prefs")
def api_set_prefs(body: PrefsIn):
    from . import iptv_vod  # noqa
    if body.groups is not None:
        # (a locked device isn't shown the groups for adults, so it can't have meant to take them away)
        kept = {g for g in prefs.get("groups") or [] if lock.hidden(lock.adult_group(g))}
        prefs["groups"] = sorted(set(body.groups) | kept)
    if body.kinds is not None:
        kept = {k for k in prefs.get("kinds") or [] if k.endswith("|vuxet") and not lock.is_open()}
        prefs["kinds"] = sorted({k for k in body.kinds if "|" in k} | kept)
    if body.skip is not None:
        prefs["skip"] = sorted(set(body.skip))
    if body.vod is not None:
        kept = [k for k in prefs.get("vod") or [] if lock.hidden(lock.adult_group(k))]
        prefs["vod"] = list(dict.fromkeys([k for k in body.vod if _VOD_CAT.match(k)] + kept))
    if body.reset_groups:
        for k in ("groups", "kinds", "skip"):
            prefs.pop(k, None)
    if body.reset_vod:
        prefs.pop("vod", None)
    save_prefs()
    return api_prefs()


@router.get("/api/iptv/channel/{cid}")
def api_channel(cid: str, play: int = 0, mp4: int = 0):
    """play: the player is opening it now (and not just asking what it shows). mp4=2: on a TV."""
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
    fam = {x["id"] for x in out["copies"]} | {cid}
    lists = {channels[x]["source"] for x in fam if x in channels}
    taken = {s for s in lists if in_use(s, but=fam)}  # a film or another channel is playing from it on another screen
    bad = {x["id"] for x in out["copies"] if x["id"] in channels and (away(channels[x["id"]]["source"]) or channels[x["id"]]["source"] in taken)}
    if bad and len(bad) < len(out["copies"]):  # a list isn't answering or is taken, and another has the channel: its copies come last
        out["copies"] = [x for x in out["copies"] if x["id"] not in bad] + [x | {"down": True} for x in out["copies"] if x["id"] in bad]
        if cid in bad:
            out["instead"] = next((x["id"] for x in out["copies"] if not x["drm"] and x["id"] not in bad), None)
            out["taken"] = c["source"] in taken and not down(c["source"])
            out["elsewhere"] = not out["taken"] and not down(c["source"])
    if c["source"] in taken and not out.get("instead"):  # no other list has it: playing it here ends that there
        out["busy"] = name_of(used_by(c["source"], but=fam)) or "något annat"
    elif full(c["source"]) and not out.get("instead"):  # in use somewhere else, and no other list has it: said as it is
        out["full"] = True
    # Another screen is on this very channel (or match), by another copy from the same list: this one joins it there.
    # A second copy would be a second connection, which the list doesn't give.
    now = time.time()
    same = next((k for k in fam if k != cid and k in channels and channels[k]["source"] == c["source"]
                 and now - _using.get(k, 0) < 15 and watched_by_others(k)), None)
    if same and not out.get("instead"):
        out["instead"], out["same"], out["busy"] = same, True, name_of(same)
    if play and not c.get("drm") and not out.get("instead") and not out.get("busy") and not out.get("full") \
            and time.time() - _not_hls.get(cid, 0) > NOT_HLS:
        _pressed[c["source"]] = cid
        claim(cid)  # (here, where it is known which device asks: a film it has just left stops at once, see film_yield)
        going = _ahead_begin(cid)  # (None: the pointer rested on it, and it is being asked for already)
        if going is not None:  # (a thread of its own: the read-ahead pool may be full of pieces that are slow to come)
            try:
                threading.Thread(target=_play_ahead, args=(cid, going, mp4), daemon=True, name="play-ahead").start()
            except Exception:
                _ahead_end(cid, going)
    return out


def _playlist_response(text: str) -> PlainTextResponse:
    return PlainTextResponse(text, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- read ahead
# When the pointer rests on a channel, its playlist and the pieces the player starts with are fetched then,
# so pressing it shows the picture at once instead of after ~3 s of asking the provider.
_ahead_pl: dict[str, tuple[float, str, str]] = {}   # cid -> (when, playlist text, its final address)
_ahead_seg: dict[str, tuple[float, Future]] = {}    # provider address of a piece -> (when, its bytes)
_ahead_lock = threading.Lock()
_ahead_pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="iptv-ahead")  # pieces (two for each start)
# (Questions for channels a marker rests on have threads of their own: a channel its list has to start first hangs for
# 11 s, and four of those rested on in turn held up every piece of the channel then chosen.)
_warm_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="iptv-warm")
AHEAD_TEXT = 4.0     # a live playlist this fresh is served as it is
AHEAD_ADDR = 25.0    # within this, the provider's final address is asked directly (it lasts ~30-90 s)
AHEAD_SEG = 45.0


# A list gives one connection, so a channel's playlist is asked for ahead by one at a time: the pointer resting on
# it (warm_channel) or the press (_play_ahead), never both, and the player's own request waits for that answer.
_ahead_going: dict[str, threading.Event] = {}  # channel -> set when its playlist, asked for ahead, is here (or isn't)
_pressed: dict[str, str] = {}                  # list -> the channel of it last chosen to play
_not_hls: dict[str, float] = {}                # channel -> when its address was found to be the stream itself
NOT_HLS = 60  # s that is believed: long enough that one start asks once, short enough that a wrong answer passes


def _ahead_begin(cid: str) -> threading.Event | None:
    """Say that this channel is being asked for ahead; None when it already is."""
    with _ahead_lock:
        if cid in _ahead_going:
            return None
        ev = _ahead_going[cid] = threading.Event()
        return ev


def _ahead_end(cid: str, ev: threading.Event) -> None:
    with _ahead_lock:
        if _ahead_going.get(cid) is ev:
            del _ahead_going[cid]
    ev.set()


def _play_ahead(cid: str, going: threading.Event, mp4: int = 0) -> None:
    """The player said it is opening this channel: its playlist is asked for now, and its first pieces begin to
    come. A TV needs most of a second from the press until its own first request (it builds the player first),
    and a channel's playlist takes the provider 0.7 s: that second is not waited out twice."""
    try:
        c = channel(cid)
        with _ahead_lock:
            hit = _ahead_pl.get(cid)
        if hit and time.time() - hit[0] < AHEAD_TEXT:
            return
        # (Another channel of the list may still be being asked for: that isn't waited for. Both lists answer one
        # question while another hangs, and playing one channel then the next costs nothing: measured 21 Dec 2026.)
        chosen = lambda: _pressed.get(c["source"]) == cid  # noqa: E731 (another channel of the list was chosen since)
        if not chosen():
            return
        _channel_ahead[0] = time.time()  # (a film read ahead gives way to it)
        claim(cid)
        text, final = _fetch_playlist(c["url"], c["headers"])
        if text is None:
            _not_hls[cid] = time.time()  # the stream itself: it starts when asked, and isn't asked about again here
            return
        now = time.time()
        with _ahead_lock:
            _ahead_pl[cid] = (now, text, final)
        if chosen():
            _segs_ahead(text, final, c["headers"], now, still=chosen, parts=cid if mp4 == 2 else "")
    except Exception as e:
        _refused_ahead(cid, e)
        log.info("%s: not asked ahead (%s)", cid, type(e).__name__)  # (the player asks itself, and says what was wrong)
    finally:
        _ahead_end(cid, going)


def _fetch_bytes(url: str, headers: dict) -> bytes:
    with net.client(headers=_headers(headers), follow_redirects=True, timeout=20) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.content


def _fetch_flow(url: str, headers: dict, flow: _Flow) -> bytes:
    """The same, with what has arrived so far put in `flow` as it comes (see _arriving)."""
    flow.begun = True
    try:
        with net.client(headers=_headers(headers), follow_redirects=True, timeout=20) as c:
            with c.stream("GET", url) as r:
                r.raise_for_status()
                for chunk in r.iter_bytes(1 << 16):
                    flow.add(chunk)
    except BaseException as e:
        flow.end(e)
        raise
    flow.end()
    return b"".join(flow.parts)


def warm_channel(cid: str, mp4: int = 0) -> None:
    c = channel(cid)
    if c.get("drm") or busy(but=cid) or time.time() - _using.get(cid, 0) < 15 or away(c["source"]):
        return  # (nothing to be had from its list now; reading ahead would cut off what is playing; and what is playing here needs none)
    _channel_ahead[0] = time.time()  # (a film read ahead gives way to it)
    claim(cid)
    with _ahead_lock:
        hit = _ahead_pl.get(cid)
    if hit and time.time() - hit[0] < AHEAD_TEXT:
        return
    if time.time() - _not_hls.get(cid, 0) < NOT_HLS:
        return
    going = _ahead_begin(cid)
    if going is None:
        return  # (it was pressed meanwhile, and is being asked for)
    try:
        text, final = _fetch_playlist(c["url"], c["headers"])
        if text is None:
            _not_hls[cid] = time.time()
            return  # not HLS: it would need ffmpeg and a connection of its own, so it starts when asked
        opened(c["source"])
        now = time.time()
        with _ahead_lock:
            _ahead_pl[cid] = (now, text, final)
        _segs_ahead(text, final, c["headers"], now, cid, parts=cid if mp4 == 2 else "")
    finally:
        _ahead_end(cid, going)


_first_ask: dict[str, float] = {}  # playlist (channel or variant) -> when the player last read it


def _starting(key: str) -> bool:
    """The player reads this playlist for the first time in a while (not one of its reloads every few s)."""
    now = time.time()
    with _ahead_lock:
        last = _first_ask.get(key, 0.0)
        _first_ask[key] = now
    return now - last > 30


def _not_again() -> bytes:
    raise RuntimeError("it broke off")  # (read ahead: the list isn't asked a second time, the player does that)


def _segs_ahead(text: str, final: str, headers: dict, now: float, resting: str = "", still=None, parts: str = "") -> None:
    """Begin fetching the pieces hls.js starts a live playlist with (one after the other). `resting`: the channel,
    when nobody plays it yet (a pointer rests on it): a piece isn't begun once something else is being watched.
    still: whether it is still the channel chosen (asked before each piece: another may have been pressed).
    parts: the channel, when a TV will ask: the first piece is made MP4 as it arrives, not first when it is asked for."""
    if "#EXT-X-STREAM-INF" in text:
        return  # which variant the player takes isn't known yet
    with _ahead_lock:
        _ahead_sweep(now)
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
    k = start_piece([d for d, _ in segs], target)
    prev: Future | None = None
    for _, u in segs[max(0, k):k + 2]:  # one after the other: the first one is needed first
        with _ahead_lock:
            had = _ahead_seg.get(u)
            if had and had[1].done() and (had[1].cancelled() or had[1].exception()):
                had = None  # (it gave way to something, or broke off, when a marker rested there: it is needed now)
            if had or u in _shared:  # (asked ahead already, or a player has it)
                continue

            flow = _arriving[u] = _Flow()

            def get(u=u, before=prev, flow=flow):
                try:
                    if before is not None and before.exception() is not None:  # (waits for it)
                        raise RuntimeError("the piece before it broke off")  # (that one is asked for anew now: this would cut it off)
                    if resting and busy(but=resting):
                        raise RuntimeError("something else is playing")  # (the player, if it comes, asks for it itself)
                    if still is not None and not still():
                        raise RuntimeError("another channel was chosen")
                except BaseException as e:
                    flow.end(e)
                    raise
                return _fetch_flow(u, headers, flow)
            prev = _ahead_pool.submit(get)
            _ahead_seg[u] = (now, prev)
        if parts and mp4_wanted(parts):
            _parts_of(u, parts, _not_again, flow)
            parts = ""  # (the first only)
    t = threading.Timer(AHEAD_SEG + 5, _ahead_swept)  # (what nobody asks for is let go, also when nothing more is played)
    t.daemon = True
    t.start()


def _ahead_sweep(now: float) -> None:
    """(with _ahead_lock held) Pieces fetched ahead too long ago to be used: each is megabytes."""
    for u, (t, _) in list(_ahead_seg.items()):
        if now - t > AHEAD_SEG:
            del _ahead_seg[u]
    for u, f in list(_arriving.items()):
        if now - f.made > AHEAD_SEG:
            del _arriving[u]


def _ahead_swept() -> None:
    now = time.time()
    with _ahead_lock:
        _ahead_sweep(now)
        for u, e in list(_shared.items()):
            if now - e["t"] > 90:
                del _shared[u]
    with _mp4_lock:
        for k, e in list(_mp4_made.items()):
            if now - e["t"] > MP4_KEEP and e["done"].is_set():
                del _mp4_made[k]


# ---------------------------------------------------------------- a stretch sent twice (iptv_repeats.py)
_repeats: dict[tuple[str, str], iptv_repeats.Watch] = {}  # (channel, playlist) -> what was heard of it
_repeats_lock = threading.Lock()


def _at_hand(url: str) -> bytes | None:
    """A piece some player has had in the last minute and a half, from memory. The list is never asked."""
    with _ahead_lock:
        e, hit = _shared.get(url), _ahead_seg.get(url)
    if e is not None:
        return e["data"] if e["done"].is_set() else None
    if hit is not None and hit[1].done() and not hit[1].cancelled() and hit[1].exception() is None:
        return hit[1].result()
    return None


@router.get("/api/iptv/repeats/{cid}")
def api_repeats(cid: str, tried: str = ""):
    """Asked by the player now and then: how many times the channel jumped back lately, and when that is too often,
    the copy to change to (`to`): one not in `tried`, whose list answers and is free, from another list if there is one."""
    c = channel(cid)
    playlist, pieces = _pieces_of.get(cid, ("", []))
    now = time.time()
    with _repeats_lock:
        for k, w in list(_repeats.items()):
            if now - w.used > 600:
                del _repeats[k]
            elif now - w.used > 60:
                w.last = []  # (14 MB of pieces nobody watches any more)
        w = _repeats.setdefault((cid, playlist), iptv_repeats.Watch())
        w.used = now
    if w.lock.acquire(blocking=False):  # (another screen's question is being answered: that does for both)
        try:
            if pieces and w.done > pieces[-1][0]:
                w.done, w.last = -1, []  # (the numbering began anew)
            for number, url in pieces:
                data = _at_hand(url) if number > w.done else None
                if data:
                    back = w.piece(number, data)
                    if back:
                        log.info("%s: %.1f s of it came twice (%d times in %d min)", cid, back, w.lately(), iptv_repeats.WINDOW // 60)
        finally:
            w.lock.release()
    out: dict = {"times": w.lately(), "to": None}
    if out["times"] >= iptv_repeats.ENOUGH:
        left = [x for x in api_channel(cid)["copies"] if x["id"] != cid and x["id"] not in tried.split(",")
                and not x["drm"] and not x.get("down") and x["id"] in channels]
        left.sort(key=lambda x: channels[x["id"]]["source"] == c["source"])  # (the same list's copies are likely made from the same stream)
        out["to"] = {"id": left[0]["id"], "label": left[0]["label"]} if left else None
    return out


@router.get("/api/iptv/taken/{what}")
def api_taken(what: str):
    """Whether another screen has the turn of the list this channel or film comes from (see _held): a player
    whose stream broke asks before it tries again, and tells its viewer instead of taking the list back."""
    other = lost(what)
    return {"taken": bool(other), "by": name_of(other) if other else ""}


@router.post("/api/iptv/take/{cid}")
def api_take(cid: str):
    """"Spela här": this device plays the channel, and what another screen plays from its list ends there."""
    c = channel(cid)
    _pressed[c["source"]] = cid
    _full.pop(c["source"], None)  # (tried again, whatever the list said a moment ago)
    take(cid)
    return {"ok": True}


@router.post("/api/iptv/warm-channel/{cid}")
def api_warm_channel(cid: str, mp4: int = 0):
    """The pointer rests on a channel: fetch its start now (mp4=2: and make it ready for a TV)."""
    channel(cid)

    def go():
        try:
            warm_channel(cid, mp4)
        except Exception as e:
            _refused_ahead(cid, e)
            log.info("%s: couldn't read ahead: %s", cid, str(e)[:120])
    _warm_pool.submit(go)
    try:
        c = api_channel(cid)
    except HTTPException:
        return {"ok": True}
    # go: nothing stands in the way of playing it, so the player begins at once when it is pressed (it asks all the same)
    return {"ok": True, "go": not (c.get("drm") or c.get("busy") or c.get("instead") or c.get("full")) and time.time() - _not_hls.get(cid, 0) > NOT_HLS}


def _playlist_now(cid: str, c: dict) -> tuple[str | None, str]:
    with _ahead_lock:
        going = _ahead_going.get(cid)
    if going is not None:
        going.wait(25)  # (asked for a moment ago, for this very start: not asked for twice, however slow the answer)
    if time.time() - _not_hls.get(cid, 0) < NOT_HLS:
        return None, c["url"]  # (found to be the stream itself: it is repackaged, and not asked about again)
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
    mine = _ahead_begin(cid)  # (the player may ask before it has said that it is opening the channel: _play_ahead then leaves it to this)
    try:
        return _fetch_playlist(c["url"], c["headers"])
    finally:
        if mine is not None:
            _ahead_end(cid, mine)


# How a channel's start went, in the log: one line for each start, once its first piece has been given. A TV took
# 6-12 s to show a picture, and what the server's share of that is could only be guessed.
_starts: dict[tuple[str, str], dict] = {}  # (device, channel) -> {"t0", "marks", "said"}


def _stage(cid: str, name: str, began: float, size: int = 0) -> None:
    now, key = time.time(), (lock.who.get(), cid)
    s = _starts.get(key)
    if name == "index" and (not s or began - s["last"] > 30):  # (not asked for in a while: a start, not a reload)
        for k in [k for k, v in list(_starts.items()) if now - v["last"] > 120]:
            _starts.pop(k, None)
        s = _starts[key] = {"t0": began, "last": began, "marks": [], "said": False}
    if s and name in ("index", "list"):
        s["last"] = now
    if not s or s["said"] or len(s["marks"]) > 12:
        return
    s["marks"].append(f"{name} at {(began - s['t0']) * 1000:.0f} ms took {(now - began) * 1000:.0f}" + (f" ({size / 1e6:.1f} MB)" if size else ""))
    if name.startswith("piece"):
        s["said"] = True
        log.info("%s: started for %s: %s", cid, key[0].rsplit(".", 1)[-1] or "?", "; ".join(s["marks"]))


@router.get("/iptv/{cid}/index.m3u8")
def iptv_index(cid: str, request: Request = None, mp4: int = 0):
    c, began = channel(cid), time.time()
    reader = request is not None and "x-reader" in request.headers
    if not reader:  # (the English transcriber is no viewer: the channel is free when its viewer leaves)
        using(cid)
    text, final = _asked(cid, lambda: _playlist_now(cid, c))
    if not reader:
        _stage(cid, "index", began)
    if text is None:  # not HLS: repackage it
        return Response(status_code=307, headers={"Location": f"/iptv/{cid}/r/index.m3u8" + (f"?mp4={mp4}" if mp4 else "")})
    _seen_pl[cid] = (time.time(), text, final)
    if _starting(cid):
        _segs_ahead(text, final, c["headers"], time.time(), parts=cid if mp4 == 2 else "")  # its first pieces start coming while hls.js reads this
    return _playlist_response(rewrite(cid, text, final, c["headers"], mp4=mp4))


@router.get("/iptv/{cid}/a.m3u8")
def iptv_audio(cid: str, request: Request):
    """The live transcriber's playlist of a channel: the one the player's reloads fetched, or a fresh one if the
    player hasn't asked for a while. From a master playlist, its audio (or smallest variant), asked for each time."""
    c = channel(cid)
    if _leftover(cid, request):
        raise HTTPException(503, "Something else is playing.")
    hit = _seen_pl.get(cid)
    if hit and time.time() - hit[0] < SEEN_FOR:
        text, final = hit[1], hit[2]
    else:
        text, final = _fetch_playlist(c["url"], c["headers"])
        if text is None:
            raise HTTPException(502, "Not a playlist")
        _seen_pl[cid] = (time.time(), text, final)
    if "#EXT-X-STREAM-INF" not in text:
        return _playlist_response(rewrite(cid, text, final, c["headers"]))  # (the player's own names: one download serves both)
    try:
        url = _audio_variant(text, final)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    text, final = _fetch_playlist(url, c["headers"])
    if text is None:
        raise HTTPException(502, "Not a playlist")
    return _playlist_response(rewrite(cid, text, final, c["headers"], playlist="audio"))


@router.get("/iptv/{cid}/m/{token}.m3u8")
def iptv_media(cid: str, token: str, request: Request, mp4: int = 0):
    channel(cid)
    began = time.time()
    if "x-reader" not in request.headers:  # (not the English transcriber: it stops when nobody watches)
        using(cid)
    elif _leftover(cid, request):
        raise HTTPException(503, "Something else is playing.")
    try:
        url, headers = _target(token)
    except HTTPException:
        # The server started anew while this was playing: which address the name stood for is forgotten, and the
        # player never reads the channel's first playlist again. It is read here, which names its variants anew.
        c = channel(cid)
        text, final = _asked(cid, lambda: _fetch_playlist(c["url"], c["headers"]))
        if text is None:
            raise
        rewrite(cid, text, final, c["headers"], mp4=mp4)
        url, headers = _target(token)
    text, final = _asked(cid, lambda: _fetch_playlist(url, headers))
    if text is None:
        raise HTTPException(502, "Not a playlist")
    if "x-reader" not in request.headers:
        _stage(cid, "list", began)
    if _starting(token):
        _segs_ahead(text, final, headers, time.time(), parts=cid if mp4 == 2 else "")
    return _playlist_response(rewrite(cid, text, final, headers, playlist=token, mp4=mp4))


@router.get("/iptv/{cid}/f/{name}")
def iptv_mp4(cid: str, name: str, p: str = "index", a: float | None = None, b: float = 0):
    """A piece of a channel as MP4 (see "MP4 pieces"), or the header its playlist's pieces share."""
    channel(cid)
    using(cid)
    began = time.time()
    if not re.fullmatch(r"[\w-]{1,40}", p):
        raise HTTPException(404)
    try:
        if name.startswith("init-"):
            pl = name[5:].split(".")[0]
            st = _mp4_state(cid, pl)
            if "cut" in st and st.get("seed"):  # (in parts)
                body = parts_init(cid, pl, _parts_of(st["seed"][0], cid, st["seed"][1]))
            else:
                body = mp4_init(cid, pl)
            _stage(cid, "header", began)
        else:
            url, headers = _target(name.split(".")[0])
            if a is not None:
                body = parts_piece(cid, p, _parts_of(url, cid, lambda: _piece_bytes(url, headers)), a, b)
                _stage(cid, "piece, its first part,", began)
                return StreamingResponse(body, media_type="video/mp4", headers={"Cache-Control": "no-store"})
            coming = mp4_piece_coming(cid, p, url, lambda: _piece_bytes(url, headers))
            if coming is not None:
                _stage(cid, "piece, sent as it comes,", began)
                return StreamingResponse(coming, media_type="video/mp4", headers={"Cache-Control": "no-store"})
            body = mp4_piece(cid, p, url, lambda: _piece_bytes(url, headers))
            _stage(cid, "piece", began, len(body))
    except HTTPException as e:
        if e.status_code == 404:
            raise
        raise _mp4_failed(cid, e)
    except Exception as e:
        raise _mp4_failed(cid, e)
    return Response(body, media_type="video/mp4", headers={"Cache-Control": "no-store"})


_shared: dict[str, dict] = {}  # provider address of a piece -> {"t", "done": Event, "data"}: one download for all


@router.get("/iptv/{cid}/s/{name}")
def iptv_segment(cid: str, name: str, request: Request):
    url, headers = _target(name.split(".")[0])
    if "x-reader" not in request.headers:
        using(cid)
        _stage(cid, "piece asked", time.time())  # (sent as it arrives: how long it takes is the player's to say)
    elif _leftover(cid, request):
        raise HTTPException(503, "Something else is playing.")
    ranged = "range" in request.headers
    ctype = "video/mp2t" if url.split("?")[0].endswith(".ts") else "application/octet-stream"
    took = None
    with _ahead_lock:
        hit = _ahead_seg.pop(url, None)
        ahead = bool(hit) and not ranged and time.time() - hit[0] < AHEAD_SEG
        if ahead and url not in _shared:  # (said at once: whoever else wants it waits for this, and doesn't fetch it too)
            took = _shared[url] = {"t": time.time(), "done": threading.Event(), "data": None}
    flow = _arriving.get(url) if ahead else None
    if flow is not None and not (flow.done and flow.error is not None):
        # Still arriving: sent on as it comes (a computer's player shows the picture from the first of it). Waited
        # for whole, a channel's 8 MB kept the picture back 1-2 s.
        sent = flow.read()
        try:
            begin = next(sent, b"")
        except Exception:
            begin = b""  # (it broke off before anything came: asked for as usual, below)
        if begin:
            def here(f: Future) -> None:  # (for the English transcriber, which waits for the whole of it)
                if f.cancelled() or f.exception() is not None:
                    with _ahead_lock:
                        if _shared.get(url) is took:
                            del _shared[url]
                else:
                    took["data"] = f.result()
                took["done"].set()
            if took is not None:
                hit[1].add_done_callback(here)

            def coming():
                yield begin
                yield from sent
            return StreamingResponse(coming(), media_type=ctype, headers={"Cache-Control": "no-store"})
    if ahead:
        try:  # fetched ahead: serve it from memory
            data = hit[1].result(timeout=20)
            if took is not None:
                took["data"] = data
            return Response(data, media_type=ctype, headers={"Cache-Control": "no-store"})
        except Exception:
            if took is not None:
                with _ahead_lock:
                    if _shared.get(url) is took:
                        del _shared[url]
        finally:
            if took is not None:
                took["done"].set()  # ask the provider as usual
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
    client = net.client(headers=_headers(headers), follow_redirects=True, timeout=30)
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
def iptv_remuxed(cid: str, name: str, request: Request, mp4: int = 0):
    if not re.fullmatch(r"index\.m3u8|s\d{6}\.ts|init\.mp4", name):
        raise HTTPException(404)
    if "x-reader" not in request.headers:  # (not the English transcriber: it is no viewer)
        using(cid)
    elif time.time() - _using.get(cid, 0) > 15:  # its viewer is gone: the transcriber doesn't keep the repackaging (and the list's connection) going
        raise HTTPException(503, "Nobody is watching.")
    if name == "init.mp4":
        try:
            return Response(mp4_init(cid, "r"), media_type="video/mp4", headers={"Cache-Control": "no-store"})
        except HTTPException:
            raise
        except Exception as e:
            raise _mp4_failed(cid, e)
    r = _remux.get(cid)
    # Segments are served from the running copy; only the playlist starts ffmpeg (again).
    d = r["dir"] if r and name != "index.m3u8" else _remux_start(cid)
    f = d / name
    for _ in range(100 if name == "index.m3u8" else 20):  # ffmpeg needs a few seconds for its first segments
        if f.exists() and (name != "index.m3u8" or "#EXTINF" in f.read_text(errors="replace")):
            break
        r = _remux.get(cid)
        if r and r["proc"].poll() is not None and not f.exists():
            _note(cid, False)
            raise HTTPException(502, "The channel stopped.")
        time.sleep(0.2)
    else:
        _note(cid, False)
        raise HTTPException(504, "The channel didn't start.")
    _note(cid, True)
    if name == "index.m3u8":
        text = f.read_text(errors="replace")
        if mp4 and mp4_wanted(cid):  # (see "MP4 pieces")
            lines = text.splitlines()
            pieces = [l for l in lines if re.fullmatch(r"s\d{6}\.ts", l)]
            if pieces:
                seed = d / pieces[max(0, len(pieces) - 4)]
                _mp4_state(cid, "r")["seed"] = (str(seed), seed.read_bytes)
                at = next(i for i, l in enumerate(lines) if l.startswith(("#EXTINF", "#EXT-X-PROGRAM-DATE-TIME")))
                lines.insert(at, '#EXT-X-MAP:URI="init.mp4"')
                text = "\n".join(l + "?mp4=1" if l in pieces else l for l in lines) + "\n"
        return _playlist_response(text)
    if mp4:
        try:
            return Response(mp4_piece(cid, "r", str(f), f.read_bytes), media_type="video/mp4", headers={"Cache-Control": "no-store"})
        except Exception as e:
            raise _mp4_failed(cid, e)
    return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "no-store"})
