"""The LG TV version (/lg/): app.css converted for Chromium 38, and the page around app.js."""
import shutil
import subprocess

import pytest

from app import config, lgtv

APP_CSS = (lgtv.WEB / "app.css").read_text(encoding="utf-8")


def test_nothing_chromium_38_cannot_read_is_left():
    out = lgtv.convert_css(APP_CSS)
    for bad in ("var(", "clamp(", "min(", "max(", "aspect-ratio", "inset:", "sticky", ":has(", ":focus-visible",
                "backdrop-filter", "display:grid", "grid-template", "{gap:", ";gap:", "row-gap", ":fullscreen", "place-items", "\x00"):
        assert bad not in out, bad
    assert "vw" not in out and "vh" not in out


def test_values_are_worked_out_for_1920_by_1080():
    out = lgtv.convert_css(APP_CSS)
    assert ".card{width:285.33px;" in out                 # (100vw - 2*64 - 5*14 - 10) / 6
    assert ".hero{position:relative;height:928.8px;" in out  # min(86vh, 56.25vw + 40px)
    assert ".hero + .rows{margin-top:-75.6px}" in out      # clamp(-90px, -7vh, -40px)
    assert "#pMenu{position:absolute;right:64px;bottom:120px;z-index:6;width:360px;max-height:calc(100% - 140px)" in out


def test_media_queries_for_a_big_screen_without_hover():
    css = """
    .a { color: red; }
    @media (max-width: 820px) { .a { color: blue; } }
    @media (min-width: 1000px) { .b { color: green; } }
    @media (hover: none) { .c { opacity: 1; } }
    @media (max-width: 600px), (max-height: 500px) { .d { top: 0; } }
    @supports not (aspect-ratio: 1 / 1) { .e { padding-top: 56.25%; } }
    """
    out = lgtv.convert_css(css)
    assert ".a{color:red}" in out and "blue" not in out
    assert ".b{color:green}" in out
    assert ".c{" not in out and ".d{" not in out
    assert ".e{padding-top:56.25%}" in out


def test_gap_becomes_margins_and_hover_also_focus():
    css = """
    .row { display: flex; gap: 12px; }
    .col { display: flex; flex-direction: column; gap: 6px; }
    .wrap { display: flex; flex-wrap: wrap; gap: 4px 10px; }
    .x:hover, .y:focus-visible { color: #fff; }
    .z:has(img) { color: red; }
    """
    out = lgtv.convert_css(css)
    assert ".row > * + *{margin-left:12px}" in out
    assert ".col > * + *{margin-top:6px}" in out
    assert ".wrap > *{margin-right:10px;margin-bottom:4px}" in out
    assert ".x:hover, .x:focus, .y:focus{color:#fff}" in out
    assert ".z" not in out


def test_variables_local_root_and_fallback():
    css = """
    :root { --pad: clamp(16px, 4vw, 64px); --c: #fff; }
    .a { --w: calc(100px + var(--pad)); width: var(--w); color: var(--c); }
    .b { transform: scale(var(--from, .6)); border-color: var(--missing); }
    """
    out = lgtv.convert_css(css)
    assert ".a{width:164px;color:#fff}" in out
    assert ".b{transform:scale(.6)}" in out


def test_prefixes_and_font_weights():
    out = lgtv.convert_css("""
    .s { animation: spin 1s linear infinite; font-weight: 650; }
    @keyframes spin { to { transform: rotate(360deg); } }
    .l { columns: 4 280px; column-gap: 32px; }
    """)
    assert "-webkit-animation:spin 1s linear infinite" in out and "font-weight:700" in out
    assert "@-webkit-keyframes spin{to{transform:rotate(360deg);-webkit-transform:rotate(360deg)}}" in out
    assert "-webkit-columns:4 280px" in out and "-webkit-column-gap:32px" in out


def test_page_loads_the_tv_files_around_app_js():
    html = lgtv.index_html()
    assert 'content="width=1920' in html and "window.LG_TV = 1" in html
    order = [html.index(s) for s in ("/tv/lib/core-js.min.js", "compat.js?v=", "app.css?v=", "tv.css?v=", "app.js?v=", "remote.js?v=")]
    assert order == sorted(order)
    assert "/api/browse/home?rows=3" in html and "/api/iptv/vod/rows?per=12" in html  # the TV's shorter start page
    # the video library is fetched when something is first played, not at every start
    assert '<script src="/tv/lib/hls.min.js">' not in html and 'window.LG_HLS = "/tv/lib/hls.min.js"' in html
    assert "preconnect" not in html


def test_version_changes_with_any_tv_file(monkeypatch):
    before = lgtv.lg_version()["v"]
    assert before == lgtv.lg_version()["v"]
    stamp = lgtv._stamp
    monkeypatch.setattr(lgtv, "_stamp", lambda p: "changed" if p.name == "remote.js" else stamp(p))
    assert lgtv.lg_version()["v"] != before


def test_text_is_a_step_bigger_on_the_tv():
    css = lgtv.convert_css(".a{font-size:16px} .b{font-size:20px;height:20px} .c{font-size:80px} #subs span{font-size:46px} .d{font-size:1.2em}")
    assert ".a{font-size:22.4px}" in css and ".b{font-size:28px;height:20px}" in css  # (only text grows, not boxes)
    assert ".c{font-size:80px}" in css and "#subs span{font-size:46px}" in css and ".d{font-size:1.2em}" in css


def test_only_a_plain_file_name_is_served():
    """With a backslash in the name, Windows walks out of the folder: any device at home could read any file here."""
    from fastapi import HTTPException
    import pytest
    for name in ("..\\..\\.env.example", "..\\app.css", "..", ".env", "a\\b.js", "a/b.js", "..%5Cx"):
        with pytest.raises(HTTPException):
            lgtv.lg_file(name)
    assert str(lgtv.lg_file("app.js").path).endswith("app.js") and str(lgtv.lg_file("remote.js").path).endswith("remote.js")


def test_locked_films_are_unlocked_beside_the_page(tmp_path):
    """SVT's bought-in films are AES-128 encrypted; the TV's own code for that is kept from pages without https, and the
    video library's took 2-5.6 s of the page's thread for each 3.8 s of film."""
    lib = (config.STATIC_DIR / "tv" / "lib" / "hls.min.js").read_text(encoding="utf-8")
    assert lib.count("if(self.LG_AES&&i===ui&&!n&&16===t.byteLength)return self.LG_AES(e,t,r);") == 1  # (kept when the library is renewed)
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't here")
    src = (config.STATIC_DIR / "lg" / "compat.js").read_text(encoding="utf-8")
    part = src[src.index("  function unlocker() {"):src.index("  (function () {\n    var worker = null")]
    test = tmp_path / "t.js"
    test.write_text(part + """
var c = require('crypto'), u = unlocker(), wrong = 0;
[0, 1, 15, 16, 17, 32, 4096, 65537].forEach(function (len) {
  for (var i = 0; i < 20; i++) {
    var key = c.randomBytes(16), iv = c.randomBytes(16), p = c.randomBytes(len), x = c.createCipheriv('aes-128-cbc', key, iv);
    var e = Buffer.concat([x.update(p), x.final()]), part = new Uint8Array(e.length + 7); part.set(e, 3);
    [new Uint8Array(e), part.subarray(3, 3 + e.length)].forEach(function (d) {
      if (Buffer.compare(Buffer.from(u(d, new Uint8Array(key).buffer, new Uint8Array(iv).buffer)), p)) { wrong++; }
    });
  }
});
console.log('wrong', wrong);
""", encoding="utf-8")
    assert subprocess.run([node, str(test)], capture_output=True, text=True, timeout=60).stdout.strip() == "wrong 0"
