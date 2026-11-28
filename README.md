# h264desk

A Windows desktop in a phone browser. Open a link, get your screen, tap and type.
No client app, no port forwarding, no WebRTC — just H.264 over a WebSocket, so it
works through any tunnel, proxy or VPN.

```
Windows                                         phone
ddagrab ──> h264_amf/nvenc/qsv ──> access units ──WebSocket──> WebCodecs ──> canvas
WH_MOUSE_LL ──> cursor x/y/shape ─────────────────────────────> cursor drawn locally
SendInput <── tap, drag, pinch, keys ──────────────────────────  touch + IME
```

## Why this one

Most browser remotes either ship raw pixel rectangles (VNC), need a Java stack
(Guacamole) or need WebRTC, which dies the moment it has to go through a tunnel.
Here the phone decodes a real H.264 stream with WebCodecs and the transport is a
plain WebSocket — that is the whole trick, and it is why the VPN does not matter.

| | h264desk | RustDesk | Guacamole | noVNC |
|---|---|---|---|---|
| phone browser, nothing to install | yes | needs their server for web | yes | yes |
| hardware video codec | yes | yes | no | no |
| survives any HTTP tunnel / VPN | yes | no | partly | partly |
| cursor drawn on the client | yes | yes (native) | no | no |
| self-hosted, no account | yes | yes | yes | yes |
| size | ~2k lines, one dependency | large | Java stack | small |

## Install

Windows 10/11, Python 3.10+, admin PowerShell.

```powershell
git clone https://github.com/dsadawq3/h264desk
cd h264desk
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The script does everything: venv, `aiohttp`, `cloudflared.exe`, **ffmpeg** (if it
is not on PATH it downloads a gyan.dev build with `ddagrab` + AMF/NVENC/QSV),
a `config.json` with fresh secrets, the elevated logon task `h264desk`, and then
prints the link.

Open the link on the phone. A fresh quick tunnel needs up to a minute before DNS
answers, so if it does not load at once, wait and retry.

## Encoders

`encoder` in `config.json`:

| value | what happens |
|---|---|
| `auto` (default) | tries `nvenc` → `qsv` → `amf` → `x264`, keeps the first one that stays alive |
| `nvenc` | NVIDIA, `-preset p1 -tune ll` |
| `qsv` | Intel Quick Sync, low-latency settings |
| `amf` | AMD, `-usage lowlatency` |
| `x264` | CPU only, the safety net |

The active encoder is reported by `/health` and in the server log, so nobody has
to guess which GPU did the work.

## Tunnels

Quick tunnel is the default: random hostname, changes on every restart, the link
lands in `current_url.txt` and `url_history.log`.

Permanent hostname, one time:

```powershell
cloudflared tunnel login
cloudflared tunnel create h264desk
cloudflared tunnel route dns h264desk desk.example.com
```

then in `config.json`:

```json
{ "tunnel_mode": "named", "tunnel_name": "h264desk", "tunnel_hostname": "desk.example.com" }
```

## Controls

| gesture | action |
|---|---|
| tap | click |
| one finger | the pointer follows the finger, always |
| two fingers | scroll when zoomed out, pan with inertia when zoomed in |
| pinch | zoom 100–500 %, anchored between the fingers |
| two-finger tap | Esc |
| long press | right click |
| second tap, held | press and drag |
| ✥ | keep the left button down (blue frame = armed) |
| ⌨ | phone keyboard, text goes to the focused window |
| Ctrl / Alt / ⇧ / ⊞ | sticky modifiers, so Ctrl+C, Alt+Tab, Win+R work |
| bottom strip | panel, hides itself after 4.5 s |
| ⤢ | fit → 250 % → 450 % |
| ⚙ | screen 1/2, HD/Eco, language, clipboard both ways |

UI languages: Russian, English, 中文. Detected from the phone, switchable in ⚙.

## How it stays cheap

- the encoder runs only while someone is watching: it starts on connect and stops
  12 s after the last viewer leaves (`idle_stop`);
- `dup_frames=0` means frames are produced only when the screen changes;
- at 1080p30 a Radeon encoder engine sits around 25 %, the 3D engine stays idle;
- a viewer joining mid-GOP gets a fresh IDR instead of a black screen.

## Security

Everything lives under a secret path, `https://host/<20 hex>/`. `GET /` is a
plain 404, so a scanner cannot even tell what is listening.

- `?k=<token>` is traded for an `HttpOnly` cookie and the browser is redirected to
  the clean URL — the key never stays in history or `Referer`;
- the cookie is an HMAC of the token, not the token itself;
- comparison is `hmac.compare_digest`;
- 20 bad keys from one IP in 5 minutes → 10 minute ban (per `CF-Connecting-IP`,
  so a tunnel does not collapse everyone into localhost);
- 150 misses a minute or 600 in 10 minutes → both secrets and the tunnel are
  rotated; the old link dies, the new one is appended to `url_history.log`;
- localhost is never counted, so your own checks cannot lock you out;
- the listener binds `127.0.0.1`; only the tunnel reaches it;
- one process per machine (`Global\h264desk-singleton`), because Windows would
  otherwise let two servers share the port.

This protects you from scanners and from a leaked URL. It does not protect you
from someone you gave the link to — for that, put Cloudflare Access in front.

## Known limits

- Windows only, one interactive session, one monitor per stream.
- H.264 over TCP has no congestion control: on bad Wi-Fi it stutters where WebRTC
  would adapt. That is the price for working through any tunnel.
- No audio, no file transfer, no clipboard images, no multi-user.
- The lock screen and the UAC consent UI live on the secure desktop: `SendInput`
  cannot reach them and DDA does not capture them. Keep the session unlocked.
- `Ctrl+Alt+Del` cannot be injected, by design.

## Config

`config.json` is created by the installer and git-ignored.

| key | meaning |
|---|---|
| `port` | loopback port, 8099 |
| `path` | secret URL segment |
| `token` | access key |
| `ffmpeg` | path to ffmpeg.exe or just `ffmpeg` |
| `cloudflared` | path to cloudflared.exe |
| `monitor` | DDA output index, 0 = primary |
| `preset` | `hd` (1080p30, 6M) or `eco` (720p20, 3M) |
| `encoder` | `auto` / `nvenc` / `qsv` / `amf` / `x264` |
| `tunnel` | `false` keeps it LAN-only |
| `tunnel_mode` | `quick` or `named` |
| `idle_stop` | seconds before the encoder stops with no viewers |

## License

AGPL-3.0-or-later. If you run a modified copy as a network service, users must be
able to get its source — the ⚙ panel links back here for that reason (§13).

`ffmpeg` and `cloudflared` are not vendored: cloudflared is downloaded by the
installer, ffmpeg is either yours or downloaded as well. GPL builds of ffmpeg
(including gyan.dev) stay GPL; if you redistribute them with this project, the
whole distribution has to satisfy the GPL too.
