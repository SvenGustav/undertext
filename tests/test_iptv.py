import gzip
import io
import json
import threading
import time

import pytest

from app import iptv


M3U = """#EXTM3U url-tvg="https://epg.example/guide.xml.gz,https://epg.example/b.xml" x-tvg-url="https://other.example/x.xml"
#EXTINF:-1 tvg-id="SVT1.se" tvg-name="SVT1 HD" tvg-logo="https://logo/svt1.png" tvg-language="Swedish" group-title="Sverige",SVT1 HD
#EXTVLCOPT:http-user-agent=MyPlayer/1.0
#EXTVLCOPT:http-referrer=https://ref.example/
http://stream.example/svt1.m3u8
#EXTINF:-1,Kanal, med komma
#EXTGRP:Nyheter
http://stream.example/nyheter.ts|User-Agent=Kodi&Referer=https://k.example/
#EXTINF:-1 tvg-id="x",Skyddad
#KODIPROP:inputstream.adaptive.license_key=https://lic.example
https://stream.example/drm.mpd
#EXTINF:-1 group-title="Övrigt",Bara text
not-a-url
"""


def test_m3u_reads_what_iptvnator_reads():
    guides, cs = iptv.parse_m3u(M3U)
    assert guides == ["https://epg.example/guide.xml.gz", "https://epg.example/b.xml", "https://other.example/x.xml"]
    assert [c["name"] for c in cs] == ["SVT1 HD", "Kanal, med komma", "Skyddad"]
    svt1, news, drm = cs
    assert svt1["tvg_id"] == "SVT1.se" and svt1["logo"] == "https://logo/svt1.png" and svt1["group"] == "Sverige"
    assert svt1["lang"] == "sv"
    assert svt1["headers"] == {"User-Agent": "MyPlayer/1.0", "Referer": "https://ref.example/"}
    assert news["url"] == "http://stream.example/nyheter.ts" and news["group"] == "Nyheter"
    assert news["headers"] == {"User-Agent": "Kodi", "Referer": "https://k.example/"}
    assert drm.get("drm") is True


def _xmltv(body: str) -> io.BytesIO:
    return io.BytesIO(gzip.decompress(gzip.compress(f'<?xml version="1.0"?><tv>{body}</tv>'.encode())))


def test_guide_matches_by_id_then_by_name():
    now = 1_800_000_000
    wanted = [{"id": "iptv-a", "tvg_id": "SVT1.se", "tvg_name": "", "name": "SVT1"},
              {"id": "iptv-b", "tvg_id": "", "tvg_name": "", "name": "Kanal 5 HD"}]
    t = lambda s: iptv.datetime.fromtimestamp(s, iptv.timezone.utc).strftime("%Y%m%d%H%M%S +0000")
    body = ('<channel id="svt1.se"><display-name>SVT 1</display-name></channel>'
            '<channel id="k5"><display-name>Kanal 5</display-name></channel>'
            f'<programme start="{t(now - 600)}" stop="{t(now + 600)}" channel="SVT1.se"><title>Rapport</title><desc>Nyheter</desc></programme>'
            f'<programme start="{t(now + 600)}" stop="{t(now + 1800)}" channel="SVT1.se"><title>Sporten</title></programme>'
            f'<programme start="{t(now - 9 * 3600)}" stop="{t(now - 8 * 3600)}" channel="SVT1.se"><title>Gammalt</title></programme>'
            f'<programme start="{t(now)}" stop="{t(now + 3600)}" channel="k5"><title>Wipeout</title></programme>')
    g = iptv.parse_xmltv(_xmltv(body), wanted, now)
    assert [p[2] for p in g["iptv-a"]] == ["Rapport", "Sporten"]  # the old one is outside the window
    assert g["iptv-a"][0][3] == "Nyheter"
    assert [p[2] for p in g["iptv-b"]] == ["Wipeout"]  # "Kanal 5 HD" ~ "Kanal 5"
    iptv.guide.clear()
    iptv.guide.update(g)
    cur, nxt = iptv.now_next("iptv-a", now)
    assert cur[2] == "Rapport" and nxt[2] == "Sporten"


def test_broken_guide_keeps_what_was_read():
    now = 1_800_000_000
    t = lambda s: iptv.datetime.fromtimestamp(s, iptv.timezone.utc).strftime("%Y%m%d%H%M%S +0000")
    body = (f'<programme start="{t(now)}" stop="{t(now + 60)}" channel="a"><title>Ett</title></programme>'
            '<programme start="x" channel="a"><title>Tom & Jerry</title></programme>')
    g = iptv.parse_xmltv(_xmltv(body), [{"id": "iptv-a", "tvg_id": "a", "tvg_name": "", "name": "A"}], now)
    assert [p[2] for p in g["iptv-a"]] == ["Ett"]


MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",NAME="English",URI="subs/en.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=900000
low/index.m3u8?token=abc
#EXT-X-STREAM-INF:BANDWIDTH=3000000
https://cdn.example/high/index.m3u8
"""


def test_master_playlist_points_back_here():
    out = iptv.rewrite("iptv-0123456789", MASTER, "https://origin.example/live/master.m3u8", {})
    lines = [l for l in out.splitlines() if l.startswith("/iptv/") or 'URI="/iptv/' in l]
    assert len(lines) == 3 and "origin.example" not in out and "cdn.example" not in out
    tok = out.splitlines()[3].split("/m/")[1].split(".")[0]
    assert iptv._target(tok)[0] == "https://origin.example/live/low/index.m3u8?token=abc"


def _media(seq: int, n: int = 4, dur: float = 6.0) -> str:
    body = "".join(f"#EXTINF:{dur},\nseg{seq + k}.ts\n" for k in range(n))
    return f"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:{seq}\n{body}"


def _times(text: str) -> list[float]:
    return [iptv.datetime.fromisoformat(l.split(":", 1)[1].replace("Z", "+00:00")).timestamp()
            for l in text.splitlines() if l.startswith("#EXT-X-PROGRAM-DATE-TIME")]


def test_media_playlist_gets_a_steady_wall_clock():
    cid = "iptv-aaaaaaaaaa"
    iptv._clock.pop(cid, None)
    first = _times(iptv.rewrite(cid, _media(100), "https://o.example/a/x.m3u8", {}, now=1000.0))
    assert first == [976.0, 982.0, 988.0, 994.0]  # the newest segment ends now
    # Re-read later, two segments on, by another reader (another quality, the transcriber...):
    # the same segment keeps the same time, so player and Whisper agree.
    later = _times(iptv.rewrite(cid, _media(102), "https://o.example/b/x.m3u8", {}, now=1015.5))
    assert later == [988.0, 994.0, 1000.0, 1006.0]


def test_existing_clock_and_subtitle_playlists_are_left_alone():
    cid = "iptv-bbbbbbbbbb"
    with_pdt = _media(5).replace("#EXTINF:6.0,\nseg5.ts", "#EXT-X-PROGRAM-DATE-TIME:2026-12-13T15:00:00Z\n#EXTINF:6.0,\nseg5.ts")
    out = iptv.rewrite(cid, with_pdt, "https://o.example/x.m3u8", {})
    assert out.count("PROGRAM-DATE-TIME") == 1
    vtt = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:6,\nsub1.vtt\n"
    assert "PROGRAM-DATE-TIME" not in iptv.rewrite(cid, vtt, "https://o.example/s.m3u8", {})


def test_passwords_stay_out_of_what_the_app_shows():
    src = {"id": "x", "kind": "xtream", "server": "tv.example:8080", "username": "me", "password": "hemligt"}
    msg = iptv._scrub("GET http://tv.example:8080/live/me/hemligt/1.m3u8 failed; xmltv.php?username=me&password=hemligt", src)
    assert "hemligt" not in msg
    pub = iptv._public(src | {"count": 3})
    assert "hemligt" not in str(pub) and pub["where"] == "tv.example (me)"


def test_live_channel_names():
    from app import live_channel
    assert live_channel.CHANNEL_RE.match("ch-svt1") and live_channel.CHANNEL_RE.match("iptv-0123456789")
    assert not live_channel.CHANNEL_RE.match("iptv-../etc")


def test_segment_names_stay_when_addresses_change():
    # Some providers give each segment a new address on every read of the playlist.
    def media(tok):
        return "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:7\n#EXTINF:6,\nhttps://edge.example/" + tok + "/a.ts\n#EXTINF:6,\nhttps://edge.example/" + tok + "/b.ts\n"
    cid = "iptv-seqnames01"
    names = lambda text: [l for l in text.splitlines() if l.startswith("/iptv/")]
    first = names(iptv.rewrite(cid, media("t1"), "https://o.example/x.m3u8", {}, now=1000.0))
    later = names(iptv.rewrite(cid, media("t2"), "https://o.example/x.m3u8", {}, now=1006.0))
    assert first == later
    assert iptv._target(later[0].split("/")[-1][:-3])[0] == "https://edge.example/t2/a.ts"  # the newest address


# ---------------------------------------------------------------- two lists

@pytest.fixture
def two_lists(monkeypatch):
    def ch(i, src, name, group, **kw):
        return {"id": f"iptv-{i:010d}", "source": src, "name": name, "group": group, "num": i, "url": f"http://{src}.example/{i}", "headers": {}} | kw
    cs = [ch(1, "aaaa", "SE: SVT1 FHD", "Sweden - Nationella"), ch(2, "aaaa", "SE: SVT1 HD", "Sweden - Nationella"),
          ch(3, "aaaa", "SE: TV4 Fakta HD", "Sweden - Dokumentärer"), ch(4, "aaaa", "SE: Eurosport 1 HD", "Sweden - Sport"),
          ch(5, "aaaa", "NO: Eurosport 1 HD", "Norway - Sport"), ch(6, "aaaa", "SE: Kanal 5", "Sweden - Nationella"),
          ch(11, "bbbb", "SVT 1 HD", "Sverige"), ch(12, "bbbb", "SVT 1", "Sverige"), ch(13, "bbbb", "TV 4 Fakta", "SE | Dokumentär"),
          ch(14, "bbbb", "Eurosport 1", "Sport"), ch(15, "bbbb", "Kanal 5 HD", "Sport"), ch(16, "bbbb", "|NO| Eurosport 1 FHD", "Norge"),
          ch(17, "bbbb", "Bara här", "Sverige")]
    monkeypatch.setattr(iptv, "sources", [{"id": "aaaa", "name": "Första", "kind": "file"}, {"id": "bbbb", "name": "Andra", "kind": "file"}])
    monkeypatch.setattr(iptv, "channels", {c["id"]: c for c in cs})
    monkeypatch.setattr(iptv, "guide", {})
    monkeypatch.setattr(iptv, "prefs", {"groups": ["Sweden - Nationella", "Sweden - Dokumentärer", "Sweden - Sport", "Norway - Sport"]})
    monkeypatch.setattr(iptv, "_health", {})
    iptv._changed()
    yield lambda i: f"iptv-{i:010d}"
    iptv._changed()


def test_where_a_channel_is_from():
    land = lambda name, group: iptv._land({"name": name, "group": group})
    assert land("SE: SVT1", "x") == "se" and land("|NO| TV 2", "") == "no" and land("[DK] DR1", "Sport") == "dk"
    assert land("SVT1", "Sweden - Sport") == "se" and land("SVT1", "Sverige") == "se" and land("SVT1", "SE | Sport") == "se"
    assert land("Sky Sports", "United Kingdom - Sport") == "uk" and land("SVT1", "Sweden Sport") == "se"
    assert land("Event 01", "Sport") == "" and land("HD: Film", "No signal") == "" and land("Is it true", "") == ""
    assert iptv._tight("tv 4 fakta", "se") == iptv._tight("tv4 fakta", "se") == "tv4fakta"
    assert iptv._tight("eurosport 1 se", "se") == "eurosport1" and iptv._tight("24", "") == ""
    assert iptv._tight("e4", "se") == "e4" and iptv._tight("e4", "") == ""  # two letters tell a channel only within a country
    # the group's country before the name's two letters: "SW" is Sweden on one list and Switzerland on another
    assert land("SW: SRF 1", "Switzerland") == "ch" and land("SW| SVT 1 HD", "Sweden") == "se" and land("SW| SVT 1 HD", "x") == "se"
    assert land("UK| ARY Digital", "United Kingdom - India Channels") == "uk" and land("DK| TV2", "Europe - Scandinave PPV") == "dk"


def test_a_list_with_its_own_group_names_gets_ours():
    t = iptv.tidy_group
    assert t("EU | SWEDEN CINEMA") == "Sweden - Cinema" and t("EU | SWEDEN") == "Sweden" and t("EU | SWEDEN TV4 PLAY") == "Sweden - TV4 Play"
    assert t("EU | UK SKY SPORTS PLUS") == "United Kingdom - Sky Sports Plus" and t("EU | UK SPORT 50 FPS") == "United Kingdom - Sport 50 FPS"
    assert t("EU | SWEDEN DAZN") == "Sweden - DAZN" and t("AM | USA FOX SPORT") == "USA - Fox Sport" and t("SE | Sport") == "Sweden - Sport"
    assert t("AR | BEIN SPORTS") == "Arabic - Bein Sports" and t("VIP | UEFA PPV") == "VIP - UEFA PPV" and t("AF | AFRICA SPORT") == "Africa - Sport"
    assert t("EU | NETHERLANDS ESPN", {"nl": "Netherland"}) == "Netherland - ESPN"    # the name another list has for the country
    assert t("Sweden - Sport") == "Sweden - Sport" and t("Sport") == "Sport" and t("") == "" and t("A | B - C") == "A | B - C"
    assert iptv.country_of(t("EU | NORWAY SPORT")) == "Norway"


def test_rows_that_are_no_channel_are_left_out(monkeypatch):
    monkeypatch.setattr(iptv, "channels", {})
    kept = iptv._tidy([{"name": "✦●✦ |SW| SPORTS ✦●✦", "group": "EU | SWEDEN SPORT"}, {"name": "===== Sweden ======", "group": "x"},
                       {"name": "SW| TV3 SPORT HD", "group": "EU | SWEDEN SPORT"}, {"name": "SE: SVT1", "group": "Sweden - Nationella"}], "bbbb")
    assert [(c["name"], c["group"]) for c in kept] == [("SW| TV3 SPORT HD", "Sweden - Sport"), ("SE: SVT1", "Sweden - Nationella")]


def test_each_list_spells_a_channel_its_own_way():
    same = lambda land, *names: len({iptv._tight(iptv.copy_tags(n)[0], land) for n in names}) == 1
    assert same("se", "SE: V Sport Premium FHD", "SE: Viaplay Sport Premium", "SW| VIASAT SPORT PREMIUM HD")
    assert same("se", "V Fotboll", "Viaplay Football", "Viasat Fotboll") and same("se", "V Vinter", "Viasat Sport Vinter")
    assert same("se", "V Sport 1", "Viasat Sport") and not same("se", "V Sport 1", "V Sport Extra")
    assert same("se", "SVT Barnkanalen", "SVT Barn") and same("se", "Sjuan 7", "SJUAN") and same("se", "TV4 Sport Live 2", "TV4 LIVE 2")
    assert same("se", "SVT 2 Skåne", "SVT 2 SKANE") and same("se", "Kanal 10 SV", "KANAL 10") and same("se", "Axess TV", "Axess")
    assert same("uk", "Sky Sport Main Event", "SKY SPORTS MAIN EVENT") and same("uk", "TNT Sports 1", "TNT SPORT 1 FHD")
    assert same("uk", "Nick Jr", "NICK JUNIOR") and same("se", "National Geographic", "NAT GEO") and same("uk", "Kerrang TV", "KERRANG!")
    assert not same("uk", "Sky Sports Golf", "Sky Sports Cricket") and not same("uk", "ITV 2", "ITV 3")
    assert iptv.clean_name("24/7-AR| Game of Thrones") == "Game of Thrones" and iptv.clean_name("Hockeylördag: Brynäs - Rögle") == "Hockeylördag: Brynäs - Rögle"
    assert iptv._copy_label(["HD", "[BK]"]) == "HD · reserv" and iptv._copy_label(["[EVENT ONLY]"]) == "evenemang"
    rank = lambda name: iptv._rank({"num": 1}, iptv.copy_tags(name)[1])
    assert rank("SW| SVT 1 HD") < rank("SW| SVT 1 HD [BK]") < rank("SW| SVT 1 HEVC")     # the spare after, what an old TV can't show last


def test_the_guide_id_settles_what_the_names_leave_open(two_lists, monkeypatch):
    i = two_lists
    def ch(n, src, name, group, tvg):
        return {"id": i(n), "source": src, "name": name, "group": group, "num": n, "url": "http://x.example/%d" % n, "headers": {}, "tvg_id": tvg}
    more = [ch(21, "aaaa", "UK: History", "United Kingdom - Documentaries", "history.uk"), ch(31, "bbbb", "UK| SKY HISTORY HD", "United Kingdom - Documentary", "History.uk"),
            ch(22, "aaaa", "UK: Now 90s", "United Kingdom - Music", "now90s.uk"), ch(32, "bbbb", "UK| NOW ROCK", "United Kingdom - Music", "now90s.uk"),
            ch(23, "aaaa", "UK: TV4 Live 1", "United Kingdom - Sport", "live.uk"), ch(33, "bbbb", "UK| TV4 SPORT LIVE 2", "United Kingdom - Sport", "live.uk"),
            # one channel in two groups of the second list: both are copies of the first list's
            ch(24, "aaaa", "UK: Sky Sport Golf", "United Kingdom - Sport", ""), ch(34, "bbbb", "UK| SKY SPORTS GOLF FHD", "United Kingdom - Sky Sports", ""),
            ch(35, "bbbb", "UK| SKY SPORTS GOLF 50 FPS", "United Kingdom - Sport 50 FPS", ""),
            # two spellings in one group of one list: one channel
            ch(25, "aaaa", "SE: V Sport Premium FHD", "Sweden - Sport", ""), ch(26, "aaaa", "SE: Viaplay Sport Premium", "Sweden - Sport", "")]
    monkeypatch.setattr(iptv, "channels", iptv.channels | {c["id"]: c for c in more})
    iptv._changed()
    of, members = iptv.families()
    ids = lambda first: [cid for cid, _ in members[i(first)]]
    assert ids(21) == [i(21), i(31)]                               # "History" and "Sky History", one guide id
    assert of[i(32)] == i(32) and of[i(33)] == i(33)               # the id alone isn't trusted: other names, other numbers
    assert ids(24) == [i(24), i(34), i(35)]
    assert ids(25) == [i(25), i(26)]


def test_a_channel_on_two_lists_is_one_channel(two_lists):
    i = two_lists
    of, members = iptv.families()
    ids = lambda first: [cid for cid, _ in members[i(first)]]
    assert ids(1) == [i(1), i(11), i(2), i(12)]            # the lists take turns: the first list's best, the second's best, …
    assert [label for _, label in members[i(1)]] == ["FHD · Första", "HD · Andra", "HD · Första", "Andra"]
    assert ids(3) == [i(3), i(13)]                         # "TV4 Fakta" and "TV 4 Fakta"
    assert ids(5) == [i(5), i(16)] and ids(4) == [i(4)]    # Eurosport 1 with its country told joins; in two countries and untold, it doesn't
    assert of[i(14)] == i(14)
    assert ids(6) == [i(6), i(15)]                         # no country told, but the name is in one country only
    assert of[i(17)] == i(17) and members[i(17)] == [(i(17), "Standard")]
    shown = [c["id"] for c in iptv.api_channels(pick=1)["channels"]]
    assert shown == [i(1), i(3), i(4), i(5), i(6)]         # once each; the second list's own groups aren't chosen
    assert {s["name"]: s["shared"] for s in iptv.api_channels()["sources"]} == {"Första": 4, "Andra": 4}


def test_one_list_alone_is_as_before(two_lists, monkeypatch):
    i = two_lists
    monkeypatch.setattr(iptv, "sources", iptv.sources[:1])
    monkeypatch.setattr(iptv, "channels", {k: c for k, c in iptv.channels.items() if c["source"] == "aaaa"})
    iptv._changed()
    assert iptv.families()[1][i(1)] == [(i(1), "FHD"), (i(2), "HD")]
    assert "shared" not in iptv.api_channels()["sources"][0] and "instead" not in iptv.api_channel(i(1))


def test_a_list_that_is_down_is_skipped_while_another_has_the_channel(two_lists, monkeypatch):
    i = two_lists
    from app import iptv_sport
    monkeypatch.setattr(iptv_sport, "match_on", lambda cid: None)
    assert "instead" not in iptv.api_channel(i(1)) and not iptv.down("aaaa")
    iptv._note(i(1), False)
    assert not iptv.down("aaaa")                           # one channel failing is that channel
    iptv._note(i(1), False)
    assert not iptv.down("aaaa")
    iptv._note(i(3), False)
    assert iptv.down("aaaa") and not iptv.down("bbbb")     # two in a row: the list
    c = iptv.api_channel(i(1))
    assert c["instead"] == i(11) and [x["id"] for x in c["copies"]] == [i(11), i(12), i(1), i(2)]
    assert [bool(x.get("down")) for x in c["copies"]] == [False, False, True, True]
    assert "instead" not in iptv.api_channel(i(11))
    assert "instead" not in iptv.api_channel(i(4)) and "down" not in iptv.api_channel(i(4))["copies"][0]  # only this list has it
    assert [s.get("down") for s in iptv.api_sources()] == [True, False]
    iptv._note(i(2), True)
    assert not iptv.down("aaaa") and "instead" not in iptv.api_channel(i(1))
    iptv._note(i(1), False, hard=True)
    iptv._note(i(1), False, hard=True)
    assert iptv.down("aaaa")                               # no connection at all, twice
    iptv._health["aaaa"]["until"] = 0.0                    # five minutes on: one is let through,
    assert not iptv.down("aaaa")
    iptv._note(i(6), False)
    assert iptv.down("aaaa")                               # and its failing says the list is still down


def test_a_stream_that_cant_be_reached_counts_against_its_list(two_lists, monkeypatch):
    import httpx
    i = two_lists

    def refused(cid, c):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(iptv, "_playlist_now", refused)
    for _ in range(2):
        with pytest.raises(httpx.ConnectError):
            iptv.iptv_index(i(1))
    assert iptv.down("aaaa")
    monkeypatch.setattr(iptv, "_playlist_now", lambda cid, c: ("#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\na.ts\n", "http://aaaa.example/x.m3u8"))
    iptv.iptv_index(i(2))
    assert not iptv.down("aaaa")


def test_the_transcriber_reads_what_the_players_reloads_fetched(two_lists, monkeypatch):
    i = two_lists

    class Req:
        headers = {"x-reader": "transcriber"}
    asked = []
    media = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:40\n#EXTINF:6,\nhttp://edge.example/tok1/a.ts\n#EXTINF:6,\nhttp://edge.example/tok1/b.ts\n"

    def fetch(url, headers):
        asked.append(url)
        return media, "http://edge.example/tok1/index.m3u8"
    monkeypatch.setattr(iptv, "_fetch_playlist", fetch)
    monkeypatch.setattr(iptv, "_seen_pl", {})
    monkeypatch.setattr(iptv, "_ahead_pl", {})
    player = iptv.iptv_index(i(1)).body.decode()
    assert len(asked) == 1
    assert iptv.audio_playlist_url(i(1)).endswith(f"/iptv/{i(1)}/a.m3u8") and len(asked) == 1
    reader = iptv.iptv_audio(i(1), Req()).body.decode()
    assert reader == player and len(asked) == 1         # the same pieces at the same times, and nothing asked of the provider
    assert "#EXT-X-PROGRAM-DATE-TIME" in reader
    when, text, final = iptv._seen_pl[i(1)]
    iptv._seen_pl[i(1)] = (when - 60, text, final)      # the player stopped asking: the reader asks itself, from the start
    iptv.iptv_audio(i(1), Req())
    assert asked == [iptv.channels[i(1)]["url"]] * 2


def test_a_channel_begins_to_come_when_the_player_says_it_is_opening_it(two_lists, monkeypatch):
    """The playlist is asked for at the press, once; the player's own request for it, a moment later, waits for
    that answer instead of asking the list again. Only asking what a channel shows starts nothing."""
    i = two_lists
    asked, begun = [], []
    media = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:40\n#EXTINF:6,\nhttp://edge.example/tok1/a.ts\n"

    def fetch(url, headers):
        asked.append(url)
        time.sleep(0.3)  # the provider takes its time
        return media, "http://edge.example/tok1/index.m3u8"
    monkeypatch.setattr(iptv, "_fetch_playlist", fetch)
    monkeypatch.setattr(iptv, "_segs_ahead", lambda text, final, headers, now, resting="", still=None, parts="": begun.append(final))
    monkeypatch.setattr(iptv, "_seen_pl", {})
    monkeypatch.setattr(iptv, "_ahead_pl", {})
    monkeypatch.setattr(iptv, "_pressed", {})
    monkeypatch.setattr(iptv, "_not_hls", {})
    iptv.api_channel(i(1))
    time.sleep(0.05)
    assert asked == []                       # (what it shows was asked for: nothing is fetched)
    iptv.api_channel(i(1), play=1)
    iptv.api_channel(i(1), play=1)           # (asked twice in a row: still one request to the list)
    time.sleep(0.05)
    t0 = time.time()
    body = iptv.iptv_index(i(1)).body.decode()
    assert len(asked) == 1 and "a.ts" not in body and "#EXTINF" in body and 0.1 < time.time() - t0 < 2
    assert begun and not iptv._ahead_going   # its first pieces were begun, and nothing is left waiting


def test_a_list_is_asked_once_for_the_channel_that_starts(two_lists, monkeypatch):
    """A list gives one connection. The pointer resting on a channel and the press that follows are one question,
    not two; a channel chosen right after another is asked for at once (the lists answer one question while another
    hangs: waiting for it was up to 3 s), and the first one's pieces aren't begun; an address that is the stream itself is asked about once."""
    i = two_lists
    at_once, most, asked, begun = [0], [0], [], []
    media = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:40\n#EXTINF:6,\nhttp://edge.example/tok1/a.ts\n"
    same = [k for k in (1, 2, 3, 4) if iptv.channels[i(k)]["source"] == iptv.channels[i(1)]["source"]]
    a, b = i(same[0]), i(same[1])
    plain = set()

    def fetch(url, headers):
        at_once[0] += 1
        most[0] = max(most[0], at_once[0])
        asked.append(url)
        time.sleep(0.3)
        at_once[0] -= 1
        return (None, url) if url in plain else (media, "http://edge.example/tok1/index.m3u8")
    monkeypatch.setattr(iptv, "_fetch_playlist", fetch)
    monkeypatch.setattr(iptv, "_segs_ahead", lambda text, final, headers, now, resting="", still=None, parts="":
                        begun.append(resting or (still is None or still())))
    for name in ("_seen_pl", "_ahead_pl", "_pressed", "_not_hls", "_ahead_going"):
        monkeypatch.setattr(iptv, name, {})
    monkeypatch.setattr(iptv, "busy", lambda but="": False)
    # the pointer rests, then the press, then the player's own request: one question
    rest = threading.Thread(target=iptv.warm_channel, args=(a,))
    rest.start()
    time.sleep(0.1)
    iptv.api_channel(a, play=1)
    iptv.iptv_index(a)
    rest.join()
    assert len(asked) == 1 and most[0] == 1
    # one channel is chosen, and another of the same list right after it
    del asked[:], begun[:]
    iptv._ahead_pl.clear()
    iptv.api_channel(a, play=1)
    time.sleep(0.1)
    iptv.api_channel(b, play=1)
    for _ in range(100):
        if not iptv._ahead_going:
            break
        time.sleep(0.05)
    assert most[0] == 2 and asked[-1] == iptv.channels[b]["url"]
    assert begun == [True]                      # only the pieces of the one that was chosen last
    # an address that is the stream itself
    del asked[:]
    iptv._ahead_pl.clear()
    plain.add(iptv.channels[a]["url"])
    iptv.api_channel(a, play=1)
    assert iptv.iptv_index(a).status_code == 307 and len(asked) == 1
    iptv.api_channel(a, play=1)
    time.sleep(0.1)
    assert len(asked) == 1 and not iptv._ahead_going


def test_every_list_s_groups_are_one_set_of_categories(monkeypatch):
    k = iptv.kind_of
    assert k("Sweden - Barn") == k("Sweden - Kids") == k("Denmark - Børn") == "barn"
    assert k("Sweden - Nationella") == k("Sweden") == k("Finland - Kansalliset") == "allmant"
    assert k("Sweden - Filmer & Serier") == k("Sweden - Cinema") == k("Sweden - Movies Club") == "film"
    assert k("Sweden - HBO Max Sport") == k("Sweden - Svensk Hockey.tv") == k("United Kingdom - Championship") == k("Sweden - PPV") == "sport"
    assert k("Sweden - Underhållning") == k("Sweden - Entertaiment") == "underh" and k("Norway - Musikk") == "musik"
    assert k("Sweden - Pluto TV") == "ovrigt" and k("XX - For Adult") == "vuxet"
    assert iptv.flag_of("Sweden") == "se" and iptv.flag_of("United Kingdom") == "gb" and iptv.flag_of("VIP") == ""
    groups = ["Sweden - Barn", "Sweden - Kids", "Sweden - Sport", "Sweden - DAZN", "Sweden - Nationella", "Norway - Sport"]
    monkeypatch.setattr(iptv, "channels", {str(i): {"id": str(i), "group": g, "name": g, "source": "a"} for i, g in enumerate(groups)})
    monkeypatch.setattr(iptv, "save_prefs", lambda: None)
    iptv._changed()
    # a category takes every list's groups of that kind, but for the ones taken out by hand; groups picked one by one stay
    monkeypatch.setattr(iptv, "prefs", {"groups": ["Sweden - Nationella"], "kinds": ["Sweden|barn", "Sweden|sport"], "skip": ["Sweden - DAZN"]})
    assert iptv.chosen_groups() == {"Sweden - Nationella", "Sweden - Barn", "Sweden - Kids", "Sweden - Sport"}
    d = iptv.api_prefs()
    se = d["countries"][0]
    assert (se["name"], se["flag"]) == ("Sweden", "se") and {g["name"]: g["kind"] for g in se["groups"]}["Sweden - Kids"] == "barn"
    assert d["groups"] == ["Sweden - Nationella"] and d["kinds"] == ["Sweden|barn", "Sweden|sport"] and d["skip"] == ["Sweden - DAZN"]
    iptv.api_set_prefs(iptv.PrefsIn(groups=[], kinds=["Norway|sport"], skip=[]))
    assert iptv.chosen_groups() == {"Norway - Sport"}
    iptv.api_set_prefs(iptv.PrefsIn(reset_groups=True))
    assert "kinds" not in iptv.prefs and iptv.chosen_groups() == set(iptv.default_groups())
    iptv._changed()


def test_a_channel_comes_from_the_other_list_while_a_film_plays_from_its_own(monkeypatch):
    A, B = "aaaaaaaa", "bbbbbbbb"
    ch = lambda i, sid, name: {"id": f"iptv-{i:010d}", "source": sid, "name": name, "group": "Sweden - Nationella", "num": i, "url": "http://x.example/1", "headers": {}}
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "file"}, {"id": B, "name": "Andra", "kind": "file"}])
    monkeypatch.setattr(iptv, "channels", {c["id"]: c for c in (ch(1, A, "SE: SVT1 FHD"), ch(2, B, "SE: SVT1 HD"), ch(3, A, "SE: TV4 HD"))})
    monkeypatch.setattr(iptv, "guide", {})
    monkeypatch.setattr(iptv, "_health", {})
    monkeypatch.setattr(iptv, "_using", {})
    iptv._changed()
    one, two = "iptv-0000000001", "iptv-0000000002"
    assert iptv.list_of(one) == A and iptv.list_of(f"vod-{B}-m7") == B and iptv.list_of(f"vod-{A}-e5-s9") == A and iptv.list_of("x") == ""
    assert "instead" not in iptv.api_channel(one)
    iptv._using[f"vod-{A}-m7"] = time.time()            # a film from the first list is playing on another screen
    d = iptv.api_channel(one)
    assert d["instead"] == two and d["taken"] and [x["id"] for x in d["copies"]] == [two, one]
    assert "instead" not in iptv.api_channel(two)        # (the other list's copy is free)
    iptv._using[one] = time.time()                        # (the channel itself playing isn't "something else")
    iptv._using[f"vod-{A}-m7"] = time.time() - 60        # the film was paused a minute ago: its list is free again
    assert "instead" not in iptv.api_channel(one)
    iptv._using["iptv-0000000003"] = time.time()         # another channel of the first list plays on another screen
    assert iptv.api_channel(one)["instead"] == two
    iptv._changed()


def test_answers_kept_ready_and_a_channel_search_without_swedish_letters(monkeypatch):
    from app import quick
    from starlette.requests import Request
    quick.forget()
    made = []
    req = lambda enc=b"gzip": Request({"type": "http", "headers": [(b"accept-encoding", enc)]})
    build = lambda: made.append(1) or {"n": len(made), "å": "ö"}
    a = quick.answer(req(), "k", 1, build)
    assert a.headers["content-encoding"] == "gzip" and json.loads(gzip.decompress(a.body)) == {"n": 1, "å": "ö"}
    b = quick.answer(req(b""), "k", 1, build)                                       # kept: not made again, and unpacked for who can't unpack
    assert "content-encoding" not in b.headers and json.loads(b.body) == {"n": 1, "å": "ö"} and len(made) == 1
    assert json.loads(quick.answer(req(b""), "k", 2, build).body)["n"] == 2          # what it is made from changed: made at once
    quick._kept["k"][0] -= 60                                                       # older than `fresh`: sent as it is, made again behind
    assert json.loads(quick.answer(req(b""), "k", 2, build).body)["n"] == 2
    for _ in range(100):
        if json.loads(quick._kept["k"][2])["n"] == 3:
            break
        time.sleep(0.02)
    assert len(made) == 3 and json.loads(quick.answer(req(b""), "k", 2, build).body)["n"] == 3
    quick._kept["k"][0] -= 5000                                                     # older than `keep`: made first
    assert json.loads(quick.answer(req(b""), "k", 2, build).body)["n"] == 4
    quick.forget()

    ch = lambda i, name, group: {"id": f"iptv-{i:010d}", "source": "a", "name": name, "group": group, "num": i, "url": "http://x.example/1", "headers": {}}
    monkeypatch.setattr(iptv, "sources", [{"id": "a", "name": "Listan", "kind": "file"}])
    monkeypatch.setattr(iptv, "channels", {c["id"]: c for c in (ch(1, "SE: Kanal Älg HD", "Sweden - Nationella"), ch(2, "SE: TV4", "Sweden - Nationella"), ch(3, "NO: NRK1", "Norway"))})
    now = time.time()
    monkeypatch.setattr(iptv, "guide", {"iptv-0000000002": [[now - 60, now + 600, "Fångarna på fortet", ""]]})
    monkeypatch.setattr(iptv, "prefs", {})
    iptv._changed()
    found = lambda q: [c["name"] for c in iptv.api_channels(q=q)["channels"]]
    assert found("alg") == found("ÄLG kanal") == ["Kanal Älg"] and found("fangarna") == ["TV4"] and found("norway") == ["NRK1"]
    assert found("nationella") == ["Kanal Älg", "TV4"] and found("finns inte") == [] and len(iptv.api_channels(q=" ")["channels"]) == 3
    iptv._changed()



def test_a_channel_only_one_list_has_asks_before_it_takes_the_list_from_another_screen(monkeypatch):
    from app import lock
    A = "aaaaaaaa"
    ch = lambda i, name: {"id": f"iptv-{i:010d}", "source": A, "name": name, "group": "Sweden - Nationella", "num": i, "url": "http://x.example/1", "headers": {}}
    monkeypatch.setattr(iptv, "sources", [{"id": A, "name": "Första", "kind": "file"}])
    monkeypatch.setattr(iptv, "channels", {c["id"]: c for c in (ch(1, "SE: SVT1 HD"), ch(2, "SE: TV4 HD"))})
    monkeypatch.setattr(iptv, "guide", {})
    monkeypatch.setattr(iptv, "_health", {})
    monkeypatch.setattr(iptv, "_using", {})
    monkeypatch.setattr(iptv, "_users", {})
    iptv._changed()
    one, two = "iptv-0000000001", "iptv-0000000002"
    assert "busy" not in iptv.api_channel(two)
    tv = lock.who.set("192.168.1.20")                    # the TV plays SVT1
    iptv._using[one], iptv._users[one] = time.time(), "192.168.1.20"
    assert "busy" not in iptv.api_channel(two)           # the TV itself zapping to TV4: nothing to ask
    lock.who.reset(tv)
    phone = lock.who.set("192.168.1.30")
    assert iptv.api_channel(two)["busy"] == "SVT1" and "instead" not in iptv.api_channel(two)   # the phone: it would end SVT1 on the TV
    assert "busy" not in iptv.api_channel(one)           # (the same channel on two screens is one read of the list)
    iptv._using[one] = time.time() - 60
    assert "busy" not in iptv.api_channel(two)           # the TV left a minute ago
    lock.who.reset(phone)
    iptv._changed()


def test_a_channel_with_several_qualities_plays_on_after_the_server_started_anew(two_lists, monkeypatch):
    """The player reads only the quality it chose, never the channel's first playlist again. After a restart the
    server had forgotten which address that name stood for, and the channel stopped with an error."""
    i = two_lists
    cid = i(1)
    base = "http://origin.example/live/"
    master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=900000\nlow/index.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=3000000\nhigh/index.m3u8\n"
    asked = []

    def fetch(url, headers):
        asked.append(url)
        return (_media(40), url) if url.endswith("index.m3u8") and "/low/" in url or "/high/" in url else (master, base + "master.m3u8")
    monkeypatch.setattr(iptv, "_fetch_playlist", fetch)
    monkeypatch.setattr(iptv, "_segs_ahead", lambda *a, **k: None)
    monkeypatch.setattr(iptv, "_seen_pl", {})
    monkeypatch.setattr(iptv, "_ahead_pl", {})

    class Req:
        headers = {}
        client = None
    out = iptv.iptv_index(cid).body.decode()
    tok = [l for l in out.splitlines() if "/m/" in l][0].split("/m/")[1].split(".")[0]
    monkeypatch.setattr(iptv, "_targets", type(iptv._targets)())    # the server started anew
    del asked[:]
    again = iptv.iptv_media(cid, tok, Req()).body.decode()
    assert "#EXTINF" in again and len(asked) == 2 and asked[1].endswith("low/index.m3u8")
    with pytest.raises(iptv.HTTPException):                         # a name that was never one of its qualities
        iptv.iptv_media(cid, "0" * 20, Req())


def test_empty_event_channels_dont_make_their_list_count_as_down(monkeypatch):
    monkeypatch.setattr(iptv, "_health", {})
    names = ["[Veikkaus] (25/12) 12:03 A - B", "PRIME UK 05|  Hull vs. Leeds (2026-12-25 12:28:00)", "SVT 1", "SVT 2"]
    monkeypatch.setattr(iptv, "channels", {str(i): {"id": str(i), "name": n, "source": "aaaa"} for i, n in enumerate(names)})

    def refused():
        raise iptv.HTTPException(502, "The channel answered 407.")
    for i in "01":
        with pytest.raises(iptv.HTTPException):
            iptv._asked(i, refused)
    assert not iptv._health
    for i in "23":
        with pytest.raises(iptv.HTTPException):
            iptv._asked(i, refused)
    assert iptv._health["aaaa"]["until"] > 0


# ---------------------------------------------------------------- a list in use somewhere else

def _refuses(monkeypatch, asked, code=458):
    def no(cid, c):
        asked.append(cid)
        raise iptv.HTTPException(502, f"The channel answered {code}.")
    monkeypatch.setattr(iptv, "_playlist_now", no)
    monkeypatch.setattr(iptv.time, "sleep", lambda s: None)


def test_a_list_in_use_elsewhere_is_said_and_is_not_down(two_lists, monkeypatch):
    i, asked = two_lists, []
    from app import iptv_sport
    monkeypatch.setattr(iptv_sport, "match_on", lambda cid: None)
    _refuses(monkeypatch, asked)
    for cid in (i(1), i(3), i(4)):
        with pytest.raises(iptv.HTTPException) as e:
            iptv.iptv_index(cid)
        assert e.value.status_code == 429
    assert asked == [i(1)]                                  # (one answer is enough: nothing here was using it)
    assert iptv.full("aaaa") and iptv.away("aaaa") and not iptv.down("aaaa") and not iptv._health
    c = iptv.api_channel(i(1))                              # another list has it: that one, and why
    assert c["instead"] == i(11) and c["elsewhere"] and not c["taken"] and "full" not in c
    c = iptv.api_channel(i(6) if i(6) not in iptv.families()[0] else i(4))
    assert iptv.api_sources()[0]["full"] and "full" not in iptv.api_sources()[1]
    monkeypatch.setattr(iptv, "sources", iptv.sources[:1])
    monkeypatch.setattr(iptv, "channels", {k: c for k, c in iptv.channels.items() if c["source"] == "aaaa"})
    iptv._changed()
    c = iptv.api_channel(i(1), play=1)                      # only this list has it: said as it is, and not asked for
    assert c["full"] and "instead" not in c and "busy" not in c and asked == [i(1)]


def test_what_this_home_just_left_is_waited_out(two_lists, monkeypatch):
    i, asked = two_lists, []
    _refuses(monkeypatch, asked)
    iptv._note(i(3), True)                                  # a channel of the list played here a moment ago
    with pytest.raises(iptv.HTTPException):
        iptv.iptv_index(i(1))
    assert len(asked) == 3 and iptv.full("aaaa")
    iptv.api_take(i(1))                                     # "Försök igen": the list is asked once more
    assert not iptv.full("aaaa")
    iptv.note_full("aaaa")
    iptv._note(i(1), True)                                  # a stream came: it is free
    assert not iptv.away("aaaa")


def test_an_ordinary_refusal_still_counts_as_down(two_lists, monkeypatch):
    i, asked = two_lists, []
    _refuses(monkeypatch, asked, 500)
    for cid in (i(1), i(3)):
        with pytest.raises(iptv.HTTPException) as e:
            iptv.iptv_index(cid)
        assert e.value.status_code == 502
    assert iptv.down("aaaa") and not iptv.full("aaaa") and "full" not in iptv.api_sources()[0]


def test_nothing_is_read_ahead_from_a_list_in_use(two_lists, monkeypatch):
    i, asked = two_lists, []

    def no(url, headers):
        asked.append(url)
        raise iptv.HTTPException(502, "The channel answered 458.")
    monkeypatch.setattr(iptv, "_fetch_playlist", no)
    monkeypatch.setattr(iptv, "busy", lambda but="": False)
    monkeypatch.setattr(iptv._warm_pool, "submit", lambda f: f())
    for n in (1, 2, 3, 4):
        iptv.api_warm_channel(i(n))
    assert len(asked) == 1 and iptv.full("aaaa")
    iptv._full.clear()
    iptv._ours["aaaa"] = iptv.time.time()                   # it can be this server's own connection: no verdict
    iptv.api_warm_channel(i(1))
    assert len(asked) == 2 and not iptv.full("aaaa")


def test_the_lists_own_count_of_connections(monkeypatch):
    src = {"id": "aaaa", "name": "Första", "kind": "xtream", "server": "x.example", "username": "u", "password": "p"}
    says = {"active_cons": "1", "max_connections": "1"}
    asked = []

    class R:
        @property
        def content(self): return iptv.json.dumps({"user_info": says}).encode()
    monkeypatch.setattr(iptv, "_get", lambda *a, **k: asked.append(1) or R())
    monkeypatch.setattr(iptv, "sources", [src, {"id": "bbbb", "name": "Fil", "kind": "file"}])
    monkeypatch.setattr(iptv, "_health", {})
    monkeypatch.setattr(iptv, "reading", [])
    iptv.look(5)
    assert iptv.all_away() == ("aaaa",) and not iptv.full("aaaa")  # (a count alone refuses nobody who presses)
    iptv.look(5)
    assert len(asked) == 1                                  # seldom
    iptv.note_list("aaaa", "x", True)                       # it gave a stream all the same: its count isn't asked for a while
    iptv.look(5)
    assert not iptv.all_away() and len(asked) == 1
    iptv._looked.clear()
    iptv.look(5)
    assert not iptv.all_away() and len(asked) == 2          # (the one counted is this server's own)
    iptv._ours.clear(); iptv._looked.clear()
    says["max_connections"] = "0"                           # (no limit told)
    iptv.look(5)
    assert not iptv.all_away()
    says.clear(); iptv._looked.clear()
    iptv.look(5)                                            # an answer without them: nothing is hidden
    assert not iptv.all_away()
