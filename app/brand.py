"""The app's name and logo: plain "undertext", or "sven play" for those who already had it.

Which one is a word in data/brand.txt (undertext or sven), read each time: change it and reload the page. Without the
file, a server that has been used before is sven play and a new one undertext, and that is written down.

The files in static/web are undertext's; sven play's own pictures are in static/web/brand/sven."""
from __future__ import annotations

import datetime
import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

from . import config
from .subtitles import decode

router = APIRouter()
WEB = config.STATIC_DIR / "web"
FILE = config.DATA_DIR / "brand.txt"
TITLES = {"undertext": "undertext", "sven": "sven play"}
_USED = ("catalog.json", "jobs.json", "progress.json")  # made by a server that has run


def name() -> str:
    try:
        said = decode(FILE.read_bytes()).strip().lower()
    except OSError:
        said = "sven" if any((FILE.parent / f).exists() for f in _USED) else "undertext"
        try:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            FILE.write_text(said + "\n", encoding="utf-8")
        except OSError:
            pass  # (asked again next time)
    return said if said in TITLES else "undertext"


def hat(day: datetime.date | None = None) -> bool:
    """The Santa hat on sven play's logo: from 1 December to 6 January."""
    day = day or datetime.date.today()
    return day.month == 12 or (day.month == 1 and day.day <= 6)


def page(html: str) -> str:
    """The web app's page with this server's name and logo."""
    if name() != "sven":
        return html
    html = html.replace("window.BRAND = 'undertext'", "window.BRAND = 'sven play'", 1).replace("<title>undertext<", "<title>sven play<", 1)
    html = html.replace('app-title" content="undertext"', 'app-title" content="sven play"', 1)
    # (The address says which logo it is: the TV's page is another one the day the hat goes, and loads itself anew.)
    return re.sub(r'<img src="/brand/logo\.png[^>]*>',
                  f'<img src="/brand/logo.png?{"hat" if hat() else "sven"}" alt="sven play – Start" width="342" height="160">', html, count=1)


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
def index():
    return HTMLResponse(page((WEB / "index.html").read_text(encoding="utf-8")))


@router.get("/manifest.json", include_in_schema=False)
def manifest():
    text = (WEB / "manifest.json").read_text(encoding="utf-8")
    return Response(text.replace('"undertext"', f'"{TITLES[name()]}"'), media_type="application/json")


@router.get("/brand/{file}", include_in_schema=False)
def picture(file: str):
    if not re.fullmatch(r"[a-z0-9-]+\.png", file):
        raise HTTPException(404)
    at = WEB / "brand"
    if name() == "sven":
        at, file = at / "sven", "logo-hat.png" if file == "logo.png" and hat() else file
    if not (at / file).is_file():
        raise HTTPException(404)
    return FileResponse(at / file)
