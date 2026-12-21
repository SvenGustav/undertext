"""Run the server in the background (no console window), for the startup task.

    .venv\\Scripts\\pythonw.exe -m app.serve

Output goes to data/server.log (the previous run's log is kept as server.log.1; a log of 20 MB begins anew).
"""
import os
import shutil
import sys
import threading
from pathlib import Path

from . import config


def normal_priority() -> str:
    """A scheduled task starts at "below normal" priority, which on Windows also means low disk and
    memory priority: reading the 3 GB Whisper model then took 12 minutes instead of 20 seconds.
    Put the server back at normal priority."""
    if os.name != "nt":
        return "not Windows"
    import ctypes
    from ctypes import wintypes

    k32, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    ntdll.NtSetInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG]
    me = k32.GetCurrentProcess()
    done = []
    if k32.SetPriorityClass(me, 0x20):  # NORMAL_PRIORITY_CLASS
        done.append("cpu")
    io = ctypes.c_ulong(2)  # IoPriorityNormal, information class 33 = ProcessIoPriority
    if ntdll.NtSetInformationProcess(me, 33, ctypes.byref(io), ctypes.sizeof(io)) == 0:
        done.append("disk")
    mem = ctypes.c_ulong(5)  # MEMORY_PRIORITY_NORMAL, information class 0 = ProcessMemoryPriority
    k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    if k32.SetProcessInformation(me, 0, ctypes.byref(mem), ctypes.sizeof(mem)):
        done.append("memory")
    return "normal priority for " + ", ".join(done) if done else "priority unchanged"


def quick_turns() -> str:
    """Answers are not kept waiting by whatever is being worked out behind them. Python lets one thread run at a
    time, and one that waits asks for its turn after 5 ms, which Windows rounds up to its clock's 15.6 ms: a small
    answer needs some eight turns, so with two threads computing (a film's lines placed by ear, the categories
    made) it took 130 ms instead of 7, and 260 one time in ten. With the clock at 1 ms for this process and the
    turn asked for after 2 ms that is 45 ms, and 75 one time in ten; what computes takes a quarter longer for it."""
    sys.setswitchinterval(0.002)
    if os.name != "nt":
        return "turns after 2 ms"
    import ctypes
    try:
        ok = ctypes.windll.winmm.timeBeginPeriod(1) == 0
    except Exception:
        ok = False
    return "turns after 2 ms" + (" on a 1 ms clock" if ok else "")


class Log:
    """The log file, begun anew when it has grown to 20 MB (what was written till then is kept as server.log.1):
    a server left running for a year with the TV on would otherwise have written a gigabyte."""
    encoding = "utf-8"

    def __init__(self, path: Path, most: int = 20 * 1024 * 1024) -> None:
        self.path, self.most, self.lock = path, most, threading.RLock()
        self.open()

    def open(self) -> None:
        self.f = open(self.path, "a", encoding="utf-8", buffering=1)
        self.size = self.path.stat().st_size

    def write(self, s: str) -> int:
        with self.lock:
            if self.size >= self.most and s:
                try:
                    self.f.close()
                    old = self.path.with_suffix(".log.1")
                    old.unlink(missing_ok=True)
                    self.path.rename(old)
                except OSError:  # (held open by something else: it goes on in the same file)
                    pass
                self.open()
            self.size += len(s)
            return self.f.write(s)

    def flush(self) -> None:
        with self.lock:
            self.f.flush()

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        return self.f.fileno()


def main() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = config.DATA_DIR / "server.log"
    if log_path.exists():
        old = log_path.with_suffix(".log.1")
        old.unlink(missing_ok=True)
        log_path.rename(old)
    sys.stdout = sys.stderr = Log(log_path)

    # The Windows setup's own ffmpeg comes first; a task started at boot may not see the user's PATH.
    own = Path(__file__).resolve().parent.parent / "ffmpeg" / "bin"
    if (own / "ffmpeg.exe").exists():
        os.environ["PATH"] = str(own) + os.pathsep + os.environ.get("PATH", "")
    elif not shutil.which("ffmpeg"):
        for d in (r"C:\ffmpeg\bin", os.path.expandvars(r"%ProgramFiles%\ffmpeg\bin"),
                  os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links")):  # install.ps1's winget ffmpeg
            if os.path.exists(os.path.join(d, "ffmpeg.exe")):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
                break

    import logging

    import uvicorn

    try:
        print("Process:", quick_turns(), flush=True)
    except Exception as e:  # never a reason not to start
        print("Turns unchanged:", e, flush=True)
    try:
        print("Process:", normal_priority(), flush=True)
    except Exception as e:  # never a reason not to start
        print("Process priority unchanged:", e, flush=True)

    # One line per subtitle poll (every 1.5 s while watching) would fill the log; keep errors only.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    uvicorn.run("app.main:app", host="0.0.0.0", port=config.PORT, log_config=None, use_colors=False)


if __name__ == "__main__":
    main()
