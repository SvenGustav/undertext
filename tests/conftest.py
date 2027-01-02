import os
import tempfile
from pathlib import Path

import pytest

os.environ["LIGHT"] = "0"  # (the same tests on a computer with no graphics card, such as GitHub's: test_light.py has its own)
# A data folder of the run's own, set before anything of the app is read: file by file, one was always forgotten, and a
# test run on a computer with a server on it emptied what that server had looked up.
_dir = tempfile.TemporaryDirectory(prefix="svt-tests-", ignore_cleanup_errors=True)  # (gone when the run ends)
_away = Path(_dir.name)
os.environ["DATA_DIR"] = str(_away / "data")

from app import config, hymt, iptv_vod, kept, searches, translate

_models = config.ROOT / "data" / "models"  # (the translation models are only read)
translate.MODEL_DIR = _models / translate.MODEL_DIR.name
hymt.MODEL = _models / hymt.MODEL.relative_to(config.DATA_DIR / "models")
iptv_vod.IDX_DIR, iptv_vod.SHELF_DIR = _away / "index", _away / "index" / "ready"  # (in the shared temp folder otherwise)
config.DATA_DIR.mkdir(exist_ok=True)


@pytest.fixture(autouse=True)
def _own_searches(tmp_path, monkeypatch):
    """Every test starts with no kept subtitle searches, and never touches the real ones."""
    monkeypatch.setattr(searches, "DB_FILE", tmp_path / "searches.db")
    monkeypatch.setattr(kept, "DB_FILE", tmp_path / "kept.db")  # (nor what was kept from outside)
    from app import iptv, iptv_vod
    for name in ("_watchers", "_held", "_using", "_users", "_full", "_counted", "_looked", "_ours"):  # (nor which screen has which list, or what each device wants made ready)
        monkeypatch.setattr(iptv, name, {})
    monkeypatch.setattr(iptv_vod, "_wish_by", {})
