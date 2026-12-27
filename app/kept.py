"""What was asked from outside, kept on disk (data/kept.db): a restart asks nothing again.

get(key) -> (when it was put, the value) or None; put(key, value). Values are JSON, packed. What nobody has
put again for two months is dropped at the start."""
import json
import logging
import sqlite3
import threading
import time
import zlib

from . import config, disk

log = logging.getLogger("kept")

DB_FILE = config.DATA_DIR / "kept.db"
DROP_AFTER = 60 * 86400
_lock = threading.RLock()
_db: sqlite3.Connection | None = None
_at: str = ""


def _con() -> sqlite3.Connection:
    global _db, _at
    path = DB_FILE  # (read once: changed between opening it and noting its name, one test's notes went into another file)
    if _db is None or _at != str(path):  # (a test's own file)
        if _db is not None:
            _db.close()
            _db = None
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            db = _open(path)
        except sqlite3.DatabaseError as e:
            if not disk.is_damaged(e):  # (locked just now: tried again by the next asker)
                raise
            disk.put_aside(path)
            db = _open(path)
        _db, _at = db, str(path)  # (only once it is whole: a half-made one would fail every ask until a restart)
    return _db


def _open(path) -> sqlite3.Connection:
    db = sqlite3.connect(path, check_same_thread=False)
    try:
        db.executescript("""PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;
            CREATE TABLE IF NOT EXISTS kept (key TEXT PRIMARY KEY, at REAL, value BLOB) WITHOUT ROWID;""")
        with db:
            db.execute("DELETE FROM kept WHERE at < ?", (time.time() - DROP_AFTER,))
    except Exception:
        db.close()
        raise
    return db


def _failed(e: Exception) -> None:
    """Damaged further in than opening it showed: begun anew, or nothing would be kept from here on."""
    global _db
    if disk.is_damaged(e):
        with _lock:
            if _db is not None:
                _db.close()
                _db = None
                disk.put_aside(DB_FILE)


def get(key: str) -> tuple[float, object] | None:
    try:
        with _lock:
            hit = _con().execute("SELECT at, value FROM kept WHERE key=?", (key,)).fetchone()
        return (hit[0], json.loads(zlib.decompress(hit[1]))) if hit else None
    except (sqlite3.Error, ValueError, zlib.error, OSError) as e:  # kept things are a nicety: asked again instead
        log.info("%s not read: %s", key[:40], e)
        _failed(e)
        return None


def put(key: str, value) -> None:
    try:
        blob = zlib.compress(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)
        with _lock, _con() as con:
            con.execute("INSERT OR REPLACE INTO kept VALUES (?,?,?)", (key, time.time(), blob))
    except (sqlite3.Error, TypeError, ValueError, OSError) as e:
        log.info("%s not kept: %s", key[:40], e)
        _failed(e)


def drop(key: str) -> None:
    try:
        with _lock, _con() as con:
            con.execute("DELETE FROM kept WHERE key=?", (key,))
    except (sqlite3.Error, OSError):
        pass
