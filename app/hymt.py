"""SVT's Swedish subtitles -> English with Tencent's Hy-MT3 1.8B, on this PC.

Hy-MT3 is a translation model (Apache-2.0) that takes background with each line: here the programme's
description and the lines around it, which is how it gets old and dialect words that opus-mt turns
into nonsense. Compared in December 2026 on 69 hard lines of old rural Swedish (Raskens) it got 45%
right against opus-mt's 8% ("draw lots" not "draw the ticket", "hungry" not "sullen", "recruit
soldiers" not "jacks", no repeating loops), and against human English subtitles of modern programmes
it scored close to opus-mt (chrF 47.1 vs 48.7). It is slower: about 90 s for an hour of TV, so
opus-mt's English is shown first and Hy-MT3's replaces it line by line (see main.upgrade_translation).

It runs under llama.cpp's server (data/tools/llama.cpp, set up by tools/setup_models.py) as a child process on
127.0.0.1, started when there is something to translate and stopped when idle, which frees the GPU
for Whisper.
"""
import concurrent.futures as cf
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx
from . import net

from . import config

log = logging.getLogger("app.hymt")

MODEL = config.DATA_DIR / "models" / "hy-mt3-1.8b" / "Hy-MT3-1.8B-Q8_0.gguf"
def _server() -> Path:
    """llama.cpp's server: the copy tools/setup_models.py put in data/tools, else one on the PATH (Linux, macOS)."""
    own = config.DATA_DIR / "tools" / "llama.cpp" / ("llama-server.exe" if os.name == "nt" else "llama-server")
    if own.exists():
        return own
    found = shutil.which("llama-server")
    return Path(found) if found else own


SERVER = _server()
PORT = config.PORT + 92
URL = f"http://127.0.0.1:{PORT}"
IDLE = 300  # seconds without work before the server is stopped
PARALLEL = 4
VERSION = 3  # bump when the prompt or the shaping changes: programmes are translated afresh

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_used = 0.0
_failed_at = 0.0


def available() -> bool:
    return MODEL.exists() and SERVER.exists()


def _start() -> bool:
    """Make sure the server is up. False if it can't start (then opus-mt's English stays)."""
    global _proc, _used, _failed_at
    with _lock:
        _used = time.time()
        if _proc and _proc.poll() is None:
            return True
        if time.time() - _failed_at < 600:  # failed a moment ago: don't try on every chunk
            return False
        if _proc is None:
            _clear_leftover()
        log_file = open(config.DATA_DIR / "hymt-server.log", "w", encoding="utf-8")
        _proc = subprocess.Popen(
            [str(SERVER), "-m", str(MODEL), "--host", "127.0.0.1", "--port", str(PORT), "-ngl", "99",
             "-c", "4096", "-np", str(PARALLEL), "--jinja", "--no-webui"],
            stdout=log_file, stderr=subprocess.STDOUT, cwd=str(SERVER.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _end_with_us(_proc)
        t = time.time()
        while time.time() - t < 90:
            if _proc.poll() is not None:
                break
            try:
                if net.get(URL + "/health", timeout=2).status_code == 200:
                    log.info("Hy-MT3 ready in %.1f s", time.time() - t)
                    threading.Thread(target=_stop_when_idle, daemon=True).start()
                    return True
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        log.warning("Hy-MT3 didn't start (see data/hymt-server.log); keeping opus-mt's English")
        _stop_locked()
        _failed_at = time.time()
        return False


def _clear_leftover() -> None:
    """A copy left running by a server that was killed hard would hold the port and GPU memory: stop
    it. Only this app's own llama-server.exe (matched by its full path) is touched."""
    if not hasattr(subprocess, "CREATE_NO_WINDOW"):
        return
    path = str(SERVER).replace("'", "''")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | "
                        f"Where-Object {{ $_.ExecutablePath -eq '{path}' }} | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                       timeout=20, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("couldn't look for a leftover Hy-MT3 server: %s", e)


_job_object = None


def _end_with_us(proc: subprocess.Popen) -> None:
    """Have Windows end the server along with this app, however the app ends: stopping the scheduled
    task kills it without running any shutdown code, which left the server holding GPU memory."""
    global _job_object
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes as w
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        if _job_object is None:
            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]

            class Extended(ctypes.Structure):
                _fields_ = [("Basic", Basic), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]
            k32.CreateJobObjectW.restype = w.HANDLE
            job = k32.CreateJobObjectW(None, None)
            info = Extended()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not job or not k32.SetInformationJobObject(w.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)):
                raise OSError(ctypes.get_last_error())
            _job_object = job  # kept open for the app's life: closing it (the app ending) ends the server
        if not k32.AssignProcessToJobObject(w.HANDLE(_job_object), w.HANDLE(int(proc._handle))):
            raise OSError(ctypes.get_last_error())
    except Exception as e:  # the leftover check at the next start still covers this
        log.warning("couldn't tie the Hy-MT3 server to this app: %s", e)


def _stop_locked() -> None:
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
        try:
            _proc.wait(15)
        except subprocess.TimeoutExpired:
            _proc.kill()
    _proc = None


def _stop_when_idle() -> None:
    while True:
        time.sleep(30)
        with _lock:
            if _proc is None or _proc.poll() is not None:
                return
            if time.time() - _used > IDLE:
                log.info("Hy-MT3 idle: stopping it")
                _stop_locked()
                return


def stop() -> None:
    with _lock:
        _stop_locked()


def _flat(t: str) -> str:
    return " ".join(t.split())


def _background(sv: list[str], i: int, about: str) -> str:
    before = "\n".join(_flat(x) for x in sv[max(0, i - 4):i])
    after = _flat(sv[i + 1]) if i + 1 < len(sv) else ""
    return f"Swedish TV programme: {about}\nThe lines before:\n{before}\nThe line after:\n{after}"


def _ask(client: httpx.Client, prompt: str) -> str:
    r = client.post(URL + "/v1/chat/completions", timeout=120, json={
        "messages": [{"role": "user", "content": prompt}], "max_tokens": 200,
        "temperature": 0, "top_k": 1, "repeat_penalty": 1.05, "seed": 1})
    r.raise_for_status()
    out = r.json()["choices"][0]["message"]["content"]
    return re.sub(r"(?s)<think>.*?</think>", "", out).strip()


def _echoed(out: str) -> bool:
    low = out.lower()
    return "background information" in low or "the lines before" in low or "swedish tv programme" in low


_DASH = re.compile(r"^\s*[–—-]\s*")
_END_DASH = re.compile(r"\s*[–—-]\s*$")
_ELLIPSIS = re.compile(r"^(\.\.\.|…)\s*|\s*(\.\.\.|…)$")


def shape(src: str, out: str) -> str | None:
    """Hy-MT3's English for one Swedish sentence (or one speaker's line), cleaned of what isn't part of
    the translation, on one line: translators.rebuild lays it out over the cues. None if unusable."""
    out = _flat(re.sub(r"(?s)<think>.*?</think>", "", out))
    out = re.sub(r"^(English|Translation)\s*:\s*", "", out, flags=re.I).strip()
    # Quotes round the whole answer, not in the Swedish: only when they are its only quotes.
    if len(out) > 1 and out[0] in '"“' and out[-1] in '"”' and sum(out.count(q) for q in '"“”') == 2 \
            and src.strip()[:1] not in '"“”':
        out = out[1:-1].strip()
    if out.startswith("[") and out.endswith("]") and not src.lstrip().startswith("["):
        out = out[1:-1].strip()
    # The Swedish had its "–" continuation marks and "..." taken off (translators.plan): so does the English.
    out = _ELLIPSIS.sub("", _END_DASH.sub("", _DASH.sub("", out))).strip()
    # Its em dash between clauses ("brandy—that's why") leaves no place to share a sentence out over two
    # cues: a comma reads the same. SVT's own en dashes (names like "Nergårds–Anna") stay.
    out = re.sub(r"(?<=\w)\s*—\s*(?=\w)", ", ", out)
    if not out or _echoed(out) or len(out) > 4 * len(src) + 40:
        return None
    return out


def skip(src: str) -> bool:
    """Nothing to translate: no letters at all (opus-mt's line stays)."""
    return not any(ch.isalpha() for ch in src)


def translate(sv: list[str], idx: list[int], about: str) -> dict[int, str | None]:
    """English for the Swedish lines sv[i], i in idx (None where Hy-MT3 gave nothing usable).
    Raises RuntimeError if the server isn't there."""
    if not _start():
        raise RuntimeError("Hy-MT3 isn't running")

    def one(i: int) -> str | None:
        src = sv[i]
        prompt = (f"[Background Information]\n{_background(sv, i, about)}\n\nPlease translate the following "
                  "text into English, taking the provided background information into consideration.\n\n"
                  f"[Source Text]\n{src}")
        out = shape(src, _ask(client, prompt))
        if out is None:  # sometimes it repeats the background instead: once more without it
            out = shape(src, _ask(client, "Translate the following text into English. Note that you should only "
                                          f"output the translated result without any additional explanation:\n\n{src}"))
        return out

    global _used
    with net.client() as client, cf.ThreadPoolExecutor(PARALLEL) as ex:
        got = dict(zip(idx, ex.map(one, idx)))
    _used = time.time()
    return got
