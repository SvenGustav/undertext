"""The subtitle sites' search answers, kept on disk, so a restart or a second look doesn't ask them again
(they count requests per day). Only answers are kept: a site that failed is asked again next time."""
import json
import logging
import sqlite3
import threading
import time
from contextlib import closing

from . import config, disk

log = logging.getLogger("searches")

DB_FILE = config.DATA_DIR / "searches.db"
FOUND, NOTHING = 7 * 86400, 12 * 3600  # seconds; "nothing" is asked again sooner, as new episodes get subtitles within days
_lock = threading.Lock()


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(DB_FILE, timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS search (key TEXT PRIMARY KEY, at REAL, hits TEXT)")
    return con


def _failed(e: Exception) -> None:
    log.warning("the kept searches: %s", e)  # (the site is asked instead)
    if disk.is_damaged(e):
        with _lock:
            disk.put_aside(DB_FILE)


def get(key: list) -> list[dict] | None:
    try:
        with _lock, closing(_con()) as con:
            row = con.execute("SELECT at, hits FROM search WHERE key=?", (json.dumps(key),)).fetchone()
        hits = json.loads(row[1]) if row else None
    except (sqlite3.Error, ValueError, TypeError, OSError) as e:
        _failed(e)
        return None
    if not isinstance(hits, list):
        return None
    return hits if time.time() - row[0] < (FOUND if hits else NOTHING) else None


def put(key: list, hits: list[dict]) -> None:
    try:
        with _lock, closing(_con()) as con, con:
            con.execute("DELETE FROM search WHERE at < ?", (time.time() - FOUND,))
            con.execute("INSERT OR REPLACE INTO search VALUES (?,?,?)", (json.dumps(key), time.time(), json.dumps(hits)))
    except (sqlite3.Error, ValueError, TypeError, OSError) as e:
        _failed(e)
