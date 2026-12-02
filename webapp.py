# SPDX-License-Identifier: AGPL-3.0-or-later
"""HTTP surface and the WebSocket that carries video down and input up."""

from __future__ import annotations

import asyncio
import json
import sys
import time

from aiohttp import WSMsgType, web

import chat
import hooks
import win32 as w32
from input import ENGINE
from access import AUTH, COOKIE, cookie_value, same
from encoder import HUB
from settings import CFG, LOCAL_IPS, PRESETS, ROOT
from tunnel import TUNNEL

STATIC_TYPES = {".js", ".css", ".png", ".svg", ".ico", ".woff2", ".webmanifest"}
INPUT = w32.Input()


def client_ip(request: web.Request) -> str:
    return (request.headers.get("CF-Connecting-IP")
            or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or request.remote or "")


async def no_server_header(request: web.Request, response: web.StreamResponse) -> None:
    response.headers.pop("Server", None)


async def chat_route(request: web.Request, rest: str) -> web.StreamResponse:
    """/<secret>/chat... -> the mobile chat (chat.py)."""
    tail = rest[len("chat"):].lstrip("/")
    if tail in ("", "index.html"):
        return await chat.page(request)
    if tail == "api/state":
        return await chat.state(request)
    if tail == "api/messages":
        return await chat.messages(request)
    if tail == "api/prompt":
        return await chat.prompt(request)
    if tail == "api/interrupt":
        return await chat.interrupt(request)
    if "/" not in tail and tail.endswith((".js", ".css", ".svg")):
        request.match_info["name"] = tail
        return await chat.asset(request)
    raise web.HTTPNotFound()


async def serve(request: web.Request, rest: str) -> web.StreamResponse:
    if rest in ("", "index.html"):
        resp: web.StreamResponse = web.FileResponse(ROOT / "static" / "index.html")
    elif rest == "ws":
        return await ws_handler(request)
    elif rest == "health":
        return web.json_response({"ok": True, "clients": len(HUB.clients), "frames": HUB.frames,
                                  "encoding": bool(HUB.task and not HUB.task.done()),
                                  "gop": len(HUB.gop), "tunnel": TUNNEL.url,
                                  "focus": hooks.FG.title, "human": hooks.HUMAN.busy,
                                  "model": ENGINE.model.snapshot(),
                                  "auth": AUTH.snapshot(),
                                  **HUB.info()})
    elif rest == "admin/unban":
        return admin_unban(request)
    elif rest == "admin/rotate":
        return admin_rotate(request)
    elif rest == "chat" or rest.startswith("chat/"):
        return await chat_route(request, rest)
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


def admin_unban(request: web.Request) -> web.Response:
    """Clear every ban and miss — localhost only.

    The way back in when a flood from your own address (CGNAT, a shared office,
    a hotel) locked you out, or after you fumbled the link twenty times.
    """
    if client_ip(request) not in LOCAL_IPS:
        raise web.HTTPNotFound()
    return web.json_response({"ok": True, "cleared": AUTH.clear_all()})


def admin_rotate(request: web.Request) -> web.Response:
    """New path, new token, new tunnel — localhost only."""
    if client_ip(request) not in LOCAL_IPS:
        raise web.HTTPNotFound()
    if AUTH.rotating:
        return web.json_response({"ok": True, "rotating": True, "already": True})
    AUTH.rotating = True
    AUTH.last_rotate = time.monotonic()
    if AUTH.on_wave:
        asyncio.get_running_loop().create_task(AUTH.on_wave())
    return web.json_response({"ok": True, "rotating": True})


async def dispatcher(request: web.Request) -> web.StreamResponse:
    # Only /<secret>/... exists. Everything else is a plain 404, so a scanner
    # cannot tell what is running here.
    prefix = "/" + CFG["path"]
    if not (request.path == prefix or request.path.startswith(prefix + "/")):
        raise web.HTTPNotFound()
    ip = client_ip(request)
    rest = request.path[len(prefix):].strip("/")

    # The token is the first segment after the secret: /<path>/<token>/...
    # A link is therefore self-contained and still has no query string.
    head, _, tail = rest.partition("/")
    carried = same(head, CFG["token"]) if head else False
    if carried:
        rest = tail

    cookie_ok = same(request.cookies.get(COOKIE), cookie_value())

    if not (carried or cookie_ok):
        # A stranger gets one plain 404 wherever he is wrong: the path, the
        # token and the ban are indistinguishable, and none of it is worth a
        # log line. What costs him is wall-clock time: the gate decides whether
        # this attempt is answered now, after a delay, or not at all.
        verdict, wait = AUTH.gate(ip)
        if wait:
            await asyncio.sleep(wait)
        AUTH.fail(ip)
        raise web.HTTPNotFound()

    # A valid key: this is the owner, whatever address he is on. Cancel the
    # misses of that address so a mistyped link cannot ban the person behind it.
    AUTH.clear(ip)

    if carried:
        # Trade the token in the path for a cookie and get it out of the
        # address bar, history and Referer.
        resp = (web.HTTPFound(prefix + "/") if rest in ("", "index.html")
                else await serve(request, rest))
        resp.set_cookie(COOKIE, cookie_value(), max_age=86400 * 365,
                        httponly=True, samesite="Lax")
        return resp

    return await serve(request, rest)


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
    # Raw pointer events: the PC decides what they mean (see input.py).
    if t == "d":
        ENGINE.down(int(msg["x"]), int(msg["y"]), float(msg.get("s", 0) or 0))
    elif t == "u":
        ENGINE.up(int(msg["x"]), int(msg["y"]))
    elif t == "m":
        ENGINE.move(int(msg["x"]), int(msg["y"]))
    elif t == "rm":
        # touchpad mode: the PC applies the finger delta to the live pointer
        INPUT.move_by(int(msg.get("dx", 0)), int(msg.get("dy", 0)))
    elif t == "click":
        button = str(msg.get("b", "l"))
        # the pointer may still be in flight from the same packet, so the
        # click carries its own point when it has one
        x = int(msg.get("x", hooks.CUR.x))
        y = int(msg.get("y", hooks.CUR.y))
        if gate.click_allowed(button, x, y):
            w32.activate_under(x, y)
            INPUT.click(button)
    elif t == "c":
        button, down = str(msg.get("b", "l")), bool(msg.get("d"))
        if down and button == "l":
            w32.activate_under(hooks.CUR.x, hooks.CUR.y)
        INPUT.button(button, down)
    elif t == "w":
        ENGINE.scroll(int(msg.get("dy", 0)), int(msg.get("dx", 0)))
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
    gate = Gate()
    try:
        await ws.send_json({"t": "hello", **HUB.info()})
        hooks.CUR.sync()
        await ws.send_str(json.dumps({"t": "cur", "x": hooks.CUR.x, "y": hooks.CUR.y,
                                      "s": hooks.CUR.shape, "v": hooks.CUR.visible}))
        # Replay the current GOP: the viewer gets a picture now instead of
        # waiting for the next IDR (or forcing the encoder to restart).
        if HUB.gop:
            await HUB.catch_up(ws)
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
