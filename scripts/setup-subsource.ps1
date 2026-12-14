# Saves your SubSource key in .env (a third source of English subtitles) and checks that SubSource accepts it.
# The key isn't shown while you paste it. Get one (free) on subsource.net: your account's API page.
$ErrorActionPreference = 'Stop'
$envFile = Join-Path (Split-Path $PSScriptRoot) '.env'

Write-Host ''
Write-Host 'Paste your SubSource key and press Enter (nothing shows while you paste):' -ForegroundColor Cyan
$s = Read-Host -AsSecureString
$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
try { $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
if (-not $key) { Write-Host 'Nothing pasted; .env not changed.' -ForegroundColor Yellow; exit 1 }

# Check it with SubSource before saving (one search, no download).
try {
    Invoke-RestMethod 'https://api.subsource.net/api/v1/movies/search?searchType=imdb&imdb=tt5603140&type=series&season=1' `
        -Headers @{ 'X-API-Key' = $key; 'Accept' = 'application/json' } -TimeoutSec 30 | Out-Null
} catch {
    $code = $null; try { $code = [int]$_.Exception.Response.StatusCode } catch {}
    if ($code -eq 401 -or $code -eq 403) {
        Write-Host "SubSource didn't accept that key ($code). Check that you copied the whole key, then run this again." -ForegroundColor Red
        exit 1
    }
    Write-Host "Couldn't check the key with SubSource just now ($($_.Exception.Message)); saving it anyway." -ForegroundColor Yellow
}

$lines = @()
if (Test-Path $envFile) { $lines = @(Get-Content $envFile -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*SUBSOURCE_API_KEY\s*=' }) }
$lines += "SUBSOURCE_API_KEY=$key"
[IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding($false)))

Write-Host ''
Write-Host 'SubSource key saved in .env. You can close this tab now.' -ForegroundColor Green
