"""tools/settings.py: the keys from the setup wizard end up in .env, and the file holding them is deleted."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import settings  # noqa: E402


def test_keys_from_the_setup_go_into_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# a comment\nSUBDL_API_KEY=old\nWHISPER_MODEL=large-v3\n", encoding="utf-8")
    monkeypatch.setattr(settings, "ENV", env)
    monkeypatch.setattr(settings, "check", lambda values: [("SubDL", True, "works")])
    keys = tmp_path / "setup-keys.txt"
    keys.write_text("﻿SUBDL_API_KEY=new\nTMDB_API_KEY=abc\nNOT_A_KEY=x\n", encoding="utf-8")

    assert settings.from_file(keys) == 0
    text = env.read_text(encoding="utf-8")
    assert "SUBDL_API_KEY=new" in text and "SUBDL_API_KEY=old" not in text
    assert "TMDB_API_KEY=abc" in text and "NOT_A_KEY" not in text
    assert "# a comment" in text and "WHISPER_MODEL=large-v3" in text
    assert not keys.exists()


def test_a_refused_key_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ENV", tmp_path / ".env")
    monkeypatch.setattr(settings, "check", lambda values: [("SubDL", False, "refused")])
    keys = tmp_path / "k.txt"
    keys.write_text("SUBDL_API_KEY=bad\n", encoding="utf-8")
    assert settings.from_file(keys) == 1
