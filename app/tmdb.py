"""TMDB (themoviedb.org) client: finds an SVT Play programme on TMDB, for its rating, genres,
countries and keywords. Only programme titles are sent; the key goes in a header (or, for the short
kind of key, a parameter) and is never logged or stored anywhere but .env."""
import threading
import time

import httpx
from . import net

from . import config, loose

API = "https://api.themoviedb.org/3"


_PERSON = {"id": int, "name": str, "order": int, "character": str, "roles": [{"character": str}], "job": str, "jobs": [{"job": str}],
           "total_episode_count": int, "profile_path": str}
_CREDITS = {"cast": [_PERSON], "crew": [_PERSON]}
_TITLE = {"id": int, "name": str, "title": str, "original_name": str, "original_title": str, "first_air_date": str, "release_date": str, "overview": str,
          "vote_average": float, "vote_count": int, "origin_country": [str], "original_language": str, "poster_path": str, "backdrop_path": str,
          "site": str, "key": str, "type": str, "iso_639_1": str, "iso_3166_1": str, "size": int, "rating": str, "release_dates": [{"certification": str, "type": int}]}
_LIST = {"results": [_TITLE]}
_WORDS = [{"name": str}]
# What is relied on in any of the answers asked for (see loose.py)
ANSWER = _TITLE | _LIST | _CREDITS | {
    "release_dates": loose.ANY, "genres": [{"id": int, "name": str}], "keywords": {"results": _WORDS, "keywords": _WORDS}, "production_countries": [{"iso_3166_1": str}],
    "networks": [{"id": int, "name": str, "logo_path": str}], "production_companies": [{"id": int, "name": str, "logo_path": str}],
    "created_by": [_PERSON], "credits": _CREDITS, "aggregate_credits": _CREDITS, "seasons": [{}], "episode_run_time": [int], "runtime": int,
    "recommendations": _LIST, "similar": _LIST, "videos": _LIST, "external_ids": {"imdb_id": str}, "imdb_id": str, "tagline": str,
    "translations": {"translations": [{"iso_639_1": str, "data": {"biography": str}}]}, "biography": str, "birthday": str, "deathday": str, "place_of_birth": str}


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
                time.sleep(min(30.0, max(0.5, float(loose.number(r.headers.get("Retry-After"), 2)))))
                continue
            if r.status_code == 404:
                return {}
            if r.status_code in (401, 403):
                raise TmdbError("TMDB refused the key (check TMDB_API_KEY in .env)")
            if r.status_code != 200:
                raise TmdbError(f"TMDB answered {r.status_code}")
            try:
                return loose.read(r.content, ANSWER)
            except ValueError:
                raise TmdbError("TMDB's answer couldn't be read")
        raise TmdbError("TMDB is busy")

    def search(self, kind: str, query: str) -> list[dict]:
        """kind: "tv" or "movie". Titles are matched in Swedish too ("Barnmorskan i East End")."""
        return self.get(f"/search/{kind}", query=query, language="sv-SE", include_adult="false").get("results") or []

    def details(self, kind: str, tmdb_id: int) -> dict:
        """Rating, genres, countries and keywords (in English, so the theme rules can rely on them)."""
        return self.get(f"/{kind}/{tmdb_id}", language="en-US", append_to_response="keywords")


client = Tmdb()
