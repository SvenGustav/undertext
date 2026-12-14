# One-time setup: opus-mt-sv-en, which translates SVT's own Swedish subtitles.
# Same as: .venv\Scripts\python tools\setup_models.py opus   (see that file for what is downloaded)
& (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'tools\setup_models.py') opus
