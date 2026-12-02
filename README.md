# h264desk

[![license](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue.svg)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4.svg)](#requirements)
[![deps](https://img.shields.io/badge/deps-aiohttp%20only-success.svg)](requirements.txt)
[![transport](https://img.shields.io/badge/transport-WebSocket%20over%20443-informational.svg)](#how-it-works)

Your Windows desktop in a phone browser. H.264 from the GPU, decoded by WebCodecs,
carried over an ordinary WebSocket — so it goes through any tunnel, proxy or VPN.

> [!NOTE]
> There is no client app to install and no port to forward. You open a link and
> get your screen; the phone draws the cursor itself and sends taps and keys back.

## How it works

```mermaid
flowchart LR
    subgraph PC[Windows]
        D[ddagrab] --> E[h264_amf / nvenc / qsv]
        E --> F[ANNEX-B access units]
        H[WH_MOUSE_LL] --> C[cursor x,y,shape]
        I[SendInput]
    end
    subgraph NET[transport]
        T[cloudflared tunnel<br/>https + wss on 443]
    end
    subgraph PHONE[phone browser]
        V[VideoDecoder → canvas]
        G[touch, pinch, keyboard]
        K[locally drawn cursor]
    end
    F --> T --> V
    C --> T --> K
    G --> T --> I
```

Why it survives everything: the video is a normal WebSocket stream. No WebRTC, no
UDP, no STUN — nothing the network can negotiate away.

<details>
<summary><b>Why not VNC / WebRTC / Guacamole</b></summary>

| | h264desk | RustDesk | Guacamole | noVNC |
|---|---|---|---|---|
| phone browser, no install | yes | needs their server | yes | yes |
| hardware video codec | yes | yes | no | no |
| through any HTTP tunnel | yes | no | partly | partly |
| cursor drawn on the client | yes | native only | no | no |
| self-hosted, no account | yes | yes | yes | yes |

VNC ships pixel rectangles, Guacamole needs a Java stack, WebRTC gives up inside a
tunnel. That is the whole selection.
</details>

## Requirements

| | |
|---|---|
| OS | Windows 10 or 11, one interactive session |
| Python | 3.10+ |
| ffmpeg | a build with `ddagrab` and `h264_amf`/`h264_nvenc`/`h264_qsv` — the installer fetches one |
| GPU | any of AMD / NVIDIA / Intel; plain x264 works without one |
| network | outbound 443; nothing inbound |

## Install

```powershell
git clone https://github.com/dsadawq3/h264desk
cd h264desk
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The script creates the venv, installs `aiohttp`, downloads `cloudflared` and
(gasp) ffmpeg if it is missing, writes `config.json` with fresh secrets, registers
the elevated logon task `h264desk` and prints the link.

<details>
<summary><b>What it puts on the machine</b></summary>

| path | what |
|---|---|
| `.venv\` | Python environment, one dependency |
| `cloudflared.exe` | the tunnel client |
| `bin\ffmpeg\` | only if ffmpeg was not already on PATH |
| `config.json` | port, secret path, token, preset, encoder |
| scheduled task `h264desk` | starts at logon, elevated, hidden |

Nothing is written outside the project folder and the task list. To remove:
`Unregister-ScheduledTask h264desk` and delete the folder.
</details>

## Controls

| gesture | action |
|---|---|
| tap | click |
| one finger (absolute) | the pointer follows the finger, always |
| 🖱 (touchpad) | the finger moves the pointer instead of placing it — one screen of travel = one desktop width; tap clicks where the pointer stands, hold = right click |
| two fingers | scroll when zoomed out, pan with inertia when zoomed in |
| pinch | zoom 100–500 %, anchored between the fingers |
| two-finger tap | <kbd>Esc</kbd> |
| long press | right click |
| second tap, held | press and drag |
| ✥ | keep the left button down (blue frame = armed) |
| ⌨ | phone keyboard → the focused window |
| <kbd>Ctrl</kbd> <kbd>Alt</kbd> <kbd>⇧</kbd> <kbd>⊞</kbd> | sticky modifiers |
| bottom strip | panel, hides itself after 4.5 s |
| ⤢ | fit → 250 % → 450 % |
| ⚙ | screen 1/2, HD/Eco, language, clipboard both ways |

Interface languages: русский, English, 中文 — picked from the phone, switchable in ⚙.

## Input decisions

The phone sends raw JSON — `{"t":"d"|"m"|"u","x":..,"y":..,"s":scale}` — and
nothing else: no timers, no gesture bookkeeping. The PC decides what happened,
and the thresholds are learned instead of written down:

| decision | rule |
|---|---|
| tap | duration ~ N(mu, sd) and drift inside the measured finger noise |
| drag | drift > mu + 3 sd of that noise (in finger pixels, not screen pixels) |
| hold → right click | the point where `P(hold|t)` overtakes `P(tap|t)`, clamped to 500–900 ms |

Both Gaussians are updated after every confirmed tap, so a person who taps in
60 ms and a person who taps in 200 ms end up with different boundaries.

Touchpad mode sends `{"t":"rm","dx":..,"dy":..}` instead: the PC applies the
delta to the pointer it actually has (`GetCursorPos`), so the phone never needs
to know the absolute position — which is always one broadcast old and makes an
absolute jump land somewhere else.

```text
/health                           -> "model": {"tap_ms":110,"tap_sd":53,"drift_px":2.0,"drag_px":6.9,"hold_ms":500}
input_trace: true                 -> input_trace.jsonl, one decision per line
tools/input_sim.py                -> scripted stream, dry run, mouse untouched
```

## Chat with the agent

The ⚙ panel has one more link: **chat with the agent**. It opens a plain text
page for the running rhamz/opencode session — bubbles, a composer, a stop button,
polling a small JSON every 1–4 s.

No video, no canvas, no cursor: useful when all you need is to type a task from
the phone. `chat.py` proxies `GET /api/session/:id/message` and
`POST /api/session/:id/prompt` from the local agent (url and basic-auth password
are read from `~/.local/state/rhamz/service.json`), under the same secret path and
the same cookie as the desktop.

## Encoders

`encoder` in `config.json`. `auto` walks the list and keeps the first encoder that
stays alive; the winner is reported by `/health` and in the log.

```text
[enc] nvenc mon=0 (1920, 30, '6M')   ← no NVIDIA, dies at once
[enc] qsv   mon=0 (1920, 30, '6M')   ← no Intel iGPU, dies at once
[enc] amf   mon=0 (1920, 30, '6M')   ← this one runs
```

| value | encoder | notes |
|---|---|---|
| `auto` | walks `nvenc → qsv → amf → x264` | default |
| `nvenc` | `h264_nvenc` | `-preset p1 -tune ll` |
| `qsv` | `h264_qsv` | `-look_ahead 0 -async_depth 1` |
| `amf` | `h264_amf` | `-usage lowlatency` |
| `x264` | `libx264` | CPU, the safety net |

## Tunnels

Default is a quick tunnel: random hostname, changes on restart, the link lands in
`current_url.txt` and `url_history.log`.

Permanent address, once:

```powershell
cloudflared tunnel login
cloudflared tunnel create h264desk
cloudflared tunnel route dns h264desk desk.example.com
```

```json
{ "tunnel_mode": "named", "tunnel_name": "h264desk", "tunnel_hostname": "desk.example.com" }
```

## Security

Everything lives under a secret path, `https://host/<20 hex>/<32 hex>/`. `GET /` is a plain
404 — a scanner cannot tell what is listening.

- the link carries the token as a path segment, `/<secret>/<token>/`; the first
  visit trades it for an `HttpOnly` cookie and redirects to `/<secret>/`, so the
  token leaves the address bar and `Referer` for good;
- the cookie is an HMAC of the token, not the token;
- comparisons use `hmac.compare_digest`;
- anything without a valid key is answered with the **same plain 404** — wrong
  path, wrong token and a ban are indistinguishable, so a scanner has no oracle;
- 20 misses from one IP in 5 minutes → 10 minute ban, keyed by `CF-Connecting-IP`;
  coming back after it → 30 minutes, a third time within a day → 2 hours;
- IP rotation is ignored, because the address is not what spends the machine:
  12 missed requests a minute start a **tarpit** (each further one is answered up
  to 2 s later — the attacker holds sockets, we hold an `await sleep`), 60 a
  minute stop the answers for the rest of the minute, 150 a minute or 600 in
  10 minutes mean a real wave → new path, new token, new tunnel (at most once per
  30 minutes);
- a request that carries the token or the cookie is served **before** any of the
  above and clears that address's misses, so traffic from your own address
  (CGNAT, a shared office) cannot lock you out;
- localhost is never counted, so your own checks cannot lock you out either;
- the listener binds `127.0.0.1`, only the tunnel reaches it;
- one process per port (`Global\h264desk-<port>-singleton`).

Forgot the link, or fumbled it twenty times? It is on the PC, no password needed:

```powershell
python tools\relink.py            # the link as it is now
python tools\relink.py --unban    # clear every ban and miss
python tools\relink.py --rotate   # new path, token and tunnel
```

Both admin calls work from `127.0.0.1` only; from the tunnel they are a plain 404.

> [!WARNING]
> This protects you from scanners and from a leaked URL, not from someone you gave
> the link to. For that, put Cloudflare Access in front.

## Limits

<details>
<summary><b>What it does not do</b></summary>

- Windows only, one interactive session, one monitor per stream.
- H.264 over TCP has no congestion control: on a bad Wi-Fi it stutters where
  WebRTC would adapt. That is the price for working through any tunnel.
- No audio, no file transfer, no clipboard images, no multi-user.
- The lock screen and the UAC consent UI live on the secure desktop: `SendInput`
  cannot reach them and DDA does not capture them. Keep the session unlocked.
- <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Del</kbd> cannot be injected, by design.
- Quick-tunnel links are random and change on restart.
</details>

## Config

<details open>
<summary><b>config.json</b> (created by the installer, git-ignored)</summary>

| key | default | meaning |
|---|---|---|
| `port` | `8099` | loopback port |
| `path` | random | secret URL segment |
| `token` | random | access key |
| `ffmpeg` | `ffmpeg` | path or command name |
| `cloudflared` | `cloudflared.exe` | path |
| `monitor` | `0` | DDA output index, 0 = primary |
| `preset` | `hd` | `hd` = 1080p30/6M, `eco` = 720p20/3M |
| `encoder` | `auto` | see above |
| `tunnel` | `true` | `false` keeps it LAN-only |
| `tunnel_mode` | `quick` | `quick` or `named` |
| `idle_stop` | `12` | seconds before the encoder stops with no viewers |
| `input_trace` | `false` | write every input decision to `input_trace.jsonl` |

</details>

## Layout

```text
server.py      entry point: main loop, rotation wiring
webapp.py      routes + websocket (gate, input dispatch)
encoder.py     ffmpeg, GOP cache, viewers
tunnel.py      cloudflared quick / named
access.py      secret path, cookie, bans
hooks.py       cursor, focused window, local input
win32.py       SendInput, clipboard, DPI, structs
settings.py    CFG, presets, paths
static/js/     client modules (no bundler)
tools/         send.py, doctor.py, hook_probe.py
```

`ARCHITECTURE.md` has the dependency graph and the "one tap, one frame" walkthrough.

## Troubleshooting

| symptom | first thing to check |
|---|---|
| page does not open | `tools/doctor.py`; tunnel DNS takes up to a minute |
| opens, no picture | `[enc]` lines in `server.log` |
| picture, no input | elevated task? `SendInput` is blocked into higher-integrity windows |
| cursor stutters | `tools/hook_probe.py`, then the `localMoveUntil` window in the client |
| link died by itself | `[auth]` in the log — secrets were rotated |
| 404 everywhere, even with the link | not rotated: banned. `python tools\relink.py --unban` |

```powershell
.\.venv\Scripts\python.exe tools\doctor.py     # environment check
.\.venv\Scripts\python.exe tools\hook_probe.py # what the hooks see
```

## License

AGPL-3.0-or-later. If you run a modified copy as a network service, users must be
able to get its source; the ⚙ panel links back here for that reason (§13).

ffmpeg and cloudflared are not vendored. GPL builds of ffmpeg stay GPL — if you
redistribute them with this project, the distribution has to satisfy the GPL too.
