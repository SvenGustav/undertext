"""SVT Play's catalogue, trimmed for the front end.

Reads the same sources svtplay.se itself renders from (contento GraphQL with the
site's saved queries, and the URQL_DATA blob in its pages) and returns small,
uniform JSON: rows of tiles, title pages with seasons, categories, search, channels.
Images are returned as [id, changed]; the browser builds svtstatic.se URLs at the
size it needs.
"""
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from . import loose, net

from . import kept, quick
from .svt import UA, SvtError, page_entries

log = logging.getLogger("browse")

GQL = "https://api.svt.se/contento/graphql"
GQL_ALT = "https://contento.svt.se/graphql"
GQL_SEARCH = "https://contento-search.svt.se/graphql"
SITE = "https://www.svtplay.se"
GQL_UA = "svtplaywebb-render-low-prio-client"

PQ = {
    "start": ("StartPage", "7b7987111571da7a838426c3eb5fbd07182991e2ffe7d1301b18131465e5eb79"),
    "details": ("DetailsPageQuery", "e240d515657bbb54f33cf158cea581f6303b8f01f3022ea3f9419fbe3a5614b0"),
    "search": ("AutoCompleteSearch", "8989b62115022fda8a6129d0f512b94f4d2de3bf2110415647c09c4316ce4a91"),
    "programs": ("ProgramsListing", "17252e11da632f5c0d1b924b32be9191f6854723a0f50fb2adb35f72bb670efa"),
}

# What the code below relies on in SVT's answers (see loose.py)
IMG = {"id": loose.ID, "changed": loose.ID, "blurHash": str, "description": str}
IMAGES = {k: IMG for k in ("wide", "cleanWide", "portrait", "cleanPortrait")}
URLS = {"svtplay": str}
ITEM = {"name": str, "svtId": str, "videoSvtId": str, "__typename": str, "urls": URLS, "positionInSeason": str, "number": loose.ID, "duration": int,
        "images": IMAGES, "videos": [{"name": str}], "parent": {"name": str, "__typename": str, "svtId": str, "images": IMAGES}}
TEASER = {"heading": str, "subHeading": str, "images": IMAGES, "badge": {"text": str}, "description": str, "durationFormatted": str, "byline": str, "item": ITEM}
SELECTION = {"id": str, "name": str, "items": [TEASER]}
HERO = {"heading": str, "subheading": str, "byline": str, "urls": URLS, "image": IMG}
DETAILS = {"id": loose.ID, "heading": str, "subHeading": str, "description": str, "images": IMAGES, "item": ITEM, "video": {"svtId": str, "urls": URLS},
           "moreDetails": {"titleDescription": str, "byline": str, "productionYearRange": str, "restrictions": {"onlyAvailableInSwedenFormatted": str}},
           "categories": [{"id": str, "heading": str}], "smartStart": {"label": str, "videoSvtId": str, "item": ITEM},
           "associatedContent": [{"id": loose.ID, "name": str, "selectionType": str, "items": [TEASER]}]}
CATEGORY = {"heading": str, "description": str, "image": IMG, "lazyLoadedTabs": [{"modules": [{}]}]}
CHANNEL = {"id": str, "name": str, "running": {"id": str, "name": str, "subHeading": str, "description": str, "progress": float, "image": IMG,
                                               "item": {"parent": {"svtId": str, "__typename": str}}}}
ANSWER = {"errors": [{"message": str}],
          "data": {"startForSvtPlay": {"modules": {"items": [{}]}}, "detailsPageByPath": DETAILS, "programAtillO": {"selections": [SELECTION]},
                   "searchPage": {"flat": {"hits": [{"teaser": TEASER}]}}}}

_client = net.client(headers=UA, follow_redirects=True, timeout=25)
_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


_renewing: set[str] = set()
STALE = 6 * 3600  # how long past its time an answer may still be given (while a new one is fetched)


def cached(key: str, ttl: float, fn, fresh: bool = False):
    """fn()'s answer, kept for ttl seconds. One that is past its time (but not by much: 20 x ttl, six hours at
    most) is still given at once, and fetched anew behind the answer: nobody waits for SVT (0.2 to 0.9 s) when
    opening a page that was open a moment ago. Only the first asking, or one after a long while, waits."""
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is None and not key.startswith("search:"):  # from before a restart (kept on disk, with when it was fetched)
            disk = kept.get("svt:" + key)
            if disk and disk[1] is not None:
                hit = _cache[key] = (disk[0] + ttl, disk[1])
        if hit and hit[0] > now:
            return hit[1]
        if hit and not fresh and now - hit[0] < min(STALE, 20 * ttl):  # (fresh: asked by what decides something)
            if key not in _renewing:
                _renewing.add(key)
                threading.Thread(target=_renew, args=(key, ttl, fn), daemon=True).start()
            return hit[1]
    try:
        value = fn()
    except Exception as e:
        if hit:  # SVT isn't answering: what it said last, however long ago, rather than an empty page
            log.info("%s: SVT didn't answer (%s), the answer from %.0f min ago is given", key, e, (now - hit[0] + ttl) / 60)
            return hit[1]
        raise
    _keep(key, ttl, value)
    return value


def _keep(key: str, ttl: float, value) -> None:
    if not key.startswith("search:"):
        kept.put("svt:" + key, value)
    with _cache_lock:
        _cache[key] = (time.time() + ttl, value)
        if len(_cache) > 500:  # drop the oldest
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                del _cache[k]


def _renew(key: str, ttl: float, fn) -> None:
    try:
        _keep(key, ttl, fn())
    except Exception as e:  # the old answer stays until SVT answers again
        log.info("%s: not renewed (%s)", key, e)
    finally:
        with _cache_lock:
            _renewing.discard(key)


# ---------------------------------------------------------------- fetching

def persisted(name: str, variables: dict, host: str = GQL) -> dict:
    op, sha = PQ[name]
    params = {"operationName": op, "variables": json.dumps(variables),
              "extensions": json.dumps({"persistedQuery": {"version": 1, "sha256Hash": sha}}), "ua": GQL_UA}
    try:
        r = _client.get(host, params=params)
        if r.status_code >= 500 and host == GQL:
            r = _client.get(GQL_ALT, params=params)
    except httpx.HTTPError as e:
        raise SvtError(f"SVT Play didn't answer ({e.__class__.__name__}).")
    try:
        d = loose.read(r.content, ANSWER)
    except ValueError:
        raise SvtError(f"SVT Play's answer ({r.status_code}) couldn't be read.")
    if not d.get("data"):
        raise SvtError("SVT Play: " + str((d.get("errors") or [{}])[0].get("message") or "no data")[:120])
    return d["data"]


def page_data(path: str) -> list[dict]:
    """The data blob svtplay.se embeds in a page (what the site renders from)."""
    try:
        r = _client.get(SITE + path)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise SvtError(f"SVT Play didn't answer ({e.__class__.__name__}).")
    if r.status_code == 404:
        raise SvtError("Not found on SVT Play.")
    m = re.search(r"URQL_DATA\s*=\s*({.+?});\s*</script>", r.text, re.S) or re.search(r"URQL_DATA\s*=\s*({.+});", r.text)
    if not m:
        raise SvtError("Could not read the SVT Play page.")
    try:
        return page_entries(m.group(1))
    except ValueError:
        raise SvtError("Could not read the SVT Play page.")


# ---------------------------------------------------------------- normalising

_TAG = re.compile(r"</?em>")


def _img(i: dict | None):
    return [str(i["id"]), str(i["changed"])] if i and i.get("id") and i.get("changed") else None


def _ep_numbers(item: dict) -> tuple[int | None, int | None]:
    pos = item.get("positionInSeason") or ""
    s = re.search(r"Säsong (\d+)", pos)
    e = re.search(r"Avsnitt (\d+)", pos)
    ep = int(e.group(1)) if e else (int(item["number"]) if str(item.get("number") or "").isdecimal() else None)
    return (int(s.group(1)) if s else (1 if ep else None)), ep


def tile(t: dict) -> dict | None:
    """A Teaser (row item, search hit, episode) -> what a card needs."""
    item = t.get("item") or {}
    imgs = t.get("images") or item.get("images") or {}
    wide = imgs.get("wide") or imgs.get("cleanWide")
    path = (item.get("urls") or {}).get("svtplay")
    title = _TAG.sub("", t.get("heading") or item.get("name") or "")
    if not (path or item.get("videoSvtId")) or not title:
        return None
    badge = t.get("badge") or {}
    out = {
        "title": title,
        "sub": t.get("subHeading") or "",
        "path": path,
        "id": item.get("svtId"),
        "video": item.get("videoSvtId"),
        "type": item.get("__typename"),
        "img": _img(wide),
        "portrait": _img(imgs.get("portrait") or imgs.get("cleanPortrait")),
        "blur": (wide or {}).get("blurHash"),
    }
    if t.get("liveNow"):
        out["live"] = True
    if badge.get("text"):
        out["badge"] = badge["text"]
    if t.get("durationFormatted"):
        out["duration"] = t["durationFormatted"]
    if t.get("description"):
        out["description"] = t["description"]
    if t.get("byline"):
        out["byline"] = t["byline"]
    return out


def _selection(module: dict) -> tuple[str, dict] | None:
    """(kind, selection) for a page module, whatever wrapper it comes in."""
    for kind, v in module.items():
        if not isinstance(v, dict) or kind in ("analytics",):
            continue
        if isinstance(v.get("items"), list):
            return kind, v
        if isinstance(v.get("selection"), dict):
            return kind, v["selection"]
        rec = v.get("recommended")
        if isinstance(rec, dict) and isinstance(rec.get("selection"), dict):
            sel = dict(rec["selection"])
            sel["name"] = v.get("heading") or sel.get("name")
            return kind, sel
    return None


def _row(module: dict) -> dict | None:
    found = _selection(module)
    if not found:
        return None
    kind, sel = found[0], loose.fit(found[1], SELECTION)
    items = [x for x in (tile(t) for t in sel.get("items") or []) if x]
    if not items:
        return None
    style = {"portraitSelection": "portrait", "showcaseSelection": "showcase", "gridSelection": "grid"}.get(kind, "wide")
    if style == "portrait" and not all(i["portrait"] for i in items):
        style = "wide"
    return {"id": str(sel.get("id") or module.get("id") or ""), "title": sel.get("name") or "", "style": style, "items": items}


# ---------------------------------------------------------------- pages

def home() -> dict:
    def load():
        data = persisted("start", {"includeFullOppetArkiv": True, "userIsAbroad": False,
                                   "includeMissingConsentForContinueWatchingBanner": False,
                                   "includeSlurpBanner": False, "kidsProfile": False})
        hero, rows = [], []
        for m in ((data.get("startForSvtPlay") or {}).get("modules") or {}).get("items") or []:
            h = loose.fit(m.get("hero") or m.get("superhero"), HERO)
            if h and h.get("heading"):
                hero.append({"title": h["heading"], "sub": h.get("subheading") or h.get("byline") or "",
                             "byline": h.get("byline") or "", "path": (h.get("urls") or {}).get("svtplay"),
                             "img": _img(h.get("image")), "description": (h.get("image") or {}).get("description") or ""})
                continue
            row = _row(m)
            if not row:
                continue
            if row["style"] == "showcase":
                hero += row["items"]
                continue
            rows.append(row)
        if not rows:  # (not kept: what it said before is better than an empty page)
            raise SvtError("SVT Play's start page had nothing on it.")
        return {"hero": [h for h in hero if h.get("img")][:8], "rows": rows}

    return cached("home", 300, load)


def title(path: str, fresh: bool = False) -> dict:
    if not path.startswith("/"):
        path = "/" + path

    def load():
        d = persisted("details", {"includeFullOppetArkiv": True, "path": path}).get("detailsPageByPath")
        if not d:
            raise SvtError("Not found on SVT Play.")
        item = d.get("item") or {}
        parent = item.get("parent") or {}
        more = d.get("moreDetails") or {}
        smart = d.get("smartStart") or {}
        smart_item = smart.get("item") or {}
        groups = []
        for g in d.get("associatedContent") or []:
            eps = []
            for t in g.get("items") or []:
                x = tile(t)
                if not x:
                    continue
                it = t.get("item") or {}
                x["sn"], x["en"] = _ep_numbers(it)
                if it.get("duration"):
                    x["seconds"] = int(it["duration"])
                x["show"] = parent.get("name") or d.get("heading")
                eps.append(x)
            if eps:
                groups.append({"id": g.get("id"), "name": g.get("name") or "", "type": g.get("selectionType") or "", "items": eps})
        sn, en = _ep_numbers(smart_item) if smart_item else (None, None)
        if en is None and smart.get("videoSvtId"):  # the episode list knows its season/number
            same = next((x for g in groups for x in g["items"] if x.get("video") == smart["videoSvtId"]), None)
            if same:
                sn, en = same.get("sn"), same.get("en")
        return {
            "path": path,
            "id": d.get("id"),
            "title": d.get("heading") or item.get("name") or "",
            "show": parent.get("name") or d.get("heading") or "",
            "sub": d.get("subHeading") or "",
            "description": d.get("description") or more.get("titleDescription") or "",
            "byline": more.get("byline") or "",
            "year": more.get("productionYearRange") or "",
            "availability": (more.get("restrictions") or {}).get("onlyAvailableInSwedenFormatted") or "",
            "categories": [{"id": c.get("id"), "title": c.get("heading")} for c in d.get("categories") or [] if c.get("id")][:4],
            "img": _img((d.get("images") or {}).get("wide") or (parent.get("images") or {}).get("wide")),
            "play": {
                "label": smart.get("label") or "Spela",
                "video": smart.get("videoSvtId") or (d.get("video") or {}).get("svtId"),
                "path": (smart_item.get("urls") or {}).get("svtplay") or ((d.get("video") or {}).get("urls") or {}).get("svtplay"),
                "title": next((v.get("name") for v in smart_item.get("videos") or [] if v.get("name")), "") or d.get("heading"),
                "sn": sn, "en": en,
                "seconds": int(smart_item["duration"]) if smart_item.get("duration") else None,
            } if (smart.get("videoSvtId") or d.get("video")) and not d.get("isUpcomingVOD") else None,
            "upcoming": bool(d.get("isUpcomingVOD")),  # (on SVT Play's pages, but not to be seen before the date in "sub")
            "groups": groups,
        }

    return cached("title:" + path, 900, load, fresh)


def categories() -> list[dict]:
    def load():
        for entry in page_data("/"):
            mc = entry.get("mainCategories")
            cats = loose.fit(mc.get("categories") if isinstance(mc, dict) else mc, [{"id": str, "heading": str}])
            if cats:
                return [{"id": c["id"], "title": c.get("heading") or c["id"]} for c in cats if c.get("id")]
        raise SvtError("No categories found.")

    return cached("categories", 6 * 3600, load)


def category(cat_id: str) -> dict:
    if not re.fullmatch(r"[a-z0-9-]+", cat_id):
        raise SvtError("Unknown category.")

    def load():
        page = next((loose.fit(e["categoryPage"], CATEGORY) for e in page_data("/kategori/" + cat_id) if e.get("categoryPage")), None)
        if not page:
            raise SvtError("Unknown category.")
        rows = []
        for tab in page.get("lazyLoadedTabs") or []:
            for m in tab.get("modules") or []:
                row = _row(m)
                if row and not row["id"].startswith("clips"):
                    rows.append(row)
        return {"id": cat_id, "title": page.get("heading") or cat_id, "description": page.get("description") or "",
                "img": _img(page.get("image")), "rows": rows}

    return cached("category:" + cat_id, 1800, load)


def category_pics() -> dict[str, list]:
    """A picture for each category: the first programme on its page that no earlier category shows."""
    def load():
        def page(c):
            try:
                return [t["img"] for r in category(c["id"])["rows"][:3] for t in r["items"] if t.get("img")]
            except Exception as e:  # one page that fails leaves that category without a picture
                log.info("category %s: no picture: %s", c["id"], e)
                return []
        cats = categories()
        with ThreadPoolExecutor(6) as pool:
            found = list(pool.map(page, cats))
        out, used = {}, set()
        for c, pics in zip(cats, found):
            pick = next((x for x in pics if x[0] not in used), pics[0] if pics else None)
            if pick:
                used.add(pick[0])
                out[c["id"]] = pick
        return out

    return cached("category-pics", 24 * 3600, load)


def search(q: str) -> list[dict]:
    q = q.strip()[:80]
    if not q:
        return []

    def load():
        d = persisted("search", {"querystring": q, "searchClickHistory": []}, host=GQL_SEARCH)
        hits = ((d.get("searchPage") or {}).get("flat") or {}).get("hits") or []
        out, seen = [], set()
        for h in hits:
            x = tile(h.get("teaser") or {})
            if x and x["path"] not in seen:
                seen.add(x["path"])
                out.append(x)
        return out

    return cached("search:" + q.lower(), 300, load)


def programs() -> list[dict]:
    """Every programme on SVT Play, A–Ö (names only, as on the site's own A–Ö page)."""
    def load():
        out = []
        for sel in (persisted("programs", {}).get("programAtillO") or {}).get("selections") or []:
            items = []
            for t in sel.get("items") or []:
                item = t.get("item") or {}
                path = (item.get("urls") or {}).get("svtplay")
                if path and t.get("heading"):
                    items.append({"title": t["heading"], "path": path, "type": item.get("__typename")})
            if items:
                out.append({"letter": sel.get("name") or sel.get("id") or "", "items": items})
        if not out:
            raise SvtError("SVT Play's list of programmes was empty.")
        return out

    return cached("programs", 3600, load)


def channels(fresh: bool = False) -> list[dict]:
    def load():
        out = []
        for entry in page_data("/kanaler"):
            chs = (entry.get("channels") or {}).get("channels") if isinstance(entry.get("channels"), dict) else None
            for c in loose.fit(chs, [CHANNEL]) or []:
                if not c.get("id"):
                    continue
                run = c.get("running") or {}
                out.append({
                    "id": c["id"], "name": c.get("name") or c["id"],
                    "now": run.get("name") or "", "sub": run.get("subHeading") or "",
                    "description": run.get("description") or "", "progress": run.get("progress"),
                    "img": _img(run.get("image")),
                    # for real subtitles on live TV: the programme on SVT Play, and when progress was read
                    "programme_id": run.get("id") or "", "at": time.time(),
                    "svt_id": ((run.get("item") or {}).get("parent") or {}).get("svtId") or "",
                    "svt_type": ((run.get("item") or {}).get("parent") or {}).get("__typename") or "",
                })
            if out:
                return out
        raise SvtError("SVT Play's page showed no channels.")

    return cached("channels", 60, load, fresh)

# ---------------------------------------------------------------- never cold
# What the app's tabs open with (the start page, the categories and their pictures, A–Ö, what is on now) is
# fetched again every ten minutes or so, used or not: about 300 small requests a day, and nobody ever waits for
# SVT when opening a tab, not first thing in the morning either.

def keep_warm() -> None:
    def loop():
        time.sleep(20)
        while True:
            for name, fn in (("home", home), ("channels", channels), ("categories", categories), ("category-pics", category_pics), ("programs", programs)):
                try:
                    fn()  # (within its time: nothing is asked; past it: what there is stays while it is fetched again)
                except Exception as e:
                    log.info("%s: not kept warm (%s)", name, e)
            time.sleep(600)
    threading.Thread(target=loop, daemon=True, name="svt-warm").start()


# ---------------------------------------------------------------- searching what is known already
# SVT's own search takes 0.3 s for every new word. Every programme's name is here already (A–Ö): those are
# searched first, in a blink, and SVT's answer (which also finds single episodes) is added when it comes.

_names: dict = {"for": None, "pair": ([], None)}


def search_names(q: str, most: int = 40) -> list[dict]:
    """Programmes whose name holds every word of q (without regard to å ä ö é): those that begin with it first."""
    words = quick.fold(q.strip()[:80]).split()
    if not words:
        return []
    groups = programs()
    if _names["for"] is not groups:
        rows = [x for g in groups for x in g["items"]]
        _names.update({"for": groups, "pair": (rows, quick.Index([quick.fold(x["title"]) for x in rows]))})
    (rows, index), whole = _names["pair"], " ".join(words)  # (read together: another asking may renew both)
    hits = [rows[i] for i in index.find(words, 2000)]

    def rank(x):
        name = quick.fold(x["title"])
        return (0 if name.startswith(whole) else 1 if (" " + whole) in (" " + name) else 2 if all((" " + w) in (" " + name) for w in words) else 3, len(name))
    hits.sort(key=rank)
    m = re.compile(r"/video/([^/]+)/")
    return [{"title": x["title"], "sub": "", "path": x["path"], "id": (m.match(x["path"]) or [None, None])[1], "video": None,
             "type": x.get("type"), "img": None, "portrait": None, "blur": None} for x in hits[:most]]
