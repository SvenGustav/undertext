from app import genres


def test_keywords_match_whole_words():
    f = {"k": ["police detective", "based on novel or book", "office"]}
    assert genres._kw(f, "detective") and genres._kw(f, "based on novel")
    assert not genres._kw(dict(f), "ice") and not genres._kw({"k": ["education"]}, "cat")


def test_slug():
    assert genres._slug("Svenska kriminalserier från 90-talet") == "svenska-kriminalserier-fran-90-talet"


def _item(i, kind="tv", g=(80,), k=(), c=("SE",), y=1995, r=7.5, v=200):
    f = {"kind": kind, "g": list(g), "k": list(k), "from": set(c), "y": y, "r": r, "v": v, "n": 2, "rt": 50}
    return {"f": f, "card": {"title": f"T{i}", "portrait": f"/p{i}.jpg"}, "score": r}


def test_build_makes_specific_named_categories():
    pool = [_item(i, k=["based on novel or book"]) for i in range(10)]            # Swedish crime series from books, 1990s
    pool += [_item(100 + i, kind="movie", g=(35,), c=("DK",), y=2015) for i in range(3)]  # too few for anything
    cats = genres._build(pool)
    titles = [c["title"] for c in cats]
    assert "Svenska kriminalserier baserade på böcker" in titles
    assert not any("komedier" in t for t in titles)
    one = next(c for c in cats if c["title"] == "Svenska kriminalserier baserade på böcker")
    assert one["count"] == 10 and one["group"] == "Kriminalare och deckare" and one["id"] == "svenska-kriminalserier-baserade-pa-bocker"
    # the same ten titles under other names are left out
    assert len([c for c in cats if c["count"] == 10]) == 1


def test_children_only_in_children_categories():
    pool = [_item(i, g=(80, 10762)) for i in range(10)]  # crime + kids: a children's detective series
    cats = genres._build(pool)
    assert cats and all(c["group"] == "Barn och familj" for c in cats)
