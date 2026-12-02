# SPDX-License-Identifier: AGPL-3.0-or-later
"""Access: the secret path, the cookie and the lockout rules.

Two threat shapes, two different answers:

* one address guessing or fumbling — a sliding window per IP, then a cooldown;
* a botnet rotating addresses — a global budget that does not care who asks:
  a tarpit that makes every extra attempt cost the attacker a held connection,
  a hard stop that answers instantly and cheaply, and only then rotation.

The owner is never in the fight: a request that carries the token or the cookie
is served before any of it, so the same address being flooded cannot lock out
the person who knows the link.
"""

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
    """Per-IP cooldowns plus an IP-less global budget.

    Per IP: 20 misses in 5 minutes, then 10 minutes of silence. An address that
    keeps coming back after the cooldown waits 30 minutes, and a third time two
    hours; one honest mistype a week never reaches the second step.

    Globally, IP rotation is ignored, because the address is not the thing that
    spends our resources:

    * from 12 missed requests a minute every next one is answered after a delay
      that grows to 2 s — the attacker holds sockets and wall-clock time, we
      hold an `await sleep`;
    * from 60 a minute the rest of the minute is answered at once with the same
      plain 404 and no work at all;
    * 150 a minute or 600 in 10 minutes means a real wave: new path, new token,
      new tunnel, at most once per 30 minutes.

    Localhost is never counted — that is the tunnel, the health check and you.
    """

    IP_WINDOW, IP_LIMIT = 300.0, 20
    BAN_SOFT, BAN_REPEAT, BAN_HARD = 600.0, 1800.0, 7200.0
    STRIKE_WINDOW = 86400.0          # a repeat offender is one within a day

    TARPIT_FROM, TARPIT_STEP, TARPIT_MAX = 12, 0.25, 2.0
    BREAKER_LIMIT = 60

    BURST_WINDOW, BURST_LIMIT = 60.0, 150
    TOTAL_WINDOW, TOTAL_LIMIT = 600.0, 600
    COOLDOWN = 1800.0

    IP_TABLE_LIMIT = 4096            # bounded memory under a distributed flood

    def __init__(self) -> None:
        self.by_ip: dict[str, deque] = {}
        self.banned: dict[str, float] = {}
        self.strikes: dict[str, tuple[int, float]] = {}
        self.events: deque = deque(maxlen=self.TOTAL_LIMIT + 400)
        self.last_rotate = 0.0
        self.rotating = False
        self.on_wave: Callable[[], None] | None = None

    # ------------------------------------------------------------------ state --
    def _trim(self, now: float) -> None:
        while self.events and now - self.events[0] > self.BURST_WINDOW:
            self.events.popleft()

    def _prune(self, now: float) -> None:
        """Keep the tables from growing without a bound."""
        if len(self.banned) > self.IP_TABLE_LIMIT:
            for ip, until in list(self.banned.items()):
                if until <= now:
                    self.banned.pop(ip, None)
        if len(self.by_ip) > self.IP_TABLE_LIMIT:
            for ip, hits in list(self.by_ip.items()):
                if not hits or now - hits[-1] > self.IP_WINDOW:
                    self.by_ip.pop(ip, None)
            if len(self.by_ip) > self.IP_TABLE_LIMIT:
                # one address per request: the per-IP table is useless here,
                # the global budget above is what protects the machine
                self.by_ip.clear()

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

    def clear(self, ip: str) -> None:
        """A valid key: this address is the owner, forget its misses and its ban.

        Without the ban being lifted here, a flood from the owner's own address
        (CGNAT, a shared office) would leave him locked out of the login page
        even though the key he has is the right one.
        """
        if ip in LOCAL_IPS:
            return
        self.by_ip.pop(ip, None)
        self.strikes.pop(ip, None)
        self.banned.pop(ip, None)

    def clear_all(self) -> int:
        cleared = len(self.by_ip) + len(self.banned)
        self.by_ip.clear()
        self.banned.clear()
        self.strikes.clear()
        self.events.clear()
        self.rotating = False
        print(f"[auth] cleared {cleared} entr{'y' if cleared == 1 else 'ies'}", flush=True)
        return cleared

    def snapshot(self) -> dict:
        now = time.monotonic()
        self._trim(now)
        return {"misses_min": len(self.events), "banned": len(self.banned),
                "tarpit": len(self.events) >= self.TARPIT_FROM,
                "blocked": len(self.events) >= self.BREAKER_LIMIT,
                "rotating": self.rotating}

    # --------------------------------------------------------------- verdicts --
    def gate(self, ip: str) -> tuple[str, float]:
        """What to do with a request that carries NO valid key.

        ('ok', 0)      answer normally (and count the miss)
        ('delay', s)   answer after s seconds — the tarpit
        ('block', 0)   answer now, no work: the budget for this minute is out
        """
        now = time.monotonic()
        self._trim(now)
        if self.banned_now(ip):
            return "block", 0.0
        if len(self.events) >= self.BREAKER_LIMIT:
            return "block", 0.0
        if len(self.events) >= self.TARPIT_FROM:
            extra = len(self.events) - self.TARPIT_FROM + 1
            return "delay", min(self.TARPIT_MAX, extra * self.TARPIT_STEP)
        return "ok", 0.0

    def fail(self, ip: str) -> None:
        if ip in LOCAL_IPS:
            return
        now = time.monotonic()
        hits = self.by_ip.setdefault(ip, deque())
        hits.append(now)
        while hits and now - hits[0] > self.IP_WINDOW:
            hits.popleft()

        if len(hits) >= self.IP_LIMIT:
            count, last = self.strikes.get(ip, (0, 0.0))
            count = count + 1 if now - last < self.STRIKE_WINDOW else 1
            duration = (self.BAN_SOFT if count <= 1
                        else self.BAN_REPEAT if count == 2 else self.BAN_HARD)
            self.strikes[ip] = (count, now)
            self.banned[ip] = now + duration
            hits.clear()
            print(f"[auth] {ip} banned {duration:.0f}s (strike {count})", flush=True)

        self.events.append(now)
        self._prune(now)

        # rotation is the expensive answer: only for a real wave, and never
        # more than once per 30 minutes, so a leaked link cannot flap the host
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
