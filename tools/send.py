#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tiny WebSocket client for poking a running h264desk.

    python tools/send.py "some text"        # type into the focused window
    python tools/send.py --key 0x0D         # press a virtual key
    python tools/send.py --combo 0x11 0x41  # ctrl+a (mods..., vk)
    python tools/send.py --health           # print /health

The link and token are read from config.json, nothing is hardcoded.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent


def load() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("text", nargs="*")
    ap.add_argument("--key", type=lambda v: int(v, 0))
    ap.add_argument("--combo", nargs="+", type=lambda v: int(v, 0))
    ap.add_argument("--click", nargs=2, type=int)
    ap.add_argument("--health", action="store_true")
    args = ap.parse_args()

    cfg = load()
    root = f"127.0.0.1:{cfg['port']}/{cfg['path']}/{cfg['token']}"
    cookie = aiohttp.CookieJar(unsafe=True)

    async with aiohttp.ClientSession(cookie_jar=cookie) as s:
        if args.health:
            async with s.get(f"http://{root}/health") as r:
                print(await r.text())
            return 0

        await s.get(f"http://{root}/")            # trades the token for a cookie
        async with s.ws_connect(f"ws://{root}/ws", max_msg_size=0) as ws:
            await ws.receive(timeout=5)
            steps: list[dict] = []
            if args.text:
                steps.append({"t": "t", "s": " ".join(args.text)})
            if args.key is not None:
                steps.append({"t": "kk", "vk": args.key})
            if args.combo:
                steps.append({"t": "combo", "mods": args.combo[:-1], "vk": args.combo[-1]})
            if args.click:
                x, y = args.click
                steps += [{"t": "m", "x": x, "y": y}, {"t": "click", "b": "l"}]
            if not steps:
                print("nothing to send, see --help", file=sys.stderr)
                return 2
            for msg in steps:
                await ws.send_str(json.dumps(msg))
                await asyncio.sleep(0.25)
            print(f"sent {len(steps)} message(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
