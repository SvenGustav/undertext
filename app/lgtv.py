"""The web app for old LG TVs (webOS 3.x, Chromium 38) at /lg/.

The TV gets the same app.js as the web app, plus static/lg/compat.js (what Chromium 38 lacks),
static/lg/remote.js (the plain remote instead of a pointer) and static/lg/tv.css (the grids as flex rows,
the focus mark). app.css is served converted, so the TV always follows the web app:

  - @media queries decided for the TV's 1920x1080 screen with no hover, @supports for Chromium 38
  - CSS variables filled in; clamp(), min(), max() and calc() worked out; vw/vh made into px
  - what Chromium 38 can't read left out (grid, gap, aspect-ratio, inset, sticky, :has(), backdrop-filter),
    gap given back as margins on flex rows, :focus-visible as :focus, every :hover also as :focus
  - -webkit- names where Chromium 38 still needs them (animations, columns, filter), font weights in 100s

The webOS app itself (dist/*.ipk, made by tools/make_lg_ipk.py) only opens this page on the PC.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from . import brand, config

VW, VH = 1920.0, 1080.0
WEB = config.STATIC_DIR / "web"
LG = config.STATIC_DIR / "lg"

router = APIRouter()
log = logging.getLogger("lgtv")

# ---------------------------------------------------------------- parsing


def _blocks(css: str) -> list[tuple[str, str]]:
    """Top-level (prelude, body) pairs; a statement without a block (like @import) has body None."""
    out, i, n = [], 0, len(css)
    while i < n:
        j = i
        while j < n and css[j] not in "{;":
            j += 1
        if j >= n:
            break
        prelude = css[i:j].strip()
        if css[j] == ";":
            if prelude:
                out.append((prelude, None))
            i = j + 1
            continue
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        out.append((prelude, css[j + 1:k - 1]))
        i = k
    return out


def _split_top(s: str, sep: str) -> list[str]:
    """Split on sep outside parentheses."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _decls(body: str) -> list[tuple[str, str]]:
    out = []
    for part in _split_top(body, ";"):
        if ":" not in part:
            continue
        prop, val = part.split(":", 1)
        prop, val = prop.strip(), val.strip()
        if prop:
            out.append((prop, val))
    return out


# ---------------------------------------------------------------- conditions


def _media_true(q: str) -> bool:
    q = q.strip().lower()
    for alt in _split_top(q, ","):
        alt = alt.strip()
        neg = alt.startswith("not ")
        conds = re.findall(r"\(([^()]*)\)", alt)
        ok = True
        for c in conds:
            name, _, val = c.partition(":")
            name, val = name.strip(), val.strip()
            num = float(re.sub(r"[^\d.]", "", val) or 0)
            if name == "max-width":
                ok &= VW <= num
            elif name == "min-width":
                ok &= VW >= num
            elif name == "max-height":
                ok &= VH <= num
            elif name == "min-height":
                ok &= VH >= num
            elif name == "hover":
                ok &= val == "hover"  # (hover: none) in app.css is the touch-screen look; the TV gets the desktop one
            elif name == "pointer":
                ok &= val == "fine"
            elif name == "orientation":
                ok &= val == "landscape"
            elif name == "prefers-reduced-motion":
                ok &= val == "no-preference"
            else:
                ok = False
        if not conds and alt not in ("screen", "all", "only screen"):
            ok = False
        if ok != neg:
            return True
    return False


UNSUPPORTED_PROPS = {"gap", "row-gap", "column-gap", "aspect-ratio", "inset", "backdrop-filter", "place-items",
                     "place-content", "place-self", "scroll-snap-type", "scroll-snap-align", "scroll-padding",
                     "scroll-margin-top", "scroll-behavior", "scrollbar-width", "color-scheme", "accent-color",
                     "font-variant-numeric", "grid-template-columns", "grid-template-rows", "grid-column",
                     "grid-row", "grid-area", "grid-auto-flow", "grid-auto-rows", "grid-auto-columns", "container",
                     "container-type", "overscroll-behavior", "touch-action", "content-visibility"}


def _supports_true(q: str) -> bool:
    q = q.strip()
    neg = q.startswith("not")
    m = re.search(r"\(\s*([\w-]+)\s*:\s*([^)]*)\)", q)
    if not m:
        return False
    prop, val = m.group(1).lower(), m.group(2).strip().lower()
    sup = prop not in UNSUPPORTED_PROPS and not (prop == "display" and "grid" in val) and \
        not (prop == "position" and "sticky" in val)
    return sup != neg


# ---------------------------------------------------------------- values

_UNIT = {"px": ("len", 1.0), "vw": ("len", VW / 100), "vh": ("len", VH / 100), "vmin": ("len", VH / 100),
         "vmax": ("len", VW / 100), "": ("num", 1.0), "%": ("pct", 1.0), "em": ("em", 1.0), "rem": ("rem", 1.0)}
_TOKEN = re.compile(r"\s*(?:(-?\d*\.?\d+(?:e-?\d+)?)([a-z%]*)|([-+*/()]))", re.I)


class _Fail(Exception):
    pass


def _eval_expr(text: str) -> tuple[float, str]:
    """A calc() expression of px/vw/vh/numbers -> (value, 'len'|'num'). Anything else: _Fail."""
    toks, pos, t = [], 0, text.strip()
    while pos < len(t):
        m = _TOKEN.match(t, pos)
        if not m or m.end() == pos:
            raise _Fail(text)
        if m.group(3):
            toks.append(m.group(3))
        else:
            unit = m.group(2).lower()
            if unit not in _UNIT:
                raise _Fail(text)
            kind, f = _UNIT[unit]
            if kind not in ("len", "num"):
                raise _Fail(text)
            toks.append((float(m.group(1)) * f, kind))
        pos = m.end()
        while pos < len(t) and t[pos].isspace():
            pos += 1
    # A "-" right after a value with no space is part of nothing here; handled by the tokenizer above.
    i = 0

    def peek():
        return toks[i] if i < len(toks) else None

    def atom():
        nonlocal i
        tk = peek()
        if tk == "(":
            i += 1
            v = add()
            if peek() != ")":
                raise _Fail(text)
            i += 1
            return v
        if tk == "-":
            i += 1
            v = atom()
            return (-v[0], v[1])
        if isinstance(tk, tuple):
            i += 1
            return tk
        raise _Fail(text)

    def mul():
        nonlocal i
        v = atom()
        while peek() in ("*", "/"):
            op = peek()
            i += 1
            w = atom()
            if op == "*":
                if v[1] == "len" and w[1] == "len":
                    raise _Fail(text)
                v = (v[0] * w[0], "len" if "len" in (v[1], w[1]) else "num")
            else:
                if w[1] != "num" or w[0] == 0:
                    raise _Fail(text)
                v = (v[0] / w[0], v[1])
        return v

    def add():
        nonlocal i
        v = mul()
        while peek() in ("+", "-"):
            op = peek()
            i += 1
            w = mul()
            if v[1] != w[1] and not (v[0] == 0 or w[0] == 0):
                raise _Fail(text)
            kind = v[1] if v[0] != 0 else w[1]
            v = (v[0] + w[0] if op == "+" else v[0] - w[0], kind)
        return v

    v = add()
    if i != len(toks):
        raise _Fail(text)
    return v


def _fmt(v: tuple[float, str]) -> str:
    s = f"{v[0]:.2f}".rstrip("0").rstrip(".")
    if s in ("-0", ""):
        s = "0"
    return s + ("px" if v[1] == "len" else "")


_FUNC = re.compile(r"([a-zA-Z-]*)\(([^()]*)\)")
_MATH = {"calc", "min", "max", "clamp", "", "-webkit-calc"}


def _math(value: str) -> str:
    """Work out clamp()/min()/max()/calc() (innermost first). What can't be worked out stays as it was, except
    min()/max()/clamp(), which this browser can't read at all: their px part is used."""
    keep: list[str] = []

    def hold(text: str) -> str:
        keep.append(text)
        return f"\x00{len(keep) - 1}\x00"

    def unhold(text: str) -> str:
        while "\x00" in text:
            text = re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], text)
        return text

    for _ in range(200):
        m = _FUNC.search(value)
        if not m:
            break
        name, inner = m.group(1).lower(), m.group(2)
        if name not in _MATH or (name == "" and m.start() > 0 and (value[m.start() - 1].isalnum() or value[m.start() - 1] in "-_")):
            rep = hold(m.group(0))
        else:
            args = [unhold(a).strip() for a in _split_top(inner, ",")]
            try:
                if name in ("calc", "-webkit-calc", ""):
                    v = _eval_expr(args[0])
                    rep = _fmt(v)
                else:
                    vals = []
                    for a in args:
                        try:
                            vals.append(_eval_expr(a))
                        except _Fail:
                            vals.append(None)
                    known = [x for x in vals if x is not None]
                    if not known:
                        raise _Fail(inner)
                    if name == "clamp" and len(vals) == 3 and all(vals):
                        lo, mid, hi = vals
                        rep = _fmt((max(lo[0], min(mid[0], hi[0])), mid[1]))
                    elif name == "clamp":
                        rep = _fmt(known[-1])
                    elif name == "min":
                        rep = _fmt(min(known, key=lambda x: x[0]))
                    else:
                        rep = _fmt(max(known, key=lambda x: x[0]))
            except _Fail:
                if name in ("min", "max", "clamp"):
                    rep = hold(args[0] if name != "clamp" else args[1])
                else:
                    rep = hold(m.group(0) if name else "(" + inner + ")")
        value = value[:m.start()] + rep + value[m.end():]
    value = unhold(value)
    # vw/vh outside any function: px for the 1920x1080 screen
    return re.sub(r"(?<![\w.])(-?\d*\.?\d+)(vw|vh)\b",
                  lambda m: _fmt((float(m.group(1)) * (VW if m.group(2) == "vw" else VH) / 100, "len")), value)


_VAR = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*(?:\([^()]*\)[^()]*)*))?\)")


def _fill_vars(value: str, local: dict[str, str], root: dict[str, str], depth: int = 0) -> str | None:
    if "var(" not in value:
        return value
    if depth > 10:
        return None
    missing = False

    def rep(m):
        nonlocal missing
        name, fb = m.group(1), m.group(2)
        v = local.get(name, root.get(name))
        if v is None:
            if fb is None:
                missing = True
                return ""
            v = fb
        return v

    out = _VAR.sub(rep, value)
    if missing:
        return None
    return _fill_vars(out, local, root, depth + 1)


# ---------------------------------------------------------------- the conversion


def _flatten(css: str) -> list[tuple[str, str | None]]:
    """Rules with @media/@supports decided; @keyframes kept whole (as ('@keyframes …', body))."""
    out = []
    for prelude, body in _blocks(css):
        low = prelude.lower()
        if body is None:
            continue
        if low.startswith("@media"):
            if _media_true(prelude[6:]):
                out += _flatten(body)
        elif low.startswith("@supports"):
            if _supports_true(prelude[9:]):
                out += _flatten(body)
        elif low.startswith("@keyframes") or low.startswith("@-webkit-keyframes"):
            out.append((prelude, body))
        elif low.startswith("@"):
            continue
        else:
            out.append((prelude, body))
    return out


def _selectors(sel: str) -> list[str]:
    out = []
    for s in _split_top(sel, ","):
        s = " ".join(s.split())
        if not s or ":has(" in s or ":is(" in s or ":where(" in s or ":fullscreen" in s:
            continue
        s = s.replace(":focus-visible", ":focus")
        if s not in out:
            out.append(s)
        if ":hover" in s:
            f = s.replace(":hover", ":focus")
            if f not in out:
                out.append(f)
    return out


def _weight(v: str) -> str:
    try:
        n = float(v)
    except ValueError:
        return v
    return str(int(min(900, max(100, int(n / 100 + 0.5) * 100))))  # 650 -> 700 (not round(): it rounds half to even)


def _tv_text(size: str) -> str:
    """Text a step bigger than on a computer: the TV is read from across the room. Small text grows most;
    the big headings are big enough."""
    m = re.fullmatch(r"(\d*\.?\d+)px", size.strip())
    if not m:
        return size
    px = float(m.group(1))
    return f"{round(px * (1.4 if px <= 24 else 1.25 if px <= 34 else 1.12 if px <= 46 else 1.05 if px <= 60 else 1.0), 1):g}px"


def convert_css(css: str) -> str:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = _flatten(css)
    root: dict[str, str] = {}
    for sel, body in rules:
        if sel.strip() == ":root":
            for p, v in _decls(body):
                if p.startswith("--"):
                    root[p] = v
    # resolve the root variables among themselves
    for _ in range(5):
        for k, v in list(root.items()):
            r = _fill_vars(v, {}, root)
            if r is not None:
                root[k] = r

    # which selectors are flex boxes, and which way they run (for gap)
    flex: dict[str, dict[str, str]] = {}
    for sel, body in rules:
        if sel.startswith("@"):
            continue
        for s in _selectors(sel):
            for p, v in _decls(body):
                if p in ("display", "flex-direction", "flex-wrap", "flex-flow"):
                    flex.setdefault(s, {})[p] = v

    out: list[str] = []
    for sel, body in rules:
        if sel.lower().startswith("@keyframes") or sel.lower().startswith("@-webkit-keyframes"):
            name = sel.split(None, 1)[1]
            inner = []
            for ksel, kbody in _blocks(body):
                decl = []
                for p, v in _decls(kbody):
                    decl.append(f"{p}:{_math(v)}")
                    if p == "transform":
                        decl.append(f"-webkit-transform:{_math(v)}")
                inner.append(f"{ksel}{{{';'.join(decl)}}}")
            out.append(f"@-webkit-keyframes {name}{{{''.join(inner)}}}")
            out.append(f"@keyframes {name}{{{''.join(inner)}}}")
            continue
        sels = _selectors(sel)
        if not sels:
            continue
        decls = _decls(body)
        local = {}
        for p, v in decls:
            if p.startswith("--"):
                r = _fill_vars(v, {}, root)
                if r is not None:
                    local[p] = r
        for k, v in list(local.items()):
            r = _fill_vars(v, local, root)
            local[k] = r if r is not None else v
        has_columns = any(p in ("columns", "column-count", "column-width") for p, _ in decls)
        kept: list[str] = []
        gaps = {"row": None, "col": None}
        for p, v in decls:
            if p.startswith("--"):
                continue
            v = _fill_vars(v, local, root)
            if v is None:
                continue
            important = ""
            if v.endswith("!important"):
                v, important = v[:-10].strip(), " !important"
            v = _math(v)
            low = v.lower()
            if p == "gap":
                parts = v.split()
                gaps["row"], gaps["col"] = parts[0], parts[-1]
                continue
            if p == "row-gap":
                gaps["row"] = v
                continue
            if p == "column-gap":
                if has_columns:
                    kept.append(f"-webkit-column-gap:{v}{important}")
                    kept.append(f"column-gap:{v}{important}")
                else:
                    gaps["col"] = v
                continue
            if p in UNSUPPORTED_PROPS:
                continue
            if p == "display" and "grid" in low:
                continue
            if p == "position" and "sticky" in low:
                continue
            if p == "font-weight":
                v = _weight(v)
            if p == "font-size" and not any("subs" in x for x in sels):  # (the subtitles have their own three sizes)
                v = _tv_text(v)
            if p == "overflow-wrap" and "anywhere" in low:
                p, v = "word-wrap", "break-word"
            if p in ("animation", "animation-name", "animation-duration", "columns", "filter", "user-select",
                     "break-inside", "mask-image"):
                if p == "break-inside":
                    kept.append(f"-webkit-column-break-inside:{v}{important}")
                else:
                    kept.append(f"-webkit-{p}:{v}{important}")
            if "hsl(" in low and not re.search(r"hsl\([^)]*,", low):
                continue  # the newer space-separated hsl()
            kept.append(f"{p}:{v}{important}")
        if kept:
            out.append(f"{', '.join(sels)}{{{';'.join(kept)}}}")
        # gap -> margins between the children of a flex box
        if gaps["row"] or gaps["col"]:
            for s in sels:
                info = flex.get(s, {})
                if "flex" not in info.get("display", "") and "flex" not in " ".join(
                        p + v for p, v in decls if p == "display"):
                    continue
                direction = info.get("flex-direction", "") + " " + info.get("flex-flow", "")
                wrap = "wrap" in info.get("flex-wrap", "") + info.get("flex-flow", "") and "nowrap" not in info.get("flex-wrap", "")
                r, c = gaps["row"], gaps["col"]
                if "column" in direction:
                    if r and r not in ("0", "0px"):
                        out.append(f"{s} > * + *{{margin-top:{r}}}")
                elif wrap:
                    m = []
                    if c and c not in ("0", "0px"):
                        m.append(f"margin-right:{c}")
                    if r and r not in ("0", "0px"):
                        m.append(f"margin-bottom:{r}")
                    if m:
                        out.append(f"{s} > *{{{';'.join(m)}}}")
                elif c and c not in ("0", "0px"):
                    out.append(f"{s} > * + *{{margin-left:{c}}}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- serving

_cache: dict[str, tuple[float, bytes]] = {}
_lock = threading.Lock()


def _stamp(path: Path) -> str:
    st = path.stat()
    return hashlib.md5(f"{path.name}{st.st_mtime_ns}{st.st_size}".encode()).hexdigest()[:10]


def app_css() -> bytes:
    src = WEB / "app.css"
    m = src.stat().st_mtime_ns
    with _lock:
        hit = _cache.get("css")
        if hit and hit[0] == m:
            return hit[1]
        data = convert_css(src.read_text(encoding="utf-8")).encode("utf-8")
        _cache["css"] = (m, data)
        return data


# The TV's own menu: seven words in a row, for the remote. (The web app's is five, with pictures: static/web/start.css.)
_NAV = "".join(f'    <a href="#/{to}" data-nav="{key}">{name}</a>\n' for to, key, name in (
    ("", "home", "Start"), ("kategorier", "categories", "Kategorier"), ("a-o", "ao", "A–Ö"), ("direkt", "live", "Direkt"),
    ("sport", "sport", "Sport"), ("kanaler", "iptv", "Kanaler"), ("min-lista", "continue", "Min lista")))


def index_html() -> str:
    """The web app's page with the TV's files around app.js. Every file carries a stamp of its own, so a
    change reaches the TV at its next start (or at once: app.js looks for updates itself)."""
    html = brand.page((WEB / "index.html").read_text(encoding="utf-8"))
    html = re.sub(r'(<nav id="nav">\n).*?(  </nav>)', lambda m: m[1] + _NAV + m[2], html, count=1, flags=re.S)
    html = re.sub(r'<link rel="stylesheet" href="start\.css[^"]*">\n?|  <button id="findBtn".*?</button>\n', "", html)
    v = {name: _stamp(LG / name) for name in ("compat.js", "remote.js", "tv.css")}
    v["app.js"] = _stamp(WEB / "app.js")
    html = re.sub(r'link\.js\?v=\w+', f'link.js?v={_stamp(WEB / "link.js")}', html)
    v["app.css"] = hashlib.md5(app_css()).hexdigest()[:10]  # (of what the TV is given: a change in the conversion counts too)
    html = re.sub(r'<meta name="viewport"[^>]*>', '<meta name="viewport" content="width=1920, user-scalable=no">', html)
    html = re.sub(r'<link rel="stylesheet" href="app\.css[^"]*">',
                  f'<link rel="stylesheet" href="app.css?v={v["app.css"]}">\n'
                  f'<link rel="stylesheet" href="tv.css?v={v["tv.css"]}">', html)
    html = re.sub(r'<link rel="(?:preconnect|icon|alternate icon)"[^>]*>\n?', "", html)
    # hls.js (0.6 MB) is fetched when something is first played, not at every start (app.js: needHls)
    html = html.replace('<script src="/tv/lib/hls.min.js"></script>\n', "", 1)
    # core-js (274 KB) comes with the video library (app.js: needHls), not at every start: running it held the
    # start page back ~0.85 s on the simulated TV, and the page's own code needs none of it (static/lg/compat.js).
    head = (f'<script>window.LG_TV = 1; window.LG_HLS = "/tv/lib/hls.min.js"; window.LG_CORE = "/tv/lib/core-js.min.js?v={_worker_stamp()}"; '
            f'window.LG_HLS_WORKER = "/lg/hls-worker.js?v={_worker_stamp()}";</script>\n'
            f'<script src="compat.js?v={v["compat.js"]}"></script>\n')
    html = html.replace("<title>", head + "<title>", 1)
    # The start page's first rows only, and fewer films in each row: the TV reads 1 KB in about 15 ms (app.js: homePage)
    early = "'/api/browse/home': fetch('/api/browse/home'), '/api/iptv/vod/rows': fetch('/api/iptv/vod/rows')"
    html = html.replace(early, "'/api/browse/home?rows=3': fetch('/api/browse/home?rows=3'), "
                               "'/api/iptv/vod/rows?per=12': fetch('/api/iptv/vod/rows?per=12')", 1)
    html = re.sub(r'<script src="app\.js[^"]*"></script>',
                  f'<script src="app.js?v={v["app.js"]}"></script>\n'
                  f'<script src="remote.js?v={v["remote.js"]}"></script>', html)
    return html


@router.get("/lg", include_in_schema=False)
def lg_bare():
    return RedirectResponse("/lg/")  # (without the slash the page's own files would be asked for beside it, not in it)


@router.get("/lg/", include_in_schema=False)
@router.get("/lg/index.html", include_in_schema=False)
def lg_index():
    return HTMLResponse(index_html())


@router.get("/api/lg/version", include_in_schema=False)
def lg_version():
    """A fingerprint of the TV's page and so of every file in it: the app asks now and then, and starts again
    when it changes (static/web/app.js: lookForUpdate)."""
    return {"v": hashlib.sha1(index_html().encode("utf-8")).hexdigest()[:16]}


@router.post("/api/lg/report", include_in_schema=False)
async def lg_report(request: Request):
    """What the TV says about itself and how long its key presses took (static/lg/remote.js): into the log,
    since nobody can look inside the TV."""
    text = (await request.body())[:12000].decode("utf-8", "replace")
    log.info("tv: %s", " ".join(text.split()))
    return {"ok": True}


@router.get("/lg/app.css", include_in_schema=False)
def lg_css():
    return Response(app_css(), media_type="text/css; charset=utf-8")


TVLIB = config.STATIC_DIR / "tv" / "lib"
_worker = {"stamp": "", "body": ""}


def _worker_stamp() -> str:
    return hashlib.md5((_stamp(TVLIB / "hls.min.js") + _stamp(TVLIB / "core-js.min.js") + "2").encode()).hexdigest()[:10]


def hls_worker() -> str:
    """hls.js's own worker, as it would build it itself, with core-js in front. The video library unpacks every
    piece of an IPTV stream in script; on the TV's one page thread that took 2 s of every 6 for a 720p film and
    5-8 s of every 10 for a 1080p channel, which never caught up. Its worker does that on another thread, but in the
    TV's browser (Chromium 38) the worker stopped with "undefined is not a function": newer functions the library
    uses are added to the page by core-js, and nothing added them in the worker."""
    stamp = _worker_stamp()
    if _worker["stamp"] != stamp:
        core = (TVLIB / "core-js.min.js").read_text(encoding="utf-8")
        hls = re.sub(r"\s*//# sourceMappingURL=\S+\s*$", "", (TVLIB / "hls.min.js").read_text(encoding="utf-8")).strip()
        if not (hls.startswith("!function e(t){") and hls.endswith("}(!1);")):
            raise ValueError("hls.min.js isn't built the way the worker is made from")
        _worker.update(stamp=stamp, body="var LG_JSON=[JSON.parse,JSON.stringify];\n" + core + "\n;JSON.parse=LG_JSON[0];JSON.stringify=LG_JSON[1];"
                                         "var exports={};var module={exports:exports};function define(f){f()};define.amd=true;("
                                         + hls[1:-len("(!1);")] + ")(true);\n")
    return _worker["body"]


@router.get("/lg/hls-worker.js", include_in_schema=False)
def lg_hls_worker():
    return Response(hls_worker(), media_type="application/javascript; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


@router.get("/api/lg/probe", include_in_schema=False)
def lg_probe():
    """About 10 KB of the kind of text the app reads, for the TV to time itself on (static/lg/remote.js: runProbe)."""
    return [{"title": f"Programmet {i} på hösten", "sub": "Säsong 2 · Avsnitt 7", "path": f"/video/x{i:05d}/programmet-{i}",
             "img": f"https://example.invalid/bild/{i * 7919:08d}/wide.jpg", "rating": 7.1, "k": f"tv:{i}"} for i in range(60)]


@router.get("/lg/{name}", include_in_schema=False)
def lg_file(name: str):
    if name in ("compat.js", "remote.js", "tv.css", "probe.js"):
        return FileResponse(LG / name)
    # (A plain file name and nothing else: with a backslash in it, Windows walks out of the folder, and any
    #  device at home could read any file on this PC.)
    if re.fullmatch(r"[\w-][\w.-]*", name) and ".." not in name and (WEB / name).is_file():  # app.js … from the web app
        return FileResponse(WEB / name)
    raise HTTPException(404)
