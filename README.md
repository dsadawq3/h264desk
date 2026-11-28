# h264desk

**Your Windows desktop in a phone browser — hardware H.264 over a plain WebSocket.**

No client app. No port forwarding. No WebRTC. Open a link, get your real desktop,
tap and type with the phone. Works with a VPN on either side, because all traffic
is ordinary HTTPS on 443.

```
              Windows                                    phone
┌──────────────────────────────┐            ┌───────────────────────────┐
│ ddagrab (Desktop Duplication)│            │ <canvas>                  │
│   └ h264_amf (Radeon VCE)    │            │   └ VideoDecoder (WebCodecs)│
│        └ Annex-B AUs ────────┼─ WebSocket ┼─►  fullscreen video       │
│ WH_MOUSE_LL ── cursor x/y/s ─┼────────────┼─►  cursor drawn locally   │
│ SendInput ◄── tap/keys ──────┼────────────┼──  touch, gestures, IME   │
└──────────────────────────────┘            └───────────────────────────┘
              cloudflared quick tunnel  →  https://<random>.trycloudflare.com
```

## Why another remote desktop

| | h264desk | RustDesk | Guacamole | noVNC |
|---|---|---|---|---|
| works from a phone **browser**, zero install | ✅ | ➖ web client needs their server | ✅ | ✅ |
| hardware video codec, no dirty-rect JPEG | ✅ | ✅ | ❌ | ❌ |
| survives any HTTP tunnel / CDN / VPN | ✅ | ❌ | ➖ | ➖ |
| cursor drawn on the client (no frame latency) | ✅ | ✅ (native) | ❌ | ❌ |
| self-hosted, no account | ✅ | ✅ | ✅ | ✅ |
| size | ~2k lines, one dep | huge | Java stack | small |

The interesting bit is the transport: **H.264 access units straight over a
WebSocket**, decoded with WebCodecs. That is why it goes through Cloudflare
Tunnels, corporate proxies and VPNs where WebRTC gives up — and why there is no
build step and no media server.

## Install (Windows 10/11, Python 3.10+)

```powershell
git clone https://github.com/dsadawq3/h264desk
cd h264desk
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The script creates a venv, installs `aiohttp`, downloads `cloudflared.exe`, writes
`config.json` with fresh secrets, registers the **h264desk** scheduled task
(elevated, at logon) and prints the link.

`ffmpeg` must be on `PATH` — you need a build with `ddagrab` and `h264_amf`
(the [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) essentials build has both).

Open the printed link on the phone. That's it.

## Using it

| gesture | action |
|---|---|
| tap | click |
| one finger drag | the pointer follows your finger, always |
| two fingers | scroll (zoomed out) / pan with inertia (zoomed in) |
| pinch | zoom 100–500%, anchored between your fingers |
| two-finger tap | Esc |
| long press | right click |
| second tap held | press and drag |
| ✥ button | hold the left button down (blue frame = armed) |
| ⌨ | phone keyboard → the focused window on the PC |
| Ctrl / Alt / ⇧ / ⊞ | sticky modifiers, so Ctrl+C, Alt+Tab, Win+R work |
| bottom strip | opens the panel; it hides itself after 4.5 s |
| ⤢ | zoom presets: fit → 250% → 450% |
| ⚙ | monitor 1/2, HD/Eco preset, phone clipboard → PC, PC clipboard → phone |

The cursor is drawn by the phone, not baked into the video: while your finger
moves it takes the position from the touch (zero latency), and network echoes
are ignored for 450 ms so it never snaps back. When the PC itself moves the
cursor it is eased, not teleported.

## How it stays cheap

* the encoder **only runs while somebody is watching** — it starts on connect and
  stops 12 s after the last viewer leaves;
* `dup_frames=0` on `ddagrab` means frames are only produced when the screen
  actually changes;
* at 1080p30 the Radeon encoder engine sits around 25%, the 3D engine stays idle;
* a viewer that joins mid-GOP gets the encoder restarted so a fresh IDR arrives
  immediately instead of a black screen.

## Security model (read this)

Everything lives under a **secret path**: `https://host/<20 hex>/`. `GET /` is a
plain 404, so a scanner cannot even tell what is listening.

* `?k=<token>` is exchanged for an `HttpOnly` cookie and the browser is
  redirected to the clean URL — the key never stays in the address bar, history
  or `Referer`;
* token comparison is `hmac.compare_digest`;
* 5 bad keys from one IP → 15-minute ban (`CF-Connecting-IP` is used, so a tunnel
  does not collapse everyone into `127.0.0.1`);
* 40 bad keys in 10 minutes → **both secrets are rotated and the tunnel is
  restarted**: the attacker's URL dies, a fresh one is appended to
  `url_history.log`;
* the listener binds `127.0.0.1` only; the outside world reaches it through the
  tunnel and nothing else;
* `Server:` header is stripped, the page title is neutral, no `/health` or
  `/static` outside the secret path;
* one process per machine (`Global\h264desk-singleton` mutex) — Windows would
  otherwise happily let two servers share one port.

What it does **not** protect you from: somebody you gave the link to. If you are
going to expose this for real, put **Cloudflare Access** (free) or a named tunnel
in front, and treat the link like a password.

## Limitations

* Windows only, one interactive session, one monitor per stream.
* H.264 over TCP has no congestion control — on a bad Wi-Fi it stutters where
  WebRTC would adapt. That is the price of working through any tunnel.
* No audio, no file transfer, no clipboard images.
* The lock screen and UAC consent UI live on the secure desktop: `SendInput`
  cannot reach them and DDA does not capture them. Keep the session unlocked;
  TightVNC/`tvnserver` is the usual fallback for that case.
* `Ctrl+Alt+Del` cannot be injected, by design.
* Quick-tunnel URLs are random and change on every restart.

## Config

`config.json` (created by the installer, **git-ignored**):

| key | meaning |
|---|---|
| `port` | loopback port, default 8099 |
| `path` | secret URL segment (20 hex) |
| `token` | access key (32 hex) |
| `monitor` | DDA output index, 0 = primary |
| `preset` | `hd` (1080p30, 6M) or `eco` (720p20, 3M) |
| `encoder` | `amf` with `x264` fallback |
| `tunnel` | `false` to keep it LAN-only |
| `idle_stop` | seconds before the encoder stops with no viewers |

## License

AGPL-3.0-or-later. If you run a modified version as a network service, users must
be able to get its source — the settings panel links here for that reason (§13).

`ffmpeg` and `cloudflared` are not bundled: the installer downloads
`cloudflared`, you supply `ffmpeg`. Note that GPL builds of ffmpeg (including
gyan's) are GPL-licensed; if you redistribute them together with this project,
the whole distribution must satisfy the GPL as well.
