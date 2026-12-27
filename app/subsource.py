"""SubSource.net API client: a third source of English subtitles (free key; 60 requests a minute,
7,200 a day). The successor to Subscene, with its archive: many season packs and streaming-service files.

Docs: https://subsource.net/api-docs. Every season of a series is its own entry ("movieId"); its
subtitles are listed by language, and a download is a zip (often the whole season, from which the
episode's file is picked by name). The key goes in a header and is never stored with a file id."""
import html
import re
import threading
import time

import httpx
from . import net

from . import config, loose
from .opensubs import BadSubtitleFile, OpenSubsError
from .subdl import episode_re, from_archive

API = "https://api.subsource.net/api/v1"


SEARCH = {"data": [{"movieId": loose.ID, "subtitleId": loose.ID, "imdbId": str, "season": int, "title": str, "alternateTitle": str, "releaseYear": int,
                    "releaseInfo": [str], "files": int, "downloads": int, "productionType": str}]}


class SubSourceError(OpenSubsError):
    pass


def _ep_in(names: list[str]) -> set[tuple[int, int]]:
    """(season, episode) pairs named in release names: "S01E03", "1x03"."""
    out = set()
    for n in names:
        for m in re.finditer(r"(?<![a-z0-9])s(\d{1,2})[ ._-]*e(\d{1,3})(?!\d)|(?<![a-z0-9])(\d{1,2})x(\d{2})(?!\d)", n, re.I):
            s, e = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            out.add((int(s), int(e)))
    return out


class SubSource:
    name, label = "subsource", "SubSource"

    def __init__(self) -> None:
        self.status: dict = {"ok": False, "checked": False}
        self._lock, self._last = threading.Lock(), 0.0

    @property
    def enabled(self) -> bool:
        return bool(config.SUBSOURCE_API_KEY)

    def _get(self, path: str, params: dict | None = None, raw: bool = False):
        for attempt in range(3):
            with self._lock:  # SubSource refuses quick bursts, well inside its per-minute limit
                wait = self._last + 0.5 - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._last = time.monotonic()
            try:
                r = net.get(f"{API}{path}", params=params or {}, timeout=30, follow_redirects=True,
                              headers={"X-API-Key": config.SUBSOURCE_API_KEY, "Accept": "*/*" if raw else "application/json",
                                       "User-Agent": config.OPENSUBTITLES_USER_AGENT})
            except httpx.HTTPError as e:
                raise SubSourceError(f"SubSource unreachable: {type(e).__name__}")
            if r.status_code != 429 or attempt == 2:
                break
            try:
                pause = float(r.headers.get("Retry-After") or 0)
            except ValueError:
                pause = 0
            time.sleep(min(max(pause, 2.0 * (attempt + 1)), 10))
        if r.status_code in (401, 403):
            raise SubSourceError("SubSource refused the key (check SUBSOURCE_API_KEY in .env).")
        if r.status_code == 429:
            raise SubSourceError("SubSource's request limit is used up for now.")
        if r.status_code == 404:
            return b"" if raw else {}
        if r.status_code != 200:
            raise SubSourceError(f"SubSource answered {r.status_code}.")
        if raw:
            return r.content
        try:
            return loose.read(r.content, SEARCH)
        except ValueError:
            raise SubSourceError("SubSource sent something that isn't JSON.")

    def search(self, query: str, season: int | None, episode: int | None, year: int | None, is_series: bool,
               imdb: str = "", lang: str = "en") -> list[dict]:
        """By title, or by IMDb id ("tt5603140") when one is given; hits found by id are marked "by_id"."""
        if not self.enabled:
            raise SubSourceError("No SUBSOURCE_API_KEY set in .env")
        season = (1 if season is None else season) if is_series else None
        params: dict = {"type": "series" if is_series else "movie"}
        if imdb:
            params.update(searchType="imdb", imdb=imdb)
        else:
            params.update(searchType="text", q=query)
            if year and not is_series:
                params["year"] = year
        if season is not None:
            params["season"] = season
        entries = (self._get("/movies/search", params) or {}).get("data") or []
        if imdb:
            entries = [m for m in entries if str(m.get("imdbId") or "").lower() == imdb.lower()]
        if season is not None:  # each season is its own entry
            entries = [m for m in entries if m.get("season") in (None, season)]
        out = []
        for m in [m for m in entries if m.get("movieId")][:2]:
            title = m.get("title") or ""
            listed = (self._get("/subtitles", {"movieId": m["movieId"], "language": "swedish" if lang == "sv" else "english", "limit": 100,
                                               "sort": "popular"}) or {}).get("data") or []
            for s in listed:
                names = [html.unescape(n) for n in s.get("releaseInfo") or [] if n]
                sid = s.get("subtitleId")
                if not sid:
                    continue
                file_id = f"subsource:{sid}"
                if is_series and episode is not None:
                    eps = _ep_in(names)
                    if eps and (season, episode) not in eps:
                        if len(eps) == 1 or (s.get("files") or 1) == 1:
                            continue  # another episode's file
                    # A season pack (or a file whose name doesn't say): only the file named for the episode will do.
                    alone = (s.get("files") or 0) == 1 and (season, episode) in eps
                    file_id += f"|{season}x{episode}" + ("?" if alone else "")
                out.append({
                    "file_id": file_id, "provider": self.name,
                    "release": names[0] if names else "", "title": title, "alt_title": m.get("alternateTitle") or "",
                    "year": m.get("releaseYear"), "downloads": int(s.get("downloads") or 0),
                    "fps": None, "hearing_impaired": bool(s.get("hearingImpaired")),
                    "machine_translated": (s.get("productionType") or "") in ("machine", "auto", "ai"),
                    "trusted": (s.get("productionType") or "") == "retail", "by_id": bool(imdb),
                })
        # Retail (streaming-service) files first, plain before [door slams], then popularity.
        out.sort(key=lambda c: (c["machine_translated"], not c["trusted"], c["hearing_impaired"], -c["downloads"]))
        return out

    def download(self, file_id: str) -> str:
        sid, _, want = file_id.removeprefix("subsource:").partition("|")
        if not sid.isdecimal():
            raise BadSubtitleFile("Not one of SubSource's files.")
        data = self._get(f"/subtitles/{int(sid)}/download", raw=True)
        return from_archive(data, want.rstrip("?"), want.endswith("?"), "SubSource")

    def check(self) -> dict:
        st: dict = {"ok": False, "checked": True, "enabled": self.enabled, "error": ""}
        if not self.enabled:
            st["error"] = "No SUBSOURCE_API_KEY in .env"
        else:
            try:
                self._get("/movies/search", {"searchType": "imdb", "imdb": "tt5603140", "type": "series", "season": 1})
                st["ok"] = True
            except SubSourceError as e:
                st["error"] = str(e)
        self.status = st
        return st


client = SubSource()
