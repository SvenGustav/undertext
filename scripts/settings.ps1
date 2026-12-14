# undertext's settings: asks for the free subtitle-site and TMDB keys, checks them and restarts undertext.
$root = Split-Path $PSScriptRoot
$py = @((Join-Path $root 'python\python.exe'), (Join-Path $root '.venv\Scripts\python.exe')) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { Write-Host 'Run install.ps1 first.' -ForegroundColor Yellow; exit 1 }
& $py (Join-Path $root 'tools\settings.py')
