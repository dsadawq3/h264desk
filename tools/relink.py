#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The owner's way back in: print the link, clear a lockout, or rotate.

    python tools/relink.py            # the link as it is now
    python tools/relink.py --unban    # clear every ban and miss (localhost only)
    python tools/relink.py --rotate   # new path, token and tunnel, then print it

The two admin calls are accepted only from 127.0.0.1, so they work on the PC
itself and are a plain 404 from the tunnel.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent


def load() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def link(cfg: dict) -> str:
    host = ""
    url_file = ROOT / "tunnel_url.txt"
    if url_file.exists():
        host = url_file.read_text(encoding="utf-8").strip()
    base = host or f"http://127.0.0.1:{cfg['port']}"
    return f"{base}/{cfg['path']}/{cfg['token']}/"


async def admin(action: str) -> dict:
    cfg = load()
    root = f"http://127.0.0.1:{cfg['port']}/{cfg['path']}/{cfg['token']}"
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as session:
        async with session.get(root + "/") as warm:
            warm.release()
        async with session.get(f"{root}/admin/{action}") as r:
            body = await r.text()
            if r.status != 200:
                raise SystemExit(f"server said {r.status}: {body[:200]}")
            return json.loads(body)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unban", action="store_true", help="clear bans and misses")
    ap.add_argument("--rotate", action="store_true", help="new path, token and tunnel")
    args = ap.parse_args()

    cfg = load()
    if args.unban:
        print("cleared:", asyncio.run(admin("unban"))["cleared"])
        return 0
    if args.rotate:
        before = link(cfg)
        asyncio.run(admin("rotate"))
        deadline = time.time() + 60
        while time.time() < deadline:
            time.sleep(1.0)
            try:
                cfg = load()
            except (OSError, ValueError):
                continue
            after = link(cfg)
            if after != before and (ROOT / "tunnel_url.txt").exists():
                print(after)
                return 0
        raise SystemExit("rotation started, the new link is not out yet — see url_history.log")
    print(link(cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
