import os
import tempfile
from pathlib import Path

import pytest

os.environ["LIGHT"] = "0"  # (the same tests on a computer with no graphics card, such as GitHub's: test_light.py has its own)

from app import brand, kept, searches

# (For the whole run, and not only in each test: a thread that outlived its test found the real files between two tests,
# and the next test's notes went into data/kept.db.)
_dir = tempfile.TemporaryDirectory(prefix="svt-tests-", ignore_cleanup_errors=True)  # (gone when the run ends)
_away = Path(_dir.name)
kept.DB_FILE, searches.DB_FILE = _away / "kept.db", _away / "searches.db"
brand.FILE = _away / "brand.txt"


@pytest.fixture(autouse=True)
def _own_searches(tmp_path, monkeypatch):
    """Every test starts with no kept subtitle searches, and never touches the real ones."""
    monkeypatch.setattr(searches, "DB_FILE", tmp_path / "searches.db")
    monkeypatch.setattr(kept, "DB_FILE", tmp_path / "kept.db")  # (nor what was kept from outside)
    from app import iptv, iptv_vod
    for name in ("_watchers", "_held"):  # (nor which screen has which list, or what each device wants made ready)
        monkeypatch.setattr(iptv, name, {})
    monkeypatch.setattr(iptv_vod, "_wish_by", {})
