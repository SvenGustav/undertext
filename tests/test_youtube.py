"""YouTube: links, film titles, the search cache and its daily cap, and which videos count as full films."""
import pytest

from app import youtube as Y


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(Y, "FILE", tmp_path / "youtube.json")
    monkeypatch.setattr(Y, "_cache", {"search": {}, "videos": {}, "day": "", "searches": 0})
    monkeypatch.setattr(Y, "_loaded", True)
    monkeypatch.setattr(Y.config, "YOUTUBE_API_KEY", "k")


def test_links_and_titles():
    assert Y.video_id("https://youtu.be/dQw4w9WgXcQ?t=3") == "dQw4w9WgXcQ"
    assert Y.video_id("https://www.youtube.com/watch?app=desktop&v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert Y.video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert Y.video_id("borg mcenroe") == ""
    assert Y.film_title("The Kid (1921) | Full Movie | Charlie Chaplin") == ("The Kid", 1921)
    assert Y.film_title("His Girl Friday | FULL MOVIE | 1940 | Comedy") == ("His Girl Friday", 1940)
    assert Y.film_title("Blade Runner 2049 | Official Trailer")[1] is None
    assert Y.is_video("yt-dQw4w9WgXcQ") and not Y.is_video("yt-short") and not Y.is_video("vod-1")


def _video(vid, secs, licensed, title="The Kid (1921) | Full Movie"):
    return {"id": vid, "snippet": {"title": title, "channelTitle": "Studio", "thumbnails": {"high": {"url": "u"}}},
            "contentDetails": {"duration": f"PT{secs // 3600}H{secs % 3600 // 60}M", "licensedContent": licensed, "caption": "true"},
            "statistics": {"viewCount": "5"}, "status": {"embeddable": True}}


def test_search_is_kept_a_day_and_capped(fresh, monkeypatch):
    asked = []

    def get(path, **p):
        asked.append(path)
        if path == "search":
            return {"items": [{"id": {"videoId": "aaaaaaaaaaa"}}, {"id": {"videoId": "bbbbbbbbbbb"}}]}
        return {"items": [_video("aaaaaaaaaaa", 4000, True), _video("bbbbbbbbbbb", 4000, False)]}
    monkeypatch.setattr(Y, "_get", get)
    monkeypatch.setattr(Y.catalog if hasattr(Y, "catalog") else __import__("app.catalog", fromlist=["x"]), "ids_for",
                        lambda t, s, y: {"kind": "movie", "tmdb": 9, "imdb": "tt1"})
    cards = Y.search("the kid")
    assert [c["id"] for c in cards] == ["yt-aaaaaaaaaaa", "yt-bbbbbbbbbbb"]
    # only the rights holder's upload (licensedContent) counts as a full film, and gets subtitles
    assert cards[0]["badge"] == "Hela filmen" and cards[0]["k"] == "movie:9" and "film" not in cards[1]
    assert cards[0]["duration"] == "1:06:00"
    Y.search("The Kid ")
    assert asked == ["search", "videos"]  # the second time: nothing asked
    Y._cache["searches"], Y._cache["day"] = Y.SEARCHES_PER_DAY, Y._today()
    with pytest.raises(Y.YoutubeError):
        Y.search("another")
    assert asked == ["search", "videos"]


def test_job_info_only_for_a_full_film(fresh, monkeypatch):
    from app import svt
    monkeypatch.setattr(Y, "_get", lambda path, **p: {"items": [_video("ccccccccccc", 1200, True, "A short clip")]})
    with pytest.raises(svt.SvtError):
        Y.job_info("yt-ccccccccccc", {})
