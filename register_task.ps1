# h264desk task registration — SPDX-License-Identifier: AGPL-3.0-or-later
$ErrorActionPreference = 'Stop'
$proj = $PSScriptRoot
$py = Join-Path $proj '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $py)) { throw "missing $py - run install.ps1 first" }

$user = "$env:USERDOMAIN\$env:USERNAME"

$action = New-ScheduledTaskAction -Execute $py -Argument "`"$proj\server.py`"" -WorkingDirectory $proj
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest

Register-ScheduledTask -TaskName 'h264desk' -Description 'h264desk: browser remote desktop (H.264 + SendInput)' `
    -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null

Start-ScheduledTask -TaskName 'h264desk'
Start-Sleep -Seconds 6
Get-ScheduledTask -TaskName 'h264desk' | Select-Object TaskName, State | Format-Table -AutoSize | Out-String
Get-Content (Join-Path $proj 'current_url.txt') -ErrorAction SilentlyContinue
