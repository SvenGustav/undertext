# Put your subtitle-site keys into .env, restart the server, and show whether they work.
#   .\scripts\setup-subtitles.ps1
# Press Enter on a question to keep what is already there. The password is typed hidden.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot  # the project folder
$envFile = Join-Path $root '.env'
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $root '.env.example') $envFile }
$lines = [System.Collections.Generic.List[string]]([IO.File]::ReadAllLines($envFile))

function Get-EnvValue($name) {
    foreach ($l in $lines) { if ($l -match "^\s*$name\s*=(.*)$") { return $Matches[1].Trim() } }
    return ''
}
function Set-EnvValue($name, $value) {
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*$name\s*=") { $lines[$i] = "$name=$value"; return }
    }
    $lines.Add("$name=$value")
}
function Read-Setting($name, $prompt, [switch]$Secret) {
    $old = Get-EnvValue $name
    $shown = if (-not $old) { 'not set' } elseif ($Secret) { 'set' } else { $old }
    if ($Secret) {
        $s = Read-Host "$prompt [$shown]" -AsSecureString
        $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
        try { $v = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
    } else {
        $v = Read-Host "$prompt [$shown]"
    }
    if ($v) { Set-EnvValue $name $v.Trim() }
}

Write-Host ''
Write-Host 'OpenSubtitles (free): sign up at https://www.opensubtitles.com, then "New consumer" at'
Write-Host 'https://www.opensubtitles.com/en/consumers and copy its API key. With your username and'
Write-Host 'password as well you get 20 downloads a day instead of 5. No paid plan is needed.'
Read-Setting 'OPENSUBTITLES_API_KEY' 'OpenSubtitles API key'
Read-Setting 'OPENSUBTITLES_USERNAME' 'OpenSubtitles username'
Read-Setting 'OPENSUBTITLES_PASSWORD' 'OpenSubtitles password' -Secret
Write-Host ''
Write-Host 'SubDL (free): sign up at https://subdl.com, then copy the API key from https://subdl.com/panel/api'
Read-Setting 'SUBDL_API_KEY' 'SubDL API key'

[IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding($false)))
Write-Host ''
Write-Host 'Saved in .env. Restarting the server...'

$task = Get-ScheduledTask -TaskName 'undertext server', 'SVT Sven Gustav server' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($task) {
    Stop-ScheduledTask -TaskName $task.TaskName
    # Wait until the old server has really exited: a start while it is still stopping is ignored.
    for ($i = 0; $i -lt 30 -and (Get-ScheduledTask -TaskName $task.TaskName).State -eq 'Running'; $i++) { Start-Sleep 1 }
    Start-ScheduledTask -TaskName $task.TaskName
} else {
    Write-Host 'No startup task found: stop and start .\scripts\start.ps1 yourself.'
}

$port = Get-EnvValue 'PORT'; if (-not $port) { $port = 8000 }
$info = $null
for ($i = 0; $i -lt 45 -and -not ($info -and $info.opensubtitles.checked -and $info.subdl.checked); $i++) {
    Start-Sleep 2
    try { $info = Invoke-RestMethod "http://localhost:$port/api/info" -TimeoutSec 3 } catch { $info = $null }
}
if (-not $info) { Write-Host "The server didn't answer; see data\server.log."; exit 1 }

function Show-Site($label, $st) {
    if (-not $st.enabled) { Write-Host "  $label : not set up" }
    elseif ($st.ok) {
        $more = ''
        if ($st.logged_in) { $more = " (logged in, $($st.remaining_downloads) downloads left today)" }
        elseif ($label -eq 'OpenSubtitles') { $more = ' (not logged in: 5 downloads a day)' }
        Write-Host "  $label : works$more" -ForegroundColor Green
        if ($st.error) { Write-Host "    $($st.error)" -ForegroundColor Yellow }
    } else { Write-Host "  $label : $($st.error)" -ForegroundColor Red }
}
Write-Host ''
Show-Site 'OpenSubtitles' $info.opensubtitles
Show-Site 'SubDL' $info.subdl
Write-Host ''
Write-Host 'Real subtitles are now used first whenever one matches the episode; Whisper fills in the rest.'
