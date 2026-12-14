"""Download Helsinki-NLP/opus-mt-sv-en and convert it for CTranslate2 (run by tools/setup_models.py).

Usage: python convert_opus.py <download folder> <output folder>
"""
import sys, shutil
from pathlib import Path
from huggingface_hub import snapshot_download
import ctranslate2
src = Path(sys.argv[1]); out = Path(sys.argv[2])
snapshot_download("Helsinki-NLP/opus-mt-sv-en", local_dir=src,
                  allow_patterns=["config.json", "generation_config.json", "pytorch_model.bin", "source.spm", "target.spm", "vocab.json", "tokenizer_config.json", "README.md"])
ctranslate2.converters.TransformersConverter(str(src)).convert(str(out), quantization="int8_float16", force=True)
for f in ("source.spm", "target.spm", "README.md"):
    shutil.copy(src / f, out / f)
print("converted to", out, [p.name for p in out.iterdir()])
