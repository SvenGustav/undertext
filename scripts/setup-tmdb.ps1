# Saves your TMDB key in .env (used for ratings and themed rows) and checks that TMDB accepts it.
# The key isn't shown while you paste it. Get one (free) at https://www.themoviedb.org/settings/api.
# Either kind works: the short "API Key" or the long "API Read Access Token".
$ErrorActionPreference = 'Stop'
$envFile = Join-Path (Split-Path $PSScriptRoot) '.env'

Write-Host ''
Write-Host 'Paste your TMDB key and press Enter (nothing shows while you paste):' -ForegroundColor Cyan
$s = Read-Host -AsSecureString
$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
try { $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
if (-not $key) { Write-Host 'Nothing pasted; .env not changed.' -ForegroundColor Yellow; exit 1 }

# Check it with TMDB before saving.
$ok = $false
try {
    if ($key.Length -gt 60) {
        Invoke-RestMethod 'https://api.themoviedb.org/3/configuration' -Headers @{ Authorization = "Bearer $key" } -TimeoutSec 20 | Out-Null
    } else {
        Invoke-RestMethod "https://api.themoviedb.org/3/configuration?api_key=$key" -TimeoutSec 20 | Out-Null
    }
    $ok = $true
} catch {
    Write-Host "TMDB didn't accept that key: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Check that you copied the whole key, then run this again.'
    exit 1
}

$lines = @()
if (Test-Path $envFile) { $lines = @(Get-Content $envFile -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*TMDB_API_KEY\s*=' }) }
$lines += "TMDB_API_KEY=$key"
[IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding($false)))

Write-Host ''
Write-Host 'TMDB key works and is saved in .env. You can close this tab now.' -ForegroundColor Green
