"""Download the models undertext uses, on Windows, Linux and macOS. Run with the project's own Python:

    .venv\\Scripts\\python tools\\setup_models.py [opus] [hymt] [whisper] [tinyasr]      (Windows)
    .venv/bin/python tools/setup_models.py [opus] [hymt] [whisper] [tinyasr]            (Linux, macOS)

With no names it gets every model that fits this computer. Each is skipped if it is already there.

  opus     Helsinki-NLP/opus-mt-sv-en and -en-sv, converted for CTranslate2 (~300 MB download, 75 MB kept
           each) in data/models. The first translates SVT's own Swedish subtitles, as the quick first pass;
           the other makes Swedish for what has none.
           The conversion needs PyTorch, so it runs in a throwaway environment that is removed afterwards.
  hymt     Tencent Hy-MT3 1.8B (Apache-2.0, 1.9 GB) in data/models/hy-mt3-1.8b: the better translation
           that replaces opus-mt's line by line. It runs under llama.cpp's server: on Windows with an
           NVIDIA card the official CUDA build (~770 MB) goes to data/tools/llama.cpp; elsewhere install
           llama.cpp yourself (llama-server on the PATH) and this fetches the model only.
  whisper  The Whisper model from .env (large-v3, ~3 GB; with light settings small, ~500 MB), which otherwise
           downloads the first time a programme needs it.
  tinyasr  Telegram's TinyASR (Apache-2.0, 40 MB), which writes down Swedish speech in Whisper's place on a computer
           without a graphics card. Its library is compiled here: git and Rust (https://rustup.rs) are needed.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402  (reads .env, and DATA_DIR from it)

MODELS = config.DATA_DIR / "models"
TOOLS = config.DATA_DIR / "tools"
LLAMA_BUILD = "b13171"
LLAMA_ZIPS = [f"llama-{LLAMA_BUILD}-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"]
HYMT_URL = "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf"


def scratch(prefix: str) -> tempfile.TemporaryDirectory:
    """A temporary folder inside data/, with pip's own temporary files kept there too: the system's
    temp folder is redirected for Microsoft Store Python, where pip then loses its unpacked files."""
    base = config.DATA_DIR / "tmp"
    base.mkdir(parents=True, exist_ok=True)
    os.environ["TMP"] = os.environ["TEMP"] = os.environ["TMPDIR"] = str(base)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=base, ignore_cleanup_errors=True)


def has_nvidia() -> bool:
    return shutil.which("nvidia-smi") is not None


def download(url: str, dest: Path) -> None:
    """url -> dest, through a .part file so a broken download is never taken for a finished one."""
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60, read=300)) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        got, shown = 0, -1
        with open(part, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
                got += len(chunk)
                pct = got * 100 // total if total else -1
                if pct >= 0 and pct // 10 != shown:
                    shown = pct // 10
                    print(f"  {dest.name}: {pct}% of {total / 1e9:.1f} GB", flush=True)
    part.replace(dest)


def opus() -> None:
    missing = [pair for pair in ("sv-en", "en-sv") if not (MODELS / f"opus-mt-{pair}" / "model.bin").exists()]
    if not missing:
        print(f"opus-mt: already there ({MODELS})")
        return
    print("opus-mt: downloading and converting (a few minutes; PyTorch is fetched into a temporary folder)...")
    with scratch("opus-") as tmp:
        venv = Path(tmp) / "venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        pip = [str(py), "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
        torch = ["torch<2.16"]  # 2.16 can't read the model's file: it was saved in PyTorch's old format
        if sys.platform != "darwin":
            torch += ["--index-url", "https://download.pytorch.org/whl/cpu"]
        subprocess.run(pip + torch, check=True)
        subprocess.run(pip + ["transformers<5", "ctranslate2", "sentencepiece", "huggingface_hub"], check=True)
        for pair in missing:
            subprocess.run([str(py), str(ROOT / "tools" / "convert_opus.py"), pair, str(Path(tmp) / f"src-{pair}"), str(MODELS / f"opus-mt-{pair}")], check=True)
    print(f"opus-mt: ready ({MODELS})")


def hymt() -> None:
    gguf = MODELS / "hy-mt3-1.8b" / "Hy-MT3-1.8B-Q8_0.gguf"
    if os.name == "nt":
        server = TOOLS / "llama.cpp" / "llama-server.exe"
        if not server.exists():
            if not has_nvidia():
                print("Hy-MT3: skipped, it needs an NVIDIA graphics card on Windows (opus-mt still translates).")
                return
            server.parent.mkdir(parents=True, exist_ok=True)
            with scratch("llama-") as tmp:
                for name in LLAMA_ZIPS:
                    print(f"Hy-MT3: downloading llama.cpp ({name})...")
                    z = Path(tmp) / name
                    download(f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/{name}", z)
                    with zipfile.ZipFile(z) as zf:
                        zf.extractall(server.parent)
    elif not shutil.which("llama-server"):
        print("Hy-MT3: skipped. Install llama.cpp so `llama-server` is on the PATH (Homebrew: brew install "
              "llama.cpp; Linux: a release from github.com/ggml-org/llama.cpp), then run this again.")
        return
    if gguf.exists():
        print(f"Hy-MT3: already there ({gguf})")
        return
    print("Hy-MT3: downloading the model (1.9 GB)...")
    download(HYMT_URL, gguf)
    print("Hy-MT3: ready")


def whisper() -> None:
    from faster_whisper import download_model

    size = {"large-v3": "about 3 GB", "small": "about 500 MB"}.get(config.WHISPER_MODEL, "a while")
    print(f"Whisper: getting {config.WHISPER_MODEL} ({size} the first time)...")
    path = download_model(config.WHISPER_MODEL)
    print(f"Whisper: ready ({path})")


TINY_SOURCE = ("https://github.com/dkaraush/tinyasr", "1aeee83863b9fd795a8b994965d379735dfdab67")
TINY_FILES = f"https://raw.githubusercontent.com/dkaraush/tinyasr/{TINY_SOURCE[1]}/models/"  # (the ones its library was made with)
TINY_SUMS = {"nl-sv-no-da-is-af.tzf": "f3953e13b986071c11fc333ae6d9ca973fc0a67e9364fb5203e4ac7082e8d234",  # (of the packed files)
             "silero_vad.onnx": "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13",
             "tinylid.bin": "3c5a84e8ef21c8245f07a9fe1f3ea2c0bf1366b2a2db7ecc26668d491ecf8e79"}


def tinyasr() -> None:
    from app import tiny_ear

    if all(f.exists() for f in (tiny_ear.LIB, tiny_ear.MODEL, tiny_ear.VAD, tiny_ear.LID)):
        print(f"TinyASR: already there ({tiny_ear.DIR})")
        return
    if not tiny_ear.LIB.exists() and not (shutil.which("cargo") and shutil.which("git")):
        print("TinyASR: skipped, its library is compiled here and that needs git and Rust (https://rustup.rs). Whisper listens without it.")
        return
    tiny_ear.DIR.mkdir(parents=True, exist_ok=True)
    with scratch("tinyasr-") as tmp:
        for name, want in TINY_SUMS.items():
            if (tiny_ear.DIR / name).exists():
                continue
            packed = Path(tmp) / (name + ".gz")
            download(TINY_FILES + packed.name, packed)
            data = packed.read_bytes()
            if hashlib.sha256(data).hexdigest() != want:
                raise RuntimeError(f"{packed.name} isn't the file that was expected")
            part = tiny_ear.DIR / (name + ".part")
            part.write_bytes(gzip.decompress(data))
            part.replace(tiny_ear.DIR / name)
        if not tiny_ear.LIB.exists():
            print("TinyASR: compiling its library (a minute or two)...")
            src = Path(tmp) / "src"
            git = ["git", "-C", str(src)]
            subprocess.run(["git", "init", "-q", str(src)], check=True)
            subprocess.run(git + ["sparse-checkout", "set", "--no-cone", "/src/", "/include/", "/Cargo.toml"], check=True)
            subprocess.run(git + ["fetch", "-q", "--depth", "1", "--filter=blob:none", *TINY_SOURCE], check=True)  # (not its 1 GB of models)
            subprocess.run(git + ["-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"], check=True)
            subprocess.run(["cargo", "rustc", "-q", "--release", "--lib", "--features", "c-api", "--crate-type", "cdylib"], cwd=src, check=True)
            part = tiny_ear.LIB.with_name(tiny_ear.LIB.name + ".part")
            shutil.copyfile(src / "target" / "release" / tiny_ear.LIB.name, part)
            part.replace(tiny_ear.LIB)
    print(f"TinyASR: ready ({tiny_ear.DIR})")


STEPS = {"opus": opus, "hymt": hymt, "whisper": whisper, "tinyasr": tinyasr}


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(line_buffering=True)  # our lines in order with pip's and the converter's
    names = argv or list(STEPS)
    bad = [n for n in names if n not in STEPS]
    if bad:
        print(__doc__)
        print("Unknown:", ", ".join(bad))
        return 2
    failed = []
    for n in names:
        try:
            STEPS[n]()
        except Exception as e:  # one model failing shouldn't stop the others
            print(f"{n}: failed: {e}")
            failed.append(n)
    shutil.rmtree(config.DATA_DIR / "tmp", ignore_errors=True)
    if failed:
        print("Not done:", ", ".join(failed), "- run this again later to retry.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
