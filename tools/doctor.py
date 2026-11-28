#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check that this machine can run h264desk. Read-only, changes nothing.

    python tools/doctor.py

Prints one line per requirement with ok / warn / fail, and exits non-zero if
something essential is missing.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ok = warn = fail = 0


def say(state: str, name: str, detail: str = "") -> None:
    global ok, warn, fail
    ok += state == "ok"
    warn += state == "warn"
    fail += state == "fail"
    mark = {"ok": "[ ok ]", "warn": "[warn]", "fail": "[fail]"}[state]
    print(f"{mark} {name:<28} {detail}")


def main() -> int:
    print(f"h264desk doctor — {ROOT}\n")

    # config
    cfg_path = ROOT / "config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            missing = [k for k in ("path", "token") if not cfg.get(k)]
            say("ok" if not missing else "fail", "config.json",
                "present" if not missing else f"missing {missing}")
        except Exception as exc:  # noqa: BLE001
            cfg = {}
            say("fail", "config.json", f"unreadable: {exc}")
    else:
        cfg = {}
        say("warn", "config.json", "absent — install.ps1 creates it")

    # python deps
    try:
        import aiohttp  # noqa: F401
        say("ok", "aiohttp", "imported")
    except Exception as exc:  # noqa: BLE001
        say("fail", "aiohttp", str(exc))

    # ffmpeg and what it can do
    ffmpeg = cfg.get("ffmpeg") or shutil.which("ffmpeg")
    if not ffmpeg or not Path(str(ffmpeg)).exists() and not shutil.which(str(ffmpeg)):
        say("fail", "ffmpeg", "not found — install.ps1 downloads it")
    else:
        say("ok", "ffmpeg", str(ffmpeg))
        try:
            enc = subprocess.run([str(ffmpeg), "-hide_banner", "-encoders"],
                                 capture_output=True, text=True, timeout=20).stdout
            filt = subprocess.run([str(ffmpeg), "-hide_banner", "-filters"],
                                  capture_output=True, text=True, timeout=20).stdout
            for name in ("h264_amf", "h264_nvenc", "h264_qsv", "libx264"):
                have = name in enc
                say("ok" if have else "warn", f"encoder {name}",
                    "built in" if have else "not in this build (normal for other GPUs)")
            say("ok" if "ddagrab" in filt else "fail", "filter ddagrab",
                "available" if "ddagrab" in filt else "missing — need a newer build")
        except Exception as exc:  # noqa: BLE001
            say("warn", "ffmpeg probe", str(exc))

    # cloudflared
    cf = cfg.get("cloudflared") or shutil.which("cloudflared")
    if cf and Path(str(cf)).exists():
        say("ok", "cloudflared", str(cf))
    else:
        say("warn", "cloudflared", "absent — LAN only, or run install.ps1")

    # win32 layer
    try:
        import win32
        win32.dpi_aware()
        win32.Input()
        say("ok", "win32 / SendInput", "ready")
    except Exception as exc:  # noqa: BLE001
        say("fail", "win32 / SendInput", str(exc))

    # hooks
    try:
        import hooks
        hooks.start()
        import time
        time.sleep(0.4)
        state = "ok" if hooks.FG.title or hooks.CUR.shape else "warn"
        say(state, "hooks",
            f"focus='{hooks.FG.title[:40]}' cursor={hooks.CUR.shape}")
    except Exception as exc:  # noqa: BLE001
        say("fail", "hooks", str(exc))

    # port
    port = int(cfg.get("port", 8099))
    with socket.socket() as s:
        s.settimeout(0.3)
        busy = s.connect_ex(("127.0.0.1", port)) == 0
    say("warn" if busy else "ok", f"port {port}",
        "in use (server already running)" if busy else "free")

    print(f"\n{ok} ok, {warn} warn, {fail} fail")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
