"""The eval page: what was said, what was shown, and where they part ways.

SVT's own Swedish subtitles (the "all speech" track) say what was said, with exact timing. Each
English line (from Whisper, or from a downloaded file) is set beside the Swedish line it overlaps,
next to SVT's line machine-translated, and lines that look wrong are flagged:

    missing   Swedish speech where Whisper had already been and wrote nothing
    invented  an English line where SVT has no speech at all (Whisper over music or noise)
    differs   the English says something else than SVT's line translated
"""
import re

TOLERANCE = 0.6  # seconds two lines may miss each other by and still be the same line

_WORD = re.compile(r"[a-z0-9']+")
_STOP = set("""a an the and or but if of to in on at by for with from as is are was were be been being am
i you he she it we they me him her us them my your his its our their this that these those there here
what who whom which when where why how not no yes so do does did done have has had will would shall should
can could may might must just very too also then than now up down out over into about all any some
oh ok okay yeah well right get got go going gonna let let's i'm you're it's that's don't can't
i'll we're they're there's what's he's she's""".split())


def words(text: str) -> set[str]:
    out = set()
    for w in _WORD.findall(text.lower().replace("’", "'")):
        if w in _STOP or len(w) < 2:
            continue
        out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


def similarity(a: str, b: str) -> float | None:
    """Share of content words two English lines have in common (of the shorter one).
    None when either is too short to judge."""
    wa, wb = words(a), words(b)
    if len(wa) < 3 or len(wb) < 3:
        return None
    return len(wa & wb) / min(len(wa), len(wb))


def is_sound(text: str) -> bool:
    """SVT's notes about sounds ("JUBEL", "TELEFONSIGNAL", "(skratt)"): not speech."""
    t = re.sub(r"[-–—\s.!?,…]", "", text)
    return bool(t) and (t.isupper() or (text.strip().startswith(("(", "[")) and text.strip().endswith((")", "]"))))


def _overlap(a: dict, b: dict) -> float:
    return min(a["e"], b["e"]) - max(a["s"], b["s"])


def _attach(rows: list[dict], cues: list[dict], key: str) -> list[dict]:
    """Put each cue on the Swedish row it overlaps most; cues near no row are returned."""
    loose = []
    for c in cues:
        best, score = None, -TOLERANCE
        for r in rows:  # rows are few hundred: fine
            if r["e"] + TOLERANCE < c["s"] or r["s"] - TOLERANCE > c["e"]:
                continue
            o = _overlap(r, c)
            if o > score:
                best, score = r, o
        if best is None:
            loose.append(c)
        else:
            best[key].append(c["t"])
    return loose


def _covered(covered: list[list[float]], s: float, e: float) -> bool:
    return any(a <= s and e <= b for a, b in covered)


def build(sv: list[dict], mt: list[dict], whisper: list[dict], covered: list[list[float]],
          file: list[dict], duration: float = 0) -> dict:
    """Rows in time order, each {s, e, sv, mt, whisper: [..], file: [..], flags: [..], sim}, and counts."""
    rows = [{"s": c["s"], "e": c["e"], "sv": c["t"], "mt": (mt[i]["t"] if i < len(mt) else ""),
             "whisper": [], "file": [], "flags": [], "sim": None, "sound": is_sound(c["t"]) or c.get("k") == "sound"}
            for i, c in enumerate(sv)]
    # SVT's track has every line spoken only when it is dense enough; otherwise it only has the
    # foreign-language scenes, and lines outside them prove nothing.
    full = bool(sv) and (not duration or len(sv) / max(duration / 60, 1) >= 3)
    loose_w = _attach(rows, whisper, "whisper")
    loose_f = _attach(rows, file, "file")
    for r in rows:
        if r["sound"]:
            continue
        if not r["whisper"] and whisper and _covered(covered, r["s"], r["e"]) and full:
            r["flags"].append("missing")
        if not r["mt"]:
            continue
        # Whisper is judged when it has a line here; a downloaded file only when Whisper has none, and
        # more leniently: people who write subtitles rephrase freely.
        if r["whisper"]:
            r["sim"] = similarity(" ".join(r["whisper"]), r["mt"])
            limit = 0.2
        elif r["file"]:
            r["sim"] = similarity(" ".join(r["file"]), r["mt"])
            limit = 0.1
        if r["sim"] is not None and r["sim"] < limit:
            r["flags"].append("differs")
    for c in loose_w:
        rows.append({"s": c["s"], "e": c["e"], "sv": "", "mt": "", "whisper": [c["t"]], "file": [],
                     "flags": ["invented"] if full else [], "sim": None, "sound": False})
    for c in loose_f:
        rows.append({"s": c["s"], "e": c["e"], "sv": "", "mt": "", "whisper": [], "file": [c["t"]],
                     "flags": [], "sim": None, "sound": False})
    rows.sort(key=lambda r: r["s"])
    sims = [r["sim"] for r in rows if r["sim"] is not None]
    counts = {k: sum(k in r["flags"] for r in rows) for k in ("missing", "invented", "differs")}
    counts.update({"sv": len(sv), "whisper": len(whisper), "file": len(file),
                   "agreement": round(sum(sims) / len(sims), 2) if sims else None, "full_swedish": full})
    return {"rows": rows, "counts": counts}
