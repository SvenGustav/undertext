# Starts the undertext server in this window, so the TV, Xbox and phones can reach it on the home network.
# (install.ps1 does the full setup; this only creates the Python environment if it is missing.)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)  # the project folder

if (-not (Test-Path .venv)) {
    Write-Host 'Setting up Python environment (first run only)...'
    python -m venv .venv
    .\.venv\Scripts\python -m pip install --upgrade pip
    $req = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { 'requirements-gpu.txt' } else { 'requirements.txt' }
    .\.venv\Scripts\python -m pip install -r $req
}
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host 'Created .env - add your OpenSubtitles API key there.' }

$port = 8000
$envPort = Select-String -Path .env -Pattern '^\s*PORT\s*=\s*(\d+)' | Select-Object -First 1
if ($envPort) { $port = [int]$envPort.Matches[0].Groups[1].Value }

.\.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port $port
