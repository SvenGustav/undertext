"""The app's own files, written so that a power cut, a full disk or a virus scanner never leaves half of one behind,
and read so that a damaged one costs what was in it and nothing more (it used to be able to stop the server from
starting). A damaged file is put aside as <name>.bad."""
import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger("disk")


def write_text(path: Path, data: str) -> None:
    """The whole file or none of it; OSError when it couldn't be written (what was there is then still there)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid():x}.{threading.get_ident():x}.tmp")  # (two savers at once: a name each)
    try:
        with open(tmp, "w", encoding="utf-8", errors="replace") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())  # (on the disk before it takes the old one's place)
        for wait in (0.05, 0.2, 0.5, 0):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # (Windows: something is reading the file just now, a virus scanner say)
                if not wait:
                    raise
                time.sleep(wait)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write(path: Path, data, indent: int | None = None) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=indent, separators=None if indent else (",", ":")))


def keep(path: Path, data, indent: int | None = None) -> bool:
    """write(), for what the app can do without: a failure is only said in the log."""
    try:
        write(path, data, indent)
        return True
    except (OSError, ValueError, TypeError, RuntimeError) as e:  # (RuntimeError: changed while it was being written down)
        log.warning("%s wasn't saved: %s: %s", path.name, type(e).__name__, e)
        return False


def read(path: Path, kind: type = dict):
    """What write() put there; None when there is no such file, or it is damaged or holds something else than a `kind`."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        log.warning("%s couldn't be read: %s", path.name, e)
        return None
    try:
        got = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(got, kind):
            raise ValueError(f"holds a {type(got).__name__}")
        return got
    except (ValueError, RecursionError) as e:
        log.warning("%s was damaged (%s): put aside", path.name, str(e)[:80])
        try:
            os.replace(path, path.with_name(path.name + ".bad"))
        except OSError:
            pass
        return None


def cues(path: Path) -> list[dict] | None:
    """Subtitle lines kept on disk; None when they aren't there or not whole."""
    got = read(path, list)
    if got is None or all(isinstance(c, dict) and isinstance(c.get("t"), str) and
                          all(isinstance(c.get(k), (int, float)) and c[k] == c[k] for k in ("s", "e")) for c in got):
        return got
    log.warning("%s didn't hold subtitle lines: made again", path.name)
    path.unlink(missing_ok=True)
    return None


def put_aside(path: Path) -> None:
    """A damaged database (and what SQLite keeps beside it) out of the way, so the next that opens it begins anew."""
    log.warning("%s was damaged: put aside, and begun anew", path.name)
    for f in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        try:
            f.replace(f.with_name(f.name + ".bad"))
        except OSError:
            pass


def is_damaged(e: Exception) -> bool:
    """Whether SQLite says the file itself is broken. (Not that it is locked or the disk full, which pass, nor a
    fault in what was asked: those are subclasses.)"""
    return type(e) is sqlite3.DatabaseError
