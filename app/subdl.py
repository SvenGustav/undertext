"""SubDL.com API client: a second source of English subtitles (free key, generous limits).

Docs: https://subdl.com/api-doc. Search needs the key. Downloads send it too: since late 2026 SubDL refuses keyless downloads from
apps ("download_token_required") once an address has made a few."""
import io
import re
import zipfile
import zlib

import httpx
from . import net

from . import config, loose
from .opensubs import BadSubtitleFile, OpenSubsError
from .subtitles import decode

API = "https://api.subdl.com/api/v1"
DL = "https://dl.subdl.com"
SUB_EXT = (".srt", ".vtt")
MAX_FILE = 5_000_000


SEARCH = {"message": str, "error": str, "results": [{"name": str, "imdb_id": str}],
          "subtitles": [{"url": str, "release_name": str, "name": str, "episode_from": int, "episode_end": int, "episode": int, "season": int,
                         "unpack_files": [{"episode": int, "season": int, "format": str, "url": str}]}]}


class SubdlError(OpenSubsError):
    pass


def _bare(url: str | None) -> str:
    """SubDL's links can carry our API key (?api_key=...); the link is stored in jobs.json and shown
    to players, so it is cut off (download() adds the key to the request itself)."""
    return (url or "").split("?", 1)[0].split("#", 1)[0]


def episode_re(season: int, episode: int) -> re.Pattern:
    return re.compile(rf"(?<![a-z0-9])(s0*{season}[ ._-]*e0*{episode}|0*{season}x0*{episode})(?!\d)", re.I)


def from_archive(data: bytes, want: str, loose: bool, site: str) -> str:
    """The subtitle text in a download: a plain file, or the right file in a zip. want ("1x3") picks
    the file named for that episode out of a season pack; loose lets a zip of one file stand for it."""
    if not data.startswith(b"PK"):
        if not data.strip():
            raise BadSubtitleFile(f"{site}'s file was empty.")
        return decode(data[:MAX_FILE])
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            files = [i for i in z.infolist() if i.filename.lower().endswith(SUB_EXT) and 0 < i.file_size <= MAX_FILE]
            if want and files:
                s, e = (int(x) for x in want.split("x"))
                pat = episode_re(s, e)
                named = [i for i in files if pat.search(i.filename.rsplit("/", 1)[-1])]
                lone = loose and len({i.filename.rsplit(".", 1)[0] for i in files}) == 1
                files = named or (files if lone else [])
            if not files:
                raise BadSubtitleFile(f"{site}'s file had no subtitles for this episode inside.")
            files.sort(key=lambda i: (".srt" not in i.filename.lower(), i.filename))
            return decode(z.read(files[0]))
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, ValueError, EOFError, OSError, KeyError):
        # (damaged in one of the many ways zipfile tells apart, packed in a way it doesn't know, or with a password)
        raise BadSubtitleFile(f"{site}'s file was a broken zip.")


class SubDL:
    name, label = "subdl", "SubDL"

    def __init__(self) -> None:
        self.status: dict = {"ok": False, "checked": False}

    @property
    def enabled(self) -> bool:
        return bool(config.SUBDL_API_KEY)

    def _get(self, path: str, params: dict) -> dict:
        try:
            r = net.get(f"{API}/{path}", params={"api_key": config.SUBDL_API_KEY, **params}, timeout=20,
                          headers={"User-Agent": config.OPENSUBTITLES_USER_AGENT, "Accept": "application/json"})
        except httpx.HTTPError as e:
            raise SubdlError(f"SubDL unreachable: {e}")
        try:
            body = loose.read(r.content, SEARCH)
        except ValueError:
            raise SubdlError(f"SubDL answered {r.status_code}: {r.text[:150]}")
        if not body.get("status"):
            err = str(body.get("message") or body.get("error") or r.status_code)
            if r.status_code in (401, 403) or "authori" in err.lower() or "key" in err.lower():
                raise SubdlError(f"SubDL refused the API key: {err}")
            if r.status_code >= 500 or r.status_code == 429:
                raise SubdlError(f"SubDL search failed ({r.status_code}): {err}")
            return {}  # e.g. "can't find movie or tv": nothing found
        return body

    def search(self, query: str, season: int | None, episode: int | None, year: int | None, is_series: bool,
               imdb: str = "", lang: str = "en") -> list[dict]:
        """By title, or by IMDb id ("tt5603140") when one is given; hits found by id are marked "by_id"."""
        if not self.enabled:
            raise SubdlError("No SUBDL_API_KEY set in .env")
        params: dict = {"languages": lang.upper(), "subs_per_page": 30, "client": "custom_integration",
                        "type": "tv" if is_series else "movie", **({"imdb_id": imdb} if imdb else {"film_name": query})}
        want = None
        if is_series and episode is not None:
            season = 1 if season is None else season
            params.update(season_number=season, episode_number=episode, unpack=1)
            want = episode_re(season, episode)
        body = self._get("subtitles", params)
        first = (body.get("results") or [{}])[0]
        title = first.get("name") or ""
        if imdb and first.get("imdb_id") and str(first["imdb_id"]).lower() != imdb.lower():
            return []  # SubDL answered with some other programme
        out = []
        for s in body.get("subtitles") or []:
            url = _bare(s.get("url"))
            if not url:
                continue
            if want is not None:
                files = [f for f in s.get("unpack_files") or []
                         if f.get("episode") == episode and f.get("season") in (None, season)
                         and str(f.get("format") or "srt").lower() in ("srt", "vtt") and f.get("url")]
                lo, hi = s.get("episode_from"), s.get("episode_end")
                if files:
                    url = _bare(files[0]["url"])
                elif s.get("full_season") or (lo and hi):
                    if lo and hi and not lo <= episode <= hi:
                        continue
                    url = f"{url}|{season}x{episode}"  # a pack: only the file named for the episode will do
                elif s.get("episode") not in (None, episode) or s.get("season") not in (None, season):
                    continue
                else:  # one episode's subtitles, but the zip may still hold several: prefer the named one
                    url = f"{url}|{season}x{episode}?"
            out.append({
                "file_id": f"subdl:{url}", "provider": self.name,
                "release": s.get("release_name") or s.get("name") or "", "title": title, "year": None,
                "downloads": 0, "fps": s.get("fps"), "hearing_impaired": bool(s.get("hi")),
                "machine_translated": False, "trusted": False, "by_id": bool(imdb),
            })
        out.sort(key=lambda c: c["hearing_impaired"])  # plain subtitles before ones with [door slams]
        return out

    def download(self, file_id: str) -> str:
        url, _, want = file_id.removeprefix("subdl:").partition("|")
        loose = want.endswith("?")  # a single episode's zip: any lone file in it is that episode
        want = want.rstrip("?")
        try:
            r = net.get(DL + url, params={"api_key": config.SUBDL_API_KEY}, timeout=30, follow_redirects=True,
                          headers={"User-Agent": config.OPENSUBTITLES_USER_AGENT})
        except httpx.HTTPError as e:
            raise SubdlError(f"SubDL download failed: {e}")
        if r.status_code == 429:
            raise SubdlError("SubDL's daily download limit is used up.")
        if r.status_code != 200:
            raise SubdlError(f"SubDL download failed ({r.status_code}): {r.text[:150]}")
        return from_archive(r.content, want, loose, "SubDL")

    def check(self) -> dict:
        st: dict = {"ok": False, "checked": True, "enabled": self.enabled, "error": ""}
        if not self.enabled:
            st["error"] = "No SUBDL_API_KEY in .env"
        else:
            try:
                self._get("me", {})
                st["ok"] = True
            except SubdlError as e:
                st["error"] = str(e)
        self.status = st
        return st


client = SubDL()
