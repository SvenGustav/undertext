"""OpenSubtitles.com REST API client (search + download English subtitles)."""
import re
import threading

import httpx
from . import net

from . import config, loose
from .subtitles import decode

API = "https://api.opensubtitles.com/api/v1"
MAX_FILE = 5_000_000


SEARCH = {"data": [{"attributes": {"release": str, "download_count": int, "fps": float, "files": [{"file_id": int, "file_name": str}],
                                   "feature_details": {"parent_title": str, "title": str, "year": int, "imdb_id": int, "parent_imdb_id": int,
                                                       "episode_number": int, "season_number": int}}}]}


class OpenSubsError(Exception):
    """The site can't be used right now (network, key, daily limit): try it again another time."""


class BadSubtitleFile(OpenSubsError):
    """This one file is no good (empty, or a pack without the episode): try the next one."""


class OpenSubtitles:
    name, label = "opensubtitles", "OpenSubtitles"

    def __init__(self) -> None:
        self._token: str | None = None
        self._base = API
        self._lock = threading.Lock()
        self.login_error = ""
        self.status: dict = {"ok": False, "checked": False}

    @property
    def enabled(self) -> bool:
        return bool(config.OPENSUBTITLES_API_KEY)

    def _headers(self) -> dict:
        h = {
            "Api-Key": config.OPENSUBTITLES_API_KEY,
            "User-Agent": config.OPENSUBTITLES_USER_AGENT,
            "Accept": "application/json",
        }
        if self._token:
            h["Authorization"] = f"Bearer {self._token}"
        return h

    def _login(self, client: httpx.Client) -> None:
        if self._token or not (config.OPENSUBTITLES_USERNAME and config.OPENSUBTITLES_PASSWORD):
            return
        r = client.post(
            f"{API}/login",
            json={"username": config.OPENSUBTITLES_USERNAME, "password": config.OPENSUBTITLES_PASSWORD},
            headers=self._headers(),
        )
        if r.status_code == 200:
            try:
                body = loose.read(r.content, {"token": str, "base_url": str})
            except ValueError:
                self.login_error = "login failed: the answer couldn't be read"
                return
            self._token = body.get("token")
            self.login_error = ""
            if re.fullmatch(r"(?:[a-z0-9-]+\.)+opensubtitles\.(?:com|org)", body.get("base_url") or ""):
                self._base = f"https://{body['base_url']}/api/v1"
        else:
            self.login_error = f"login failed ({r.status_code}): {r.text[:150]}"

    def check(self) -> dict:
        """Test the key (and login): shown in /api/info and the server log."""
        st: dict = {"ok": False, "checked": True, "enabled": self.enabled,
                    "logged_in": False, "user": None, "remaining_downloads": None, "error": ""}
        if not self.enabled:
            st["error"] = "No OPENSUBTITLES_API_KEY in .env"
        else:
            try:
                with self._lock, net.client(timeout=15, follow_redirects=True) as client:
                    self._token = None
                    self._login(client)
                    if self._token:
                        r = client.get(f"{self._base}/infos/user", headers=self._headers())
                        d = (loose.read(r.content, {"data": {}}).get("data") or {}) if r.status_code == 200 else {}
                        st.update(ok=True, logged_in=True, user=config.OPENSUBTITLES_USERNAME,
                                  remaining_downloads=d.get("remaining_downloads"))
                    else:
                        r = client.get(f"{API}/infos/formats", headers=self._headers())
                        st["ok"] = r.status_code == 200
                        st["error"] = self.login_error or ("" if st["ok"] else f"API key rejected ({r.status_code}): {r.text[:150]}")
            except (httpx.HTTPError, ValueError) as e:
                st["error"] = f"OpenSubtitles unreachable: {e}"
        self.status = st
        return st

    def search(self, query: str, season: int | None, episode: int | None, year: int | None, is_series: bool,
               imdb: str = "", lang: str = "en") -> list[dict]:
        """By title, or with imdb ("tt5603140": the series' id for an episode) by id, which finds the
        programme whatever the site calls it; hits found by id are marked "by_id". lang: "en" or "sv"."""
        if not self.enabled:
            raise OpenSubsError("No OPENSUBTITLES_API_KEY set in .env")
        num = imdb.lower().removeprefix("tt").lstrip("0")
        if imdb:
            params: dict = {"languages": lang, ("parent_imdb_id" if is_series else "imdb_id"): num}
            year = None  # the id says which one
        else:
            params = {"languages": lang, "query": query.lower()}
        if is_series and episode is not None:
            params.update(type="episode", season_number=1 if season is None else season, episode_number=episode)
        elif not is_series:
            params["type"] = "movie"
            if year:
                params["year"] = year
        # The API asks for alphabetically sorted parameters (it redirects otherwise).
        params = dict(sorted(params.items()))
        try:
            with net.client(timeout=20, follow_redirects=True) as client:
                data = self._search(client, params)
                if not data and not is_series and year:
                    # Year metadata often differs by one; retry without it.
                    params.pop("year")
                    data = self._search(client, params)
        except httpx.HTTPError as e:
            raise OpenSubsError(f"OpenSubtitles unreachable: {e}")

        results = []
        for item in data:
            a = item.get("attributes") or {}
            fd = a.get("feature_details") or {}
            if is_series and episode is not None:
                if fd.get("episode_number") not in (None, episode) or fd.get("season_number") not in (None, 1 if season is None else season):
                    continue
            files = [f for f in a.get("files") or [] if f.get("file_id")]
            if not files:
                continue
            got = str((fd.get("parent_imdb_id") if is_series else fd.get("imdb_id")) or "").lstrip("0")
            if imdb and got and got != num:
                continue
            results.append({
                "file_id": files[0]["file_id"],
                "release": a.get("release") or files[0].get("file_name") or "",
                "title": fd.get("parent_title") or fd.get("title") or "",
                "year": fd.get("year"),
                "downloads": a.get("download_count", 0),
                "fps": a.get("fps"),
                "hearing_impaired": a.get("hearing_impaired", False),
                "machine_translated": a.get("machine_translated", False) or a.get("ai_translated", False),
                "trusted": a.get("from_trusted", False),
                "by_id": bool(imdb),
            })
        # Prefer human translations, trusted uploaders, then popularity.
        results.sort(key=lambda r: (r["machine_translated"], not r["trusted"], -r["downloads"]))
        return results

    def _search(self, client: httpx.Client, params: dict) -> list:
        r = client.get(f"{API}/subtitles", params=params, headers=self._headers())
        if r.status_code != 200:
            raise OpenSubsError(f"OpenSubtitles search failed ({r.status_code}): {r.text[:200]}")
        try:
            return loose.read(r.content, SEARCH).get("data") or []
        except ValueError:
            raise OpenSubsError(f"OpenSubtitles answered with something that isn't JSON: {r.text[:150]}")

    def download(self, file_id: int) -> str:
        try:
            with self._lock, net.client(timeout=30, follow_redirects=True) as client:
                self._login(client)
                r = client.post(f"{self._base}/download", json={"file_id": file_id, "sub_format": "srt"}, headers=self._headers())
                if r.status_code == 401 and self._token:  # the login token expires after a day: log in again
                    self._token = None
                    self._login(client)
                    r = client.post(f"{self._base}/download", json={"file_id": file_id, "sub_format": "srt"}, headers=self._headers())
                if r.status_code != 200:
                    raise OpenSubsError(f"OpenSubtitles download failed ({r.status_code}): {r.text[:200]}")
                try:
                    link = loose.read(r.content, {"link": str})["link"]
                except (ValueError, KeyError, TypeError):
                    raise OpenSubsError(f"OpenSubtitles gave no download link: {r.text[:150]}")
                sub = client.get(link)
                if sub.status_code != 200:
                    raise OpenSubsError(f"OpenSubtitles file download failed ({sub.status_code})")
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            raise OpenSubsError(f"OpenSubtitles unreachable: {e}")
        return decode(sub.content[:MAX_FILE])


client = OpenSubtitles()
