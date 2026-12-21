"""Small answers for the TV, which reads 1 KB in about 15 ms with everything else stopped."""
import json
from pathlib import Path

from app import lgtv, main


def test_the_start_page_in_parts_without_what_the_tv_doesnt_draw():
    rows = [{"id": f"r{i}", "title": f"Rad {i}", "items": [{"title": f"t{k}", "blur": "x" * 40, "rating": None, "path": f"/p{k}"} for k in range(100)]}
            for i in range(9)]
    body = json.dumps({"hero": [{"title": "h"}], "rows": rows}).encode()
    first = main._home_part(body, 0, 3)
    assert [r["id"] for r in first["rows"]] == ["r0", "r1", "r2"] and first["more"] == 6 and first["hero"]
    assert len(first["rows"][0]["items"]) == main.HOME_TV and set(first["rows"][0]["items"][0]) == {"title", "path"}
    nxt = main._home_part(body, 3, 2)
    assert [r["id"] for r in nxt["rows"]] == ["r3", "r4"] and nxt["more"] == 4 and nxt["hero"] == []
    assert main._home_part(body, 8, 2)["more"] == 0 and main._home_part(body, 20, 2)["rows"] == []
    assert len(json.dumps(first)) < len(body) / 5


def test_a_to_o_by_letter_from_both_sources(monkeypatch):
    monkeypatch.setitem(main._ao, "at", 0.0)
    monkeypatch.setattr(main.browse, "programs", lambda: [
        {"letter": "A", "items": [{"title": "Ängeln", "path": "/angeln", "type": "Single"}, {"title": "Agenda", "path": "/agenda", "type": "Series"}]},
        {"letter": "Z", "items": [{"title": "Zebra", "path": "/zebra", "type": "Show"}]}])
    monkeypatch.setattr(main.iptv_vod, "api_ao", lambda: [
        {"title": "Åsa-Nisse", "href": "#/iptv/film/vod-1-m2", "type": "Single"}, {"title": "Aftersun", "href": "#/iptv/film/vod-1-m3", "type": "Single"},
        {"title": "Élite", "href": "#/iptv/serie/ser-1-9", "type": "Series"}, {"title": "1917", "href": "#/iptv/film/vod-1-m4", "type": "Single"}])
    letters = main.browse_ao()
    assert [g["letter"] for g in letters] == ["A", "E", "Z", "Å", "Ä", "#"]  # å ä ö after z, digits last
    assert letters[0]["n"] == [1, 0, 0, 1]  # [SVT series, SVT other, IPTV series, IPTV other]
    a = main.browse_ao("A")["items"]
    assert a == [["Aftersun", "#/iptv/film/vod-1-m3", 1, 0], ["Agenda", "#/titel/agenda", 0, 1]]
    assert main.browse_ao("E")["items"][0][:3] == ["Élite", "#/iptv/serie/ser-1-9", 1]
    assert main.browse_ao("Q")["items"] == []
    monkeypatch.setitem(main._ao, "at", 0.0)  # (not kept for the next test)


def test_the_tvs_page_asks_for_the_small_answers():
    html = lgtv.index_html()
    assert "fetch('/api/browse/home?rows=3')" in html and "fetch('/api/browse/home')" not in html
    assert "'/api/iptv/vod/rows?per=12'" in html
    assert len(json.dumps(lgtv.lg_probe())) > 8000


def test_the_video_librarys_worker_gets_the_missing_functions_first():
    w = lgtv.hls_worker()
    assert w.startswith("var LG_JSON=[JSON.parse,JSON.stringify];\n/**\n * core-js") and w.rstrip().endswith(")(true);")
    assert ";JSON.parse=LG_JSON[0];JSON.stringify=LG_JSON[1];var exports={};" in w  # the browser's own JSON reader stays
    assert ";var exports={};var module={exports:exports};function define(f){f()};define.amd=true;(function e(t){" in w
    assert "sourceMappingURL" not in w[-300:]
    assert 'window.LG_HLS_WORKER = "/lg/hls-worker.js?v=' in lgtv.index_html()


def test_the_tv_keeps_the_browsers_own_json_reader():
    # core-js comes only with the video library (app.js: needHls): not at the start, and the browser's own reader is
    # put back after it ran
    page = lgtv.index_html()
    assert 'window.LG_CORE = "/tv/lib/core-js.min.js' in page and '<script src="/tv/lib/core-js' not in page
    js = (Path(__file__).resolve().parent.parent / "static" / "web" / "app.js").read_text(encoding="utf-8")
    need = js[js.index("function needHls()"):]
    a, b, c = (need.index(x) for x in ("var json = [JSON.parse, JSON.stringify]", "load(window.LG_CORE)", "JSON.parse = json[0]"))
    assert a < b < c
