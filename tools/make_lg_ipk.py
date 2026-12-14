"""Make the webOS app for old LG TVs: dist/se.hemma.svengustav_<version>_all.ipk

    .venv\\Scripts\\python tools\\make_lg_ipk.py [--server http://192.168.1.20:8000]

The app is small: a start page that finds this PC's server and opens http://<PC>:8000/lg/ (the web app
with the TV's remote layer, see app/lgtv.py). So the TV always runs what the server has, and the .ipk
only has to be installed once. If the PC can't be reached, the start page says so and offers
"Försök igen" and "Ändra adress" (the address is kept on the TV).

Install it as the old app was: Developer Mode on the TV, then webOS Dev Manager → Apps → Install.
Without --server, the PC's address on the home network is used. With --ask (the build on GitHub's releases
page), the app asks for the address the first time it starts.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import socket
import struct
import tarfile
import time
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
APP_ID = "se.hemma.svengustav"
VERSION = "1.0.0"
TITLE = "svengustav"
BG = (15, 16, 18)
GREEN = (34, 195, 34)

LAUNCHER = r"""<!DOCTYPE html>
<html lang="sv">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=1920, user-scalable=no">
<title>svengustav</title>
<style>
html, body { margin: 0; height: 100%; background: #0f1012; color: #f4f5f6; font-family: "LG Smart UI", "Museo Sans", Helvetica, Arial, sans-serif; overflow: hidden; }
#box { position: absolute; left: 0; right: 0; top: 34%; text-align: center; }
.logo { font-size: 84px; font-weight: 600; letter-spacing: -2px; }
.logo i { display: inline-block; width: 0; height: 0; margin-left: 10px; border-left: 34px solid #22c322;
          border-top: 20px solid transparent; border-bottom: 20px solid transparent; }
#msg { font-size: 32px; line-height: 1.5; color: #a9afb7; margin: 34px auto 0; max-width: 1200px; min-height: 48px; }
#edit { margin-top: 30px; }
.btns { margin-top: 40px; }
button { font: inherit; font-size: 30px; padding: 16px 38px; margin: 0 12px; border-radius: 12px; border: 0; background: #2c3035; color: #fff; }
button:focus { background: #fff; color: #000; outline: none; }
input { font: inherit; font-size: 32px; width: 700px; padding: 14px 20px; border-radius: 12px; border: 3px solid #444; background: #17191c; color: #fff; }
input:focus { border-color: #fff; outline: none; }
.hidden { display: none; }
</style>
</head>
<body>
<div id="box">
  <div class="logo">svengustav<i></i></div>
  <div id="msg">Ansluter till datorn…</div>
  <div id="edit" class="hidden"><input id="addr" type="text" autocomplete="off"></div>
  <div id="btns" class="btns hidden"><button id="retry">Försök igen</button><button id="change">Ändra adress</button></div>
</div>
<script>
(function () {
  'use strict';
  var DEFAULT = '__SERVER__', KEY = 'sg.server', timer = null, editing = false;
  function $(id) { return document.getElementById(id); }
  function server() { try { return localStorage.getItem(KEY) || DEFAULT; } catch (e) { return DEFAULT; } }
  function tidy(a) {
    a = (a || '').replace(/\s+/g, '').replace(/\/+$/, '');
    if (!a) { return DEFAULT; }
    if (!/^https?:\/\//i.test(a)) { a = 'http://' + a; }
    if (!/:\d+$/.test(a.replace(/^https?:\/\//i, ''))) { a += ':8000'; }
    return a;
  }
  function say(t) { $('msg').textContent = t; }
  function buttons(on) { $('btns').className = on ? 'btns' : 'btns hidden'; if (on && !editing) { $('retry').focus(); } }
  function connect() {  // a picture from the server shows it's there (a picture isn't held back across origins)
    clearTimeout(timer);
    if (!server()) { startEdit(); return; }  // a release build knows no address: ask for it
    var s = server(), im = new Image(), done = false, giveUp;
    say('Ansluter till datorn (' + s.replace(/^https?:\/\//, '') + ')…');
    function fail() {
      if (done) { return; } done = true; clearTimeout(giveUp); im.onload = im.onerror = null;
      say('Hittar inte svengustav på datorn (' + s.replace(/^https?:\/\//, '') + '). Är datorn på, och servern igång? Försöker igen var tionde sekund.');
      buttons(true);
      timer = setTimeout(connect, 10000);
    }
    im.onload = function () {
      if (done) { return; } done = true; clearTimeout(giveUp);
      say('Öppnar…'); location.replace(s + '/lg/');
    };
    im.onerror = fail;
    giveUp = setTimeout(fail, 6000);
    im.src = s + '/tv/icon.png?t=' + new Date().getTime();
  }
  function startEdit() {
    editing = true; clearTimeout(timer);
    $('edit').className = ''; $('btns').className = 'btns hidden';
    $('addr').value = server().replace(/^http:\/\//, '');
    say('Datorns adress på hemnätverket (installationen visar den, och den står i serverns logg), t.ex. 192.168.1.20:8000. Tryck OK när du är klar.');
    $('addr').focus();
  }
  function endEdit(save) {
    editing = false; $('edit').className = 'hidden';
    if (save) { try { localStorage.setItem(KEY, tidy($('addr').value)); } catch (e) {} }
    $('addr').blur();
    connect();
  }
  $('retry').onclick = connect;
  $('change').onclick = startEdit;
  document.addEventListener('keydown', function (e) {
    var k = e.keyCode, a = document.activeElement;
    if (editing) {
      if (k === 13) { e.preventDefault(); endEdit(true); }
      else if (k === 461 || k === 27) { e.preventDefault(); endEdit(false); }
      return;
    }
    if (k === 37 || k === 39) {
      e.preventDefault();
      if ($('btns').className.indexOf('hidden') < 0) { (a === $('retry') ? $('change') : $('retry')).focus(); }
    } else if (k === 13 && a && a.tagName === 'BUTTON') { e.preventDefault(); a.click(); }
    else if (k === 461 || k === 27) { e.preventDefault(); window.close(); }
  });
  connect();
}());
</script>
</body>
</html>
"""


def lan_server() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        ip = "127.0.0.1"
    return f"http://{ip}:8000"


def png(w: int, h: int, pixel) -> bytes:
    """A PNG from pixel(x, y) -> (r, g, b, a), with plain zlib (no imaging library needed)."""
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            rows += bytes(pixel(x, y))
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def _in_triangle(px: float, py: float, a, b, c) -> bool:
    def side(p1, p2):
        return (px - p2[0]) * (p1[1] - p2[1]) - (p1[0] - p2[0]) * (py - p2[1])
    d1, d2, d3 = side(a, b), side(b, c), side(c, a)
    return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))


def icon(size: int) -> bytes:
    """The web app's icon (static/web/icon.svg): a green play triangle on a black rounded square."""
    k, r, ss = size / 64, size * 14 / 64, 4
    tri = ((22 * k, 14 * k), (52 * k, 32 * k), (22 * k, 50 * k))

    def inside_square(x, y):
        cx = min(max(x, r), size - r)
        cy = min(max(y, r), size - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    def pixel(x, y):
        sq = gr = 0
        for i in range(ss):
            for j in range(ss):
                px, py = x + (i + 0.5) / ss, y + (j + 0.5) / ss
                if inside_square(px, py):
                    sq += 1
                    gr += _in_triangle(px, py, *tri)
        n = ss * ss
        if not sq:
            return (0, 0, 0, 0)
        g = gr / sq
        return (round(GREEN[0] * g), round(GREEN[1] * g), round(GREEN[2] * g), round(255 * sq / n))

    return png(size, size, pixel)


def splash() -> bytes:
    """Dark, with the green play triangle in the middle."""
    tri = ((900, 470), (1030, 540), (900, 610))

    def pixel(x, y):
        if 890 <= x <= 1040 and 460 <= y <= 620:
            hit = sum(_in_triangle(x + i / 2 + .25, y + j / 2 + .25, *tri) for i in range(2) for j in range(2)) / 4
            return tuple(round(BG[c] + (GREEN[c] - BG[c]) * hit) for c in range(3)) + (255,)
        return BG + (255,)

    return png(1920, 1080, pixel)


def tar_gz(files: dict[str, bytes], dirs: list[str]) -> bytes:
    raw = io.BytesIO()
    now = int(time.time())
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as t:
        for d in dirs:
            ti = tarfile.TarInfo(d)
            ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, now
            t.addfile(ti)
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode, ti.mtime = len(data), 0o644, now
            t.addfile(ti, io.BytesIO(data))
    return gzip.compress(raw.getvalue(), mtime=now)


def ar(members: list[tuple[str, bytes]]) -> bytes:
    out = bytearray(b"!<arch>\n")
    now = int(time.time())
    for name, data in members:
        head = f"{name:<16}{now:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n".encode()
        assert len(head) == 60
        out += head + data
        if len(data) % 2:
            out += b"\n"
    return bytes(out)


def build(server: str, dist: Path | None = None) -> Path:
    appinfo = {
        "id": APP_ID, "version": VERSION, "vendor": "Privat", "type": "web", "main": "index.html",
        "title": TITLE, "icon": "icon.png", "largeIcon": "largeIcon.png", "bgColor": "#0f1012",
        "resolution": "1920x1080", "disableBackHistoryAPI": True, "splashBackground": "splash.png",
        "iconColor": "#0f1012",
    }
    app = {
        "appinfo.json": json.dumps(appinfo, indent=2).encode(),
        "index.html": LAUNCHER.replace("__SERVER__", server).encode("utf-8"),
        "icon.png": icon(80),
        "largeIcon.png": icon(130),
        "splash.png": splash(),
    }
    base = f"./usr/palm/applications/{APP_ID}/"
    files = {base + k: v for k, v in app.items()}
    pkginfo = {"app": APP_ID, "id": APP_ID, "loc_name": TITLE, "package_format_version": 2,
               "vendor": "Privat", "version": VERSION}
    files[f"./usr/palm/packages/{APP_ID}/packageinfo.json"] = json.dumps(pkginfo, indent=2).encode()
    dirs = ["./", "./usr/", "./usr/palm/", "./usr/palm/applications/", base,
            "./usr/palm/packages/", f"./usr/palm/packages/{APP_ID}/"]
    size_kb = max(1, sum(len(v) for v in files.values()) // 1024)
    control = (f"Package: {APP_ID}\nVersion: {VERSION}\nSection: misc\nPriority: optional\nArchitecture: all\n"
               f"Installed-Size: {size_kb}\nMaintainer: Privat <noreply@localhost>\nDescription: {TITLE}\n"
               f"webOS-Package-Format-Version: 2\nwebOS-Packager-Version: x.y.x\n").encode()
    ipk = ar([("debian-binary", b"2.0\n"),
              ("control.tar.gz", tar_gz({"./control": control}, ["./"])),
              ("data.tar.gz", tar_gz(files, dirs))])
    dist = dist or ROOT / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    path = dist / f"{APP_ID}_{VERSION}_all.ipk"
    path.write_bytes(ipk)
    (dist / "lg-launcher-preview.html").write_text(LAUNCHER.replace("__SERVER__", server), encoding="utf-8")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=None, help="the PC's address, e.g. http://192.168.1.20:8000")
    ap.add_argument("--ask", action="store_true", help="no address built in: the TV asks for it at the first start")
    a = ap.parse_args()
    srv = "" if a.ask else (a.server or lan_server()).rstrip("/")
    p = build(srv)
    print(f"{p}  ({p.stat().st_size // 1024} KB), " + (f"opens {srv}/lg/" if srv else "asks for the address"))
