"""Resolve an SVT Play URL into stream URLs and metadata.

Uses the same public sources the SVT Play website (and svtplay-dl) uses:
the URQL_DATA blob in the page for title/season/episode, and
api.svt.se/video/<id> for streams and subtitle tracks.
"""
import re
from urllib.parse import urljoin, urlparse

import httpx
from . import loose, net

VIDEO_API = "https://api.svt.se/video/"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


class SvtError(Exception):
    pass


_IMG = {"wide": {"id": loose.ID, "changed": loose.ID}}
PAGE = {"analytics": {"json": {"viewId": str}}, "smartStart": {"videoSvtId": str}, "images": _IMG, "description": str, "moreDetails": {"productionYear": int},
        "item": {"name": str, "parent": {"name": str, "__typename": str}}}
VIDEO = {"programTitle": str, "episodeTitle": str, "contentDuration": float, "rights": {}, "firstFrame": str,
         "videoReferences": [{"format": str, "url": str}], "subtitleReferences": [{"language": str, "type": str, "url": str}]}


def page_entries(blob: str) -> list[dict]:
    """The answers a page of svtplay.se was made from (its URQL_DATA). ValueError when it isn't that."""
    out = []
    for entry in loose.read(blob, {}).values():
        data = entry.get("data") if isinstance(entry, dict) else None
        if isinstance(data, str):
            try:
                data = loose.read(data)
            except ValueError:
                continue
        if isinstance(data, dict):
            out.append(data)
    return out


def _details_from_page(url: str, client: httpx.Client) -> dict:
    html = client.get(url).text
    m = re.search(r"URQL_DATA = ({.+});", html)
    if not m:
        raise SvtError("Could not read the SVT Play page. Is this a /video/ link?")
    for entry in page_entries(m.group(1)):
        page = loose.fit(entry.get("detailsPageByPath"), PAGE)
        if page and (page.get("smartStart") or {}).get("videoSvtId"):
            return page
    raise SvtError("No video found on that SVT Play page.")


def _season_episode(page: dict) -> tuple[int | None, int | None]:
    page = loose.fit(page, PAGE) or {}
    view_id = ((page.get("analytics") or {}).get("json") or {}).get("viewId") or ""
    name = (page.get("item") or {}).get("name") or ""
    season = episode = None
    if m := re.search(r"/s(?:ä|a)song (\d+)/", view_id):
        season = int(m.group(1))
    if m := re.search(r"/avsnitt (\d+)", view_id) or re.search(r"Avsnitt (\d+)", name) or re.search(r"^(\d+)\. ", name):
        episode = int(m.group(1))
    if episode is not None and season is None:
        season = 1
    return season, episode


def _image(page: dict) -> str | None:
    """Programme image on svtstatic.se, same URL form as the SVT Play site and the LG app."""
    wide = (page.get("images") or {}).get("wide") or {}
    if wide.get("id") and wide.get("changed"):
        return f"https://www.svtstatic.se/image/wide/720/{wide['id']}/{wide['changed']}?quality=80"
    return None


def _audio_playlist(master_url: str, master: str) -> str | None:
    """Pick the Swedish (or default) audio rendition from an HLS master playlist."""
    best = None
    for line in master.splitlines():
        if line.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in line:
            uri = re.search(r'URI="([^"]+)"', line)
            if not uri:
                continue
            score = ("LANGUAGE=\"sv\"" in line) * 2 + ("DEFAULT=YES" in line)
            if best is None or score > best[0]:
                try:
                    best = (score, urljoin(master_url, uri.group(1)))
                except ValueError:  # (not an address)
                    continue
    return best[1] if best else None


def streams(video: dict) -> dict[str, str]:
    """The addresses of a video's streams, by format."""
    return {v["format"]: v["url"] for v in video.get("videoReferences") or [] if v.get("format") and v.get("url")}


def resolve(url: str = "", svt_id: str | None = None, hints: dict | None = None) -> dict:
    """_resolve(), with whatever can go wrong on the way said as an SvtError."""
    try:
        return _resolve(url, svt_id, hints)
    except httpx.HTTPError as e:
        raise SvtError(f"SVT Play didn't answer ({type(e).__name__}).") from e
    except (httpx.InvalidURL, ValueError) as e:
        raise SvtError(f"SVT Play's answer couldn't be read ({type(e).__name__}).") from e


def _resolve(url: str = "", svt_id: str | None = None, hints: dict | None = None) -> dict:
    """Streams and metadata for one video.

    `svt_id` (the video id the player is playing) is authoritative when given; the
    svtplay.se page at `url` then only adds details, and only if it is about the same
    video. `hints` (title, season, episode) come from the TV app and win over guesses.
    """
    hints = {k: v for k, v in (hints or {}).items() if v not in (None, "", 0)}
    page: dict = {}
    if url:
        parsed = urlparse(url.strip())
        if "svtplay.se" not in parsed.netloc:
            raise SvtError("Paste an svtplay.se link.")
    elif not svt_id:
        raise SvtError("Nothing to look up.")

    with net.client(headers=UA, follow_redirects=True, timeout=20) as client:
        if url:
            try:
                page = _details_from_page(url, client)
            except (SvtError, ValueError, KeyError, httpx.HTTPError) as e:
                if not svt_id:
                    raise SvtError(str(e) or "No video found on that SVT Play page.")
        if not svt_id:
            svt_id = page["smartStart"]["videoSvtId"]
        elif page and (page.get("smartStart") or {}).get("videoSvtId") != svt_id:
            page = {}  # a show page whose "watch next" is another episode: don't borrow its details
        r = client.get(VIDEO_API + svt_id)
        if r.status_code >= 400:
            raise SvtError("SVT has no video with that id (removed?).")
        video = loose.read(r.content, VIDEO)

        rights = video.get("rights") or {}  # sometimes sent as null
        refs = streams(video)
        hls = refs.get("hls-cmaf-avc") or refs.get("hls")
        audio = None
        if hls:
            audio = _audio_playlist(hls, client.get(hls).text)

    season, episode = _season_episode(page) if page else (None, None)
    ep_title = video.get("episodeTitle") or ""
    if episode is None and (m := re.search(r"Avsnitt (\d+)", ep_title)):
        episode = int(m.group(1))
    season = hints.get("season") or season
    episode = hints.get("episode") or episode
    if episode is not None and season is None:
        season = 1
    parent = (page.get("item") or {}).get("parent") or {}
    title = hints.get("title") or parent.get("name") or video.get("programTitle") or ""
    # Swedish tracks: "open" subtitles often only cover non-Swedish speech, while the
    # "allt tal" (caption-sdh) track covers all dialogue. Both are kept; the caller
    # uses whichever has the most cues as the timing reference.
    sv_subs = [s["url"] for s in (video.get("subtitleReferences") or []) if s.get("language") == "sv" and s.get("url")]
    # The "Svenska" (type subtitle) track is SVT's translation of speech that isn't Swedish: a few
    # lines in a Swedish film, every line in a French series.
    sv_open = [s["url"] for s in (video.get("subtitleReferences") or [])
               if s.get("language") == "sv" and s.get("type") == "subtitle" and s.get("url")]

    return {
        "svt_id": svt_id,
        "url": url,
        "title": title,
        "episode_name": (page.get("item") or {}).get("name") or ep_title,
        "is_series": parent.get("__typename") == "TvSeries" or episode is not None,
        "season": season,
        "episode": episode,
        "year": (page.get("moreDetails") or {}).get("productionYear"),
        "duration": video.get("contentDuration"),
        "drm": bool(rights.get("drmCopyProtection")),
        "hls_url": hls,
        "audio_url": audio,
        "sv_subtitle_urls": sv_subs,
        "sv_open_urls": sv_open,
        "thumbnail": (_image(page) if page else None) or video.get("firstFrame"),
        "description": page.get("description") or "",
    }


def fetch_text(url: str) -> str:
    r = net.get(url, headers=UA, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.content.decode("utf-8", errors="replace")
