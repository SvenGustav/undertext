"""Stretches a film's file lacks, from its own index (app/film_holes.py)."""
import subprocess

import pytest

from app import film_holes, iptv_vod as vod


def test_a_long_step_with_no_data_is_a_hole_and_one_with_data_is_not():
    pts = [(t * 5.0, t * 1_000_000) for t in range(60)]                     # 5 minutes, an entry every 5 s
    pts += [(600 + t * 5.0, 60_000_000 + t * 1_000_000) for t in range(20)]   # five minutes lacking
    pts += [(800.0, 81_000_000 + 20_000_000)]                                  # a long step, but its data is there
    assert film_holes.holes(pts) == [(295.0, 600.0)]
    assert film_holes.holes(pts[:10]) == []


@pytest.mark.parametrize("ext", ["mkv", "mp4"])
def test_a_real_film_with_a_stretch_cut_out(tmp_path, monkeypatch, ext):
    f = tmp_path / f"f.{ext}"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=300", "-vf", "select='not(between(t,100,190))'",
                    "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "ultrafast", "-g", "20", str(f)], check=True)
    d = f.read_bytes()
    monkeypatch.setattr(vod, "IDX_DIR", tmp_path / "idx")
    assert vod.holes_of("vod-x-m1") is None  # (not read yet)
    vod._idx_keep("vod-x-m1", len(d), 0, d, True)
    vod._idx_keep("vod-x-m1", len(d), len(d) // 2, d[len(d) // 2:], False)
    (a, b), = vod.holes_of("vod-x-m1")
    assert 97 <= a <= 101 and 189 <= b <= 192
