# SPDX-License-Identifier: AGPL-3.0-or-later
"""cloudflared: quick tunnel (random host) or named tunnel (your own domain)."""

from __future__ import annotations

import asyncio
import re
import sys
import time
from pathlib import Path

from settings import CFG, NO_WINDOW, ROOT

QUICK_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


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

    @property
    def named(self) -> bool:
        return (str(CFG.get("tunnel_mode", "quick")) == "named"
                and bool(CFG.get("tunnel_name")) and bool(CFG.get("tunnel_hostname")))

    def _argv(self, exe: str) -> list[str]:
        if self.named:
            return [exe, "tunnel", "--no-autoupdate", "run", str(CFG["tunnel_name"])]
        return [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{CFG['port']}"]

    async def run(self) -> None:
        exe = str(CFG.get("cloudflared") or "")
        if not CFG.get("tunnel", True):
            return
        if not Path(exe).exists():
            print(f"[tun] cloudflared missing: {exe}", file=sys.stderr)
            return
        if self.named:
            self.url = f"https://{CFG['tunnel_hostname']}"   # known in advance
            self.publish()

        backoff = 3.0
        while True:
            print(f"[tun] {'named' if self.named else 'quick'} tunnel starting", flush=True)
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    *self._argv(exe), stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    stdin=asyncio.subprocess.DEVNULL, creationflags=NO_WINDOW)
                while True:
                    line = await self.proc.stderr.readline()
                    if not line:
                        break
                    if self.named:
                        continue                      # hostname comes from config
                    found = QUICK_URL.search(line.decode("utf-8", "replace"))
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
            if not self.named:
                self.url = None
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 2)


TUNNEL = Tunnel()
