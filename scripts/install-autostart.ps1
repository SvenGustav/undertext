# Starts the subtitle server in the background every time you sign in to Windows
# (no window; log in data\server.log). Run once. To undo: .\scripts\install-autostart.ps1 -Remove
#
# Why "at sign-in" and not "at boot": the server runs as you (your files, your GPU), and a Microsoft Store
# Python can't run before a user has signed in anyway. If you want it up right after power-on, let Windows
# sign you in automatically, or don't shut down (sleep is fine: the server pauses with the PC and continues).
param([switch]$Remove, [switch]$NoMigrate)  # -NoMigrate: leave tasks with the old name alone
$ErrorActionPreference = 'Stop'
$name = 'undertext server'
$oldNames = if ($NoMigrate) { @() } else { @('SVT Sven Gustav server') }  # what the task was called before; replaced by this one

if ($Remove) {
    foreach ($n in @($name) + $oldNames) { Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue }
    Write-Host "Removed '$name'. (A running server keeps running until you sign out or end pythonw.exe.)"
    return
}

$root = Split-Path $PSScriptRoot  # the project folder
$pyw = @((Join-Path $root 'python\pythonw.exe'), (Join-Path $root '.venv\Scripts\pythonw.exe')) |
    Where-Object { Test-Path $_ } | Select-Object -First 1  # the setup's own Python, or install.ps1's .venv
if (-not $pyw) { throw 'Run .\install.ps1 first, to set up Python.' }
if (-not (Test-Path (Join-Path $root '.env'))) { Copy-Item (Join-Path $root '.env.example') (Join-Path $root '.env') }

foreach ($n in $oldNames) {
    if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $n -Confirm:$false
        Write-Host "Replaced the old task '$n'."
    }
}

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $pyw -Argument '-m app.serve' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -Priority 4 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "undertext: English subtitles for SVT Play and IPTV ($root). Log: data\server.log" -Force | Out-Null
Write-Host "Installed '$name': the server starts in the background whenever $user signs in."
Write-Host "Start it now: Start-ScheduledTask -TaskName '$name'"
