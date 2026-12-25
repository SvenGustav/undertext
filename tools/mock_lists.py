"""Two pretend IPTV lists on this PC, for measuring how fast things start without touching the real ones (each real
list has ONE connection, and the TV may be using it). Used by tools/start_bench.py.

    .venv\\Scripts\\python.exe tools\\mock_lists.py [--port 9100] [--media data/sim/startbench/media]

It speaks Xtream Codes (player_api.php, /live, /movie, /series) and behaves like the real lists as the real server's
log shows them: a channel's address leads on to another one, a playlist takes about half a second, a piece begins after
some 0.2 s and comes at about 40 Mbit/s, a film at about 19 Mbit/s, and a new connection on an account cuts off the one
before it. The delays vary (the same way each time it is started, by --seed).
Channels 1-60 are 1080p and 61-90 720p, in pieces of 12 s; 91-95 aren't HLS (the stream itself); 96-99 never answer;
films and episodes are MKV and MP4, 1080p, 20 minutes; film 191 plays its second sound track, film 193 is 4K, and
film 195 lacks 40 seconds."""
import argparse
import asyncio
import random
import subprocess
import time
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=9100)
ap.add_argument("--media", default=str(Path(__file__).resolve().parent.parent / "data" / "sim" / "startbench" / "media"))
ap.add_argument("--seed", type=int, default=7)
ap.add_argument("--log", default="")
ap.add_argument("--burst", type=int, default=0)
A = ap.parse_args()
MEDIA = Path(A.media)
rnd = random.Random(A.seed)
async def _note(request: Request):
    """--log: each question as it comes, to see who has the connection."""
    if A.log:
        t = time.time()
        with open(A.log, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S', time.localtime(t))}.{int(t * 1000) % 1000:03d} {request.url.path} {request.headers.get('range', '')} {request.query_params.get('t', '')}\n")


app = FastAPI(dependencies=[Depends(_note)])
_gen: dict[str, int] = {}      # account -> its newest connection
_first: dict[tuple, float] = {}  # (account, channel) -> when its playlist was first asked for: its broadcast begins then
cuts = [0]


def ffmpeg(*a) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *a], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))


def make() -> None:
    """The videos: a moving test picture with noise (so the bit rate is a broadcast's) and a tone."""
    MEDIA.mkdir(parents=True, exist_ok=True)
    for name, size, rate, secs in (("c1080", "1920x1080", "5500k", 300), ("c720", "1280x720", "3000k", 300)):
        d = MEDIA / name
        if not (d / "done").exists():
            d.mkdir(exist_ok=True)
            ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={size}:r=25,noise=alls=12:allf=t", "-f", "lavfi", "-i", "sine=440:r=48000", "-t", str(secs),
                   "-c:v", "libx264", "-preset", "veryfast", "-b:v", rate, "-maxrate", rate, "-bufsize", rate, "-g", "50", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-b:a", "128k", "-f", "hls", "-hls_time", "12", "-hls_list_size", "0",
                   "-hls_segment_filename", str(d / "%d.ts"), str(d / "x.m3u8"))
            (d / "done").write_text("1")
    if not (MEDIA / "film.mkv").exists():
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=24,noise=alls=12:allf=t", "-f", "lavfi", "-i", "sine=330:r=48000", "-t", "1200",
               "-c:v", "libx264", "-preset", "veryfast", "-b:v", "6000k", "-maxrate", "9000k", "-bufsize", "9000k", "-g", "120", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", str(MEDIA / "film.part.mkv"))
        (MEDIA / "film.part.mkv").replace(MEDIA / "film.mkv")
    if not (MEDIA / "light.mkv").exists():
        # As heavy as the middle one of 37 real films kept on this PC (184 kB in its first half second once made here, 2.0 MB
        # in 6 s; film.mkv gives 850 kB and 7.6 MB, more than the heaviest of them), and as long: 80 minutes.
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1056x594:r=24,pad=1920:1080:432:243", "-f", "lavfi", "-i", "sine=330:r=48000", "-t", "1200",
               "-c:v", "h264_nvenc", "-preset", "p4", "-b:v", "3500k", "-maxrate", "6000k", "-bufsize", "6000k", "-g", "120", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", str(MEDIA / "light1.mkv"))
        ffmpeg("-stream_loop", "3", "-i", str(MEDIA / "light1.mkv"), "-c", "copy", str(MEDIA / "light.part.mkv"))
        ffmpeg("-i", str(MEDIA / "light.part.mkv"), "-c", "copy", str(MEDIA / "light.mp4"))
        (MEDIA / "light1.mkv").unlink()
        (MEDIA / "light.part.mkv").replace(MEDIA / "light.mkv")
    if not (MEDIA / "film.mp4").exists():
        ffmpeg("-i", str(MEDIA / "film.mkv"), "-c", "copy", str(MEDIA / "film.part.mp4"))
        (MEDIA / "film.part.mp4").replace(MEDIA / "film.mp4")
    if not (MEDIA / "second.mkv").exists():  # the sound track to play is the second one
        ffmpeg("-t", "300", "-i", str(MEDIA / "film.mkv"), "-f", "lavfi", "-t", "300", "-i", "sine=990:r=48000", "-map", "0:v", "-map", "0:a", "-map", "1:a",
               "-c:v", "copy", "-c:a", "aac", "-disposition:a:0", "0", "-disposition:a:1", "default", str(MEDIA / "second.part.mkv"))
        (MEDIA / "second.part.mkv").replace(MEDIA / "second.mkv")
    if not (MEDIA / "uhd.mkv").exists():
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=3840x2160:r=24", "-f", "lavfi", "-i", "sine=330:r=48000", "-t", "120",
               "-c:v", "libx265", "-preset", "ultrafast", "-b:v", "9000k", "-pix_fmt", "yuv420p", "-c:a", "aac", str(MEDIA / "uhd.part.mkv"))
        (MEDIA / "uhd.part.mkv").replace(MEDIA / "uhd.mkv")
    if not (MEDIA / "gap.mkv").exists():  # 30-70 s is missing
        cut = "lt(t,30)+gte(t,70)"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=180,noise=alls=12:allf=t", "-f", "lavfi", "-i", "sine=r=48000:d=180", "-vf", f"select='{cut}'",
               "-af", f"aselect='{cut}'", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast", "-g", "100", "-pix_fmt", "yuv420p", "-c:a", "aac", str(MEDIA / "gap.part.mkv"))
        (MEDIA / "gap.part.mkv").replace(MEDIA / "gap.mkv")


def wobble(s: float) -> float:
    return s * rnd.uniform(0.6, 1.6)


def open_one(user: str) -> int:
    _gen[user] = _gen.get(user, 0) + 1
    return _gen[user]


async def send(user: str, f: Path, start: int, end: int, rate: float, burst: int = 0):
    """The bytes of a file at the list's speed, broken off when the account opens something else.
    burst: after so many of them, half a megabyte a second (one of the real lists, for films)."""
    mine, t0, sent = open_one(user), time.perf_counter(), 0
    with open(f, "rb") as fh:
        fh.seek(start)
        left = end - start
        while left > 0:
            if _gen.get(user) != mine:
                cuts[0] += 1
                raise ConnectionResetError("another connection began")
            b = fh.read(min(1 << 15, left))
            if not b:
                return
            left -= len(b)
            sent += len(b)
            yield b
            behind = (sent / rate if not burst or sent <= burst else burst / rate + (sent - burst) / 500_000) - (time.perf_counter() - t0)
            if behind > 0.004:
                await asyncio.sleep(behind)


def heavy(n: int) -> bool:
    return n % 1000 % 10 in (1, 2) or n % 1000 > 190


@app.get("/player_api.php")
def api(username: str = "", action: str = "", vod_id: int = 0, series_id: int = 0):
    lst = 1 if username == "one" else 2
    if not action:
        return {"user_info": {"auth": 1, "status": "Active", "active_cons": "0", "max_connections": "1"}, "server_info": {}}
    if action == "get_live_categories":
        return [{"category_id": "1", "category_name": "Sweden"}]
    if action == "get_live_streams":
        return [{"num": i, "stream_id": i, "name": f"SE: Prov {i:02d} HD", "category_id": "1", "stream_icon": "", "epg_channel_id": ""} for i in range(1, 100)]
    if action == "get_vod_categories":
        return [{"category_id": "5", "category_name": "Movies: Swedish"}]
    if action == "get_series_categories":
        return [{"category_id": "6", "category_name": "Series: Swedish"}]
    if action == "get_vod_streams":
        return [{"stream_id": lst * 1000 + i, "name": f"Provfilm{'AB'[lst - 1]} {i} (2001)", "category_id": "5", "container_extension": "mkv" if i % 2 else "mp4", "added": "1700000000"} for i in range(1, 200)]
    if action == "get_series":
        return [{"series_id": lst * 1000 + i, "name": f"Provserie{'AB'[lst - 1]} {i}", "category_id": "6", "last_modified": "1700000000"} for i in range(1, 40)]
    if action == "get_vod_info":
        time.sleep(wobble(0.4))
        return {"info": {"duration_secs": 1200 if heavy(vod_id) else 4800, "plot": "Prov"}, "movie_data": {}}
    if action == "get_series_info":
        time.sleep(wobble(0.5))
        return {"info": {"plot": "Prov"}, "episodes": {"1": [{"id": str(series_id * 100 + n), "episode_num": n, "title": f"S01E{n:02d}", "season": 1,
                "container_extension": "mkv" if n % 2 else "mp4", "info": {"duration_secs": 4800}} for n in range(1, 21)]}}
    return []


_woken: dict = {}


@app.get("/live/{user}/{pw}/{n}.m3u8")
async def live(user: str, pw: str, n: int):
    if 96 <= n <= 97:  # one its list starts when somebody asks: nothing after 11 s, and the playlist when asked again
        began = _woken.get((user, n), 0)
        if time.time() - began > 60:
            _woken[(user, n)] = time.time()
            await asyncio.sleep(11)
            return PlainTextResponse("", media_type="text/html")
        await asyncio.sleep(max(0, began + 13.5 - time.time()))
    if n >= 98:  # one that isn't sending
        if time.time() - _woken.get((user, n), 0) > 30:
            _woken[(user, n)] = time.time()
            await asyncio.sleep(11)
            return PlainTextResponse("Cannot read the stream", media_type="text/html")
        raise HTTPException(407)
    await asyncio.sleep(wobble(0.18))
    return RedirectResponse(f"/hls/{user}/{n}/list.m3u8?t={int(time.time())}", 302)


@app.get("/hls/{user}/{n}/list.m3u8")
async def pieces(user: str, n: int):
    await asyncio.sleep(wobble(0.24))
    if 91 <= n <= 95:  # the stream itself
        async def raw():
            i = 0
            while True:
                async for b in send(user, MEDIA / "c720" / f"{i % 25}.ts", 0, (MEDIA / "c720" / f"{i % 25}.ts").stat().st_size, 1_500_000):
                    yield b
                i += 1
        return StreamingResponse(raw(), media_type="video/mp2t")
    open_one(user)
    t = _first.setdefault((user, n), time.time())
    k = int((time.time() - t) // 12)
    out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:12", f"#EXT-X-MEDIA-SEQUENCE:{k}"]
    for i in range(k, k + 7):
        out += ["#EXTINF:12.000,", f"/hls/{user}/{n}/{i}.ts"]
    return PlainTextResponse("\n".join(out) + "\n", media_type="application/vnd.apple.mpegurl")


@app.get("/hls/{user}/{n}/{i}.ts")
async def piece(user: str, n: int, i: int):
    await asyncio.sleep(wobble(0.2))
    f = MEDIA / ("c1080" if n <= 60 else "c720") / f"{i % 25}.ts"
    size = f.stat().st_size
    return StreamingResponse(send(user, f, 0, size, 5_000_000), media_type="video/mp2t", headers={"Content-Length": str(size)})


@app.get("/{kind}/{user}/{pw}/{name}")
async def film(kind: str, user: str, pw: str, name: str, request: Request):
    if kind not in ("movie", "series"):
        raise HTTPException(404)
    if "t" not in request.query_params:  # (its own address leads to the one that has the file)
        await asyncio.sleep(wobble(0.2))
        return RedirectResponse(f"/{kind}/{user}/{pw}/{name}?t=1", 302)
    await asyncio.sleep(wobble(0.3))
    odd = {"1191.mkv": "second.mkv", "1193.mkv": "uhd.mkv", "1195.mkv": "gap.mkv"}
    n = int(name.split(".")[0])
    f = MEDIA / (odd.get(name) or ("film" if kind == "movie" and heavy(n) else "light") + (".mp4" if name.endswith("mp4") else ".mkv"))
    size, h = f.stat().st_size, request.headers.get("range")
    a, b = 0, size
    if h:
        x, _, y = h.split("=", 1)[1].partition("-")
        a, b = int(x), (int(y) + 1 if y else size)
    hd = {"Accept-Ranges": "bytes", "Content-Length": str(b - a)} | ({"Content-Range": f"bytes {a}-{b - 1}/{size}"} if h else {})
    return StreamingResponse(send(user, f, a, b, 2_400_000, A.burst), status_code=206 if h else 200, media_type="video/x-matroska", headers=hd)


@app.get("/cuts")
def n_cuts():
    return {"cuts": cuts[0]}


if __name__ == "__main__":
    make()
    print("ready", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=A.port, log_level="error")
