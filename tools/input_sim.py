#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Feed the input engine a scripted stream and show what it decided.

    python tools/input_sim.py

Dry run: nothing is injected into Windows, the mouse does not move. It prints
the decision for every event and the model parameters it learned on the way, so
the Bayesian boundaries can be checked without a phone.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import input as inp  # noqa: E402


async def play(engine: inp.Engine, name: str, script: list[tuple[float, str, int, int]]) -> None:
    print(f"\n{name}")
    base = 400, 400
    for gap, kind, dx, dy in script:
        await asyncio.sleep(gap)
        x, y = base[0] + dx, base[1] + dy
        if kind == "d":
            engine.down(x, y)
        elif kind == "m":
            engine.move(x, y)
        else:
            engine.up(x, y)


async def main() -> int:
    engine = inp.Engine(dry=True)
    engine.trace = False
    print("start:", engine.model.snapshot())

    await play(engine, "tap (80 ms, no drift)", [(0, "d", 0, 0), (0.08, "u", 0, 0)])
    await play(engine, "tap (60 ms, 2 px)", [(0, "d", 0, 0), (0.06, "u", 2, 1)])
    await play(engine, "swipe up (fast vertical) — must scroll, not select", [
        (0, "d", 0, 0), (0.02, "m", 0, -30), (0.02, "m", 0, -60),
        (0.02, "m", 0, -90), (0.05, "u", 0, -90),
    ])
    await play(engine, "drag (moves 40 px)", [
        (0, "d", 0, 0), (0.02, "m", 10, 0), (0.02, "m", 25, 0), (0.02, "m", 40, 0),
        (0.05, "u", 40, 0),
    ])
    await play(engine, "hold (1.2 s, still)", [(0, "d", 0, 0), (1.2, "u", 0, 0)])
    await play(engine, "slow tap (300 ms, still) — must stay a click", [
        (0, "d", 0, 0), (0.30, "u", 0, 0),
    ])
    await play(engine, "jittery tap (5 px)", [(0, "d", 0, 0), (0.07, "u", 5, 3)])

    print("\nlearned:", engine.model.snapshot())
    print("\ninterpretation:")
    print("  tap_ms   mean press length this user does")
    print("  tap_sd   how much it varies")
    print("  drift_px finger noise while tapping")
    print("  drag_px  3 sigma of that noise: above it a press is a drag")
    print("  hold_ms  posterior crossing of hold vs tap: the right-click timer")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
