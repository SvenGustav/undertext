# One-time setup: Tencent Hy-MT3 1.8B, the better Swedish -> English translator (needs an NVIDIA card).
# Same as: .venv\Scripts\python tools\setup_models.py hymt   (see that file for what is downloaded)
& (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'tools\setup_models.py') hymt
