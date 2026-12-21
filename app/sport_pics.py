"""Pictures for the match cards: photos of each sport from Unsplash and Wikimedia Commons (picked by hand), with the
teams' badges on them from TheSportsDB (free, no account), or flags from flagcdn.com.

Only team names are asked about. The free service allows few lookups a minute, so they are done one at a time in
the background and the answers are kept; the pictures too, so each is fetched once and the browsers get them
from this PC. A card without both badges is just the photo.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from pathlib import Path

import httpx
from . import net
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from . import iptv

log = logging.getLogger("iptv.sport")
router = APIRouter()

API = "https://www.thesportsdb.com/api/v1/json/123/searchteams.php"
KEEP, RETRY = 120 * 86400, 14 * 86400  # how long an answer is kept, and a team that wasn't found left alone
PAUSE, TOO_MANY = 6.5, 65              # seconds between lookups (ten a minute are allowed), and after "too many requests"
SPORTS = {"Fotboll": "Soccer", "Ishockey": "Ice Hockey", "Basket": "Basketball", "Handboll": "Handball"}
FLAGS = {"sverige": "se", "norge": "no", "danmark": "dk", "finland": "fi", "island": "is", "tyskland": "de", "frankrike": "fr", "spanien": "es",
         "portugal": "pt", "italien": "it", "england": "gb-eng", "skottland": "gb-sct", "wales": "gb-wls", "nordirland": "gb-nir", "irland": "ie",
         "nederlanderna": "nl", "belgien": "be", "schweiz": "ch", "osterrike": "at", "polen": "pl", "tjeckien": "cz", "slovakien": "sk", "ungern": "hu",
         "rumanien": "ro", "bulgarien": "bg", "kroatien": "hr", "serbien": "rs", "slovenien": "si", "montenegro": "me", "bosnien": "ba",
         "nordmakedonien": "mk", "albanien": "al", "kosovo": "xk", "grekland": "gr", "turkiet": "tr", "ukraina": "ua", "lettland": "lv", "litauen": "lt",
         "estland": "ee", "faroarna": "fo", "kazakstan": "kz", "usa": "us", "kanada": "ca", "brasilien": "br", "argentina": "ar", "japan": "jp",
         "marocko": "ma"}
PHOTOS = {
    "Fotboll": "1629217855633-79a6925d6c47 1679391029864-d46f366a456b 1706675780107-7c43cc487928 1544366981-43d8d59eeba9 1781152791873-ced9456b14ac "
               "1431324155629-1a6deb1dec8d 1607627000458-210e8d2bdb1d 1745997645080-941f962f1392 1583214499157-ce8d6f368fef 1554290995-b244e882cfa4 "
               "1789476332262-3f9826198129 1544367946-af49aa3a7b86",
    "Ishockey": "1608980125376-d72052af1180 1561917488-91aa9bc0a3a7 1607238892590-6a6d2e9867e7 1576584520374-c55375496eac 1585805152588-5beb7808255d "
                "1711413236898-d2fef57ad3a3 1765302966993-0633da24b61d 1614708349046-ce2d71292282 1741954034331-fab787e04de6 "
                "1611674865083-72c3b4652ab4 1632649177901-89d46eec248f",
    "Basket": "1626003573503-2e088d82c647 1719521178357-64ac2316f0ea 1767016697775-001518392206 1581852549708-72910bd52cff 1765924705648-9a0731ac5202 "
              "1640862101983-9f7ef7fd7cc9",
    "Handboll": "1513028738826-f000cded30a4 1584196825674-e6f64590b914",
    "Innebandy": "1575367725568-fa703267a526 1575367728985-8cb72541609a",
    "dart": "1579019163248-e7761241d85a 1517127766989-c19048cd61e1 1582172958571-208b55ba4bab 1663436298398-d67e42e6143c",
    "snooker": "1595538740791-5baed7b484ff 1692115272001-978ff4a5e848 1788617822145-e1a8fe24a9e8",
    "kampsport": "1552072092-7f9b8d63efcb 1509563268479-0f004cf3f58b 1564097147829-44f8c74a8549 1585511543559-6c4d1f7d3da8 1506799699865-4c8d6491b32b",
    "skidor": "1646000049826-12ddfd26a1b6 1612827625484-16186ba0fcfe 1612827545722-08083fa8d706 1673433107266-e11be1613490",
}
PHOTOS = {k: v.split() for k, v in PHOTOS.items()}
# Unsplash has none of bandy: these come with the app, from Wikimedia Commons (photographers in docs/guide.md).
OURS = Path(__file__).resolve().parent.parent / "static" / "web" / "sport"
PHOTOS["Bandy"] = sorted(f.name for f in OURS.glob("bandy-*.jpg"))
# Found only under another name than the lists use.
ALSO = {"fribourg gotteron": ["HC Fribourg", "Gotteron"], "kac": ["Klagenfurt"], "malmo redhawks": ["Malmo Redhawks"],
        "paris saint germain": ["Paris SG"], "koln": ["FC Koln"], "bayern munchen": ["Bayern Munich"], "inter": ["Inter Milan"], "milan": ["AC Milan"],
        "roda stjarnan": ["Red Star Belgrade"], "kopenhamn": ["FC Copenhagen"], "sporting": ["Sporting CP"], "goteborg": ["IFK Goteborg"]}
_JUNIOR = re.compile(r"(?i)\b(U\d\d|II|B|reserves?|youth|academy|women|ladies|femen\w*|f[ée]minin\w*|dam)\b")

_lock = threading.RLock()
_known: dict[str, dict] = {}   # id -> {"name", "badge", "at"}
_given: dict[str, str] = {}    # match -> its photo
_loaded = [False]
_queue: list[tuple[str, str, list[str]]] = []
_worker: list[threading.Thread] = []


def _file():
    return iptv.DIR / "teams.json"


def _load() -> None:
    with _lock:
        if not _loaded[0]:
            _loaded[0] = True
            try:
                _known.update(json.loads(_file().read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass


def _save() -> None:
    iptv.DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(_known, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_file())


def _ascii(s: str) -> str:
    s = s.replace("ø", "o").replace("Ø", "O").replace("æ", "ae").replace("ß", "ss")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def key(sport: str, team: str) -> str:
    return hashlib.sha1(f"{sport}|{team}".encode()).hexdigest()[:12]


def _pick(teams: list[dict], sport: str, names: list[str]) -> dict | None:
    """The team among the answers: the right sport, and one of the names written the way we compare them."""
    from .iptv_sport import norm
    want = {norm(n) for n in names}
    best = None
    for t in teams:
        if t.get("strSport") != sport or _JUNIOR.search(t.get("strTeam") or "") or t.get("strGender") == "Female":
            continue
        called = {norm(x) for x in [t.get("strTeam") or "", *re.split(r"[,;]", t.get("strTeamAlternate") or "")]} - {""}
        hit = 0 if called & want else 1 if any(set(w.split()) <= set(c.split()) for w in want for c in called if len(w) > 3) else None
        if hit is not None and (best is None or hit < best[0]):
            best = (hit, t)
    return best[1] if best else None


def _look_up(sport: str, names: list[str]) -> dict:
    for q in list(dict.fromkeys(_ascii(n).strip() for n in names))[:4]:
        while True:
            r = net.get(API, params={"t": q}, timeout=20)
            time.sleep(PAUSE)
            if r.status_code != 429:
                break
            time.sleep(TOO_MANY)
        r.raise_for_status()
        t = _pick(r.json().get("teams") or [], SPORTS[sport], names)
        if t:
            return {"badge": t.get("strBadge") and t["strBadge"] + "/small"}
    return {"badge": None}


def _work() -> None:
    while True:
        with _lock:
            if not _queue:
                _worker.clear()
                return
            k, sport, names = _queue[0]
        try:
            found = _look_up(sport, names)
        except (httpx.HTTPError, ValueError) as e:
            log.info("team pictures: %s; trying again later", type(e).__name__)
            with _lock:
                _queue.clear()
                _worker.clear()
            return
        with _lock:
            _known[k] = {"name": names[0], "at": time.time()} | found
            _queue.pop(0)
            _save()


def photos(matches: list[tuple[str, str]]) -> dict[str, str]:
    """A photo for each (match, sport or league): the same one as long as the match is shown, and as few repeats as possible."""
    with _lock:
        for m in set(_given) - {m for m, _ in matches}:
            del _given[m]
        for m, of in matches:
            if m not in _given and PHOTOS.get(of):
                used = list(_given.values())
                first = int(hashlib.sha1(m.encode()).hexdigest(), 16) % len(PHOTOS[of])
                _given[m] = min(PHOTOS[of][first:] + PHOTOS[of][:first], key=used.count)
        return {m: f"/api/iptv/photo/{p}" for m, p in _given.items()}


def badge(sport: str, team: str, name: str) -> str | None:
    """The address of a team's badge, if it is known now; if not it is looked up for the next time. `team` is its
    identity (iptv_sport.team_id), `name` how the list wrote it."""
    _load()
    if team in FLAGS:
        k = key("flag", team)
        with _lock:
            _known.setdefault(k, {"name": team, "at": time.time(), "badge": f"https://flagcdn.com/w160/{FLAGS[team]}.png"})
        return f"/api/iptv/team/{k}/badge"
    if sport not in SPORTS:
        return None
    k = key(sport, team)
    with _lock:
        e = _known.get(k)
        if (not e or time.time() - e["at"] > (KEEP if e.get("badge") else RETRY)) and not any(q[0] == k for q in _queue):
            _queue.append((k, sport, [*ALSO.get(team, []), *_names(sport, team), name]))
            if not _worker:
                _worker.append(threading.Thread(target=_work, daemon=True, name="team-badges"))
                _worker[0].start()
    return f"/api/iptv/team/{k}/badge" if e and e.get("badge") else None


def _names(sport: str, team: str) -> list[str]:
    """The club's own name and the longest other way to write it ("Boston", "Boston Bruins")."""
    from . import iptv_sport as s
    leagues = [k for k, v in s.LEAGUES.items() if v[0] == sport and k in s.CLUBS] + (["euro"] if sport == "Fotboll" else [])
    for k in leagues:
        for club in s._CLUBS[k].split("|"):
            names = club.split("=")
            if s.norm(names[0]) == team:
                return names[:1] + sorted(names[1:], key=len, reverse=True)[:1]
    return []


@router.get("/api/iptv/team/{k}/badge")
def api_badge(k: str):
    _load()
    return _serve((_known.get(k) or {}).get("badge"))


@router.get("/api/iptv/photo/{p}")
def api_photo(p: str, w: int = 0):
    if not any(p in v for v in PHOTOS.values()):
        return _serve(None)
    small = w == SMALL  # the TV asks for the size it shows: its processor is slow at unpacking and shrinking
    if p.endswith(".jpg"):
        return FileResponse(_small(OURS / p) if small else OURS / p, media_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=2592000"})
    size = f"w={SMALL}&h={SMALL * 9 // 16}" if small else "w=800&h=450"
    return _serve(f"https://images.unsplash.com/photo-{p}?{size}&fit=crop&fm=jpg&q=75")


SMALL = 352


def _small(path: Path) -> Path:
    """One of our own photos at the TV's size, made once by ffmpeg (the whole photo when there is no ffmpeg)."""
    out = iptv.DIR / "teams" / f"{path.stem}-{SMALL}.jpg"
    if out.exists():
        return out
    exe = shutil.which("ffmpeg")
    if not exe:
        return path
    tmp = out.with_name(out.stem + ".tmp.jpg")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([exe, "-v", "error", "-y", "-i", str(path), "-vf", f"scale={SMALL}:-2", "-q:v", "4", str(tmp)],
                       check=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        tmp.replace(out)
        return out
    except Exception as e:
        log.info("photo %s: not made smaller (%s)", path.name, e)
        return path


def small_ahead() -> None:
    """Our own photos at the TV's size, made after a start: not inside the first asking for each."""
    for f in sorted(OURS.glob("*.jpg")):
        _small(f)


def _serve(url: str | None) -> FileResponse:
    """A picture from the copy on this PC, fetched the first time."""
    if not url:
        raise HTTPException(404, "No picture.")
    folder = iptv.DIR / "teams"
    path = folder / hashlib.sha1(url.encode()).hexdigest()[:20]
    if not path.exists():
        try:
            r = net.get(url, timeout=20, follow_redirects=True)
            r.raise_for_status()
        except httpx.HTTPError:
            raise HTTPException(502, "The picture couldn't be fetched.")
        if r.headers.get("content-type", "").split(";")[0] not in ("image/png", "image/jpeg", "image/webp") or len(r.content) > 4_000_000:
            raise HTTPException(502, "Not a picture.")
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{threading.get_ident()}")
        tmp.write_bytes(r.content)
        tmp.replace(path)
    with open(path, "rb") as f:
        head = f.read(4)
    kind = "image/png" if head == b"\x89PNG" else "image/webp" if head == b"RIFF" else "image/jpeg"
    return FileResponse(path, media_type=kind, headers={"Cache-Control": "public, max-age=2592000", "X-Content-Type-Options": "nosniff"})
