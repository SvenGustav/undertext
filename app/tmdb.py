"""TMDB (themoviedb.org) client: finds an SVT Play programme on TMDB, for its rating, genres,
countries and keywords. Only programme titles are sent; the key goes in a header (or, for the short
kind of key, a parameter) and is never logged or stored anywhere but .env."""
import threading
import time

import httpx
from . import net

from . import config

API = "https://api.themoviedb.org/3"


class TmdbError(Exception):
    pass


class Tmdb:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last = 0.0
        self._client: httpx.Client | None = None

    @property
    def enabled(self) -> bool:
        return bool(config.TMDB_API_KEY)

    def _http(self) -> httpx.Client:
        if self._client is None:
            key = config.TMDB_API_KEY
            bearer = len(key) > 60  # the long "API Read Access Token"; the short "API Key" goes as a parameter
            self._client = net.client(base_url=API, timeout=20,
                                        headers={"Accept": "application/json", **({"Authorization": f"Bearer {key}"} if bearer else {})},
                                        params={} if bearer else {"api_key": key})
        return self._client

    def get(self, path: str, **params) -> dict:
        if not self.enabled:
            raise TmdbError("No TMDB_API_KEY in .env")
        with self._lock:  # gentle: at most ~8 requests a second (TMDB allows ~40)
            wait = self._last + 0.12 - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
        for attempt in range(3):
            try:
                r = self._http().get(path, params=params)
            except httpx.HTTPError as e:
                if attempt == 2:
                    raise TmdbError(f"TMDB unreachable: {type(e).__name__}")
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After") or 2))
                continue
            if r.status_code == 404:
                return {}
            if r.status_code in (401, 403):
                raise TmdbError("TMDB refused the key (check TMDB_API_KEY in .env)")
            if r.status_code != 200:
                raise TmdbError(f"TMDB answered {r.status_code}")
            return r.json()
        raise TmdbError("TMDB is busy")

    def search(self, kind: str, query: str) -> list[dict]:
        """kind: "tv" or "movie". Titles are matched in Swedish too ("Barnmorskan i East End")."""
        return self.get(f"/search/{kind}", query=query, language="sv-SE", include_adult="false").get("results") or []

    def details(self, kind: str, tmdb_id: int) -> dict:
        """Rating, genres, countries and keywords (in English, so the theme rules can rely on them)."""
        return self.get(f"/{kind}/{tmdb_id}", language="en-US", append_to_response="keywords")


client = Tmdb()
