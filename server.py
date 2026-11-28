#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 h264desk contributors
"""h264desk — a Windows desktop in a phone browser.

Flow:
    ddagrab grabs the screen, h264_amf encodes it, access units go over one
    WebSocket, the phone decodes them with WebCodecs and paints a canvas.
    A WH_MOUSE_LL hook reports where the cursor is, so the phone draws it by
    itself. Touch and keys come back as JSON and are injected with SendInput.

All Win32 calls live in win32.py. This file only decides who may connect, when
the encoder runs and what each message does.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import sys
import time
from collections import deque
from pathlib import Path

from aiohttp import WSMsgType, web

import win32 as w32

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
PRESETS = {"hd": (1920, 30, "6M"), "eco": (1280, 20, "3M")}
NO_WINDOW = 0x08000000
LOCAL_IPS = {"127.0.0.1", "::1", ""}


def _log_to_file_if_headless() -> None:
    # pythonw.exe has no stdout; write the log somewhere instead of losing it.
    if sys.stdout is None or sys.stderr is None:
        stream = open(ROOT / "server.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


_log_to_file_if_headless()


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #

def save_config(cfg: dict | None = None) -> None:
    CONFIG.write_text(json.dumps(cfg or CFG, indent=2), encoding="utf-8")


def load_config() -> dict:
    cfg = {"port": 8099, "path": secrets.token_hex(10), "token": secrets.token_hex(16),
           "ffmpeg": "ffmpeg", "cloudflared": str(ROOT / "cloudflared.exe"),
           "monitor": 0, "preset": "hd", "encoder": "auto", "tunnel": True, "idle_stop": 12,
           "tunnel_mode": "quick", "tunnel_name": "", "tunnel_hostname": ""}
    stored = {}
    if CONFIG.exists():
        try:
            stored = json.loads(CONFIG.read_text(encoding="utf-8"))
            cfg.update(stored)
        except Exception as exc:  # noqa: BLE001
            print(f"[cfg] {CONFIG.name} ignored: {exc}", file=sys.stderr)
    if not (stored.get("path") and stored.get("token")):
        save_config(cfg)          # first start, or a config from an older version
    return cfg


CFG = load_config()


def single_instance() -> bool:
    # Windows allows two sockets on one port when SO_REUSEADDR is set, so check
    # by name instead: a second copy exits on its own.
    handle = w32.kernel32.CreateMutexW(None, False, "Global\\h264desk-singleton")
    return bool(handle) and w32.ctypes.get_last_error() != 183


# --------------------------------------------------------------------------- #
# H.264 framing
# --------------------------------------------------------------------------- #

class Framer:
    """Cuts the h264 pipe into access units.

    ffmpeg writes one AUD before every frame, so a new frame starts at an AUD
    that follows slice data. SPS/PPS are remembered and glued to later IDRs,
    otherwise a viewer that connects late cannot decode.
    """

    LIMIT = 8 * 1024 * 1024

    def __init__(self) -> None:
        self.buf = bytearray()
        self.sps = self.pps = b""

    @staticmethod
    def _nals(buf: bytearray) -> list[tuple[int, int]]:
        found, i = [], 0
        while True:
            j = buf.find(b"\x00\x00\x01", i)
            if j < 0 or j + 3 >= len(buf):
                return found
            found.append((j, buf[j + 3] & 0x1F))
            i = j + 3

    def feed(self, data: bytes) -> list[tuple[bytes, bool]]:
        self.buf += data
        if len(self.buf) > self.LIMIT:
            print("[enc] framer overflow, resync", file=sys.stderr)
            self.buf.clear()
            return []

        nals = self._nals(self.buf)
        units: list[tuple[bytes, bool]] = []
        start, has_slice = 0, False
        for idx, (pos, kind) in enumerate(nals[:-1]):     # last NAL may be partial
            if kind == 9 and has_slice:
                units.append(self._seal(bytes(self.buf[start:pos])))
                start, has_slice = pos, False
                continue
            has_slice = has_slice or kind in (1, 5)
            if kind in (7, 8):
                end = nals[idx + 1][0] if idx + 1 < len(nals) else len(self.buf)
                if kind == 7:
                    self.sps = bytes(self.buf[pos:end])
                else:
                    self.pps = bytes(self.buf[pos:end])
        del self.buf[:start]
        return units

    def _seal(self, chunk: bytes) -> tuple[bytes, bool]:
        has_idr = has_sps = False
        i = 0
        while True:
            j = chunk.find(b"\x00\x00\x01", i)
            if j < 0 or j + 3 >= len(chunk):
                break
            kind = chunk[j + 3] & 0x1F
            has_idr = has_idr or kind == 5
            has_sps = has_sps or kind == 7
            i = j + 3
        if has_idr and not has_sps and self.sps and self.pps:
            chunk = self.sps + self.pps + chunk
        return chunk, has_idr

    def drain(self) -> list[tuple[bytes, bool]]:
        if not self.buf:
            return []
        chunk = bytes(self.buf)
        self.buf = bytearray()
        return [self._seal(chunk)]


# --------------------------------------------------------------------------- #
# encoder and viewers
# --------------------------------------------------------------------------- #

def encoder_cmd(kind: str) -> list[str]:
    width, fps, bitrate = PRESETS[HUB.preset]
    source = f"ddagrab=output_idx={HUB.monitor}:framerate={fps}:draw_mouse=0:dup_frames=0"
    vf = "hwdownload,format=bgra"
    if width < 1920:
        vf += f",scale={width}:-2:flags=fast_bilinear"
    rate = ["-b:v", bitrate, "-maxrate", bitrate, "-bufsize", "1M", "-g", str(fps), "-bf", "0"]
    if kind == "amf":
        codec = ["-c:v", "h264_amf", "-usage", "lowlatency", "-quality", "speed",
                 "-rc", "cbr", *rate, "-profile:v", "main", "-latency", "1"]
    elif kind == "nvenc":
        codec = ["-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ll", "-rc", "cbr",
                 *rate, "-profile:v", "main", "-delay", "0", "-zerolatency", "1"]
    elif kind == "qsv":
        codec = ["-c:v", "h264_qsv", "-preset", "veryfast", "-look_ahead", "0",
                 "-async_depth", "1", *rate, "-profile:v", "main"]
    else:
        codec = ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                 "-profile:v", "main", *rate,
                 "-x264-params", f"aud=1:keyint={fps}:bframes=0:scenecut=0"]
    return [CFG["ffmpeg"], "-hide_banner", "-loglevel", "warning",
            "-f", "lavfi", "-i", source, "-vf", vf, *codec, "-f", "h264", "pipe:1"]


def encoder_order() -> list[str]:
    """`encoder` in config: auto | amf | nvenc | qsv | x264.

    "auto" tries the hardware encoders in the usual order and keeps the first one
    that stays alive, so nobody has to edit code for their GPU.
    """
    want = str(CFG.get("encoder", "auto")).lower()
    if want in ("amf", "nvenc", "qsv", "x264"):
        return [want] if want == "x264" else [want, "x264"]
    return ["nvenc", "qsv", "amf", "x264"]


class Hub:
    """Viewers, and the encoder that only exists while they are connected."""

    def __init__(self) -> None:
        self.clients: dict[web.WebSocketResponse, bool] = {}
        self.preset = str(CFG.get("preset", "hd"))
        self.monitor = int(CFG.get("monitor", 0))
        self.kind = str(CFG.get("encoder", "amf"))
        self.frames = 0
        self.key_at = 0.0
        self.restarted_at = 0.0
        self.task: asyncio.Task | None = None
        self.idle: asyncio.Task | None = None

    def info(self) -> dict:
        return {"preset": self.preset, "monitor": self.monitor,
                "fps": PRESETS[self.preset][1], "encoder": self.kind}

    async def push(self, unit: tuple[bytes, bool]) -> None:
        data, key = unit
        self.frames += 1
        if key:
            self.key_at = time.monotonic()
        payload = bytes([int(key)]) + data
        for ws in list(self.clients):
            try:
                await ws.send_bytes(payload)
            except Exception:  # noqa: BLE001
                self.clients.pop(ws, None)

    async def broadcast(self, msg: dict) -> None:
        text = json.dumps(msg)
        for ws in list(self.clients):
            try:
                await ws.send_str(text)
            except Exception:  # noqa: BLE001
                self.clients.pop(ws, None)

    def start(self) -> None:
        if self.idle and not self.idle.done():
            self.idle.cancel()
            self.idle = None
        if not (self.task and not self.task.done()):
            self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task, self.task = self.task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def restart(self) -> None:
        await self.stop()
        if self.clients:
            self.start()

    def schedule_idle(self) -> None:
        # Nothing to encode when nobody watches: stop after idle_stop seconds.
        if self.idle and not self.idle.done():
            self.idle.cancel()

        async def later() -> None:
            try:
                await asyncio.sleep(float(CFG.get("idle_stop", 12)))
            except asyncio.CancelledError:
                return
            if not self.clients:
                print("[enc] idle, stopped", flush=True)
                await self.stop()

        self.idle = asyncio.create_task(later())

    def want_keyframe(self) -> None:
        # A second viewer joining in the middle of a GOP would see nothing until
        # the next IDR, which on a still desktop can take a long time. Restart
        # the encoder so a fresh keyframe goes out at once.
        now = time.monotonic()
        if not self.clients or not (self.task and not self.task.done()):
            return
        if now - self.key_at < 1.5 or now - self.restarted_at < 3.0:
            return
        self.restarted_at = now
        print("[enc] no recent keyframe, restarting", flush=True)
        asyncio.create_task(self.restart())

    async def _run(self) -> None:
        order = encoder_order()
        attempt = 0
        while True:
            kind = order[min(attempt, len(order) - 1)]
            started = time.monotonic()
            print(f"[enc] {kind} mon={self.monitor} {PRESETS[self.preset]}", flush=True)
            proc = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    *encoder_cmd(kind), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE, stdin=asyncio.subprocess.DEVNULL,
                    creationflags=NO_WINDOW)
                self.kind = kind            # what actually runs, for /health and the UI
                framer = Framer()
                pump = asyncio.create_task(_drain(proc))
                while True:
                    chunk = await proc.stdout.read(65536)
                    if not chunk:
                        break
                    for unit in framer.feed(chunk):
                        await self.push(unit)
                for unit in framer.drain():
                    await self.push(unit)
                pump.cancel()
                await proc.wait()
            except asyncio.CancelledError:
                if proc and proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                raise
            except Exception as exc:  # noqa: BLE001
                print(f"[enc] {kind} died: {exc}", file=sys.stderr)
            # A healthy encoder runs for minutes; a fast death means this GPU
            # cannot do it, so step down the ladder to the next one.
            if time.monotonic() - started > 20:
                attempt, self.kind = 0, kind
            else:
                attempt += 1
            await asyncio.sleep(1.0)


async def _drain(proc) -> None:
    while True:
        line = await proc.stderr.readline()
        if not line:
            return
        print(f"[ffmpeg] {line.decode('utf-8', 'replace').rstrip()}", file=sys.stderr, flush=True)


HUB = Hub()
INPUT = w32.Input()


async def cursor_loop() -> None:
    # 60 Hz diff: the phone needs the pointer position, not a video frame.
    last = None
    while True:
        await asyncio.sleep(1 / 60)
        if not HUB.clients:
            continue
        state = (w32.CUR.x, w32.CUR.y, w32.CUR.shape, w32.CUR.visible)
        if state != last:
            last = state
            await HUB.broadcast({"t": "cur", "x": state[0], "y": state[1],
                                 "s": state[2], "v": state[3]})


# --------------------------------------------------------------------------- #
# cloudflared
# --------------------------------------------------------------------------- #

TUNNEL_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


class Tunnel:
    def __init__(self) -> None:
        self.url: str | None = None
        self.proc = None

    def link(self) -> str:
        base = self.url or f"http://127.0.0.1:{CFG['port']}"
        return f"{base}/{CFG['path']}/?k={CFG['token']}"

    def publish(self) -> None:
        url = self.link()
        (ROOT / "current_url.txt").write_text(url + "\n", encoding="utf-8")
        with open(ROOT / "url_history.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {url}\n")
        print(f"[web] link {url}", flush=True)

    async def run(self) -> None:
        exe = str(CFG.get("cloudflared") or "")
        if not CFG.get("tunnel", True):
            return
        if not Path(exe).exists():
            print(f"[tun] cloudflared missing: {exe}", file=sys.stderr)
            return

        # quick: random hostname, scraped from stderr, changes on every restart.
        # named: tunnel_mode=named + tunnel_name + tunnel_hostname in config, a
        # permanent address you set up once with `cloudflared tunnel create`.
        named = (str(CFG.get("tunnel_mode", "quick")) == "named"
                 and CFG.get("tunnel_name") and CFG.get("tunnel_hostname"))
        if named:
            self.url = f"https://{CFG['tunnel_hostname']}"
            self.publish()
            args = [exe, "tunnel", "--no-autoupdate", "run", str(CFG["tunnel_name"])]
        else:
            args = [exe, "tunnel", "--no-autoupdate", "--url",
                    f"http://127.0.0.1:{CFG['port']}"]

        backoff = 3.0
        while True:
            print(f"[tun] {'named' if named else 'quick'} tunnel starting", flush=True)
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    *args, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    stdin=asyncio.subprocess.DEVNULL, creationflags=NO_WINDOW)
                while True:
                    line = await self.proc.stderr.readline()
                    if not line:
                        break
                    if named:
                        continue
                    found = TUNNEL_URL.search(line.decode("utf-8", "replace"))
                    if found and found.group(0) != self.url:
                        self.url = found.group(0)
                        self.publish()
                await self.proc.wait()
            except asyncio.CancelledError:
                if self.proc and self.proc.returncode is None:
                    self.proc.kill()
                raise
            except Exception as exc:  # noqa: BLE001
                print(f"[tun] died: {exc}", file=sys.stderr)
            if not named:
                self.url = None
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 2)


TUNNEL = Tunnel()


# --------------------------------------------------------------------------- #
# access
# --------------------------------------------------------------------------- #

COOKIE = "wd"


def cookie_value() -> str:
    # The cookie is derived from the token, so a stolen cookie does not reveal it.
    return hmac.new(CFG["token"].encode(), b"h264desk", hashlib.sha256).hexdigest()


def same(given: str | None, expected: str) -> bool:
    return bool(given) and hmac.compare_digest(str(given), expected)


class Auth:
    """Three rules:

    * localhost is never counted — that is you, the tunnel and health checks;
    * one IP gets 20 misses in 5 minutes, then 10 minutes of 429;
    * secrets rotate only on a real wave (150/min or 600/10 min), at most once
      per 30 minutes, so a leaked link cannot lock you out by flapping.
    """

    IP_WINDOW, IP_LIMIT, IP_BAN = 300.0, 20, 600.0
    BURST_WINDOW, BURST_LIMIT = 60.0, 150
    TOTAL_WINDOW, TOTAL_LIMIT = 600.0, 600
    COOLDOWN = 1800.0

    def __init__(self) -> None:
        self.by_ip: dict[str, deque] = {}
        self.banned: dict[str, float] = {}
        self.events: deque = deque()
        self.last_rotate = 0.0
        self.rotating = False

    def banned_now(self, ip: str) -> bool:
        if ip in LOCAL_IPS:
            return False
        until = self.banned.get(ip, 0.0)
        if until and time.monotonic() < until:
            return True
        if until:
            self.banned.pop(ip, None)
            self.by_ip.pop(ip, None)
        return False

    def fail(self, ip: str) -> None:
        if ip in LOCAL_IPS:
            return
        now = time.monotonic()
        hits = self.by_ip.setdefault(ip, deque())
        hits.append(now)
        while hits and now - hits[0] > self.IP_WINDOW:
            hits.popleft()
        if len(hits) >= self.IP_LIMIT:
            self.banned[ip] = now + self.IP_BAN
            hits.clear()
            print(f"[auth] {ip} banned", flush=True)
        self.events.append(now)
        while self.events and now - self.events[0] > self.TOTAL_WINDOW:
            self.events.popleft()
        if self.rotating or now - self.last_rotate < self.COOLDOWN:
            return
        burst = sum(1 for t in self.events if now - t <= self.BURST_WINDOW)
        if burst >= self.BURST_LIMIT or len(self.events) >= self.TOTAL_LIMIT:
            self.rotating = True
            self.last_rotate = now
            print(f"[auth] wave {burst}/min, rotating", flush=True)
            asyncio.get_running_loop().create_task(rotate())


AUTH = Auth()


async def rotate() -> None:
    # A leaked link dies with the tunnel it points at: new path, new token, new
    # hostname. The new link goes to url_history.log.
    CFG["path"] = secrets.token_hex(10)
    CFG["token"] = secrets.token_hex(16)
    save_config()
    print(f"[auth] new path /{CFG['path']}/", flush=True)
    if TUNNEL.proc and TUNNEL.proc.returncode is None:
        TUNNEL.proc.kill()
    else:
        TUNNEL.publish()
    await HUB.broadcast({"t": "hello", "reload": True, **HUB.info()})
    AUTH.rotating = False


# --------------------------------------------------------------------------- #
# http
# --------------------------------------------------------------------------- #

STATIC_TYPES = {".js", ".css", ".png", ".svg", ".ico", ".woff2", ".webmanifest"}


def client_ip(request: web.Request) -> str:
    return (request.headers.get("CF-Connecting-IP")
            or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or request.remote or "")


async def no_server_header(request: web.Request, response: web.StreamResponse) -> None:
    response.headers.pop("Server", None)


async def serve(request: web.Request, rest: str) -> web.StreamResponse:
    if rest in ("", "index.html"):
        resp: web.StreamResponse = web.FileResponse(ROOT / "static" / "index.html")
    elif rest == "ws":
        return await ws_handler(request)
    elif rest == "health":
        return web.json_response({"ok": True, "clients": len(HUB.clients), "frames": HUB.frames,
                                  "encoding": bool(HUB.task and not HUB.task.done()),
                                  "tunnel": TUNNEL.url, **HUB.info()})
    elif rest.startswith("static/"):
        path = (ROOT / "static" / rest[7:]).resolve()
        # no traversal, and only files we actually serve
        if (ROOT / "static").resolve() not in path.parents or path.suffix not in STATIC_TYPES:
            raise web.HTTPNotFound()
        resp = web.FileResponse(path)
    else:
        raise web.HTTPNotFound()
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def dispatcher(request: web.Request) -> web.StreamResponse:
    # Only /<secret>/... exists. Everything else is a plain 404, so a scanner
    # cannot tell what is running here.
    prefix = "/" + CFG["path"]
    if not (request.path == prefix or request.path.startswith(prefix + "/")):
        raise web.HTTPNotFound()
    ip = client_ip(request)
    if AUTH.banned_now(ip):
        raise web.HTTPTooManyRequests()
    rest = request.path[len(prefix):].strip("/")
    key = request.query.get("k")
    cookie = request.cookies.get(COOKIE)

    if key is not None:
        if not same(key, CFG["token"]):
            AUTH.fail(ip)
            raise web.HTTPForbidden()
        # First visit with the key: leave a cookie, then drop the key out of the
        # address bar (history, Referer, screenshots).
        resp = (web.HTTPFound(prefix + "/") if rest in ("", "index.html")
                else await serve(request, rest))
        resp.set_cookie(COOKIE, cookie_value(), max_age=86400 * 365,
                        httponly=True, samesite="Lax")
        return resp

    if not same(cookie, cookie_value()):
        AUTH.fail(ip)
        raise web.HTTPForbidden()
    return await serve(request, rest)


# --------------------------------------------------------------------------- #
# websocket input
# --------------------------------------------------------------------------- #

class Gate:
    """Drops duplicated and replayed instructions.

    The client numbers every message (seq); anything not newer is ignored, so a
    reconnect, a retransmit or a double send cannot move the mouse twice. Clicks
    at the same spot within 40 ms are treated as one.
    """

    CLICK_WINDOW = 0.04

    def __init__(self) -> None:
        self.seq = -1
        self.last_click = (0.0, "", -1, -1)

    def accept(self, msg: dict) -> bool:
        seq = msg.get("seq")
        if isinstance(seq, int):
            if seq <= self.seq:
                return False
            self.seq = seq
        return True

    def click_allowed(self, button: str, x: int, y: int) -> bool:
        now = time.monotonic()
        at, prev, px, py = self.last_click
        self.last_click = (now, button, x, y)
        return not (prev == button and now - at < self.CLICK_WINDOW
                    and abs(px - x) <= 2 and abs(py - y) <= 2)


def apply(msg: dict, gate: Gate, ws: web.WebSocketResponse) -> None:
    t = msg.get("t")
    if t == "m":
        INPUT.move(int(msg["x"]), int(msg["y"]))
    elif t == "click":
        button = str(msg.get("b", "l"))
        if gate.click_allowed(button, w32.CUR.x, w32.CUR.y):
            w32.activate_under(w32.CUR.x, w32.CUR.y)
            INPUT.click(button)
    elif t == "c":
        button, down = str(msg.get("b", "l")), bool(msg.get("d"))
        if down and button == "l":
            w32.activate_under(w32.CUR.x, w32.CUR.y)
        INPUT.button(button, down)
    elif t == "w":
        INPUT.wheel(int(msg.get("dy", 0)), int(msg.get("dx", 0)))
    elif t == "t":
        INPUT.text(str(msg.get("s", "")))
    elif t == "kk":
        INPUT.key(int(msg["vk"]), True)
        INPUT.key(int(msg["vk"]), False)
    elif t == "k":
        INPUT.key(int(msg["vk"]), bool(msg.get("d")))
    elif t == "combo":
        INPUT.chord([int(m) for m in msg.get("mods", [])], int(msg["vk"]))
    elif t == "clip":
        ok = w32.clipboard_set(str(msg.get("s", "")))
        if ok and msg.get("paste"):
            INPUT.chord([0x11], 0x56)
        asyncio.create_task(ws.send_str(json.dumps({"t": "clipok", "ok": ok})))
    elif t == "getclip":
        data = w32.clipboard_get()[:200_000]
        asyncio.create_task(ws.send_str(json.dumps({"t": "clipdata", "s": data})))
    elif t == "preset" and msg.get("p") in PRESETS:
        HUB.preset = str(msg["p"])
        asyncio.create_task(settings_changed())
    elif t == "monitor":
        HUB.monitor = int(msg.get("i", 0))
        INPUT.refresh()
        asyncio.create_task(settings_changed())


async def settings_changed() -> None:
    await HUB.broadcast({"t": "hello", **HUB.info()})
    await HUB.restart()


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=0)
    await ws.prepare(request)
    HUB.clients[ws] = True
    print(f"[ws] +1 ({len(HUB.clients)})", flush=True)
    HUB.start()
    HUB.want_keyframe()
    gate = Gate()
    try:
        await ws.send_json({"t": "hello", **HUB.info()})
        w32.CUR.sync()
        await ws.send_str(json.dumps({"t": "cur", "x": w32.CUR.x, "y": w32.CUR.y,
                                      "s": w32.CUR.shape, "v": w32.CUR.visible}))
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    payload = json.loads(msg.data)
                    if gate.accept(payload):
                        apply(payload, gate, ws)
                except Exception as exc:  # noqa: BLE001
                    print(f"[in] {exc}: {msg.data[:80]}", file=sys.stderr)
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        HUB.clients.pop(ws, None)
        print(f"[ws] -1 ({len(HUB.clients)})", flush=True)
        if not HUB.clients:
            HUB.schedule_idle()
    return ws


def build_app() -> web.Application:
    app = web.Application()
    app.on_response_prepare.append(no_server_header)
    app.router.add_route("*", "/{tail:.*}", dispatcher)
    return app


# --------------------------------------------------------------------------- #
# start
# --------------------------------------------------------------------------- #

async def main() -> None:
    if not single_instance():
        print("[web] already running", flush=True)
        return
    w32.dpi_aware()
    w32.start_hook()
    runner = web.AppRunner(build_app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", int(CFG["port"])).start()
    print(f"[web] 127.0.0.1:{CFG['port']} path /{CFG['path']}/", flush=True)
    if CFG.get("tunnel", True):
        (ROOT / "current_url.txt").write_text("starting…\n", encoding="utf-8")
    tasks = [asyncio.create_task(cursor_loop()), asyncio.create_task(TUNNEL.run())]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await HUB.stop()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
