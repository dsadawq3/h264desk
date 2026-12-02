# SPDX-License-Identifier: AGPL-3.0-or-later
"""cloudflared: quick tunnel (random host) or named tunnel (your own domain).

The process is started detached and outlives the server, so restarting h264desk
does not change the link. The URL we get is written to tunnel_url.txt, and on
the next start we check whether cloudflared is still alive: if it is, the same
hostname is reused instead of creating a new one.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import time
from pathlib import Path

from settings import CFG, NO_WINDOW, ROOT

QUICK_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
URL_FILE = ROOT / "tunnel_url.txt"
PID_FILE = ROOT / "tunnel.pid"
LOG_FILE = ROOT / "tunnel.log"


class Tunnel:
    def __init__(self) -> None:
        self.url: str | None = None
        self.proc = None

    # ------------------------------------------------------------------ link --
    def link(self) -> str:
        base = self.url or f"http://127.0.0.1:{CFG['port']}"
        return f"{base}/{CFG['path']}/{CFG['token']}/"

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

    # ---------------------------------------------------------------- helpers --
    @staticmethod
    def _alive(pid: int) -> bool:
        """Is that pid still a cloudflared process?

        Checking for *any* cloudflared.exe on the machine is not enough: another
        copy of the app keeps its own tunnel running, and reusing its hostname
        leaves us with a link that answers 530. The pid we spawned is the only
        proof that the saved hostname is still ours.
        """
        if pid <= 0:
            return False
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                                 capture_output=True, text=True, timeout=5).stdout
        except Exception:  # noqa: BLE001
            return False
        return "cloudflared" in out.lower()

    @staticmethod
    def _spawn(exe: str, argv: list[str]):
        LOG_FILE.write_text("", encoding="utf-8")
        handle = open(LOG_FILE, "ab", buffering=0)
        proc = subprocess.Popen(
            argv, stdout=handle, stderr=handle, stdin=subprocess.DEVNULL, cwd=str(ROOT),
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | NO_WINDOW)
        try:
            PID_FILE.write_text(str(proc.pid), encoding="utf-8")
        except OSError:
            pass
        return proc

    # ------------------------------------------------------------------- run --
    async def run(self) -> None:
        exe = str(CFG.get("cloudflared") or "")
        if not CFG.get("tunnel", True):
            return
        if not Path(exe).exists():
            print(f"[tun] cloudflared missing: {exe}", file=sys.stderr)
            return

        if self.named:
            self.url = f"https://{CFG['tunnel_hostname']}"     # known in advance
            self.publish()
        else:
            saved = URL_FILE.read_text(encoding="utf-8").strip() if URL_FILE.exists() else ""
            try:
                saved_pid = int(PID_FILE.read_text(encoding="utf-8").strip() or "0")
            except (OSError, ValueError):
                saved_pid = 0
            if saved.startswith("https://") and self._alive(saved_pid):
                # the tunnel survived a restart: keep the same address
                self.url = saved
                self.publish()
                print(f"[tun] reusing the running tunnel: {saved}", flush=True)
                return
            if saved:
                print(f"[tun] saved tunnel is gone (pid {saved_pid}), new host", flush=True)

        self.proc = self._spawn(exe, self._argv(exe))
        print("[tun] spawned", flush=True)
        backoff = 3.0
        offset = 0
        while True:
            await asyncio.sleep(0.4)
            if self.proc.poll() is not None:
                print(f"[tun] exited rc={self.proc.returncode}, restarting", file=sys.stderr)
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2)
                self.proc = self._spawn(exe, self._argv(exe))
                offset = 0
                continue
            backoff = 3.0
            if self.named or self.url:
                continue
            try:
                text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if len(text) <= offset:
                continue
            chunk, offset = text[offset:], len(text)
            found = QUICK_URL.search(chunk)
            if found:
                self.url = found.group(0)
                URL_FILE.write_text(self.url + "\n", encoding="utf-8")
                self.publish()


TUNNEL = Tunnel()
