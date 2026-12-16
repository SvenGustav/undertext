import pytest

from app import searches


@pytest.fixture(autouse=True)
def _own_searches(tmp_path, monkeypatch):
    """Every test starts with no kept subtitle searches, and never touches the real ones."""
    monkeypatch.setattr(searches, "DB_FILE", tmp_path / "searches.db")
