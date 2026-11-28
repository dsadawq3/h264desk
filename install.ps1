# h264desk installer — SPDX-License-Identifier: AGPL-3.0-or-later
#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location $root

function Say($msg, $color = 'Gray') { Write-Host $msg -ForegroundColor $color }

Say "h264desk installer" 'Cyan'
Say "folder: $root"

# ---------------------------------------------------------------- python ----
$py = $null
foreach ($cand in @('py -3', 'python')) {
    try {
        $probe = & cmd /c "$cand -c `"import sys;print(sys.version_info[0]*100+sys.version_info[1])`"" 2>$null
        if ($probe -and [int]$probe -ge 310) { $py = $cand; break }
    } catch { }
}
if (-not $py) { throw "Python 3.10+ not found. Install it from https://python.org and tick 'Add to PATH'." }
Say "python: $py" 'Green'

# ------------------------------------------------------------------ venv ----
$venvPy = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    Say "creating venv..."
    & cmd /c "$py -m venv `"$root\.venv`""
}
& cmd /c "`"$venvPy`" -m pip install --quiet --upgrade pip"
& cmd /c "`"$venvPy`" -m pip install --quiet -r `"$root\requirements.txt`""
Say "python deps: ok" 'Green'

# -------------------------------------------------------------- cloudflared --
$cf = Join-Path $root 'cloudflared.exe'
if (-not (Test-Path $cf)) {
    Say "downloading cloudflared..."
    Invoke-WebRequest -Uri 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' `
        -OutFile $cf -UseBasicParsing
}
if ((Get-Item $cf).Length -lt 1MB) { throw "cloudflared.exe looks broken, delete it and retry." }
Say "cloudflared: ok" 'Green'

# ----------------------------------------------------------------- ffmpeg ----
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Say "WARNING: ffmpeg is not on PATH" 'Yellow'
    Say "  you need a build with ddagrab + h264_amf (gyan.dev 'essentials' has both)"
    Say "  put ffmpeg.exe on PATH, or set the full path in config.json -> ffmpeg"
} else {
    Say "ffmpeg: $((Get-Command ffmpeg).Source)" 'Green'
}

# ----------------------------------------------------------------- config ----
$cfgPath = Join-Path $root 'config.json'
if (-not (Test-Path $cfgPath)) {
    $hex = -join (1..72 | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
    $cfg = Get-Content (Join-Path $root 'config.example.json') -Raw | ConvertFrom-Json
    $cfg.path = $hex.Substring(0, 20)
    $cfg.token = $hex.Substring(20, 32)
    $cfg.cloudflared = $cf
    $cfg | ConvertTo-Json -Depth 5 | Set-Content $cfgPath -Encoding UTF8
    Say "config.json created with fresh secrets" 'Green'
} else {
    Say "config.json exists, keeping it" 'Green'
}

# ------------------------------------------------------------------- task ----
& (Join-Path $root 'register_task.ps1')

# ------------------------------------------------------------------- link ----
$urlFile = Join-Path $root 'current_url.txt'
$link = $null
for ($i = 0; $i -lt 45; $i++) {
    Start-Sleep -Seconds 2
    if (Test-Path $urlFile) {
        $cand = (Get-Content $urlFile -Raw).Trim()
        if ($cand -match '^https://') { $link = $cand; break }
    }
}

Say ""
if ($link) {
    Say "OPEN THIS ON YOUR PHONE:" 'Cyan'
    Say $link 'White'
    Say ""
    Say "(DNS for a fresh quick tunnel needs up to a minute; if it does not open, wait and retry)" 'DarkGray'
} else {
    Say "tunnel is still starting - the link lands in current_url.txt" 'Yellow'
    Say "log: $root\server.log"
}
