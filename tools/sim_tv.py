"""A simulated LG TV that uses the app by itself and times everything it does, on the second server (tools/sim.py).

    .venv\\Scripts\\python.exe tools\\sim_tv.py --label "what changed" [--rounds 6] [--slow 10] [--base http://127.0.0.1:8001]

A headless Edge at the TV's size, with the TV's name (user agent), its processor slowed down (--slow times, set so
that a key press takes about as long as on the real TV) and the home's Wi-Fi. It is driven with the remote's keys:
it starts the app, moves around the first page, opens tabs and programmes, searches letter by letter, plays an SVT
video for a while, uses the player's keys, closes it and goes back. Each round takes its own random way.

Times are taken the way the TV's own report takes them: from the key press until the screen shows the result (two
frames after the page has changed), or until a page has stopped changing. Each run is kept in data/sim/runs, and
its p50, p90 and p99 for each feature in data/sim/history.json, which tools/sim_chart.py draws."""
import argparse
import hashlib
import json
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import httpx
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parent.parent
SIM = ROOT / "data" / "sim"
RUNS = SIM / "runs"
HISTORY = SIM / "history.json"
BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe", "/usr/bin/chromium", "/usr/bin/google-chrome"]
UA = ("Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/87.0.4280.88 Safari/537.36 "
      "WebAppManager")
KEYS = {"Up": ("ArrowUp", 38), "Down": ("ArrowDown", 40), "Left": ("ArrowLeft", 37), "Right": ("ArrowRight", 39),
        "Enter": ("Enter", 13), "Back": ("Escape", 27)}
QUERIES = ["bron", "agenda", "rapport", "doku", "barn", "skavlan", "fotboll", "deckare", "film", "melodifestivalen"]
FILMS = ["about a boy", "inception", "titanic", "matrix", "gladiator", "notting hill", "interstellar", "jaws"]
TABS = ["#/kategorier", "#/a-o", "#/direkt", "#/kanaler", "#/min-lista"]
TAB_NAMES = {"#/": "Start", "#/kategorier": "Kategorier", "#/a-o": "A–Ö", "#/direkt": "Direkt", "#/sport": "Sport", "#/kanaler": "Kanaler", "#/min-lista": "Min lista"}
LIMIT_MS = 15000

# In the page from its first line: each key press is timed until two frames after it was handled, the last change to
# the page is noted, and every time the page's script ran 100 ms or more without a break (a freeze).
PROBE = """(function () {
  var s = window.__sim = { keys: [], last: 0, freezes: [] };
  window.addEventListener('keydown', function (e) {
    var t0 = performance.now(), h0 = location.hash;
    requestAnimationFrame(function () { requestAnimationFrame(function () {
      s.keys.push({ k: e.key, t0: t0, ms: performance.now() - t0, hash: location.hash, moved: h0 !== location.hash });
    }); });
  }, true);
  window.addEventListener('input', function (e) {  // (the TV's on-screen keyboard: text, not key presses)
    var t0 = performance.now();
    requestAnimationFrame(function () { requestAnimationFrame(function () {
      s.keys.push({ k: 'text', t0: t0, ms: performance.now() - t0, hash: location.hash, moved: false });
    }); });
  }, true);
  // A page opened: when its first content (anything to choose) is on the screen. What #view held before is not
  // counted, unless it comes back (a page kept for Back).
  var FIRST = '#view a[href], #view button, #view [tabindex], #view .empty';
  s.arm = function (hash) {
    var v = document.getElementById('view');
    s.old = new WeakSet(v ? [].slice.call(v.children) : []); s.want2 = hash; s.armed = true; s.first = 0; s.firstShown = 0;
    (function each() { if (s.armed && !s.first) { firstCheck(); requestAnimationFrame(each); } })();  // (also each frame: a page drawn before its address changes has no change after it)
  };
  function firstCheck() {
    if (!s.armed || s.first || (s.want2 && location.hash !== s.want2)) { return; }
    var v = document.getElementById('view'); if (!v) { return; }
    var found = [].some.call(v.querySelectorAll(FIRST), function (e) {
      var top = e; while (top.parentNode && top.parentNode !== v) { top = top.parentNode; }
      if (s.old.has(top) && !s.backOk) { return false; }
      var r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0;
    });
    if (found) { s.first = performance.now(); requestAnimationFrame(function () { requestAnimationFrame(function () { s.firstShown = performance.now(); }); }); }
  }
  function watch() {
    if (!document.body) { return setTimeout(watch, 20); }
    new MutationObserver(function () {
      s.last = performance.now();  // (nothing measured here: reading where things are would lay the page out at once, which the TV wouldn't)
      if (s.wantHash && !s.hits && location.hash === s.wantHash && document.querySelector('#view a[href^="#/titel/"], #view a[href^="#/iptv/"]')) {  // a search's first hits
        s.hits = s.last;
        requestAnimationFrame(function () { requestAnimationFrame(function () { s.hitsShown = performance.now(); }); });
      }
      if (!s.tiles && document.querySelector('#view a[href^="#/titel/"] img, #view a[href^="#/titel/"]')) {  // the first tiles: the app can be used
        s.tiles = s.last;
        requestAnimationFrame(function () { requestAnimationFrame(function () { s.tilesShown = performance.now(); }); });
      }
    }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });  // (content, and what is shown or hidden: not the marker moving, nor a picture fading in)
  }
  watch();
  try { new PerformanceObserver(function (l) { l.getEntries().forEach(function (e) { if (e.duration >= 100) { s.freezes.push([e.startTime, e.duration]); } }); }).observe({ entryTypes: ['longtask'] }); } catch (e) {}
})();"""

# What the selector finds that is shown (a row drawn bit by bit has tiles that aren't yet), and the focus put on the
# i-th of them the way the remote puts it (the TV's page is moved, not scrolled).
PICK = """(function (sel, i) {
  var all = [].slice.call(document.querySelectorAll(sel)).filter(function (e) { var r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; });
  if (i < 0) { return all.length; }
  var e = all[i]; if (!e) { return 0; }
  if (window.TV_FOCUS) { window.TV_FOCUS(e); } else { e.focus(); }
  return document.activeElement === e ? 1 : 0;
})"""

# A page is ready when its content is there, nothing is still loading, and nothing has changed for a while.
READY = """(function (t0, quietMs) {
  var v = document.getElementById('view'), s = window.__sim, now = performance.now();
  var player = document.querySelector('#player.open, .player.open, #player:not([hidden])');
  var busy = !v || !v.firstChild || !!v.querySelector('.spinner, .skeleton');
  return JSON.stringify({ busy: busy, quiet: now - Math.max(s.last, t0), last: Math.max(s.last, t0) - t0, hash: location.hash, player: !!player });
})"""


class TV:
    def __init__(self, base: str, slow: float, own_profile: bool = False):
        exe = next((b for b in BROWSERS if Path(b).exists()), None) or shutil.which("msedge") or shutil.which("chrome")
        if not exe:
            sys.exit("No Edge or Chrome found.")
        # One profile kept from round to round, as the TV keeps its cache (pictures, and the app's compiled code)
        # between starts: with a new one each time, compiling the app froze the start for 1.7 s more than on the TV.
        self.base, self.dir = base.rstrip("/"), str(SIM / "svt-sim-tv-profile")
        if own_profile:  # (a look of its own beside a run: a profile can be open in one browser only)
            self.dir = tempfile.mkdtemp(prefix="svt-sim-tv-")
        Path(self.dir, "DevToolsActivePort").unlink(missing_ok=True)
        self.proc = subprocess.Popen([exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.dir}", "--no-first-run",
                                      "--no-default-browser-check", "--mute-audio", "--autoplay-policy=no-user-gesture-required",
                                      "--window-size=1920,1080", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file, until = Path(self.dir) / "DevToolsActivePort", time.time() + 20
        while not port_file.exists():
            if time.time() > until:
                raise RuntimeError("the browser didn't start")
            time.sleep(0.1)
        time.sleep(0.3)
        port = int(port_file.read_text().split()[0])
        page = next(t for t in httpx.get(f"http://127.0.0.1:{port}/json", timeout=10).json() if t["type"] == "page")
        self.link = connect(page["webSocketDebuggerUrl"], max_size=None, ping_interval=None)  # (a wait with events unread isn't a lost browser)
        self.ws, self.n, self.errors = self.link.__enter__(), 0, []
        self.call("Runtime.enable")
        self.call("Page.enable")
        self.call("Network.enable")
        self.call("Emulation.setDeviceMetricsOverride", width=1920, height=1080, deviceScaleFactor=1, mobile=False)
        self.call("Emulation.setUserAgentOverride", userAgent=UA)
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)  # (a headless page is never "in front": typing needs it)
        self.call("Emulation.setCPUThrottlingRate", rate=slow)
        # The TV on the home's Wi-Fi: some 40 Mbit/s and a few ms to the PC.
        self.call("Network.emulateNetworkConditions", offline=False, latency=4, downloadThroughput=5_000_000, uploadThroughput=2_000_000)
        self.call("Page.addScriptToEvaluateOnNewDocument", source=PROBE)
        # No English made by ear (the second server has no Whisper), and nothing shared with other screens.
        self.call("Page.addScriptToEvaluateOnNewDocument", source="try{localStorage.setItem('sg.subs','\"sv\"');localStorage.setItem('sg.share','false');}catch(e){}")

    def call(self, method: str, **params) -> dict:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv(timeout=60))
            if m.get("id") == self.n:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error'].get('message')}")
                return m.get("result", {})
            if m.get("method") == "Runtime.exceptionThrown":
                d = m["params"].get("exceptionDetails", {})
                self.errors.append((d.get("exception", {}).get("description") or d.get("text") or "an error").splitlines()[0][:160])

    def js(self, expr: str):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("text", "script error"))
        return r.get("result", {}).get("value")

    def now(self) -> float:
        return self.js("performance.now()")

    def key(self, name: str) -> dict | None:
        """Press a key as the remote does, and return its timing: until the screen showed it."""
        k, code = KEYS[name]
        n = self.js("window.__sim ? window.__sim.keys.length : 0")
        extra = {"text": "\r"} if k == "Enter" else {}
        self.call("Input.dispatchKeyEvent", type="rawKeyDown" if not extra else "keyDown", key=k, code=k if k.startswith("Arrow") else k,
                  windowsVirtualKeyCode=code, nativeVirtualKeyCode=code, **extra)
        self.call("Input.dispatchKeyEvent", type="keyUp", key=k, code=k, windowsVirtualKeyCode=code, nativeVirtualKeyCode=code)
        return self.wait_key(n)

    def type_char(self, ch: str) -> dict | None:
        n = self.js("window.__sim ? window.__sim.keys.length : 0")
        self.call("Input.insertText", text=ch)  # (as the TV's on-screen keyboard types)
        return self.wait_key(n)

    def wait_key(self, n: int) -> dict | None:
        until = time.time() + LIMIT_MS / 1000
        while time.time() < until:
            got = self.js(f"window.__sim && window.__sim.keys.length > {n} ? JSON.stringify(window.__sim.keys[{n}]) : ''")
            if got:
                return json.loads(got)
            time.sleep(0.03)
        return None

    def settle(self, t0: float, quiet_ms: int = 400, want=None) -> dict:
        """Wait until the page is ready (see READY), and say how long after t0 it last changed."""
        until = time.time() + LIMIT_MS / 1000 + quiet_ms / 1000
        while True:
            r = json.loads(self.js(f"({READY})({t0}, {quiet_ms})"))
            ok = (not r["busy"] or r["player"]) and r["quiet"] >= quiet_ms and (want is None or want(r))
            if ok:
                return {"ms": r["last"], "hash": r["hash"]}
            if time.time() > until:
                return {"ms": LIMIT_MS, "hash": r["hash"], "timeout": True}
            time.sleep(0.12)

    def close(self) -> None:
        for step in (lambda: self.call("Browser.close"), lambda: self.link.__exit__(None, None, None), lambda: self.proc.wait(10)):
            try:
                step()
            except Exception:
                pass
        if self.proc.poll() is None:
            self.proc.kill()


def lists_free() -> bool:
    """Whether the lists may be used now: each has one connection, so not while a screen at home plays from them.
    The real server's log: the TV's report (every 10-30 s while it plays) in the last 90 s."""
    log = ROOT / "data" / "server.log"
    try:
        with log.open("rb") as f:
            f.seek(max(0, log.stat().st_size - 400_000))
            tail = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return False
    now = datetime.now()
    for line in reversed(tail):
        if " tv: " not in line:
            continue
        try:
            at = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if (now - at).total_seconds() > 90:
            break
        if '"play":{"id":"#/spela/iptv-' in line or '"play":{"id":"#/spela/vod-' in line:
            return False
    return True


class Run:
    def __init__(self, tv: TV, rnd: random.Random, lists: bool = False):
        self.tv, self.rnd, self.samples, self.lists = tv, rnd, [], lists
        self.seed = rnd.randrange(1 << 30)

    def at(self, step: int) -> random.Random:
        """Each step's own chance (so two servers that show different pages still take the same steps after it)."""
        self.rnd = random.Random(self.seed * 100 + step)
        return self.rnd

    def rec(self, feature: str, ms, detail: str = "", timeout: bool = False) -> None:
        if ms is None:
            ms, timeout = LIMIT_MS, True
        self.samples.append({"f": feature, "ms": round(float(ms), 1), "d": detail[:160], "to": timeout, "at": time.time()})

    def press(self, feature: str, name: str) -> dict | None:
        r = self.tv.key(name)
        self.rec(feature, r["ms"] if r else None, r["hash"] if r else "")
        return r

    def start_app(self) -> None:
        tv = self.tv
        # The same remembered state at every start, on either server (data/sim/tv-state.json: what is being watched,
        # channels seen): a browser keeps it for each address apart, and what one run played made the next one's Min
        # lista and "Fortsätt titta" longer, on that server only.
        state = SIM / "tv-state.json"
        if state.exists():
            tv.call("Page.navigate", url=tv.base + "/api/lg/version")
            time.sleep(0.8)
            tv.js(f"(function (s) {{ localStorage.clear(); Object.keys(s).forEach(function (k) {{ localStorage.setItem(k, s[k]); }}); return 1; }})({state.read_text(encoding='utf-8')})")
        tv.call("Page.navigate", url=tv.base + "/lg/#/")
        time.sleep(0.5)
        until = time.time() + 30
        while time.time() < until:
            try:
                if tv.js("!!(window.__sim && window.__sim.tilesShown)"):
                    break
            except RuntimeError:
                pass
            time.sleep(0.2)
        shown = tv.js("window.__sim && window.__sim.tilesShown || 0")
        self.rec("start app", shown or None)  # (from the start of the page's loading until its first tiles are on the screen)
        r = tv.settle(0, 600)
        self.rec("start app: all drawn", r["ms"], timeout=r.get("timeout", False))

    def move_around(self, feature: str, n: int) -> None:
        for _ in range(n):
            self.press(feature, self.rnd.choice(["Down", "Down", "Right", "Right", "Right", "Left", "Up"]))

    def open_by_focus(self, feature: str, selector: str, want=None) -> dict | None:
        """Put the focus on one of what the selector finds (as the remote would have), press OK, and time the page."""
        tv = self.tv
        n = tv.js(f"({PICK})({json.dumps(selector)}, -1)")
        if not n or not tv.js(f"({PICK})({json.dumps(selector)}, {self.rnd.randrange(min(n, 12))})"):
            return None
        # (any page that comes counts, whatever its address: a tile's address may lead on to a shorter one)
        tv.js("window.__sim.backOk = false; window.__sim.arm(null)")
        time.sleep(0.3)
        h0 = tv.js("location.hash")
        k = tv.key("Enter")
        if not k:
            self.rec(feature, None)
            return None
        return self.timed_page(feature, k, want, h0=h0)

    def timed_page(self, feature: str, k: dict, want=None, back: bool = False, h0: str | None = None) -> dict | None:
        """After a key that opens a page: when its first content showed (feature), and when it stopped changing.
        A press that opened nothing (the address is the same) is counted as missed, not timed."""
        tv = self.tv
        r = tv.settle(k["t0"], 400, want)
        if h0 is not None and r["hash"] == h0:
            tv.js("window.__sim.armed = false")
            self.rec("missed press", 0, feature)
            return None
        shown = tv.js("window.__sim.firstShown || 0")
        while not shown and tv.js("performance.now()") - k["t0"] < LIMIT_MS:  # (quiet before its paint: a long frame)
            time.sleep(0.1)
            shown = tv.js("window.__sim.firstShown || 0")
        self.rec(feature, shown - k["t0"] if shown else None, r["hash"], not shown)
        if not back:
            self.rec("page: all drawn", max(r["ms"], shown - k["t0"] if shown else 0), r["hash"], r.get("timeout", False))  # (it is on the screen once painted)
        tv.js("window.__sim.armed = false")
        return r

    def search(self) -> None:
        tv, q = self.tv, self.rnd.choice(QUERIES)
        tv.js(f"({PICK})('#searchInput', 0)")
        k = tv.key("Enter")  # (the box is locked until OK opens it, as on the TV: no keyboard pops up while moving past)
        self.rec("open the search box", k["ms"] if k else None)
        tv.js("document.getElementById('searchInput').value = ''")
        last = None
        typed = q[: self.rnd.randint(3, len(q))]
        tv.js(f"window.__sim.wantHash = '#/sok/' + encodeURIComponent({json.dumps(typed)}); window.__sim.hits = 0; window.__sim.hitsShown = 0")
        for ch in typed:
            last = tv.type_char(ch)
            self.rec("type a letter", last["ms"] if last else None, q)
            time.sleep(self.rnd.uniform(0.15, 0.5))
        if last and tv.js("document.getElementById('searchInput').value") != typed:  # (the letters missed the box: not a wait)
            self.rec("missed press", 0, "search box")
            return
        if last:
            r = tv.settle(last["t0"], 1500)  # (the search waits for the typing to stop)
            shown = tv.js("window.__sim.hitsShown || 0")
            self.rec("search: first hits", shown - last["t0"] if shown else None, typed)
            self.rec("search results", r["ms"], typed, r.get("timeout", False))

    def play(self, kind: str = "play", selector: str = "#view .btn-play") -> None:
        """OK on what plays (Spela on a programme's page, a channel's row), watch for a while, use the player's keys,
        close it. kind: "play" (SVT), "channel" or "film" (from a list)."""
        tv = self.tv
        n = tv.js(f"({PICK})({json.dumps(selector)}, -1)")
        i = self.rnd.randrange(min(n, 15)) if kind == "channel" and n else 0
        if not n or not tv.js(f"window.TV_START = null; ({PICK})({json.dumps(selector)}, {i})"):
            return
        time.sleep(0.3)
        tv.key("Enter")
        until, pic = time.time() + 30, None
        while time.time() < until:
            pic = tv.js("window.TV_START && window.TV_START.pic ? JSON.stringify(window.TV_START) : ''")
            if pic:
                break
            time.sleep(0.2)
        st = json.loads(pic) if pic else None
        hsh = tv.js("location.hash")
        self.rec(f"{kind}: first picture", st["pic"] if st else None, hsh + (" " + json.dumps(st, separators=(",", ":")) if st else ""))
        if st and "piece" in st and "fed" in st:
            self.rec(f"{kind}: first piece unpacked", st["fed"] - st["piece"], hsh)
        if not st:
            tv.key("Back")
            return
        time.sleep(self.rnd.uniform(4, 9))
        for _ in range(self.rnd.randint(2, 4)):
            self.press("player key", self.rnd.choice(["Down", "Up", "Right", "Left"]))
            time.sleep(self.rnd.uniform(0.3, 1.2))
        k = tv.key("Back")
        if k and "/spela/" in (tv.js("location.hash") or ""):
            k = tv.key("Back")  # (the first Back may only hide the controls)
        if k:
            r = tv.settle(k["t0"], 400, lambda x: "/spela/" not in x["hash"])
            self.rec("close player", r["ms"], r["hash"], r.get("timeout", False))

    def round(self) -> None:
        tv = self.tv
        rnd = self.at(1)
        self.start_app()
        self.move_around("move on first page", rnd.randint(6, 14))
        rnd = self.at(2)
        for j, tab in enumerate(rnd.sample(TABS, rnd.randint(2, 4))):
            self.open_by_focus(f"open tab {TAB_NAMES[tab]}", f'#nav a[href="{tab}"]')
            self.at(20 + j)
            self.move_around("move on a tab", self.rnd.randint(3, 8))
        self.at(30)  # (a step of its own: the others' random choices stay as they were)
        if self.open_by_focus("open tab Sport", '#nav a[href="#/sport"]'):
            self.move_around("move on a tab", self.rnd.randint(3, 8))
        rnd = self.at(3)
        self.open_by_focus("open tab Start", '#nav a[href="#/"]')
        r = self.open_by_focus("open a programme", '#view a[href^="#/titel/"]')
        if r:
            rnd = self.at(4)
            time.sleep(rnd.uniform(1.5, 4))  # (its text read before anything is pressed, as people do)
            self.move_around("move on a programme", rnd.randint(2, 5))
            if rnd.random() < 0.85:
                self.play()
            tv.js("window.__sim.arm(null); window.__sim.backOk = true")
            k = tv.key("Back")
            if k:
                self.timed_page("go back", k, back=True)
        tv.js("location.hash = '#/sok'")
        time.sleep(1)
        rnd = self.at(5)
        self.search()
        tv.key("Down")
        self.at(6)
        self.open_by_focus("open a search result", '#view a[href^="#/titel/"], #view a[href^="#/iptv/"]')
        rnd = self.at(7)
        if self.lists and lists_free() and rnd.random() < 0.7:
            self.open_by_focus("open tab Kanaler", '#nav a[href="#/kanaler"]')
            self.play("channel", "#view .iptv-row")
        if self.lists and lists_free() and rnd.random() < 0.5:
            tv.js("location.hash = '#/sok'")
            time.sleep(1)
            q = rnd.choice(FILMS)
            tv.js(f"({PICK})('#searchInput', 0)")
            tv.key("Enter")
            tv.js("document.getElementById('searchInput').value = ''")
            for ch in q:
                tv.type_char(ch)
            time.sleep(2.5)
            tv.key("Down")  # (out of the box, to the results)
            if self.open_by_focus("open a list's film", '#view a[href^="#/iptv/film/"]'):
                self.play("film")
                tv.key("Back")


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


def named(s: dict) -> str:
    if s["f"] == "open a tab":
        return "open tab " + TAB_NAMES.get(s["d"].split("/")[0] + ("/" + s["d"].split("/")[1] if "/" in s["d"] else ""), "?")
    return s["f"]


def summary(samples: list[dict]) -> dict:
    by: dict[str, list[float]] = {}
    for s in samples:
        s["f"] = named(s)
        by.setdefault(s["f"], []).append(s["ms"])
    return {f: {"n": len(v), "p50": pct(v, 0.5), "p90": pct(v, 0.9), "p99": pct(v, 0.99), "max": round(max(v), 1),
                "mean": round(statistics.fmean(v), 1)} for f, v in sorted(by.items())}


def pc_load() -> int:
    """The processor's load now, in %: others' work on this PC makes the simulated TV slower too."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-c", "(Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return int(float(out))
    except Exception:
        return -1


def code_stamp() -> str:
    code = SIM / "code"
    h = hashlib.sha1()
    for p in sorted(list((code / "static").rglob("*")) + list((code / "app").rglob("*.py"))):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True, help="what changed since the last run, for the chart")
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--slow", type=float, default=10, help="how many times slower the TV's processor is than this PC's")
    ap.add_argument("--base", default="http://127.0.0.1:8001")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--lists", action="store_true", help="also play channels and films from the IPTV lists (when no screen at home does)")
    ap.add_argument("--against", default=None, help="the twin with the real code (http://127.0.0.1:8002): each round's same steps "
                    "are taken there too, just before or after, so a busy PC slows both alike (no lists then: the twin has none)")
    a = ap.parse_args()
    if ":8000" in a.base or ":8000" in (a.against or ""):
        sys.exit("The simulated TV uses the second server (port 8001), not the one the home uses.")
    rnd = random.Random(a.seed)
    RUNS.mkdir(parents=True, exist_ok=True)
    stamp, t0 = datetime.now().strftime("%Y%m%d-%H%M%S"), time.time()
    samples, errors, load, old = [], [], [pc_load()], []
    for i in range(a.rounds):
        if a.against:  # the same steps on both, the order turned each round (what comes second finds a warmer PC)
            seed = rnd.randrange(1 << 30)
            sides = [(a.base, samples), (a.against, old)]
            for base, into in (sides if i % 2 == 0 else sides[::-1]):
                waited = time.time()  # (a short wait only: a busy PC slows both sides alike here)
                while pc_load() > 70 and time.time() - waited < 60:
                    time.sleep(15)
                tv = TV(base, a.slow)
                run = Run(tv, random.Random(seed), False)
                try:
                    run.round()
                except Exception as e:
                    errors.append(f"round {i + 1} ({base[-4:]}): {type(e).__name__}: {str(e)[:160]}")
                try:
                    for _, d in json.loads(tv.js("JSON.stringify(window.__sim ? window.__sim.freezes : [])") or "[]"):
                        run.rec("freeze", d)
                except Exception:
                    pass
                errors += [f"round {i + 1} ({base[-4:]}): page: {e}" for e in tv.errors]
                tv.close()
                into += run.samples
            load.append(pc_load())
            print(f"round {i + 1}/{a.rounds}: both sides done, PC load {load[-1]}%", flush=True)
            continue
        # (a busy PC slows the simulated TV with it: then the times measure the PC. Waited for, at most 10 minutes.)
        waited = time.time()
        while pc_load() > 70 and time.time() - waited < 600:
            time.sleep(20)
        if time.time() - waited > 30:
            print(f"round {i + 1}: waited {round(time.time() - waited)} s for the PC to be less busy", flush=True)
        tv = TV(a.base, a.slow)
        run = Run(tv, rnd, a.lists)
        try:
            run.round()
        except Exception as e:  # (a round that goes wrong is said, and the next one starts anew)
            errors.append(f"round {i + 1}: {type(e).__name__}: {str(e)[:160]}")
        try:
            fr = tv.js("JSON.stringify(window.__sim ? window.__sim.freezes : [])")
            for _, d in json.loads(fr or "[]"):
                run.rec("freeze", d)
        except Exception:
            pass
        errors += [f"round {i + 1}: page: {e}" for e in tv.errors]
        tv.close()
        samples += run.samples
        load.append(pc_load())
        print(f"round {i + 1}/{a.rounds}: {len(run.samples)} timings, PC load {load[-1]}%", flush=True)
    summ = summary(samples)
    entry = {"run": stamp, "label": a.label, "code": code_stamp(), "slow": a.slow, "rounds": a.rounds,
             "minutes": round((time.time() - t0) / 60, 1), "load": round(statistics.fmean(load)), "errors": errors[:40], "features": summ}
    if a.against:
        entry["against"] = summary(old)  # (the real code, measured in turn with it)
    (RUNS / f"{stamp}.json").write_text(json.dumps({**entry, "samples": samples, "against_samples": old}, ensure_ascii=False), encoding="utf-8")
    hist = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else []
    hist.append(entry)
    HISTORY.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    ag = entry.get("against", {})
    print(f"{'feature':28} {'n':>4} {'p50':>7} {'p90':>7} {'p99':>7}" + ("   | real code: p50     p90     p99" if ag else ""))
    for f, s in summ.items():
        o = ag.get(f)
        print(f"{f:28} {s['n']:>4} {s['p50']:>7.0f} {s['p90']:>7.0f} {s['p99']:>7.0f}" + (f"   |  {o['p50']:>12.0f} {o['p90']:>7.0f} {o['p99']:>7.0f}" if o else ""))
    for e in errors[:10]:
        print("error:", e)


if __name__ == "__main__":
    main()
