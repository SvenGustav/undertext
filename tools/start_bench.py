"""How long it takes from pressing something to watch until its picture moves, step by step.

    .venv\\Scripts\\python.exe tools\\start_bench.py servers            the two servers made and started: new (port 8003, the real
                                                                 code copied) and old (8004, the same, to compare with)
    .venv\\Scripts\\python.exe tools\\start_bench.py run --rounds 5     every kind of start on both, in turn
    .venv\\Scripts\\python.exe tools\\start_bench.py show               the table of the last run

The servers live in data/sim/startbench (git leaves it alone) and use tools/mock_lists.py (port 9100) in place of the
IPTV lists, so nothing here touches the real lists or the server the home uses. SVT Play is the real one.
Two screens: "tv" (the simulated LG TV of tools/sim_tv.py: processor 10 times slower, 18 Mbit/s as the TV's own
reports say) and "pc". Kinds: channel, film, episode, svt, svtlive. Times are read in the page: `first` is the first
picture on the screen, `moves` when the picture has moved on by 0.15 s."""
import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import httpx  # noqa: E402
import sim_tv  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HOME = ROOT / "data" / "sim" / "startbench"
PORTS = {"new": 8003, "old": 8004}
MOCK = "http://127.0.0.1:9100"
LISTS = [{"id": "aaaaaaaa", "kind": "xtream", "name": "Prov A", "server": MOCK, "username": "one", "password": "x"},
         {"id": "bbbbbbbb", "kind": "xtream", "name": "Prov B", "server": MOCK, "username": "two", "password": "x"}]
LIMIT = 40.0

PROBE = """(function () {
  var s = window.__st = { t0: 0 };
  function pressed() { if (s.on) { s.t0 = performance.now(); s.on = false; s.first = 0; s.moves = 0; s.m0 = null; s.last = 0; s.stop = 0; s.stopAt = 0; watch(); } }
  s.go = function (h) { s.arm(); pressed(); window.TV_START = null; location.hash = h; };  // (a card that plays at once does just this)
  s.arm = function () { s.on = true; s.t0 = 0; s.first = 0; s.moves = 0; s.held = 0; try { performance.clearResourceTimings(); performance.setResourceTimingBufferSize(3000); } catch (e) {} };
  window.addEventListener('keydown', pressed, true); window.addEventListener('mousedown', pressed, true);
  function watch() {
    var v = document.getElementById('video'), n = s.n = (s.n || 0) + 1;
    function each(now, m) {
      if (s.n !== n) { return; }
      if (!/^#\\/spela/.test(location.hash)) { v.requestVideoFrameCallback(each); return; }
      if (!s.first) { s.first = performance.now(); s.m0 = m.mediaTime; }
      else if (!s.moves && Math.abs(m.mediaTime - s.m0) >= 0.15) { s.moves = performance.now(); }
      // (and the longest a picture then stood still in its first five seconds, but for the first moment that `moves` is about)
      if (s.last && now - s.last > (s.stop || 0)) { s.stop = now - s.last; s.stopAt = s.last - s.first; }
      s.last = now;
      if (performance.now() - s.first < 5000) { v.requestVideoFrameCallback(each); }
    }
    v.requestVideoFrameCallback(each);
  }
  s.read = function () {
    return JSON.stringify({ t0: s.t0, first: s.first && s.first - s.t0, moves: s.moves && s.moves - s.t0, at: document.getElementById('video').currentTime, m0: s.m0, tv: window.TV_START || null, hash: location.hash,
      msg: (document.getElementById('pMsg').className.indexOf('hidden') < 0 ? document.getElementById('pMsg').textContent.slice(0, 80) : ''),
      res: performance.getEntriesByType('resource').filter(function (r) { return r.startTime >= s.t0 - 2 && /m3u8|\\/iptv\\/|api\\/iptv\\/(vod|channel)|api\\.svt\\.se|mp4|m4s|\\.ts|hls|core-js|cmaf/.test(r.name); }).slice(0, 60)
        .map(function (r) { return [r.name.replace(/^https?:\\/\\/[^\\/]+/, '').split('?')[0].slice(-60), Math.round(r.startTime - s.t0), Math.round(r.responseStart ? r.responseStart - s.t0 : -1), Math.round(r.responseEnd - s.t0), r.transferSize || r.encodedBodySize || 0]; }) });
  };
})();"""


# A page made ten times slower gets its timers up to seconds late while nothing on it is drawn (50 ms became 500, also on
# an empty page; not while a video plays): a dot drawn again and again keeps them exact, and work takes ten times as long as before.
AWAKE = """(function () { var c = null, n = 0;
  function f() {
    if (!c && document.body) { c = document.createElement('canvas'); c.width = c.height = 2; c.style.cssText = 'position:fixed;right:0;bottom:0;width:2px;height:2px;z-index:99999;pointer-events:none'; document.documentElement.appendChild(c); }
    if (c) { var g = c.getContext('2d'); g.fillStyle = (n++ & 1) ? '#000' : '#111'; g.fillRect(0, 0, 2, 2); }
    requestAnimationFrame(f);
  }
  requestAnimationFrame(f); })();"""


class Screen(sim_tv.TV):
    """The simulated TV, or this PC's own browser (tv=False)."""

    def __init__(self, base: str, tv: bool, slow: float, mbit: float):
        super().__init__(base, slow if tv else 1, own_profile=True)
        self.tv = tv
        if tv:
            self.call("Network.emulateNetworkConditions", offline=False, latency=4, downloadThroughput=int(mbit * 125_000), uploadThroughput=2_000_000)
        else:
            self.call("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
            self.call("Emulation.setUserAgentOverride", userAgent=sim_tv.UA.replace("Web0S; Linux/SmartTV", "Windows NT 10.0; Win64; x64").replace("Chrome/87.0.4280.88", "Chrome/143.0.0.0").replace(" WebAppManager", ""))
        self.call("Page.addScriptToEvaluateOnNewDocument", source=PROBE)
        if tv:
            self.call("Page.addScriptToEvaluateOnNewDocument", source=AWAKE)

    def open(self, hsh: str, fresh: bool) -> None:
        if fresh:
            self.call("Page.navigate", url=self.base + ("/lg/" if self.tv else "/") + hsh)
        else:
            self.js(f"location.hash = {json.dumps(hsh)}")

    def find(self, sel: str, i: int = 0, secs: float = 25) -> bool:
        until = time.time() + secs
        while time.time() < until:
            try:
                if (self.js(f"({sim_tv.PICK})({json.dumps(sel)}, -1)") or 0) > i:
                    return True
            except RuntimeError:
                pass
            time.sleep(0.1)
        return False

    def press(self, sel: str, i: int, rest: float) -> None:
        if self.tv:
            self.js(f"({sim_tv.PICK})({json.dumps(sel)}, {i})")
            time.sleep(rest)
            self.js("window.__st.arm(); window.TV_START = null")
            self.key("Enter")
            return
        box = json.loads(self.js(f"(function () {{ var a = [].slice.call(document.querySelectorAll({json.dumps(sel)})).filter(function (e) {{ var r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }}); var e = a[{i}]; e.scrollIntoView({{ block: 'center' }}); var r = e.getBoundingClientRect(); return JSON.stringify([r.left + Math.min(60, r.width / 2), r.top + r.height / 2]); }})()"))
        self.call("Input.dispatchMouseEvent", type="mouseMoved", x=box[0], y=box[1])
        time.sleep(rest)
        self.js("window.__st.arm()")
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=t, x=box[0], y=box[1], button="left", clickCount=1)

    def picture(self) -> dict:
        until, r = time.time() + LIMIT, {}
        while time.time() < until:
            r = json.loads(self.js("window.__st.read()"))
            if r["moves"] or r["msg"]:
                break
            time.sleep(0.1)
        return r


def steps(r: dict) -> dict:
    """What the time went to, from the page's own list of requests (ms after the press)."""
    res = r.get("res") or []
    def end(f): return next((x[3] for x in res if f(x[0])), None)
    lists = [x for x in res if ".m3u8" in x[0]]
    init = [x for x in res if "init" in x[0]]
    pieces = [x for x in res if x[0].endswith((".ts", ".mp4", ".m4s", ".cmfv", ".m4v")) and "init" not in x[0]]
    return {"api": end(lambda n: "/api/iptv/" in n or "/video/" in n), "library": end(lambda n: "hls.min" in n), "list": max([x[3] for x in lists[:3]], default=None),
            "header": init[0][3] if init else None, "piece asked": pieces[0][1] if pieces else None, "piece begins": pieces[0][2] if pieces else None,
            "piece here": pieces[0][3] if pieces else None, "picture": r.get("first") and round(r["first"]), "moves": r.get("moves") and round(r["moves"])}


def finish(s: "Screen", screen: str, kind: str, name: str, page: str, a) -> dict:
    r = s.picture()
    got = {"screen": screen, "kind": kind, "turn": name, "steps": steps(r), "raw": r, "page": page}
    if not r.get("moves"):
        got["error"] = r.get("msg") or "no picture"
    time.sleep(a.watch)
    got["steps"]["stop"] = round(s.js("window.__st.stop") or 0)
    s.js("location.hash = '#/min-lista'")
    time.sleep(1.2)
    return got


def calm(most: int = 35, wait: float = 900) -> int:
    """Waits until nothing else keeps the PC busy (another project's tests made every start here three times slower)."""
    until, load = time.time() + wait, 100
    while time.time() < until:
        load = max(sim_tv.pc_load(), sim_tv.pc_load())
        if load <= most:
            break
        time.sleep(5)
    return load


def one(base: str, screen: str, kind: str, k: int, a) -> list[dict]:
    """A browser opened, the kind of thing started twice: once as the first thing played, once later."""
    calm()
    s, out = Screen(base, screen == "tv", a.slow, a.mbit), []
    film = a.offset + k * 2 + (0 if screen == "tv" or a.again else 25)  # (each screen a film of its own: the second to open one finds it made)
    try:  # (at once: a server that doesn't answer left a browser open and playing each time, and the PC full of them)
        s.ids = [c["id"] for c in httpx.get(base + "/api/iptv/channels?pick=1", timeout=20).json()["channels"][:40]]
        s.call("Page.navigate", url=base + "/api/lg/version")
        time.sleep(0.3)
        s.js("localStorage.clear()")
        for turn, name in enumerate(("first", "later")):
            i = (k * 2 + turn) * 7 % 40
            page = sel = ""
            if kind == "channel":
                page, sel, i = "#/kanaler", "#view .iptv-row", i % 12
            elif kind == "film":
                page, sel, i = f"#/iptv/film/vod-aaaaaaaa-m{1001 + film + turn}", "#view .btn-play", 0
            elif kind == "episode":
                page, sel, i = f"#/iptv/serie/ser-aaaaaaaa-{1001 + a.offset % 30 + (k * 2 + turn) % 8}", "#view .btn-play", 0
            elif kind == "svt":
                page, sel, i = a.svt[(k * 2 + turn) % len(a.svt)], "#view .btn-play", 0
            else:
                page, sel, i = "#/direkt", "#view .channel", (k * 2 + turn) % 3
            if kind.endswith("-direct"):  # from a card that plays at once ("Fortsätt titta", a match): no page of its own was open before
                what = {"channel": s.ids[i % 12], "film": f"vod-aaaaaaaa-m{1101 + film + turn}",
                        "episode": f"vod-aaaaaaaa-e{(1001 + a.offset % 30 + (k * 2 + turn) % 8) * 100 + 5 + k % 10}-s{1001 + a.offset % 30 + (k * 2 + turn) % 8}"}[kind.split("-")[0]]
                if turn == 0:
                    s.open("#/", fresh=True)
                    s.find("#view a[href]")
                time.sleep(a.settle)
                s.js(f"window.__st.go('#/spela/{what}')")
                out.append(finish(s, screen, kind, name, "#/", a))
                continue
            s.open(page, fresh=turn == 0)
            if turn:
                time.sleep(1.0)
            if not s.find(sel, i):
                out.append({"screen": screen, "kind": kind, "turn": name, "error": "nothing to press on " + page})
                continue
            time.sleep(a.settle)
            s.press(sel, i, a.rest)
            out.append(finish(s, screen, kind, name, page, a))
        if s.errors:
            out.append({"screen": screen, "kind": kind, "turn": "-", "error": "; ".join(s.errors[:3])})
    finally:
        s.close()
        shutil.rmtree(s.dir, ignore_errors=True)
    return out


def servers(which: list[str], copy: bool) -> None:
    for name in which:
        top = HOME / name
        if copy:
            for part in ("app", "static", "tools"):
                shutil.rmtree(top / "code" / part, ignore_errors=True)
                shutil.copytree(ROOT / part, top / "code" / part, ignore=shutil.ignore_patterns("__pycache__"))
        if not (top / "data" / "iptv" / "sources.json").exists():
            if name != "new" and not (top / "data" / "catalog.json").exists():
                shutil.copytree(HOME / "new" / "data", top / "data", dirs_exist_ok=True)
            (top / "data" / "iptv").mkdir(parents=True, exist_ok=True)
            (top / "data" / "iptv" / "sources.json").write_text(json.dumps(LISTS), encoding="utf-8")
        (top / "tmp").mkdir(exist_ok=True)
        pid = top / "pid"
        if pid.exists():  # (only the one this tool started)
            subprocess.run(["taskkill", "/T", "/F", "/PID", pid.read_text().strip()], capture_output=True)
            time.sleep(0.5)
        env = os.environ | {"SIM_PORT": str(PORTS[name]), "TEMP": str(top / "tmp"), "TMP": str(top / "tmp")}
        p = subprocess.Popen([sys.executable, str(top / "code" / "tools" / "sim_server.py")], env=env, cwd=top / "code",
                             stdout=open(top / "out.log", "wb"), stderr=subprocess.STDOUT, creationflags=0x08000000)
        pid.write_text(str(p.pid))
    for name in which:
        base, until = f"http://127.0.0.1:{PORTS[name]}", time.time() + 60
        while time.time() < until:
            try:
                if httpx.get(base + "/api/info", timeout=3).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.4)
        else:
            sys.exit(f"{name} didn't start: see {HOME / name / 'server.log'}")
        for s in LISTS:
            if not (HOME / name / "data" / "iptv" / f"{s['id']}.vod.json").exists():
                httpx.post(f"{base}/api/iptv/sources/{s['id']}/refresh", timeout=60)
                t = time.time()
                while time.time() - t < 60 and not (HOME / name / "data" / "iptv" / f"{s['id']}.vod.json").exists():
                    time.sleep(0.3)
        print(name, base, "ready")


def pct(v: list, p: float):
    return round(sim_tv.pct([float(x) for x in v], p)) if v else None


def show(rows: list[dict]) -> None:
    cols = ["api", "library", "list", "header", "piece asked", "piece begins", "piece here", "picture", "moves", "stop"]
    print(f"{'screen kind turn side':32} {'n':>3} " + " ".join(f"{c:>18}" for c in cols) + "   (p50/p90/slowest, ms after the press)")
    keys = sorted({(r["screen"], r["kind"], r["turn"], r["side"]) for r in rows if "steps" in r})
    for k in keys:
        rs = [r for r in rows if "steps" in r and (r["screen"], r["kind"], r["turn"], r["side"]) == k]
        cells = []
        for c in cols:
            v = [r["steps"][c] for r in rs if r["steps"].get(c) is not None]
            cells.append(f"{pct(v, .5)}/{pct(v, .9)}/{pct(v, 1)}" if v else "-")
        print(f"{' '.join(k):32} {len(rs):>3} " + " ".join(f"{c:>18}" for c in cells))
    for r in rows:
        if r.get("error"):
            print("error:", r["side"], r["screen"], r["kind"], r["turn"], r["error"][:200])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["servers", "run", "show"])
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--sides", default="new,old")
    ap.add_argument("--screens", default="tv,pc")
    ap.add_argument("--kinds", default="channel,channel-direct,film,film-direct,episode,episode-direct,svt,svtlive")
    ap.add_argument("--slow", type=float, default=10)
    ap.add_argument("--mbit", type=float, default=18)
    ap.add_argument("--rest", type=float, default=0.15, help="s the marker or pointer rests on it before the press")
    ap.add_argument("--settle", type=float, default=0.5, help="s the page is looked at first")
    ap.add_argument("--watch", type=float, default=4.0)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--svt", default="", help="SVT pages (#/titel/...), comma between")
    ap.add_argument("--name", default="last")
    ap.add_argument("--again", action="store_true", help="the PC opens the film the TV just had")
    ap.add_argument("--anew", action="store_true", help="run: both servers started again before each round")
    ap.add_argument("--keep", action="store_true", help="servers: don't copy the code anew")
    a = ap.parse_args()
    if a.what == "servers":
        servers(a.sides.split(","), not a.keep)
        return
    f = HOME / f"run-{a.name}.json"
    if a.what == "show":
        show(json.loads(f.read_text(encoding="utf-8")))
        return
    a.svt = [x for x in a.svt.split(",") if x] or json.loads((HOME / "svt.json").read_text(encoding="utf-8"))
    rows = []
    sides = a.sides.split(",")
    for k in range(a.rounds):
        if a.anew:
            servers(sides, False)
        for kind in a.kinds.split(","):
            for screen in a.screens.split(","):
                for side in (sides if k % 2 == 0 else sides[::-1]):
                    try:
                        got = one(f"http://127.0.0.1:{PORTS[side]}", screen, kind, k, a)
                    except Exception as e:
                        got = [{"screen": screen, "kind": kind, "turn": "-", "error": f"{type(e).__name__}: {str(e)[:200]}"}]
                        (HOME / "dump").touch()  # (a server with a watcher for it says where its threads are)
                    rows += [r | {"side": side, "round": k, "load": sim_tv.pc_load()} for r in got]
                    f.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        print(f"round {k + 1}/{a.rounds} done, PC load {sim_tv.pc_load()}%", flush=True)
    show(rows)


if __name__ == "__main__":
    main()
