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
# Needs ddagrab + h264_amf / h264_nvenc / h264_qsv. gyan.dev 'essentials' has all
# three, so download it when nothing usable is on PATH.
$ffmpegPath = $null
$onPath = Get-Command ffmpeg -ErrorAction SilentlyContinue
if ($onPath) {
    $ffmpegPath = $onPath.Source
    Say "ffmpeg: $ffmpegPath" 'Green'
} else {
    Say "ffmpeg not found, downloading gyan.dev essentials (~90 MB)..."
    $bin = Join-Path $root 'bin'
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    $zip = Join-Path $env:TEMP 'h264desk-ffmpeg.zip'
    try {
        Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' `
            -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath $bin -Force
    } finally {
        Remove-Item $zip -ErrorAction SilentlyContinue
    }
    $exe = Get-ChildItem $bin -Recurse -Filter 'ffmpeg.exe' | Select-Object -First 1
    if (-not $exe) { throw "ffmpeg download failed; grab a build from https://www.gyan.dev/ffmpeg/builds/" }
    $ffmpegPath = $exe.FullName
    Say "ffmpeg: $ffmpegPath" 'Green'
}

# ----------------------------------------------------------------- config ----
$cfgPath = Join-Path $root 'config.json'
if (-not (Test-Path $cfgPath)) {
    $hex = -join (1..72 | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
    $cfg = Get-Content (Join-Path $root 'config.example.json') -Raw | ConvertFrom-Json
    $cfg.path = $hex.Substring(0, 20)
    $cfg.token = $hex.Substring(20, 32)
    $cfg.cloudflared = $cf
    $cfg.ffmpeg = $ffmpegPath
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
for ($i = 0; $i -lt 60; $i++) {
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
    Say "(a fresh quick tunnel needs up to a minute for DNS; if it does not open, wait and retry)" 'DarkGray'
} else {
    Say "tunnel is still starting - the link lands in current_url.txt" 'Yellow'
    Say "log: $root\server.log"
}
$cfgNow = Get-Content $cfgPath -Raw | ConvertFrom-Json
if ($cfgNow.tunnel_mode -ne 'named') {
    Say ""
    Say "want a permanent address instead of a random one?" 'DarkGray'
    Say "  cloudflared tunnel login" 'DarkGray'
    Say "  cloudflared tunnel create h264desk" 'DarkGray'
    Say "  cloudflared tunnel route dns h264desk desk.example.com" 'DarkGray'
    Say "then set tunnel_mode=named, tunnel_name=h264desk, tunnel_hostname=desk.example.com in config.json" 'DarkGray'
}
