# SPDX-License-Identifier: AGPL-3.0-or-later
"""Input decisions on the PC.

The phone sends raw JSON: down, move, up, wheel. Nothing else. This module
decides what those events mean and learns the user's habits while doing it.

The decision is Bayesian, not a set of magic numbers:

    tap   ~ N(duration; mu_tap, var_tap)   * N(drift; mu_drift, var_drift)

Both Gaussians start from a rough prior and are updated after every confirmed
tap (Welford), so a person who taps in 60 ms and a person who taps in 200 ms end
up with different, correct boundaries. The "did it turn into a hold" timer is
not a constant either: it is the point where the posterior of a hold overtakes
the posterior of a tap, recomputed from the current estimates.

Nothing here blocks: the hold timer is a plain loop timer, so an idle finger
costs the phone zero work.
"""

from __future__ import annotations

import asyncio
import json
import math
import time

import win32 as w32
from settings import CFG, ROOT

PRIOR_TAP = 0.80           # most presses are taps
PRIOR_HOLD = 0.12
PRIOR_DRAG = 0.35          # given a movement, how often it is a drag
SWIPE_MS = 180             # a flick younger than this scrolls instead of dragging
SCROLL_PX = 40             # finger pixels per wheel notch


def _log_n(x: float, mu: float, var: float) -> float:
    var = max(var, 1e-6)
    return -0.5 * math.log(2 * math.pi * var) - (x - mu) ** 2 / (2 * var)


class Gauss:
    """Running mean and variance (Welford), used for both models."""

    def __init__(self, mu: float, sd: float, n: int = 3) -> None:
        self.mu = mu
        self.m2 = (sd ** 2) * (n - 1)
        self.n = n

    @property
    def var(self) -> float:
        return self.m2 / (self.n - 1) if self.n > 1 else 1.0

    @property
    def sd(self) -> float:
        return math.sqrt(self.var)

    def add(self, x: float) -> None:
        self.n += 1
        delta = x - self.mu
        self.mu += delta / self.n
        self.m2 += delta * (x - self.mu)


class Model:
    """Posteriors for tap / drag / hold, plus the thresholds derived from them."""

    def __init__(self) -> None:
        self.tap_ms = Gauss(120.0, 60.0)
        self.drift_px = Gauss(2.0, 2.0)
        self.hold = Gauss(900.0, 400.0)

    # ---------------------------------------------------------- boundaries --
    def hold_ms(self) -> float:
        """Where P(hold | t) overtakes P(tap | t) for the current estimates."""
        lo, hi = 80.0, 1500.0

        def f(t: float) -> float:
            return (math.log(PRIOR_HOLD) + _log_n(t, self.hold.mu, self.hold.var)
                    - math.log(PRIOR_TAP) - _log_n(t, self.tap_ms.mu, self.tap_ms.var))

        if f(lo) < 0 and f(hi) < 0:
            return 550.0                       # no crossing: fall back to neutral
        for _ in range(40):                    # bisection is plenty here
            mid = (lo + hi) / 2
            if f(mid) > 0:
                hi = mid
            else:
                lo = mid
        # never below 500 ms: a slow tap or a laggy touchend must not turn
        # into a right click while the finger is still down
        return max(500.0, min(900.0, (lo + hi) / 2))

    def drag_px(self) -> float:
        """3 sigma of the measured finger noise, never below 6 px."""
        return max(6.0, self.drift_px.mu + 3 * self.drift_px.sd)

    def kind(self, duration_ms: float, drift: float) -> str:
        if drift > self.drag_px():
            return "drag"
        if duration_ms > self.hold_ms():
            return "hold"
        return "tap"

    # --------------------------------------------------------------- update --
    def learn_tap(self, duration_ms: float, drift: float) -> None:
        self.tap_ms.add(duration_ms)
        self.drift_px.add(drift)

    def learn_hold(self, duration_ms: float) -> None:
        self.hold.add(min(duration_ms, 3000.0))

    def snapshot(self) -> dict:
        return {"tap_ms": round(self.tap_ms.mu), "tap_sd": round(self.tap_ms.sd),
                "drift_px": round(self.drift_px.mu, 1),
                "drag_px": round(self.drag_px(), 1),
                "hold_ms": round(self.hold_ms())}


class Engine:
    MOVE_HZ_MAX = 120.0

    def __init__(self, dry: bool = False) -> None:
        self.dry = dry
        self.model = Model()
        self.trace = bool(CFG.get("input_trace", False))
        self.path = ROOT / "input_trace.jsonl"
        self.scale = 1.0            # desktop px per finger px, sent by the client
        self.press: tuple[int, int, float] | None = None
        self.swiping = False        # a quick flick scrolls, it does not select
        self.scroll_acc = 0.0
        self._last_steps = 0
        self.dragging = False
        self.hold_fired = False
        self.timer = None
        self.last_move = 0.0
        self.last_arrival = 0.0
        self.sample_ms = 16.0                  # measured input interval
        self.input = w32.Input()

    # -------------------------------------------------------------- trace ---
    def _log(self, came: dict, did: str, why: str = "") -> None:
        if self.trace:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"ts": round(time.time(), 3), "in": came,
                                         "did": did, "why": why}, ensure_ascii=False) + "\n")
            except Exception:  # noqa: BLE001
                pass
        if self.dry:
            print(f"  {came} -> {did} {why}".rstrip())

    def _do(self, fn, *args) -> None:
        if not self.dry:
            fn(*args)

    # ------------------------------------------------------------- events ---
    def down(self, x: int, y: int, scale: float = 0.0) -> None:
        if scale > 0:
            self.scale = scale
        self._cancel()
        self.press = (x, y, time.monotonic())
        self.hold_fired = False
        self._do(self.input.move, x, y)
        delay = self.model.hold_ms() / 1000.0
        self.timer = asyncio.get_running_loop().call_later(delay, self._hold, x, y)
        self._log({"t": "d", "x": x, "y": y}, "press", f"hold-timer={delay*1000:.0f}ms")

    def move(self, x: int, y: int) -> None:
        now = time.monotonic()
        if self.last_arrival:
            self.sample_ms = 0.9 * self.sample_ms + 0.1 * (now - self.last_arrival) * 1000
        self.last_arrival = now

        # 1) a swipe in progress: translate the finger into wheel steps
        if self.swiping and self.press:
            px, py, started = self.press
            self._scroll_by(y - py)
            self.press = (x, y, started)
            self._log({"t": "m", "x": x, "y": y}, "scroll", f"{self._last_steps:+d}")
            return

        # 2) a press that has not become anything yet
        if self.press and not self.dragging and not self.hold_fired:
            px, py, started = self.press
            dxd, dyd = x - px, y - py
            moved = max(abs(dxd), abs(dyd)) / self.scale
            if moved > self.model.drag_px():
                age = now - started
                if age < SWIPE_MS / 1000.0 and abs(dyd) > abs(dxd) * 1.4:
                    # quick and mostly vertical: scroll the content, do not
                    # drag a selection across it
                    self.swiping = True
                    self.scroll_acc = 0.0
                    self._scroll_by(dyd)
                    self._log({"t": "m", "x": x, "y": y}, "swipe",
                              f"{moved:.1f}px in {age * 1000:.0f}ms")
                else:
                    self._do(self.input.button, "l", True)
                    self.dragging = True
                    self._log({"t": "m", "x": x, "y": y}, "drag-start",
                              f">{self.model.drag_px():.0f}px")
                    self._do(self.input.move, x, y)
                self.press = (x, y, started)
                return

        # 3) plain movement, rate limited to what the finger actually produces
        cap = min(self.MOVE_HZ_MAX, max(60.0, 1000.0 / max(self.sample_ms, 1.0) * 1.2))
        if now - self.last_move < 1.0 / cap:
            return
        self.last_move = now
        self._do(self.input.move, x, y)

    def _scroll_by(self, dy_px: float) -> None:
        """Finger delta in screen px -> whole wheel notches. Down = wheel up."""
        self.scroll_acc += dy_px / self.scale
        steps = int(self.scroll_acc / SCROLL_PX)
        self._last_steps = steps
        if steps:
            self.scroll_acc -= steps * SCROLL_PX
            self._do(self.input.wheel, steps, 0)

    def up(self, x: int, y: int) -> None:
        self._cancel()
        if self.swiping:
            self.swiping = False
            self.scroll_acc = 0
            self.press = None
            self._log({"t": "u", "x": x, "y": y}, "scroll-end")
            return
        press, self.press = self.press, None
        if self.dragging:
            self.dragging = False
            self._do(self.input.button, "l", False)
            self._log({"t": "u", "x": x, "y": y}, "drag-end")
            return
        if self.hold_fired:
            self.hold_fired = False
            self._log({"t": "u", "x": x, "y": y}, "none", "hold already clicked")
            return
        if not press:
            self._log({"t": "u", "x": x, "y": y}, "none", "release without press")
            return

        px, py, started = press
        duration_ms = (time.monotonic() - started) * 1000
        drift = max(abs(x - px), abs(y - py)) / self.scale     # back to finger px
        verdict = self.model.kind(duration_ms, drift)
        if verdict == "drag":
            # released after drifting without a down: treat as a short drag
            self._do(w32.activate_under, x, y)
            self._do(self.input.button, "l", True)
            self._do(self.input.button, "l", False)
            self._log({"t": "u", "x": x, "y": y}, "drag-tap", f"{drift:.1f}px")
            return
        if verdict == "hold":
            # it never moved: the timer will do the right click, just not yet
            self._do(w32.activate_under, x, y)
            self._do(self.input.click, "r")
            self.model.learn_hold(duration_ms)
            self._log({"t": "u", "x": x, "y": y}, "right-click", f"{duration_ms:.0f}ms")
            return

        self._do(w32.activate_under, x, y)
        self._do(self.input.click, "l")
        self.model.learn_tap(duration_ms, drift)
        self._log({"t": "u", "x": x, "y": y}, "click", f"{duration_ms:.0f}ms {drift:.1f}px")

    def scroll(self, dy: int, dx: int = 0) -> None:
        self._do(self.input.wheel, dy, dx)
        self._log({"t": "w", "dy": dy, "dx": dx}, "wheel")

    # ----------------------------------------------------------- internal ---
    def _hold(self, x: int, y: int) -> None:
        if not self.press or self.dragging:
            return
        self.hold_fired = True
        self._do(w32.activate_under, x, y)
        self._do(self.input.click, "r")
        self._log({"t": "hold", "x": x, "y": y}, "right-click",
                  f"posterior, {self.model.hold_ms():.0f}ms")
        # a lost touchend must not leave the engine stuck in "pressed"
        self.timer = asyncio.get_running_loop().call_later(1.5, self._forget_press)

    def _forget_press(self) -> None:
        if self.press and self.hold_fired:
            self.press = None
            self.hold_fired = False
            self._log({"t": "auto"}, "released", "no touchend, press cleared")

    def _cancel(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None


ENGINE = Engine()
