"""The LG TV version (/lg/): app.css converted for Chromium 38, and the page around app.js."""
from app import lgtv

APP_CSS = (lgtv.WEB / "app.css").read_text(encoding="utf-8")


def test_nothing_chromium_38_cannot_read_is_left():
    out = lgtv.convert_css(APP_CSS)
    for bad in ("var(", "clamp(", "min(", "max(", "aspect-ratio", "inset:", "sticky", ":has(", ":focus-visible",
                "backdrop-filter", "display:grid", "grid-template", "{gap:", ";gap:", "row-gap", "\x00"):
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
    order = [html.index(s) for s in ("/tv/lib/core-js.min.js", "compat.js?v=", "tv.css?v=", "/tv/lib/hls.min.js",
                                     "app.js?v=", "remote.js?v=")]
    assert order[0] < order[1] < order[3] < order[4] < order[5]
    assert "preconnect" not in html
