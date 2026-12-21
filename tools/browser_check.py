"""Open every page of the running app in a real browser (headless Edge or Chrome) and say what is wrong.

    .venv\\Scripts\\python.exe tools\\browser_check.py            (the server on this PC, port 8000)
    .venv\\Scripts\\python.exe tools\\browser_check.py http://192.168.1.10:8000

For each page, at a computer's and at a phone's size, and the TV's version of the app at the TV's size: a script
error, a page that scrolls sideways, a menu that doesn't fit, or more than 0.1 s before the page answers a tap,
is a failure (exit code 1). It plays nothing, and tells the app it is only looking ('sg.quiet'): no film is read
ahead for it (that would use a list's one connection), no subtitles are made ready, and "Fortsätt titta" is
neither sent nor read. Besides the menu's pages it opens one programme, one film, one person and one category. No new dependency: it speaks the
browser's own remote protocol over the `websockets` package the server already has."""
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from websockets.sync.client import connect

PAGES = ["#/", "#/kategorier", "#/a-o", "#/direkt", "#/kanaler", "#/min-lista", "#/kanaler/urval", "#/kanaler/listor", "#/sok/bron"]
SIZES = [("computer", "", 1366, 768, False), ("tablet", "", 768, 1024, True), ("phone", "", 375, 812, True), ("TV", "/lg/", 1920, 1080, False)]
LIMIT_MS = 100
BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe", "/usr/bin/chromium", "/usr/bin/google-chrome",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]

# Go to a page and report: when the page first changed, when it stopped changing, and how it then looks.
MEASURE = """(function (hash) { return new Promise(function (done) {
  var main = document.getElementById('view') || document.body, t0 = performance.now(), first = 0, last = t0;
  // "first": when the first change was on the screen (the frame after it), not when the script made it
  var asked = 0, mo = new MutationObserver(function () {
    last = performance.now();
    if (!asked) { asked = 1; requestAnimationFrame(function () { first = performance.now() - t0; }); }
  });
  mo.observe(main, { childList: true, subtree: true });
  if (location.hash === hash) { location.hash = '#/min-lista'; }
  location.hash = hash;
  var iv = setInterval(function () {
    var now = performance.now();
    var busy = main.querySelector('.spinner, .skeleton');  // (still waiting for its data)
    if ((first && !busy && now - last > 600) || now - t0 > 10000) {
      clearInterval(iv); mo.disconnect();
      var w = document.documentElement.clientWidth, nav = [].slice.call(document.querySelectorAll('#nav a'));
      done(JSON.stringify({ first: Math.round(first), settled: Math.round(last - t0), nodes: main.querySelectorAll('*').length,
        sideways: document.documentElement.scrollWidth > w + 2, waiting: !!busy,
        navOut: nav.filter(function (a) { var r = a.getBoundingClientRect(); return r.width && (r.right > w + 1 || r.left < -1); }).length,
        empty: !main.textContent.trim() && !main.querySelector('img'),
        error: (main.querySelector('.error') || {}).textContent || '' }));
    }
  }, 50);
}); })"""


class Browser:
    def __init__(self, exe: str):
        self.dir = tempfile.mkdtemp(prefix="svt-check-")
        self.proc = subprocess.Popen([exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.dir}", "--no-first-run",
                                      "--no-default-browser-check", "--mute-audio", "--autoplay-policy=user-gesture-required", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file, until = Path(self.dir) / "DevToolsActivePort", time.time() + 20
        while not port_file.exists():
            if time.time() > until:
                raise RuntimeError("the browser didn't start")
            time.sleep(0.1)
        time.sleep(0.2)
        port = int(port_file.read_text().split()[0])
        page = next(t for t in httpx.get(f"http://127.0.0.1:{port}/json", timeout=10).json() if t["type"] == "page")
        self.link = connect(page["webSocketDebuggerUrl"], max_size=None)
        self.ws, self.n, self.events = self.link.__enter__(), 0, []

    def call(self, method: str, **params) -> dict:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv(timeout=30))
            if m.get("id") == self.n:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error'].get('message')}")
                return m.get("result", {})
            self.events.append(m)

    def errors(self) -> list[str]:
        """Script errors since the last time asked (a picture that isn't there is none)."""
        out = []
        for m in self.events:
            p = m.get("params", {})
            if m.get("method") == "Runtime.exceptionThrown":
                d = p.get("exceptionDetails", {})
                out.append((d.get("exception", {}).get("description") or d.get("text") or "an error").splitlines()[0][:160])
            elif m.get("method") == "Runtime.consoleAPICalled" and p.get("type") == "error":
                out.append(" ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))[:160])
        self.events = []
        return out

    def close(self) -> None:
        try:
            self.call("Browser.close")
        except Exception:
            pass
        try:
            self.link.__exit__(None, None, None)
        except Exception:
            pass
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


def more_pages(base: str) -> list[str]:
    """One of each kind of page that is reached from a tile: a programme of SVT's, a film of a list's, a person,
    a category. (Whichever comes first in the server's own lists; none where a list has none.)"""
    out = []

    def first(path, pick):
        try:
            got = pick(httpx.get(base + path, timeout=20).json())
            if got:
                out.append(got)
        except Exception as e:  # the check goes on without that page
            print(f"  (no page from {path}: {e})")
    first("/api/browse/programs", lambda d: "#/titel" + next(x["path"] for g in d for x in g["items"] if x.get("type") == "TvSeries"))
    first("/api/iptv/vod/rows", lambda d: next((x["href"] for r in d for x in r.get("items", []) if "/iptv/film/" in x.get("href", "")), ""))
    first("/api/people?job=actor&limit=1", lambda d: "#/person/" + d["items"][0]["id"])
    out.append("#/kategori/serier")
    return out


def check(base: str) -> list[str]:
    exe = next((b for b in BROWSERS if Path(b).exists()), None)
    if not exe:
        raise SystemExit("No Edge or Chrome found.")
    b, failures = Browser(exe), []
    try:
        b.call("Page.enable"), b.call("Runtime.enable")
        b.call("Page.addScriptToEvaluateOnNewDocument",
               source="try { localStorage.setItem('sg.share', 'false'); localStorage.setItem('sg.quiet', 'true'); } catch (e) {}")
        pages = PAGES + more_pages(base)
        for name, path, w, h, mobile in SIZES:
            b.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=2 if mobile else 1, mobile=mobile)
            b.call("Emulation.setTouchEmulationEnabled", enabled=mobile, maxTouchPoints=5)  # (a finger: no hover, the touch layout)
            b.call("Page.navigate", url=f"{base}{path or '/'}#/min-lista")
            time.sleep(4 if path else 2.5)
            for e in b.errors():
                failures.append(f"{name}: loading: {e}")
            print(f"\n{name} ({w} x {h})\n  {'page':<28}{'answers':>9}{'done':>8}{'elements':>10}")
            for hash_ in pages:
                r = b.call("Runtime.evaluate", expression=f"{MEASURE}({json.dumps(hash_)})", awaitPromise=True, returnByValue=True)
                d = json.loads(r["result"]["value"])
                wrong = [e for e in b.errors()]
                if d["first"] > LIMIT_MS or not d["first"]:
                    wrong.append(f"answers after {d['first']} ms" if d["first"] else "nothing happens")
                if d["waiting"]:
                    wrong.append("still waiting for its data after 10 s")
                if d["sideways"] and not path:  # (the TV's pages never scroll: the app moves them)
                    wrong.append("scrolls sideways")
                if d["navOut"]:
                    wrong.append(f"{d['navOut']} of the menu's sections don't fit")
                if d["empty"]:
                    wrong.append("stays empty")
                if d["error"]:
                    wrong.append("shows: " + d["error"][:80])
                print(f"  {hash_[:28]:<28}{d['first']:>6} ms{d['settled']:>5} ms{d['nodes']:>10}" + ("   <-- " + "; ".join(wrong) if wrong else ""))
                failures += [f"{name} {hash_}: {x}" for x in wrong]
    finally:
        b.close()
    return failures


if __name__ == "__main__":
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
    bad = check(base)
    print(f"\n{len(bad)} wrong" + ("".join("\n  " + x for x in bad) if bad else ": every page opens, fits and answers in time"))
    sys.exit(1 if bad else 0)
