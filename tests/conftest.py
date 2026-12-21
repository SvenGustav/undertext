import pytest

from app import kept, searches


@pytest.fixture(autouse=True)
def _own_searches(tmp_path, monkeypatch):
    """Every test starts with no kept subtitle searches, and never touches the real ones."""
    monkeypatch.setattr(searches, "DB_FILE", tmp_path / "searches.db")
    monkeypatch.setattr(kept, "DB_FILE", tmp_path / "kept.db")  # (nor what was kept from outside)
    from app import iptv, iptv_vod
    for name in ("_watchers", "_held"):  # (nor which screen has which list, or what each device wants made ready)
        monkeypatch.setattr(iptv, name, {})
    monkeypatch.setattr(iptv_vod, "_wish_by", {})
