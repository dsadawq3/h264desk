#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Print what the hooks see, for a few seconds.

    python tools/hook_probe.py            # 8 seconds
    python tools/hook_probe.py --seconds 20

Useful when the cursor feels wrong on the phone: it shows the raw position,
shape, focused window title and whether the local human is active. Nothing is
sent anywhere, it only reads.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hooks  # noqa: E402
import win32  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--interval", type=float, default=0.25)
    args = ap.parse_args()

    win32.dpi_aware()
    hooks.start()
    hooks.CUR.sync()
    hooks.FG.sync()
    time.sleep(0.4)                      # let the hook threads install

    print(f"{'time':>6}  {'cursor':>11}  {'shape':<8} {'vis':<3} {'human':<5} window")
    end = time.monotonic() + args.seconds
    while time.monotonic() < end:
        print(f"{time.monotonic() % 1000:6.1f}  "
              f"{hooks.CUR.x:5d},{hooks.CUR.y:<5d}  {hooks.CUR.shape:<8} "
              f"{'yes' if hooks.CUR.visible else 'no':<3} "
              f"{'yes' if hooks.HUMAN.busy else 'no':<5} {hooks.FG.title[:60]}")
        time.sleep(args.interval)

    print("\nsummary:")
    print(f"  cursor      {hooks.CUR.x},{hooks.CUR.y} {hooks.CUR.shape} visible={hooks.CUR.visible}")
    print(f"  focus       {hooks.FG.title or '<none>'}")
    print(f"  human       keystrokes seen={hooks.HUMAN.keystrokes} busy={hooks.HUMAN.busy}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
