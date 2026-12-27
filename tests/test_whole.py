"""The whole server on damaged files, and every address asked with odd values (whole.py, each in a process of its own)."""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

HOW = ("sound", "missing", "empty", "half", "zeros", "null", "list", "dict", "bytes", "bent1", "bent11", "bent15", "bent21")


@pytest.fixture(scope="module")
def runs():
    def run(how: str) -> dict:
        p = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).with_name("whole.py")), how], capture_output=True, text=True, encoding="utf-8", timeout=180)
        said = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
        return json.loads(said[0][7:]) if said else {"fell": p.stderr[-2000:]}
    with ThreadPoolExecutor(5) as pool:
        yield dict(zip(HOW, pool.map(run, HOW)))


@pytest.mark.parametrize("how", HOW)
def test_the_server_starts_and_answers_whatever_its_files_are(runs, how):
    r = runs[how]
    assert "fell" not in r, r["fell"]
    assert r["faults"] == {} and not [x for x in r["slow"] if x[0] > 30], json.dumps({k: r[k] for k in ("faults", "slow")}, indent=1, ensure_ascii=False)
    assert r["odd"] == {}, r["odd"]  # (an answer an app would fall over: nothing where a list has its things)
    assert set(r["after"].values()) == {200}, r["after"]
    assert how != "sound" or (r["channels"] == 2 and r["answers"]["200"] > 200)
