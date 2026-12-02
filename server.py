#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 h264desk contributors
"""h264desk — a Windows desktop in a phone browser.

Entry point only. The pieces live next to this file:

    settings.py   paths, presets, the live config dict
    win32.py      SendInput, WH_MOUSE_LL hook, clipboard, DPI
    encoder.py    ffmpeg, access-unit framing, GOP cache, viewers
    access.py     secret path, cookie, lockout and rotation
    tunnel.py     cloudflared quick / named tunnel
    webapp.py     HTTP routes and the WebSocket (video down, input up)

Flow: ddagrab -> h264_amf/nvenc/qsv -> access units -> WebSocket -> WebCodecs
on the phone. The cursor is drawn by the phone from WH_MOUSE_LL coordinates.
"""

from __future__ import annotations

import asyncio
import sys

from aiohttp import web

import hooks
import win32 as w32
from access import AUTH, new_secrets
from encoder import HUB
from settings import CFG, ROOT, log_to_file_if_headless
from tunnel import TUNNEL
from webapp import build_app


def single_instance() -> bool:
    # Windows allows two sockets on one port when SO_REUSEADDR is set, so check
    # by name instead: a second copy exits on its own.
    handle = w32.kernel32.CreateMutexW(None, False, f"Global\\h264desk-{CFG['port']}-singleton")
    return bool(handle) and w32.ctypes.get_last_error() != 183


async def rotate() -> None:
    # A leaked link dies with the tunnel it points at: new path, new token, new
    # hostname. The new link goes to url_history.log.
    new_secrets()
    # the tunnel process is detached and keeps running: kill it so a new host
    # is issued, otherwise the old (possibly leaked) link would stay alive
    if TUNNEL.proc and TUNNEL.proc.poll() is None:
        TUNNEL.proc.kill()
    else:
        TUNNEL.publish()
    await HUB.broadcast({"t": "hello", "reload": True, **HUB.info()})
    AUTH.rotating = False


async def cursor_loop() -> None:
    # 60 Hz diff: the phone needs the pointer position, not a video frame.
    last = last_focus = None
    while True:
        await asyncio.sleep(1 / 60)
        if not HUB.clients:
            continue
        state = (hooks.CUR.x, hooks.CUR.y, hooks.CUR.shape, hooks.CUR.visible)
        if state != last:
            last = state
            await HUB.broadcast({"t": "cur", "x": state[0], "y": state[1],
                                 "s": state[2], "v": state[3]})
        if hooks.FG.title != last_focus:
            last_focus = hooks.FG.title
            await HUB.broadcast({"t": "fg", "w": last_focus})


async def main() -> None:
    log_to_file_if_headless()
    if not single_instance():
        print("[web] already running", flush=True)
        return
    AUTH.on_wave = rotate
    w32.dpi_aware()
    hooks.start()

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
