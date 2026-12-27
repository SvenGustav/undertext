"""Pictures for the match cards: photos of each sport from Unsplash, TheSportsDB and Wikimedia Commons (picked by hand),
or for football the home team's ground, with the teams' badges on them from ESPN's team lists (sport_teams.py) or
TheSportsDB (free, no account), or flags from flagcdn.com.

Only team names are asked about. The free service allows few lookups a minute, so they are done one at a time in
the background and the answers are kept; the pictures too, so each is fetched once and the browsers get them
from this PC. A card with neither badge is just the photo.
"""
from __future__ import annotations

import hashlib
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

from . import disk, iptv, loose, sport_teams

log = logging.getLogger("iptv.sport")
router = APIRouter()

API = "https://www.thesportsdb.com/api/v1/json/123/"
ART = "https://r2.thesportsdb.com/images/media/league/fanart/"  # ("db-…" among PHOTOS)
KEEP, RETRY = 120 * 86400, 14 * 86400  # how long an answer is kept, and a team that wasn't found left alone
PAUSE, TOO_MANY = 6.5, 65              # seconds between lookups (ten a minute are allowed), and after "too many requests"
SPORTS = {"Fotboll": "Soccer", "Ishockey": "Ice Hockey", "Basket": "Basketball", "Handboll": "Handball",
          "Amerikansk fotboll": "American Football", "Baseboll": "Baseball", "Rugby": "Rugby", "Cricket": "Cricket", "Volleyboll": "Volleyball",
          "Australiensisk fotboll": "Australian Football"}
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
               "1789476332262-3f9826198129 1544367946-af49aa3a7b86 1522778119026-d647f0596c20 1489944440615-453fc2b6a9a9 1434648957308-5e6a859697e8 "
               "1674760726595-d12f5e45482a 1473976345543-9ffc928e648d 1540379708242-14a809bef941 1686484527934-6e49abf574be",
    "Ishockey": "1608980125376-d72052af1180 1561917488-91aa9bc0a3a7 1607238892590-6a6d2e9867e7 1576584520374-c55375496eac 1585805152588-5beb7808255d "
                "1711413236898-d2fef57ad3a3 1765302966993-0633da24b61d 1614708349046-ce2d71292282 1741954034331-fab787e04de6 "
                "1611674865083-72c3b4652ab4 1632649177901-89d46eec248f",
    "Basket": "1626003573503-2e088d82c647 1719521178357-64ac2316f0ea 1767016697775-001518392206 1581852549708-72910bd52cff 1765924705648-9a0731ac5202 "
              "1640862101983-9f7ef7fd7cc9",
    "Handboll": "1513028738826-f000cded30a4 1584196825674-e6f64590b914 "
                "db-zi96yk1729079587 db-ktztqm1729079731 db-trtye21729079854 db-yer1mv1623953975 db-381yaj1611005378",
    "Innebandy": "1575367725568-fa703267a526 1575367728985-8cb72541609a",
    "dart": "1579019163248-e7761241d85a 1517127766989-c19048cd61e1 1582172958571-208b55ba4bab 1663436298398-d67e42e6143c "
            "db-905wn71555965725 db-j6eecb1555965738 db-ofz9z21555965754 db-0brqcn1555621036",
    "snooker": "1595538740791-5baed7b484ff 1692115272001-978ff4a5e848 1788617822145-e1a8fe24a9e8 "
               "db-122v9u1555615434 db-jg7iio1555615448 db-86kac61555615454",
    "kampsport": "1552072092-7f9b8d63efcb 1509563268479-0f004cf3f58b 1564097147829-44f8c74a8549 1585511543559-6c4d1f7d3da8 1506799699865-4c8d6491b32b",
    "skidor": "1646000049826-12ddfd26a1b6 1612827625484-16186ba0fcfe 1612827545722-08083fa8d706 1673433107266-e11be1613490 1505985098938-d1db678d02b3 1646000050958-a44ca81e5bd8",
    "f1": "db-hreocd1620552411 db-wtpwup1463223855 db-17brr81520017442 db-f2tfhm1567664262",
    "f2f3": "db-hreocd1620552411 db-wtpwup1463223855 db-17brr81520017442 db-f2tfhm1567664262",
    "formulae": "db-0mfrpd1793913712 db-k6ky5s1793913795 db-l5elkw1793913988 db-qy1d8p1793913899",
    "motogp": "db-vvwuxq1432213976 db-srvrsu1432342683 db-uvyqqv1432603197 db-xtqyvq1432214108",
    "wsbk": "db-pe351z1775895996 db-hbt3cm1780906184 db-1am3os1780906190",
    "nascar": "db-uqqtsw1421618402 db-xpqvqt1421673263 db-ruxrxu1421686012",
    "indycar": "db-wttyur1431994800 db-sqrpsv1481021448 db-wtxvsr1481021507 db-sxvsux1481021544",
    "wrc": "db-vspyyv1421444119 db-rqtupu1421500942 db-turwts1421501080 db-vh50ii1582237597 db-i3nwzi1768764779",
    "wec": "db-xxpvss1432297980 db-ywwvyw1432298074 db-yrxpyt1432298239 db-gy2d3w1589228982 db-bxntik1589229008 "
           "db-ph3u2q1589229026",
    "mx": "1606497058128-19b758a3dd88 1435244837924-21c508f9db25 1575396565846-19fe83e261bf 1727081525676-dc20100f744d "
          "1515540468442-bcec79e94728",
    "Motorsport": "db-srjgby1567087694 db-v9zed51567087708 db-4we69i1567087715 db-swyyuy1432747584 db-bugao61589229047 "
                  "db-av8puf1768759790",
    "Tennis": "db-vqcuyh1487422744 db-rklwf21487677095 db-mu92cb1487677014 db-pmpc2e1549450367 db-ekuvrt1549450374 "
              "db-blieqk1549450381",
    "nfl": "db-mle56m1631264965 db-il1x7f1631264828 db-cofxkn1631264748 db-ltl4mb1659698829",
    "Amerikansk fotboll": "1537882111161-c3379a777c8b 1631490238089-0e2ca174a876 1490323522928-9bfab6309902 1618901720974-70b35884683b "
                          "1781650104690-a5309d91a26b",
    "Golf": "db-yvspsq1423572855 db-ttvptq1423572926 db-qrxqwy1423572978 db-uwtsxy1423573063",
    "Cykling": "db-0lpzsn1487659285 db-9728ea1617736988 db-r7wrvs1621065100 db-zmu7x11621065875",
    "Baseboll": "db-9ppjtt1521040145 db-xyvvtv1423694425 db-ewfwzm1521039743",
    "Rugby": "db-oa92j51613818195 db-a71fuo1613818208 db-5jzgsg1613818215 db-xqqupr1422582318",
    "Cricket": "db-ehstd91544174436 db-12vdq51544174546 db-o8iunk1544174588",
    "Australiensisk fotboll": "db-wtpytr1474061821 db-yxkt6j1659044718 db-4hreig1659044831",
    "Volleyboll": "1547347298-4074fc3086f0 1728971121170-2c8bae90d6fb 1731221180372-57e35146bf20 1567781830902-685fb3401f1d "
                  "1666901356149-93f2eb3ba5a2",
    "alpint": "1675028467986-c1a60a3dcae5 1605540436563-5bca919ae766",
    "biathlon": "1645999138782-5c017830e1e3 1552976057-5c84c968d063 1645999140377-fc5e5461e265 1645999137707-cc28a1c4d70e",
    "skridsko": "1603138232018-7254ec9e535d 1791565444226-f7fdc1f68d2c 1791565444250-55caaf649cb8",
    "curling": "db-pspnym1644075209 db-4614kn1644075201 db-1z9et71644075189 db-3g52am1644075181",
    "bob": "db-s9embm1644060053 db-0g27i81644060063 db-pbv8pi1644060071 db-abg0sy1644060079 db-oxbpwg1644099847 "
           "db-bwl1401644099853",
    "Friidrott": "db-xm6fk61789114617 db-wg5xn81789114683 db-vn6l7u1657903491 db-1smhs21783843590 db-21mtw71783843598 "
                 "db-ndd7ox1783843614",
    "Simning": "1530549387789-4c1017266635 1560090995-01632a28895b 1772987548827-4f769a0625bd 1519315901367-f34ff9154487",
    "Hästsport": "1507514604110-ba3347c457f6 1533284133567-0da9844151ce 1783382194219-b28790cd0d0a 1495543377553-b2aba1f925d7",
    "Racketsport": "db-4wr4qn1749759509 db-o0t00j1749759514 db-6so0sw1749759519",
    "Gymnastik": "db-1gnnaw1790872264 db-9jfv761790872317 db-7k616s1790872364",
}
PHOTOS = {k: v.split() for k, v in PHOTOS.items()}
PHOTOS |= {"Kampsport": PHOTOS["kampsport"], "Vintersport": PHOTOS["skidor"]}
# Unsplash has none of bandy: these come with the app, from Wikimedia Commons (photographers in docs/guide.md).
OURS = Path(__file__).resolve().parent.parent / "static" / "web" / "sport"
PHOTOS["Bandy"] = sorted(f.name for f in OURS.glob("bandy-*.jpg"))
# Found only under another name than the lists use.
ALSO = {"fribourg gotteron": ["HC Fribourg", "Gotteron"], "kac": ["Klagenfurt"], "malmo redhawks": ["Malmo Redhawks"],
        "paris saint germain": ["Paris SG"], "koln": ["FC Koln"], "bayern munchen": ["Bayern Munich"], "inter": ["Inter Milan"], "milan": ["AC Milan"],
        "roda stjarnan": ["Red Star Belgrade"], "kopenhamn": ["FC Copenhagen"], "sporting": ["Sporting CP"], "goteborg": ["IFK Goteborg"], "mas fes": ["Maghreb Fez", "Maghreb de Fes"]}
_JUNIOR = re.compile(r"(?i)\b(U\d\d|II|B|reserves?|youth|academy|women|ladies|femen\w*|f[ée]minin\w*|dam)\b")

_lock = threading.RLock()
_known: dict[str, dict] = {}   # id -> {"name", "badge", "at"}
_given: dict[str, str] = {}    # match -> its photo
_loaded = [False]
_queue: list[tuple] = []       # (id, sport, names), and for a home ground (id, sport, names, "ground")
_worker: list[threading.Thread] = []


def _file():
    return iptv.DIR / "teams.json"


def _load() -> None:
    with _lock:
        if not _loaded[0]:
            _loaded[0] = True
            got = loose.entries(disk.read(_file()), {"at": float, "pic_at": float}, "at")  # (null in the others says that it was looked for)
            _known.update({k: v for k, v in got.items() if all(isinstance(v.get(x) or "", str) for x in ("name", "badge", "photo", "venue", "pic"))})


def _save() -> None:
    disk.keep(_file(), _known, indent=1)


def _ascii(s: str) -> str:
    s = s.replace("ø", "o").replace("Ø", "O").replace("æ", "ae").replace("ß", "ss").replace("ł", "l").replace("Ł", "L").replace("đ", "d").replace("ı", "i")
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
        t = _pick(_ask("searchteams.php", t=q).get("teams") or [], SPORTS[sport], names)
        if t:
            return {"badge": t.get("strBadge") and t["strBadge"] + "/small", "venue": t.get("idVenue") if t.get("idVenue") != "0" else None}
    return {"badge": None, "venue": None}


def _ask(what: str, **params) -> dict:
    while True:
        r = net.get(API + what, params=params, timeout=20)
        time.sleep(PAUSE)
        if r.status_code != 429:
            break
        time.sleep(TOO_MANY)
    r.raise_for_status()
    return loose.read(r.content, {})


def _green(picture: bytes) -> float:
    """How much of the lower part of a picture is grass: a ground seen from within has it, one from the street or the air hasn't."""
    raw = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", "scale=32:18", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                         input=picture, capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    px = [raw[i:i + 3] for i in range(32 * 3 * 6, len(raw) - 2, 3)]
    return sum(g > 75 and g > r * 1.12 and g > b * 1.25 for r, g, b in px) / max(1, len(px))


def _ground(sport: str, names: list[str], e: dict) -> dict:
    """The picture of a team's home ground that shows the most of the pitch, or none."""
    found = {} if "venue" in e else _look_up(sport, names)
    if e.get("badge"):
        found.pop("badge", None)
    venue, best = (found | e).get("venue") or found.get("venue"), (0.08, None)
    v = ((_ask("lookupvenue.php", id=venue).get("venues") or [None])[0] or {}) if venue else {}
    for k in ("strFanart1", "strFanart2", "strFanart3", "strFanart4", "strThumb"):
        url = v.get(k) or ""
        if url.startswith("https://r2.thesportsdb.com/"):
            r = net.get(url + "/small", timeout=20)
            if r.status_code == 200:
                best = max(best, (_green(r.content), url), key=lambda x: x[0])
    return found | {"pic": best[1], "pic_at": time.time()}


def _work() -> None:
    while True:
        with _lock:
            if not _queue:
                _worker.clear()
                return
            job = _queue[0]
            k, sport, names = job[:3]
            had = dict(_known.get(k) or {})
        try:
            found = _ground(sport, names, had) if len(job) > 3 else _look_up(sport, names)
        except (httpx.HTTPError, OSError, subprocess.SubprocessError) as e:
            log.info("team pictures: %s; trying again later", type(e).__name__)
            with _lock:
                _queue.clear()
                _worker.clear()
            return
        except Exception as e:  # (an answer that made no sense: this team goes without, and the worker goes on)
            log.info("team pictures: %s: %s: %s", names[0], type(e).__name__, e)
            found = {}
        with _lock:
            if found.get("badge") is None and (_known.get(k) or {}).get("badge"):
                found.pop("badge", None)  # (one it has already is kept)
            _known[k] = {"name": names[0]} | (_known.get(k) or {}) | {"at": time.time()} | found
            _queue.remove(job)
            _save()


def photos(matches: list[tuple[str, str]], given: dict[str, str] | None = None) -> dict[str, str]:
    """A photo for each (match, sport or league): the same one as long as the match is shown, and as few repeats as possible."""
    given = _given if given is None else given
    with _lock:
        for m in set(given) - {m for m, _ in matches}:
            del given[m]
        for m, of in matches:
            if m not in given and PHOTOS.get(of):
                used = list(given.values())
                first = int(hashlib.sha1(m.encode()).hexdigest(), 16) % len(PHOTOS[of])
                given[m] = min(PHOTOS[of][first:] + PHOTOS[of][:first], key=used.count)
        return {m: f"/api/iptv/photo/{p}" for m, p in given.items()}


def ground(sport: str, team: str, name: str) -> str | None:
    """The photo of a football team's home ground, if one is known now; if not it is looked up after the badges."""
    if sport != "Fotboll" or team in FLAGS:
        return None
    _load()
    k = key(sport, team)
    with _lock:
        e = _known.get(k) or {}
        if time.time() - e.get("pic_at", 0) > KEEP and not any(q[0] == k and len(q) > 3 for q in _queue):
            _queue.append((k, sport, [*ALSO.get(team, []), *_names(sport, team), name, _short(name)], "ground"))
            _begin()
    return f"/api/iptv/photo/team-{k}" if e.get("pic") else None


def _begin() -> None:
    if not _worker:
        _worker.append(threading.Thread(target=_work, daemon=True, name="team-badges"))
        _worker[0].start()


def badge(sport: str, team: str, name: str, league: str = "") -> str | None:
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
    names = [*ALSO.get(team, []), *_names(sport, team), name, _short(name)]
    e = _known.get(k)
    if not (e or {}).get("badge") and (url := sport_teams.logo(league, sport, names)):
        return given_badge(sport, team, name, url)
    with _lock:
        if (not e or time.time() - e["at"] > (KEEP if e.get("badge") else RETRY)) and not any(q[0] == k and len(q) == 3 for q in _queue):
            _queue.insert(next((i for i, q in enumerate(_queue) if i and len(q) > 3), len(_queue)), (k, sport, names))  # (before the grounds; the first is being looked up)
            _begin()
    return f"/api/iptv/team/{k}/badge" if e and e.get("badge") else None


def given_badge(sport: str, team: str, name: str, url: str) -> str:
    """A badge the scoreboard has for the team (its own picture, found already): it needn't be looked up."""
    _load()
    k = key(sport, team)
    with _lock:
        e = _known.get(k)
        if not e or not e.get("badge"):
            _known[k] = {"name": name} | (e or {}) | {"at": time.time(), "badge": sport_teams.small(url)}
    return f"/api/iptv/team/{k}/badge"


def _short(name: str) -> str:
    """"ACF Fiorentina" is found as "fiorentina"."""
    from .iptv_sport import norm
    return norm(name)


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
    small = w == SMALL  # the TV asks for the size it shows: its processor is slow at unpacking and shrinking
    if p.startswith("team-"):
        _load()
        url = (_known.get(p[5:]) or {}).get("pic")
        return _serve(url and url + ("/small" if small else "/medium"))
    if not any(p in v for v in PHOTOS.values()):
        return _serve(None)
    if p.startswith("db-"):
        return _serve(f"{ART}{p[3:]}.jpg/" + ("small" if small else "medium"))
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
