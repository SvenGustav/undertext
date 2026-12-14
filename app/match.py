"""Does a subtitle search hit belong to the programme? Subtitle sites search loosely ("Doktor Glas"
also finds "Doctor Zhivago"), and every wrong download costs one of the day's few, so hits are
kept only when their title, or the title at the start of their release name, is close to SVT's."""
import re
import unicodedata
from difflib import SequenceMatcher

GOOD = 0.8

# Where the title ends in a release name: year, SxxEyy, 1x02, resolution, source, language tags.
_RELEASE_END = re.compile(
    r"[ ._\-\[(](?:19\d\d|20\d\d|s\d{1,2}(?:e\d{1,3})?|e\d{1,3}|\d{1,2}x\d{2}|\d{3,4}p|web|webrip|web-dl|hdtv|bluray|"
    r"brrip|bdrip|dvdrip|xvid|x264|x265|h\.?264|h\.?265|swedish|swesub|nordic|multi|complete|season)(?![a-z])",
    re.I)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"^(the|a|an) ", "", s)


def release_title(release: str) -> str:
    m = _RELEASE_END.search(release or "")
    return (release[:m.start()] if m else release or "").replace(".", " ").replace("_", " ")


def score(query: str, title: str = "", release: str = "") -> float:
    """1.0 for the same title; about 0.9 for Doktor/Doctor; low for a different programme."""
    q = norm(query)
    if not q:
        return 0.0
    # "Charles Dickens: Lilla Dorrit" -> also try "Lilla Dorrit"
    queries = {q} | {norm(part) for part in re.split(r"[:–-]", query) if len(norm(part)) >= 4}
    best = 0.0
    for name in (title, release_title(release)):
        n = norm(name)
        if not n:
            continue
        for qq in queries:
            best = max(best, SequenceMatcher(None, qq, n).ratio())
            if len(qq) >= 4 and (n.startswith(qq + " ") or n.endswith(" " + qq)):
                best = max(best, 0.9)  # "Bron Broen", "Wallander Mastermind"
    return round(best, 3)
