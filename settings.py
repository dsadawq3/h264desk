# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings: paths, presets and the live config dict.

Everything else imports CFG from here, so there is exactly one source of truth
and no import cycles.
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"

# width, fps, bitrate
PRESETS = {"hd": (1920, 30, "6M"), "eco": (1280, 20, "3M")}

NO_WINDOW = 0x08000000          # children must never flash a console
LOCAL_IPS = {"127.0.0.1", "::1", ""}


def save_config(cfg: dict | None = None) -> None:
    CONFIG.write_text(json.dumps(cfg or CFG, indent=2), encoding="utf-8")


def load_config() -> dict:
    cfg = {"port": 8099, "path": secrets.token_hex(10), "token": secrets.token_hex(16),
           "ffmpeg": "ffmpeg", "cloudflared": str(ROOT / "cloudflared.exe"),
           "monitor": 0, "preset": "hd", "encoder": "auto", "tunnel": True,
           "idle_stop": 12, "tunnel_mode": "quick", "tunnel_name": "", "tunnel_hostname": ""}
    stored = {}
    if CONFIG.exists():
        try:
            stored = json.loads(CONFIG.read_text(encoding="utf-8"))
            cfg.update(stored)
        except Exception as exc:  # noqa: BLE001
            print(f"[cfg] {CONFIG.name} ignored: {exc}", file=sys.stderr)
    if not (stored.get("path") and stored.get("token")):
        save_config(cfg)          # first start, or a config from an older version
    return cfg


def log_to_file_if_headless() -> None:
    # pythonw.exe has no stdout; keep the log instead of losing it.
    if sys.stdout is None or sys.stderr is None:
        stream = open(ROOT / "server.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


CFG = load_config()
