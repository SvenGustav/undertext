# undertext installer for Windows 10/11. Installs or updates everything, and can be run again at any time.
#
# From the web (installs to %USERPROFILE%\undertext):
#   irm https://raw.githubusercontent.com/SvenGustav/undertext/main/install.ps1 | iex
# From a downloaded copy: double-click install.cmd, or run .\install.ps1 in the folder.
#
# What it does, asking first where it matters:
#   1. Python 3.11-3.13 and ffmpeg, from winget if they are missing
#   2. the Python packages, in .venv (the CUDA libraries too when there is an NVIDIA card)
#   3. .env from .env.example (Whisper on the CPU when there is no NVIDIA card)
#   4. the models: opus-mt, Hy-MT3 (NVIDIA only) and Whisper (tools\setup_models.py)
#   5. a task that starts the server in the background when you sign in (scripts\install-autostart.ps1)
#   6. a firewall rule so other devices on the home network can reach it (Windows asks for admin rights)
#   7. starts it and shows the address to open
#
# Options: -Dir <folder>  where to install from the web    -Port <n>     another port than 8000
#          -Update        get the newest version first      -Unattended   take the defaults, ask nothing
#          -NoModels  -NoAutostart  -NoFirewall  -NoStart   skip those steps
param(
    [string]$Dir,
    [int]$Port = 0,
    [switch]$Update,
    [switch]$Unattended,
    [switch]$NoModels,
    [switch]$NoAutostart,
    [switch]$NoFirewall,
    [switch]$NoStart,
    [string]$Source
)

$Repo = 'SvenGustav/undertext'
$TaskName = 'undertext server'

function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }
function Step($text) { Write-Host ''; Write-Host "== $text" -ForegroundColor Cyan }

function Ask($question, [bool]$default = $true) {
    if ($Unattended) { return $default }
    $hint = if ($default) { '[Y/n]' } else { '[y/N]' }
    $a = Read-Host "$question $hint"
    if (-not $a) { return $default }
    return $a.Trim().ToLower().StartsWith('y')
}

function Update-Path {
    # winget changes PATH for new windows only: read it again so this one sees what was just installed
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u"
}

function Get-Undertext($dest) {
    # The newest release, or the main branch if there is no release yet, unpacked over $dest.
    # .env, data\ and .venv are not in the download, so settings, caches and models are kept.
    $ProgressPreference = 'SilentlyContinue'
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("undertext-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force $tmp | Out-Null
    try {
        $zip = Join-Path $tmp 'undertext.zip'
        if ($Source -and (Test-Path $Source)) {
            Copy-Item $Source $zip
        } else {
            $urls = if ($Source) { @($Source) } else {
                @("https://github.com/$Repo/releases/latest/download/undertext-windows.zip",
                  "https://github.com/$Repo/archive/refs/heads/main.zip")
            }
            $got = $false
            foreach ($u in $urls) {
                try { Invoke-WebRequest $u -OutFile $zip -UseBasicParsing; $got = $true; Say "Downloaded $u"; break } catch { }
            }
            if (-not $got) { throw "Couldn't download undertext from GitHub. Check the internet connection and try again." }
        }
        Expand-Archive $zip -DestinationPath (Join-Path $tmp 'x') -Force
        $top = Get-ChildItem (Join-Path $tmp 'x') -Recurse -Filter main.py |
            Where-Object { $_.Directory.Name -eq 'app' } | Select-Object -First 1
        if (-not $top) { throw 'The download does not look like undertext.' }
        $src = $top.Directory.Parent.FullName
        Get-ChildItem $src -Recurse -File | Unblock-File
        New-Item -ItemType Directory -Force $dest | Out-Null
        robocopy $src $dest /E /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "Copying undertext into $dest failed (robocopy $LASTEXITCODE)." }
    } finally {
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    }
}

function Find-Python {
    # A real Python 3.11-3.14 (3.13 preferred). The "python" that only opens the Microsoft Store is skipped.
    $tries = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in '3.13', '3.12', '3.11', '3.14') { $tries += , @('py', "-$v") }
    }
    foreach ($c in 'python', 'python3') {
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if ($cmd) { $tries += , @($cmd.Source) }
    }
    foreach ($t in $tries) {
        $exe = $t[0]; $pre = @($t | Select-Object -Skip 1)
        try {
            $out = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2]); print(sys.executable)" 2>$null
        } catch { continue }
        if ($LASTEXITCODE -ne 0 -or -not $out) { continue }
        $out = @($out)
        $ver = [version]$out[0]
        if ($ver -ge [version]'3.11' -and $ver -lt [version]'3.15') { return $out[1].Trim() }
    }
    return $null
}

function Set-EnvValue($file, $name, $value) {
    $lines = [Collections.Generic.List[string]]([IO.File]::ReadAllLines($file))
    $done = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*$name\s*=") { $lines[$i] = "$name=$value"; $done = $true }
    }
    if (-not $done) { $lines.Add("$name=$value") }
    [IO.File]::WriteAllLines($file, $lines, (New-Object Text.UTF8Encoding($false)))
}

function Get-EnvValue($file, $name) {
    foreach ($l in [IO.File]::ReadAllLines($file)) { if ($l -match "^\s*$name\s*=(.*)$") { return $Matches[1].Trim() } }
    return ''
}

function Install-Undertext($root) {
    $ErrorActionPreference = 'Stop'
    Set-Location $root
    Say "undertext in $root" 'White'
    # Files that moved to scripts\ (or went) in 1.0.1: remove the copies an update left in the folder
    foreach ($f in 'start.ps1', 'start.sh', 'install-autostart.ps1', 'setup-subtitles.ps1', 'setup-subsource.ps1',
                   'setup-tmdb.ps1', 'get-hymt.ps1', 'get-translation-model.ps1',
                   'scripts\setup-subtitles.ps1', 'scripts\setup-subsource.ps1', 'scripts\setup-tmdb.ps1') {
        $old = Join-Path $root $f
        if ((Test-Path $old) -and (Test-Path (Join-Path $root 'scripts'))) { Remove-Item $old -Force }
    }

    Step 'Python'
    $python = Find-Python
    if (-not $python) {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            throw 'Python 3.13 is needed: install it from https://www.python.org/downloads/ (tick "Add to PATH"), then run this again.'
        }
        if (-not (Ask 'Python 3.13 is needed. Install it with winget now?')) { throw 'Python is needed: install Python 3.13, then run this again.' }
        winget install --id Python.Python.3.13 -e --scope user --silent --accept-package-agreements --accept-source-agreements
        Update-Path
        $python = Find-Python
        if (-not $python) { throw 'Python was installed but cannot be found yet: open a new PowerShell window and run this again.' }
    }
    Say "Using $python"

    Step 'ffmpeg'
    $wingetLinks = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $wingetLinks 'ffmpeg.exe'))) {
        $env:Path += ";$wingetLinks"
    }
    if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
        Say "Found $((Get-Command ffmpeg).Source)"
    } elseif ((Get-Command winget -ErrorAction SilentlyContinue) -and (Ask 'ffmpeg is needed for Whisper and IPTV. Install it with winget now?')) {
        winget install --id Gyan.FFmpeg -e --silent --accept-package-agreements --accept-source-agreements
        Update-Path
        if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { $env:Path += ";$wingetLinks" }
        if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Say 'ffmpeg was installed; it will be found after you sign in again.' 'Yellow' }
    } else {
        Say 'No ffmpeg: Whisper and IPTV need it. Get it from https://www.gyan.dev/ffmpeg/builds/ and put its bin folder on the PATH.' 'Yellow'
    }

    $gpu = $null
    if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
        try { $gpu = (& nvidia-smi '--query-gpu=name,memory.total' '--format=csv,noheader' 2>$null | Select-Object -First 1) } catch { }
    }

    Step 'Python packages (a few minutes the first time)'
    $venvPy = Join-Path $root '.venv\Scripts\python.exe'
    $works = $false
    if (Test-Path $venvPy) { try { $works = [bool](& $venvPy -c "print(1)" 2>$null) } catch { } }
    if ((Test-Path $venvPy) -and -not $works) {
        Say 'The old .venv no longer works (Python was moved or removed): making it again.' 'Yellow'
        Remove-Item -Recurse -Force (Join-Path $root '.venv')
    }
    if (-not (Test-Path $venvPy)) { & $python -m venv (Join-Path $root '.venv'); if ($LASTEXITCODE) { throw 'Could not create .venv' } }
    $req = if ($gpu) { 'requirements-gpu.txt' } else { 'requirements.txt' }
    & $venvPy -m pip install --upgrade --quiet --disable-pip-version-check pip
    & $venvPy -m pip install --quiet --disable-pip-version-check -r (Join-Path $root $req)
    if ($LASTEXITCODE) { throw 'Installing the Python packages failed (see above).' }
    Say "Installed ($req)"

    Step 'Settings (.env)'
    $envFile = Join-Path $root '.env'
    if (-not (Test-Path $envFile)) {
        Copy-Item (Join-Path $root '.env.example') $envFile
        if (-not $gpu) {
            Set-EnvValue $envFile 'WHISPER_DEVICE' 'cpu'
            Set-EnvValue $envFile 'WHISPER_COMPUTE_TYPE' 'int8'
        }
        Say 'Created .env'
    } else { Say 'Kept your .env' }
    if ($Port) { Set-EnvValue $envFile 'PORT' $Port }
    $p = Get-EnvValue $envFile 'PORT'; $port = if ($p) { [int]$p } else { 8000 }
    if ($gpu) { Say "NVIDIA card: $gpu (Whisper runs on it)" }
    else { Say 'No NVIDIA card found: light settings are on (a small Whisper model on the processor). Real subtitles and SVT''s own still work as usual.' 'Yellow' }

    if (-not $Unattended) {
        Step 'Subtitle sites and ratings'
        & $venvPy (Join-Path $root 'tools\settings.py') --install
    }

    if (-not $NoModels) {
        Step 'Models'
        $want = @()
        if (Ask 'Get the translation model for SVT''s Swedish subtitles (opus-mt, ~300 MB)?') { $want += 'opus' }
        if ($gpu -and (Ask 'Get Hy-MT3, the better translator (~2.7 GB)?')) { $want += 'hymt' }
        if (Ask "Get the Whisper model now rather than at the first programme that needs it ($(if ($gpu) { '~3 GB' } else { '~500 MB' }))?") { $want += 'whisper' }
        if ($want) { & $venvPy (Join-Path $root 'tools\setup_models.py') @want }
    }

    $task = $null
    if (-not $NoAutostart) {
        Step 'Start with Windows'
        if (Ask 'Start the server in the background whenever you sign in?') {
            & (Join-Path $root 'scripts\install-autostart.ps1')
            $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        }
    }

    if (-not $NoFirewall -and -not $Unattended) {
        Step 'Home network'
        $rule = Get-NetFirewallRule -DisplayName 'undertext' -ErrorAction SilentlyContinue
        if ($rule) { Say 'The firewall already lets the home network in.' }
        elseif (Ask "Let other devices on your home network reach port $port? (Windows asks for admin rights)") {
            $cmd = "New-NetFirewallRule -DisplayName 'undertext' -Direction Inbound -Protocol TCP -LocalPort $port -Action Allow -Profile Private"
            try {
                Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile', '-Command', $cmd
                Say 'Done (for networks set to Private: check that your home Wi-Fi is).'
            } catch { Say 'Skipped. Allow Python on private networks when Windows asks instead.' 'Yellow' }
        }
    }

    if (-not $NoStart -and $task) {
        Step 'Starting'
        if ($task.State -eq 'Running') {
            Stop-ScheduledTask -TaskName $TaskName
            for ($i = 0; $i -lt 30 -and (Get-ScheduledTask -TaskName $TaskName).State -eq 'Running'; $i++) { Start-Sleep 1 }
        }
        Start-ScheduledTask -TaskName $TaskName
        $info = $null
        for ($i = 0; $i -lt 60 -and -not $info; $i++) {
            Start-Sleep 2
            try { $info = Invoke-RestMethod "http://localhost:$port/api/info" -TimeoutSec 3 } catch { }
        }
        if ($info) {
            Say ''
            Say "undertext is running. Open this in any browser on your home network:  $($info.lan_url)" 'Green'
            if (-not $Unattended) { Start-Process "http://localhost:$port/" }
        } else {
            Say "The server didn't answer yet; see $root\data\server.log" 'Yellow'
        }
    } elseif (-not $NoStart) {
        Say ''
        Say "Ready. Start it with:  cd `"$root`"; .\scripts\start.ps1" 'Green'
    }

    Say ''
    Say 'Change the subtitle-site keys later with:  .\scripts\settings.ps1'
    Say 'Update later with:  .\install.ps1 -Update     Remove: .\scripts\install-autostart.ps1 -Remove, then delete the folder.'
}

# --- where to install --------------------------------------------------------------------------------
$here = $PSScriptRoot
$inside = $here -and (Test-Path (Join-Path $here 'app\main.py'))
$pass = @()
foreach ($k in 'Port') { if ($PSBoundParameters.ContainsKey($k)) { $pass += "-$k", $PSBoundParameters[$k] } }
foreach ($k in 'Unattended', 'NoModels', 'NoAutostart', 'NoFirewall', 'NoStart') { if ($PSBoundParameters[$k]) { $pass += "-$k" } }

if (-not $inside -or $Update) {
    # Run from the web, or asked to update: fetch undertext, then run the installer that came with it
    # (in a new PowerShell, so the newest installer runs and script policies don't stop it).
    $target = if ($inside) { $here } elseif ($Dir) { $Dir } else { Join-Path $HOME 'undertext' }
    Write-Host "Getting undertext into $target ..." -ForegroundColor Cyan
    Get-Undertext $target
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $target 'install.ps1') @pass
} else {
    Install-Undertext $here
}
