# SPDX-License-Identifier: AGPL-3.0-or-later
"""Access: the secret path, the cookie and the lockout rules."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from collections import deque
from typing import Callable

from settings import CFG, LOCAL_IPS, save_config

COOKIE = "wd"


def cookie_value() -> str:
    # Derived from the token, so a stolen cookie does not reveal the token.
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
        self.on_wave: Callable[[], None] | None = None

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
            if self.on_wave:
                asyncio.get_running_loop().create_task(self.on_wave())


AUTH = Auth()


def new_secrets() -> None:
    """New path and token, written to disk. Old links stop working."""
    CFG["path"] = secrets.token_hex(10)
    CFG["token"] = secrets.token_hex(16)
    save_config()
    print(f"[auth] new path /{CFG['path']}/", flush=True)
