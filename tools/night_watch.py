"""Uses the app by itself for hours, on the real server, and writes down what goes wrong.

    .venv\\Scripts\\python.exe tools\\night_watch.py [--until 08:00] [--rounds N] [--seconds 40]

A headless Edge with the TV's page. Each round looks through one page (empty rows, rows that say the same, pictures that
don't come, slow opening, the marker lost) and plays one thing it suggests, watching the picture: how soon it comes,
stops, jumps, lost frames, its size and sharpness, black or frozen picture, no sound.

It gives way: when anything at home but this PC talks to the server it stops within a few seconds, and goes on only after ten
quiet minutes. A list is asked for one thing every few minutes, and left alone for an hour when it refuses. No subtitles
are looked up (they have a daily number), no speech is listened to, and nothing is noted as watched.

data/night/<when>.jsonl has every measurement, data/night/<when>.md the issues, the most frequent first."""
import argparse
import json
import random
import re
import subprocess
import sys
import time
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_tv  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "night"
LOG = ROOT / "data" / "server.log"
BLOCK = ["*/api/lg/report*", "*/api/prepare*", "*/api/queue*", "*/api/live/*", "*/api/iptv/watched/*", "*/api/progress*"]
SLOW_PAGE, SLOW_KEY, SLOW_START = 1000, 100, 5000  # ms
QUIET = 600     # s without anyone before it goes on
GAP = 150       # s at least between two things from a list
SULK = 3600     # s a list is left alone after refusing

LIB = r"""(function () {
  var N = window.NW = {};
  N.text = function (e) { return (e.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 60); };
  N.shown = function (e) { var r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  N.page = function () {
    var v = document.getElementById('view') || document.body, out = { rows: [], broken: [], empty: [] }, by = {};
    [].forEach.call(v.querySelectorAll('section'), function (s) {
      var h = s.querySelector('h1,h2,h3'), cards = [].filter.call(s.querySelectorAll('a.card'), N.shown); if (!h || !N.shown(s)) { return; }
      var name = N.text(h), what = cards.map(N.text).join('|');
      if (s.querySelector('.rail, .row, .cards') && !cards.length) { out.empty.push(name); }
      if (cards.length > 3) { if (by[what]) { out.rows.push(by[what] + ' = ' + name); } else { by[what] = name; } }
    });
    [].forEach.call(document.images, function (i) {
      var r = i.getBoundingClientRect();
      if (r.width > 0 && r.top < innerHeight && r.bottom > 0 && r.left < innerWidth && r.right > 0 && i.getAttribute('src') && getComputedStyle(i).display !== 'none' && (!i.complete || !i.naturalWidth)) {
        out.broken.push((i.complete ? 'broken ' : 'not there yet ') + i.src.replace(/^https?:\/\/[^/]+/, '').slice(0, 90)); }
    });
    out.links = [].filter.call(v.querySelectorAll('a,button,[tabindex]'), N.shown).length;
    return JSON.stringify(out);
  };
  N.marker = function () {
    var a = document.activeElement; if (!a || a === document.body) { return 'nothing'; }
    var r = a.getBoundingClientRect(); return r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth ? 'off the screen: ' + N.text(a) : '';
  };
  N.cards = function (sel) { return JSON.stringify([].map.call(document.querySelectorAll(sel), function (e, i) {
    return [i, N.shown(e) ? N.text(e) : '', e.getAttribute('href') || '']; }).filter(function (x) { return x[1]; })); };
  N.open = function (sel, i) { var e = document.querySelectorAll(sel)[i]; if (!e) { return ''; } N.press(); var t = N.text(e); e.click(); return t; };
  N.play = function () { var b = [].filter.call(document.querySelectorAll('#view button.btn-play'), N.shown)[0]; if (!b) { return ''; } N.press(); var t = N.text(b); b.click(); return t; };
  N.press = function () {
    if (N.t) { clearInterval(N.t); }
    var v = document.querySelector('video'), r = N.r = { first: 0, stalls: [], jumps: [], sizes: [], waits: [], light: [], fine: [], same: 0, looks: 0, toast: [] };
    var t0 = performance.now(), last = -1, at = t0, still = 0, n = 0, before = null, c = document.createElement('canvas'), x = c.getContext('2d', { willReadFrequently: true });
    c.width = 256; c.height = 256; r.q0 = v.getVideoPlaybackQuality().totalVideoFrames;
    N.t = setInterval(function () {
      var now = performance.now(), p = v.currentTime, d = p - last, w = (now - at) / 1000, k;
      r.hash = location.hash; r.p = p; r.total = (now - t0) / 1000;
      var m = document.getElementById('pMsg'), wt = document.getElementById('pWait'), wx = document.getElementById('pWaitText');
      r.msg = m && !m.classList.contains('hidden') ? N.text(m) : '';
      k = wt && !wt.classList.contains('hidden') && wx ? N.text(wx) : ''; if (k && r.waits[r.waits.length - 1] !== k) { r.waits.push(k); }
      k = [].map.call(document.querySelectorAll('#toast:not(.hidden), .toast:not(.hidden)'), N.text).join(' '); if (k && r.toast[r.toast.length - 1] !== k) { r.toast.push(k); }
      if (!r.first) { if (v.videoWidth && p > 0 && !v.paused && last >= 0 && p > last && d < 1) { r.first = Math.round(now - t0); r.from = p; } last = p; at = now; return; }
      if (d === 0) { still += w; } else { if (still > 0.4 && !v.paused) { r.stalls.push([Math.round((now - t0) / 1000), Math.round(still * 10) / 10]); } still = 0;
        if (d < -0.2 || d > w + 1.5) { r.jumps.push([Math.round((now - t0) / 1000), Math.round(d * 10) / 10]); } }
      r.still = still; last = p; at = now;
      k = v.videoWidth + 'x' + v.videoHeight; if (r.sizes[r.sizes.length - 1] !== k) { r.sizes.push(k); }
      if (++n % 30 === 0 && v.videoWidth >= 256 && v.videoHeight >= 256) {  /* the middle of the picture, pixel for pixel */
        try {
          x.drawImage(v, (v.videoWidth - 256) / 2, (v.videoHeight - 256) / 2, 256, 256, 0, 0, 256, 256);
          var g = x.getImageData(0, 0, 256, 256).data, sum = 0, f = 0, e = 0, i, j, o, a, b, dif = 0, now2 = new Uint8Array(4096);
          for (i = 0; i < 254; i += 2) { for (j = 0; j < 254; j += 2) { o = (i * 256 + j) * 4 + 1; a = g[o]; sum += a;
            f += Math.abs(a - g[o + 4]) + Math.abs(a - g[o + 1024]); e += Math.abs(a - g[o + 8]) + Math.abs(a - g[o + 2048]); } }
          for (i = 0; i < 4096; i++) { now2[i] = g[i * 64 + 1]; if (before) { dif += Math.abs(now2[i] - before[i]); } }
          r.looks++; r.light.push(Math.round(sum / 16129)); if (e / 16129 > 4) { r.fine.push(Math.round(f / e * 100) / 100); }
          if (before && dif / 4096 < 0.05) { r.same++; } before = now2;
        } catch (er) { r.canvas = String(er).slice(0, 80); }
      }
      var q = v.getVideoPlaybackQuality(); r.frames = q.totalVideoFrames; r.lost = q.droppedVideoFrames; r.sound = v.webkitAudioDecodedByteCount; r.kbit = p - r.from > 5 ? Math.round(v.webkitVideoDecodedByteCount * 8 / 1000 / (p - r.from)) : 0;
      r.ahead = v.buffered.length ? Math.round(v.buffered.end(v.buffered.length - 1) - p) : 0; r.frag = window.TV_FRAG || null;
    }, 100);
  };
})();"""


class SomeoneElse(Exception):
    pass


def at_home() -> bool:
    """Whether anything but this PC is connected to the server (or was, a minute or two ago)."""
    out = subprocess.run(["netstat", "-an"], capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    for line in out.splitlines():
        p = line.split()
        if len(p) >= 4 and p[1].endswith(":8000") and not p[2].endswith((":0", "*")):
            here, there = p[1].rsplit(":", 1)[0], p[2].rsplit(":", 1)[0]
            if there not in (here, "127.0.0.1", "[::1]", "0.0.0.0"):
                return True
    return False


class Night:
    def __init__(self, a) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        name = datetime.now().strftime("%Y-%m-%d_%H%M")
        self.a, self.rows, self.md = a, OUT / f"{name}.jsonl", OUT / f"{name}.md"
        self.issues: dict[str, dict] = OrderedDict()
        self.starts: dict[str, list[int]] = {}
        self.count = {"pages": 0, "played": 0, "gave way": 0}
        self.tv: sim_tv.TV | None = None
        self.last_list = 0.0
        self.sulk = 0.0
        self.seen: set[str] = set()
        self.log_at = LOG.stat().st_size if LOG.exists() else 0
        self.checked = 0.0
        self.began = datetime.now()

    # ---------------------------------------------------------------- notes
    def issue(self, kind: str, what: str, where: str) -> None:
        k = f"{kind}: {what}"
        i = self.issues.setdefault(k, {"n": 0, "where": []})
        i["n"] += 1
        if where not in i["where"] and len(i["where"]) < 6:
            i["where"].append(where)
        print(datetime.now().strftime("%H:%M:%S"), "ISSUE", k, "|", where, flush=True)

    def row(self, **d) -> None:
        with self.rows.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds")} | d, ensure_ascii=False) + "\n")

    def report(self) -> None:
        o = [f"# Night watch, {self.began:%d %b %H:%M} – {datetime.now():%H:%M}", "",
             ", ".join(f"{k} {v}" for k, v in self.count.items()), "", "| From | Played | Typical start | Slowest |", "|---|---|---|---|"]
        for k, v in self.starts.items():
            v = sorted(v)
            o.append(f"| {k} | {len(v)} | {v[len(v) // 2] / 1000:.1f} s | {v[-1] / 1000:.1f} s |")
        o += ["", "## Issues", ""]
        for k, i in sorted(self.issues.items(), key=lambda x: -x[1]["n"]):
            o.append(f"- **{i['n']}×** {k}")
            o += [f"  - {w}" for w in i["where"]]
        self.md.write_text("\n".join(o) + "\n", encoding="utf-8")

    # ---------------------------------------------------------------- giving way
    def look(self) -> None:
        if time.time() - self.checked > 2.5:
            self.checked = time.time()
            if at_home():
                raise SomeoneElse

    def sleep(self, s: float) -> None:
        until = time.time() + s
        while time.time() < until:
            self.look()
            if self.tv is not None:
                self.tv.js("0")  # (what the browser has told meanwhile is read, so it doesn't pile up)
            time.sleep(min(1.0, max(0.05, until - time.time())))

    def browser(self) -> sim_tv.TV:
        if self.tv is None:
            tv = self.tv = sim_tv.TV(self.a.base, 1, own_profile=True)
            tv.call("Network.setBlockedURLs", urls=BLOCK)
            tv.call("Page.addScriptToEvaluateOnNewDocument", source=LIB)
            tv.call("Page.navigate", url=self.a.base + "/lg/#/")
            self.sleep(6)
        return self.tv

    def shut(self) -> None:
        if self.tv is not None:
            try:
                self.tv.js("location.hash = '#/min-lista'")  # (the player closed: its list is free at once)
                time.sleep(0.7)
            except Exception:
                pass
            self.tv.close()
            self.tv = None

    # ---------------------------------------------------------------- what the server said meanwhile
    def server(self, where: str) -> None:
        try:
            size = LOG.stat().st_size
            if size < self.log_at:
                self.log_at = 0
            with LOG.open("rb") as f:
                f.seek(self.log_at)
                new = f.read(3_000_000).decode("utf-8", "replace")
            self.log_at = size
        except OSError:
            return
        for line in new.splitlines():
            if " tv: " in line or "_call_connection_lost" in line or "WinError 10054" in line:  # (a player that left)
                continue
            m = re.match(r"\S+ \S+ (\S+) (WARNING|ERROR|CRITICAL) (.*)", line)
            if m or re.match(r"[A-Za-z_.]*(Error|Exception)\b", line):
                said = m.group(3) if m else line
                said = re.sub(r"https?://\S+", "URL", said)
                if re.search(r"isn't answering|\b(403|429|458|509)\b", said) and "SubDL" not in said:
                    self.sulk = time.time() + SULK
                self.issue("server", re.sub(r"\b(?:iptv|vod|job)[- ][\w-]+|\b\w+(?:\.\w+){1,}\b|\d+", "…", said)[:140], where + " · " + said[:140])
            elif "came twice" in line:
                self.issue("list", "the same seconds sent twice", line[24:180])

    # ---------------------------------------------------------------- pages
    def page(self, hash_: str) -> None:
        tv = self.browser()
        tv.js("location.hash = '#/min-lista'; 0" if hash_ != "#/min-lista" else "location.hash = '#/a-o'; 0")
        self.sleep(1.5)
        tv.errors.clear()
        t0 = tv.now()
        tv.js(f"window.__sim.arm({json.dumps(hash_)}); location.hash = {json.dumps(hash_)}; 0")
        until = time.time() + 5
        while not tv.js("window.__sim.firstShown || 0") and time.time() < until:
            time.sleep(0.05)
        shown = tv.js("window.__sim.firstShown || 0")
        ms = round(shown - t0) if shown else None
        self.sleep(6)
        p = json.loads(tv.js("NW.page()"))
        if p["broken"]:
            self.sleep(6)
            again = json.loads(tv.js("NW.page()"))["broken"]
            p["broken"] = [x for x in p["broken"] if x in again]
        name = re.sub(r"[0-9a-f-]{8,}|\d+", "…", hash_)
        if ms is None and not p["links"]:
            self.issue("page", "nothing came", name)
        elif ms and ms > SLOW_PAGE:
            self.issue("page", f"opens slower than {SLOW_PAGE} ms", f"{name}: {ms} ms")
        for x in p["rows"]:
            self.issue("page", "two rows are the same", f"{name}: {x}")
        for x in p["empty"]:
            self.issue("page", "an empty row", f"{name}: {x}")
        for x in p["broken"][:3]:
            self.issue("page", "a picture that doesn't come", f"{name}: {x}")
        slow = []
        for k in random.choices(["Down", "Down", "Right", "Right", "Left", "Up"], k=14):
            r = tv.key(k)
            if r and r["ms"] > SLOW_KEY:
                slow.append(round(r["ms"]))
            lost = tv.js("NW.marker()")
            if lost and k != "Up":
                time.sleep(0.4)  # (it may be on its way)
                lost = tv.js("NW.marker()")
                if lost:
                    self.issue("remote", "the marker is lost", f"{name}, {k}: {lost}")
                    break
        if slow:
            self.issue("remote", f"a key press over {SLOW_KEY} ms", f"{name}: {max(slow)} ms")
        for e in tv.errors[:3]:
            self.issue("script", e, name)
        self.count["pages"] += 1
        self.row(page=hash_, ms=ms, links=p["links"], slow=slow, broken=len(p["broken"]))

    # ---------------------------------------------------------------- playing
    def pick(self, hash_: str, sel: str, keep=lambda x: True) -> tuple[int, str, str] | None:
        tv = self.browser()
        tv.js(f"location.hash = {json.dumps(hash_)}; 0")
        self.sleep(3)
        if hash_ != "#/kanaler":  # (the TV's page draws its rows as the marker comes near)
            for _ in range(random.randint(2, 12)):
                tv.key("Down")
                time.sleep(0.15)
            self.sleep(1)
        all_ = [x for x in json.loads(tv.js(f"NW.cards({json.dumps(sel)})")) if keep(x)]
        new = [x for x in all_ if x[1] not in self.seen] or all_
        return tuple(random.choice(new)) if new else None

    def play(self, source: str, hash_: str, sel: str, keep=lambda x: True) -> None:
        tv = self.browser()
        got = self.pick(hash_, sel, keep) or self.pick(hash_, sel, keep)
        if not got:
            self.row(source=source, note="nothing to choose")
            if source != "SVT, suggested":  # (at night no match is on, and SVT's channels rest)
                self.play("SVT, suggested", "#/", "#view section a.card", lambda x: x[2].startswith("#/titel/"))
            return
        i, text, _ = got
        self.seen.add(text)
        tv.errors.clear()
        tv.js(f"NW.open({json.dumps(sel)}, {i})")
        until = time.time() + 10
        while time.time() < until and not tv.js("location.hash.indexOf('#/spela/') === 0"):
            if tv.js("location.hash") != hash_ and tv.js("[].some.call(document.querySelectorAll('#view button.btn-play'), NW.shown)"):
                self.sleep(1.5)  # (as one reads the title before pressing Spela)
                if tv.js("NW.play()"):
                    time.sleep(0.3)
                    if tv.js("location.hash.indexOf('#/spela/') === 0"):
                        break
            time.sleep(0.2)
        where = f"{source} · {text}"
        if not tv.js("location.hash.indexOf('#/spela/') === 0"):
            tv.js("clearInterval(NW.t)")
            self.row(source=source, title=text, note="has no play button", hash=tv.js("location.hash"))
            return
        listed = bool(re.search(r"#/spela/(vod|iptv)-", tv.js("location.hash")))
        end, r = time.time() + 30, {}
        while time.time() < end:  # (till the picture, then for so long; a refusal is said at once)
            self.look()
            r = json.loads(tv.js("JSON.stringify(NW.r)"))
            if r.get("first") or r.get("msg"):
                break
            time.sleep(0.3)
        if r.get("first"):
            self.sleep(self.a.seconds)
            r = json.loads(tv.js("JSON.stringify(NW.r)"))
        tv.js("clearInterval(NW.t); 0")
        if listed:
            self.last_list = time.time()
        self.judge(source, where, r, listed)
        for e in tv.errors[:3]:
            self.issue("script", e, where)
        self.server(where)
        tv.js("history.back(); 0")
        self.sleep(1.5)

    def judge(self, source: str, where: str, r: dict, listed: bool) -> None:
        self.count["played"] += 1
        self.row(source=source, title=where, **{k: v for k, v in r.items() if k not in ("q0",)})
        if not r.get("first"):
            why = r.get("msg") or ("waiting: " + r["waits"][-1] if r.get("waits") else "no picture in 30 s")
            return self.issue("play", "no picture: " + re.sub(r"\d+", "…", why)[:80], where)
        self.starts.setdefault(source, []).append(r["first"])
        if r["first"] > SLOW_START:
            self.issue("play", f"over {SLOW_START // 1000} s to a picture", f"{where}: {r['first'] / 1000:.1f} s ({', '.join(r['waits'])})")
        stalls = [s for s in r["stalls"]]
        if r.get("still", 0) > 2:
            stalls.append([round(r["total"]), round(r["still"], 1)])
        if stalls:
            self.issue("play", "it stopped", f"{where}: " + ", ".join(f"{s} s at {t} s" for t, s in stalls[:4]) + (f" ({', '.join(r['waits'])})" if r["waits"] else ""))
        if r["jumps"]:
            self.issue("play", "it jumped", f"{where}: " + ", ".join(f"{d:+} s at {t} s" for t, d in r["jumps"][:4]))
        frames = max(1, r.get("frames", 0) - r.get("q0", 0))
        if r.get("lost", 0) / max(frames, 1) > 0.02 and r["lost"] > 15:
            self.issue("play", "frames lost", f"{where}: {r['lost']} of {frames}")
        w = int((r["sizes"] or ["0x0"])[-1].split("x")[0])
        if w < 1280:
            self.issue("quality", "less than 720p", f"{where}: {r['sizes'][-1] if r['sizes'] else '?'}")
        elif 0 < r.get("kbit", 0) < (1200 if w > 1280 else 700) and r["light"] and max(r["light"]) > 30:
            self.issue("quality", "few bits for its size", f"{where}: {r['sizes'][-1]} at {r['kbit'] / 1000:.1f} Mbit/s")
        if r["looks"] >= 8:
            if sorted(r["light"])[int(len(r["light"]) * 0.9)] <= 17:
                self.issue("quality", "black all the time", where)
            elif r["same"] >= r["looks"] - 2:
                self.issue("quality", "the picture stands still while the time goes on", where)
        if not r.get("sound"):
            self.issue("quality", "no sound", where)
        if r["toast"]:
            self.row(source=source, title=where, toast=r["toast"])

    # ---------------------------------------------------------------- the night
    def round(self, n: int) -> None:
        self.page(["#/", "#/kategorier", "#/a-o", "#/direkt", "#/sport", "#/kanaler", "#/min-lista"][n % 7])
        self.server("between")
        card = "#view section a.card"
        svt = lambda x: x[2].startswith("#/titel/")          # noqa: E731
        lst = lambda x: x[2].startswith("#/iptv/")           # noqa: E731
        free = time.time() - self.last_list > GAP and time.time() > self.sulk
        if free:
            kind = [("film or series from a list, suggested", "#/", card, lst), ("channel", "#/kanaler", "#view .iptv-row", lambda x: True),
                    ("film or series from a list, category", self.category(), "#view a.card", lst), ("match", "#/sport", "#view a.card.match", lambda x: "Börjar" not in x[1])][self.turn("l") % 4]
        else:
            kind = [("SVT, suggested", "#/", card, svt), ("SVT live", "#/direkt", "#view .channel", lambda x: "uppehåll" not in x[1]),
                    ("SVT, suggested", "#/", card, svt)][self.turn("s") % 3]
        self.play(*kind)
        self.report()

    def turn(self, k: str) -> int:
        self.turns = getattr(self, "turns", {})
        self.turns[k] = self.turns.get(k, -1) + 1
        return self.turns[k]

    def category(self) -> str:
        tv = self.browser()
        tv.js("location.hash = '#/kategorier'; 0")
        self.sleep(3)
        c = json.loads(tv.js("NW.cards('#view a.gtile')"))
        return random.choice(c)[2] if c else "#/"

    def run(self) -> None:
        end = datetime.combine(self.began.date(), datetime.strptime(self.a.until, "%H:%M").time())
        if end <= self.began:
            end += timedelta(days=1)
        n = bad = 0
        while datetime.now() < end and (not self.a.rounds or n < self.a.rounds):
            try:
                self.look()
                self.round(n)
                n, bad = n + 1, 0
                self.sleep(self.a.pause)
            except SomeoneElse:
                self.count["gave way"] += 1
                self.shut()
                print(datetime.now().strftime("%H:%M:%S"), "someone else is on: waiting", flush=True)
                quiet = time.time()
                while time.time() - quiet < QUIET and datetime.now() < end:
                    if at_home():
                        quiet = time.time()
                    time.sleep(5)
            except Exception as e:  # (the browser gone, the server restarting: begun anew)
                bad += 1
                self.issue("the script itself", f"{type(e).__name__}: {e}"[:140], f"round {n}")
                self.shut()
                n += 1
                if bad >= 5:
                    print("five rounds in a row failed: stopping", flush=True)
                    break
                time.sleep(20)
        self.shut()
        self.report()
        print("\n" + self.md.read_text(encoding="utf-8"), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--until", default="08:00")
    ap.add_argument("--rounds", type=int, default=0)
    ap.add_argument("--seconds", type=float, default=40)
    ap.add_argument("--pause", type=float, default=15)
    sys.stdout.reconfigure(encoding="utf-8")
    night = Night(ap.parse_args())
    try:
        night.run()
    finally:
        night.shut()
