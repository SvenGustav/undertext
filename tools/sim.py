"""The second server, for trying changes on before the real one gets them: its own copy of the code and the data,
under data/sim (which git leaves alone), served on port 8001 by tools/sim_server.py.

    .venv\\Scripts\\python.exe tools\\sim.py prepare     the code and the data copied anew from the real ones
    .venv\\Scripts\\python.exe tools\\sim.py code        only the code copied anew (the data is kept)
    .venv\\Scripts\\python.exe tools\\sim.py changed     what differs between the copy's code and the real code
    .venv\\Scripts\\python.exe tools\\sim.py promote     the copy's changed files written over the real ones
    .venv\\Scripts\\python.exe tools\\sim.py lists       the copy may use the IPTV lists (their accounts copied in)
    .venv\\Scripts\\python.exe tools\\sim.py twin        a twin with the real code (data/sim/twin, port 8002): the same steps
                                                 run on both in turn (tools/sim_tv.py --against), so a busy PC slows both

The real server's static files are what the TV loads, and a change to them reaches the TV the next time it leaves
the player: so a change is made in the copy, measured there (tools/sim_tv.py), and only then promoted."""
import filecmp
import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIM = ROOT / "data" / "sim"
CODE, DATA = SIM / "code", SIM / "data"
PARTS = ["app", "static", "tools"]  # (the code; .env stays out: the copy is given no keys)
SKIP = {"__pycache__"}
# The data a server reads to answer pages. Not the models and tools (3 GB, and the copy runs neither), not the
# saved subtitle jobs (it would take them up again), not the logs.
FILES = ["catalog.json", "genre_facts.json", "trailers.json", "youtube.json", "lock.json", "progress.json"]
DIRS = ["cache", "iptv"]
DBS = ["kept.db", "people.db", "searches.db"]


def _files(top: Path):
    for p in sorted(top.rglob("*")):
        if p.is_file() and not SKIP & set(p.parts):
            yield p


def copy_code() -> None:
    for part in PARTS:
        dst = CODE / part
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(ROOT / part, dst, ignore=shutil.ignore_patterns(*SKIP))
    print("code copied to", CODE)


def copy_data() -> None:
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True)
    src = ROOT / "data"
    for f in FILES:
        if (src / f).exists():
            shutil.copy2(src / f, DATA / f)
    for d in DIRS:
        if (src / d).exists():
            shutil.copytree(src / d, DATA / d)
    strip_lists(DATA / "iptv" / "sources.json")  # (the copy can't reach the lists unless `lists`: each has one connection)
    for db in DBS:  # (read through sqlite: the running server may be writing to it)
        if (src / db).exists():
            a, b = sqlite3.connect(f"file:{src / db}?mode=ro", uri=True), sqlite3.connect(DATA / db)
            a.backup(b)
            a.close()
            b.close()
    print("data copied to", DATA)


def strip_lists(lists: Path) -> None:
    """The lists' accounts taken out of a copy's sources.json: no account, no password, no address."""
    if lists.exists():
        srcs = json.loads(lists.read_text(encoding="utf-8"))
        for s in srcs:
            s.update(username="", password="", server="http://127.0.0.1:9", epg_url="", guide_urls=[])
            if "url" in s:
                s["url"] = "http://127.0.0.1:9/"
        lists.write_text(json.dumps(srcs, ensure_ascii=False), encoding="utf-8")


def make_twin() -> None:
    """data/sim/twin: the real code on a copy of the copy's data (the lists' accounts left out: each list has one
    connection, and the twin and the copy would take turns on it)."""
    twin = SIM / "twin"
    for part in PARTS:
        dst = twin / "code" / part
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(ROOT / part, dst, ignore=shutil.ignore_patterns(*SKIP))
    if not (twin / "data").exists():
        shutil.copytree(DATA, twin / "data", ignore=shutil.ignore_patterns("*.log*"))
        strip_lists(twin / "data" / "iptv" / "sources.json")
    print("twin made in", twin)


def changed() -> list[tuple[Path, Path]]:
    out = []
    for part in PARTS:
        for p in _files(CODE / part):
            real = ROOT / p.relative_to(CODE)
            if not real.exists() or not filecmp.cmp(p, real, shallow=False):
                out.append((p, real))
    return out


def main() -> None:
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "prepare":
        copy_code()
        copy_data()
    elif what == "lists":  # (only when nobody at home uses them: each list has one connection)
        shutil.copy2(ROOT / "data" / "iptv" / "sources.json", DATA / "iptv" / "sources.json")
        print("the copy may now use the lists")
    elif what == "twin":
        make_twin()
    elif what == "code":
        copy_code()
    elif what in ("changed", "promote"):
        diff = changed()
        for p, real in diff:
            print(("promoted " if what == "promote" else "changed ") + str(real.relative_to(ROOT)))
            if what == "promote":
                shutil.copy2(p, real)
        if not diff:
            print("the copy's code is the same as the real code")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
