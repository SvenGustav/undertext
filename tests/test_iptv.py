import gzip
import io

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
