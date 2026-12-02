# How h264desk is put together

Six modules, one direction of dependencies. Nothing imports upwards, so you can
read any file and only look one level down.

```
                    server.py
        entry point, main loop, rotation wiring
                 │
     ┌───────────┼────────────┬─────────────┬────────────┐
     ▼           ▼            ▼             ▼            ▼
 webapp.py   encoder.py   tunnel.py    access.py    input.py
     │                                                          │
     └── chat.py  (proxies the agent API for the mobile chat page)
 routes, WS  ffmpeg+GOP   cloudflared  path, cookie, bans
     │           │            │             │
     ├───────────┴────────────┴─────────────┤
     ▼                                      ▼
 hooks.py                              settings.py
 cursor, focus, local input            CFG, presets, paths
     │
     ▼
 win32.py
 SendInput, clipboard, DPI, structs
```

## One tap, end to end

```
finger ──► app.js send({t:'click',x,y,seq})
             │  WebSocket text frame
             ▼
        webapp.Gate.accept()      seq newer?            no  ─► drop
             │ yes
             ▼
        webapp.apply()            activate window, SendInput click
             │
             ▼
        Windows moves the pointer
             │
        WH_MOUSE_LL (hooks.py)    HWND/cursor change, injected flag ignored
             │
             ▼
        server.cursor_loop()      60 Hz diff, only what changed
             │  {"t":"cur"} / {"t":"fg"}
             ▼
        app.js draws the cursor locally
```

## One frame, end to end

```
ddagrab (Desktop Duplication)        only on change, dup_frames=0
   └─ h264_amf / nvenc / qsv         hardware encoder, ladder from encoder_order()
        └─ annex-B pipe
             └─ encoder.Framer       cut at AUD, SPS/PPS glued to later IDRs
                  └─ Hub.push()      append to the GOP cache, fan out
                       ├─ client 1   binary frame: [1 byte key] + access unit
                       └─ client 2
Hub.catch_up(ws)                     new viewer starts at the last keyframe,
                                     no encoder restart needed
```

## One touchpad gesture, end to end

```
finger ──► gestures.padMove()      finger delta × pxScale()
             │  {"t":"rm","dx":..,"dy":..}        never an absolute point
             ▼
        webapp.apply()             win32.Input.move_by()
             │                     GetCursorPos → SendInput absolute
             ▼
        the real pointer moves by exactly that delta
             │
        meanwhile the phone moved its drawn arrow by the same delta
```

## Where the picture lives

`state.view()` returns the `visualViewport` rectangle, not `innerWidth/innerHeight`.
A phone keyboard shrinks the visual viewport only and fires no window resize, so
laying out against the layout viewport puts half the picture under the keyboard
and every tap lands on something else. `layout()` centres the canvas in that
rectangle, `clampPan()` clamps to it, and the panels are pushed up by `--below`.

## When someone guesses

Two shapes of attack, two different answers (`access.Auth`).

```
one address                       a botnet with rotating addresses
─────────────                     ─────────────────────────────────
20 misses / 5 min                 12 misses / min
  → 10 min ban                      → tarpit: each next one +0.25 s, max 2 s
  → 30 min on the next visit       60 / min
  → 2 h on the third                  → instant 404 for the rest of the minute
                                    150 / min or 600 / 10 min
                                      → new path, token and tunnel (once per 30 min)

a valid key ──► served before all of it, ban lifted, misses forgotten
```

Everything a stranger gets is the same plain 404, so the response never says
whether the path was right, the token was wrong or the address is banned. The
only difference he can measure is time, and that time is ours to give.

## Who decides what

| question | answered by |
|---|---|
| may this request in? | `access.Auth` + `webapp.dispatcher` |
| may this attempt in? | `access.Auth.gate()` — per-IP cooldown, then the IP-less budget |
| may this request in? | `webapp.dispatcher`: token segment or cookie |
| is the link still valid? | `access.cookie_value()` (HMAC of the token) |
| which encoder? | `encoder.encoder_order()` — auto walks nvenc → qsv → amf → x264 |
| is the encoder needed? | `encoder.Hub.start()` on connect, `schedule_idle()` 12 s after the last one |
| where is the cursor? | `hooks.Cursor` (hook) → `server.cursor_loop()` (push) |
| what is focused? | `hooks.Focus` (WinEvent) → same loop |
| may the phone talk to the agent? | `chat.py`, same cookie as the desktop |
| is a person at the PC? | `hooks.LocalUser` (injected flag ignored) |
| touchpad or absolute? | `state.st.pad` → `gestures.padMove()` (deltas) vs `sendMove()` (absolute) |
| where does the picture sit? | `state.view()` — the visual viewport, so the keyboard cannot cover it |
| rot or not? | `access.Auth.fail()` → `server.rotate()` → `tunnel` restart |

## Rules the code keeps

- **No module imports `server.py`.** Wiring is done there, not discovered.
- **`settings.CFG` is the only mutable config.** Rotating secrets mutates it and
  writes the file in the same place (`access.new_secrets`).
- **Win32 never leaks upwards.** Nothing outside `win32.py` and `hooks.py` touches
  ctypes, so a bug in injection is always in one of two files.
- **The encoder has no idea who is watching.** It pushes into `Hub`, and `Hub`
  decides about clients, GOP cache and idle stop.

## Where to look when something breaks

| symptom | first file |
|---|---|
| page does not open, 403/404 | `access.py`, `webapp.dispatcher` |
| opens, but no picture | `encoder.py`, the `[enc]` lines in `server.log` |
| picture but no input | `webapp.apply`, then `win32.Input` |
| cursor jumps or lags | `hooks.py`, then `app.js` `localMoveUntil` |
| picture sits behind the keyboard | `state.view()`, the visualViewport listeners in `main.js` |
| saved tunnel link answers 530 | `tunnel.pid` — the process that issued it is gone |
| 404 with the right link | banned: `python tools\relink.py --unban` |
| link dies on its own | `access.Auth` rotated the secrets (see `[auth]` in the log) |
