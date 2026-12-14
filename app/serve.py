"""Run the server in the background (no console window), for the startup task.

    .venv\\Scripts\\pythonw.exe -m app.serve

Output goes to data/server.log (the previous run's log is kept as server.log.1).
"""
import os
import shutil
import sys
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


def main() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = config.DATA_DIR / "server.log"
    if log_path.exists():
        old = log_path.with_suffix(".log.1")
        old.unlink(missing_ok=True)
        log_path.rename(old)
    log = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log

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
        print("Process:", normal_priority(), flush=True)
    except Exception as e:  # never a reason not to start
        print("Process priority unchanged:", e, flush=True)

    # One line per subtitle poll (every 1.5 s while watching) would fill the log; keep errors only.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    uvicorn.run("app.main:app", host="0.0.0.0", port=config.PORT, log_config=None, use_colors=False)


if __name__ == "__main__":
    main()
