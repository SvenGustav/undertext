"""A film whose file lacks a stretch (app/iptv_vod.py, gap): found ahead of the player, and its pieces can be played."""
import shutil
import subprocess

import pytest

from app import iptv, iptv_vod as vod

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """A film of 20 s with sound, 40 s missing, then 20 s more, made into pieces as the server does (once: it takes a while)."""
    src = tmp_path_factory.mktemp("film") / "film.mkv"
    cut = "lt(t,20)+gte(t,60)"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=80", "-f", "lavfi", "-i", "sine=r=48000:d=80",
                    "-vf", f"select='{cut}'", "-af", f"aselect='{cut}'", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "ultrafast", "-g", "25",
                    "-c:a", "aac", str(src)], check=True)
    at = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(src)],
                        capture_output=True, text=True).stdout.replace(",", " ").split()
    if any(25 < float(x) < 55 for x in at):
        pytest.skip("this ffmpeg closes the gap when the film is made")
    pieces = src.parent / "pieces"
    pieces.mkdir()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(vod, "local_url", lambda vid: str(src))
        cmd = vod._ffmpeg("vod-x-m1", 0, {"audio": 0, "height": 180}, "libx264", pieces, "run0.m3u8")
    for a in ("-reconnect", "-reconnect_delay_max", "-user_agent"):  # (for a file on the net)
        k = cmd.index(a)
        del cmd[k:k + 2]
    subprocess.run(cmd, check=True, capture_output=True)
    return src, pieces


@pytest.fixture
def film(made, monkeypatch):
    """That film as one being watched, with pieces of its own to change."""
    src, pieces = made
    monkeypatch.setattr(vod, "local_url", lambda vid: str(src))
    r = vod._Run("vod-x-m1")
    monkeypatch.setitem(vod._runs, "vod-x-m1", r)
    shutil.copytree(pieces, r.dir, dirs_exist_ok=True)
    r.stolen = True  # (all of it is made: nothing to start)
    yield r
    shutil.rmtree(r.dir, ignore_errors=True)


def test_a_missing_stretch_is_found_ahead_and_skipped(film):
    g = vod.gap("vod-x-m1", 3)
    assert 19 <= g["from"] <= 20.2 and 59.8 <= g["to"] <= 60.6
    assert vod.gap("vod-x-m1", 66) == {}  # (past it)


def test_the_end_is_not_known_until_it_is_made(film):
    for f in film.dir.glob("s*.ts"):
        if int(f.stem[1:]) >= 8:
            f.unlink()
    g = vod.gap("vod-x-m1", 3)
    assert g["to"] is None and g["from"] < 20.2


def test_a_piece_without_sound_is_given_silence_so_it_can_be_played(film):
    n = 5  # 30-36 s
    assert vod._sound(film, n) is None
    q = vod._silent(film, n)
    head, body = iptv.ts_to_mp4(q.read_bytes())
    assert head and body
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time,duration", "-of", "csv=p=0", str(q)], capture_output=True, text=True).stdout
    rows = {x.split(",")[0]: [float(v) for v in x.strip().split(",")[1:3]] for x in out.split() if x}
    assert abs(rows["audio"][0] - rows["video"][0]) < 0.15 and rows["audio"][1] > 5.5


def test_a_scrap_of_sound_from_before_the_gap_is_not_the_pieces_own(film):
    shutil.copy(film.path(3), film.path(5))  # (sound at 18-20 s, in the piece for 30-36 s: a slow computer wrote it so)
    assert vod._sound(film, 3) and vod._sound(film, 5) is None
    assert vod.gap("vod-x-m1", 3)["to"] > 59


def test_a_film_that_claims_a_hundred_pictures_a_second_is_sent_with_the_ones_it_has():
    line = "  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(tv), 720x560 [SAR 1:1], 4325 kb/s, %s, 90k tbn (default)"
    rate = lambda x: vod._from_dump([line % x])["rate"]
    assert [rate(x) for x in ("25 fps, 100 tbr", "23.98 fps, 1k tbr", "25 fps, 25 tbr", "50 fps, 50 tbr", "59.94 fps, 59.94 tbr")] == ["25", "24000/1001", "", "", ""]
    cmd = lambda r: " ".join(vod._ffmpeg("vod-x-m1", 0, {"audio": 0, "height": 560, "rate": r}, "libx264", vod.Path("x"), "x.m3u8"))
    assert " -r 25 " in cmd("25") and " -fpsmax 60 " in cmd("") and " -r " not in cmd("")


def test_a_rate_first_learnt_as_the_film_opens_starts_it_again(monkeypatch):
    r = vod._Run("vod-x-m2")
    try:
        began = []
        r.proc = type("P", (), {"poll": lambda s: None, "kill": lambda s: None, "wait": lambda s, t: None})()
        monkeypatch.setattr(r, "start", began.append)
        pr = {"audio": 0, "height": 560, "rate": ""}
        r._recheck(3, r.proc, pr)
        assert not began  # (an ordinary film goes on)
        r.path(3).write_bytes(b"x")
        r._recheck(3, r.proc, {**pr, "rate": "25"}, guessed=False)
        assert began == [3] and not r.path(3).exists()
    finally:
        shutil.rmtree(r.dir, ignore_errors=True)
