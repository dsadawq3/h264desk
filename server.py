#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 h264desk contributors
"""
h264desk — remote desktop for a phone browser.

capture  : ddagrab (Desktop Duplication) -> h264_amf (Radeon hardware encoder)
transport: WebSocket, raw Annex-B access units (one frame per message)
decode   : WebCodecs VideoDecoder in the browser, drawn to <canvas>
cursor   : WH_MOUSE_LL low-level hook -> position + shape pushed to the client,
           so the pointer is drawn locally with no frame latency
input    : SendInput through ctypes (absolute mouse, unicode text, vk chords)
encoder  : runs only while at least one viewer is attached
"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import hmac
import json
import re
import secrets
import sys
import threading
import time
from collections import deque
from ctypes import wintypes
from pathlib import Path

from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"


def _ensure_std_streams() -> None:
    """Under pythonw.exe sys.stdout is None; send prints to server.log."""
    if sys.stdout is None or sys.stderr is None:
        f = open(ROOT / "server.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = f
        if sys.stderr is None:
            sys.stderr = f


_ensure_std_streams()


def single_instance() -> bool:
    """Two servers must never share port 8099: on Windows SO_REUSEADDR lets
    both bind, which silently splits clients between two encoders and two
    tunnels. A named mutex is the only reliable guard."""
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, "Global\\h264desk-singleton")
    if not handle:
        return True
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #

def load_config() -> dict:
    cfg = {
        "port": 8099,
        "path": secrets.token_hex(10),
        "token": secrets.token_hex(16),
        "ffmpeg": "ffmpeg",
        "cloudflared": str(ROOT / "cloudflared.exe"),
        "monitor": 0,
        "fps": 30,
        "bitrate": "6M",
        "preset": "hd",
        "encoder": "amf",
        "tunnel": True,
        "idle_stop": 12,
    }
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception as exc:  # noqa: BLE001
            print(f"[cfg] {CONFIG_PATH.name} ignored: {exc}", file=sys.stderr)
    # a config written by an older version may miss the path/token: persist
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
    except Exception:  # noqa: BLE001
        raw = {}
    if not raw.get("path") or not raw.get("token"):
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


CFG = load_config()

PRESETS = {
    "hd": {"width": 1920, "fps": 30, "bitrate": "6M"},
    "eco": {"width": 1280, "fps": 20, "bitrate": "3M"},
}


# --------------------------------------------------------------------------- #
# Win32 plumbing
# --------------------------------------------------------------------------- #

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:  # noqa: BLE001
    try:
        user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CURSOR_SHOWING = 0x0001


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE), ("ptScreenPos", POINT)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetCursorInfo.argtypes = (ctypes.POINTER(CURSORINFO),)
user32.GetCursorInfo.restype = wintypes.BOOL

VK = {
    "esc": 0x1B, "tab": 0x09, "enter": 0x0D, "backspace": 0x08, "delete": 0x2E,
    "space": 0x20, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "insert": 0x2D,
    "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "capslock": 0x14,
}


def _send(*inputs: INPUT) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        print(f"[input] SendInput {sent}/{len(inputs)} err={ctypes.get_last_error()}", file=sys.stderr)


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(dx, dy, data, flags, 0, 0)))


def _key(vk: int, up: bool) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD,
                 u=_INPUTUNION(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, 0)))


user32.WindowFromPoint.argtypes = (POINT,)
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.SetForegroundWindow.restype = wintypes.BOOL


def activate_under(x: int, y: int) -> None:
    """Bring the window under the pointer to the foreground before clicking.

    Without this the first tap on an inactive window (an admin tool, a dialog
    that just appeared) is swallowed by Windows as an activation click.
    """
    hwnd = user32.WindowFromPoint(POINT(x, y))
    if not hwnd:
        return
    root = user32.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT
    if user32.GetForegroundWindow() == root:
        return
    # a bare Alt press releases the foreground lock for SetForegroundWindow
    _send(_key(0x12, False), _key(0x12, True))
    user32.SetForegroundWindow(root)


class Injector:
    """Mouse/keyboard injection over the whole virtual desktop."""

    def __init__(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        self.vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        self.vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        self.vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

    def move(self, x: int, y: int) -> None:
        ax = int(round((x - self.vx) * 65535 / max(1, self.vw - 1)))
        ay = int(round((y - self.vy) * 65535 / max(1, self.vh - 1)))
        _send(_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                     max(0, min(65535, ax)), max(0, min(65535, ay))))

    def button(self, name: str, down: bool) -> None:
        table = {
            "l": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "r": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "m": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        }
        flag = table.get(name, table["l"])[0 if down else 1]
        _send(_mouse(flag))

    def click(self, name: str = "l") -> None:
        self.button(name, True)
        self.button(name, False)

    def wheel(self, dy: int, dx: int = 0) -> None:
        parts = []
        if dy:
            parts.append(_mouse(MOUSEEVENTF_WHEEL, data=ctypes.c_long(dy * 120).value))
        if dx:
            parts.append(_mouse(MOUSEEVENTF_HWHEEL, data=ctypes.c_long(dx * 120).value))
        _send(*parts)

    def text(self, s: str) -> None:
        for ch in s:
            if ch == "\n":
                _send(_key(0x0D, False), _key(0x0D, True))
                continue
            if ch == "\t":
                _send(_key(0x09, False), _key(0x09, True))
                continue
            units = ch.encode("utf-16-le")
            for i in range(0, len(units), 2):
                code = int.from_bytes(units[i:i + 2], "little")
                down = INPUT(type=INPUT_KEYBOARD,
                             u=_INPUTUNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0)))
                up = INPUT(type=INPUT_KEYBOARD,
                           u=_INPUTUNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)))
                _send(down, up)

    def key(self, vk: int, down: bool) -> None:
        _send(_key(vk, not down))

    def chord(self, mods: list[int], vk: int) -> None:
        pressed = []
        for m in mods:
            _send(_key(m, False))
            pressed.append(m)
        _send(_key(vk, False), _key(vk, True))
        for m in reversed(pressed):
            _send(_key(m, True))


INP = Injector()


# --------------------------------------------------------------------------- #
# clipboard (Win32, no pwsh spawn)
# --------------------------------------------------------------------------- #

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = wintypes.HANDLE


def clipboard_set(text: str) -> bool:
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            kernel32.GlobalFree(h)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            return False
        return True
    finally:
        user32.CloseClipboard()


def clipboard_get() -> str:
    if not user32.OpenClipboard(None):
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


# --------------------------------------------------------------------------- #
# cursor: low-level mouse hook + shape
# --------------------------------------------------------------------------- #

WH_MOUSE_LL = 14

CURSOR_IDS = {
    32512: "arrow", 32513: "ibeam", 32514: "wait", 32515: "cross",
    32516: "up", 32640: "size", 32641: "icon", 32642: "nwse", 32643: "nesw",
    32644: "ew", 32645: "ns", 32646: "move", 32648: "no", 32649: "hand",
    32650: "progress", 32651: "help",
}


class Cursor:
    """Latest pointer state, fed by the WH_MOUSE_LL hook."""

    def __init__(self) -> None:
        self.x = 0
        self.y = 0
        self.shape = "arrow"
        self.visible = True
        self._hidden_since: float | None = None
        self._shape_by_handle: dict[int, str] = {}
        self._last_shape_check = 0.0
        user32.LoadCursorW.restype = wintypes.HANDLE
        for ident, name in CURSOR_IDS.items():
            h = user32.LoadCursorW(None, ctypes.cast(ident, wintypes.LPCWSTR))
            if h:
                self._shape_by_handle[int(h)] = name

    def update_from_system(self) -> None:
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if user32.GetCursorInfo(ctypes.byref(ci)):
            self.x = ci.ptScreenPos.x
            self.y = ci.ptScreenPos.y
            now = time.monotonic()
            # Windows hides the pointer for a moment while typing or during
            # repaints; only trust a hide that lasts, otherwise the drawn
            # cursor blinks on the phone.
            showing = bool(ci.flags & CURSOR_SHOWING)
            if showing:
                self._hidden_since = None
                self.visible = True
            elif self._hidden_since is None:
                self._hidden_since = now
            elif now - self._hidden_since > 0.35:
                self.visible = False
            if now - self._last_shape_check > 0.1:
                self._last_shape_check = now
                self.shape = self._shape_by_handle.get(int(ci.hCursor or 0), self.shape)

    def set_pos(self, x: int, y: int) -> None:
        self.x = x
        self.y = y


CUR = Cursor()

HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HMODULE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HANDLE
user32.CallNextHookEx.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
user32.DispatchMessageW.restype = ctypes.c_ssize_t


@HOOKPROC
def _mouse_hook(n_code, w_param, l_param):  # noqa: ANN001
    if n_code >= 0:
        try:
            info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            CUR.set_pos(int(info.pt.x), int(info.pt.y))
            if w_param in (0x0200, 0x0201, 0x0202, 0x0204, 0x0205, 0x020A, 0x020E):
                CUR.update_from_system()
        except Exception:  # noqa: BLE001
            pass
    return user32.CallNextHookEx(None, n_code, w_param, l_param)


def _hook_thread() -> None:
    hook = user32.SetWindowsHookExW(WH_MOUSE_LL, _mouse_hook, None, 0)
    if not hook:
        print(f"[hook] SetWindowsHookEx failed err={ctypes.get_last_error()}", file=sys.stderr)
        while True:
            time.sleep(3600)
    print("[hook] WH_MOUSE_LL installed", flush=True)
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def start_hook() -> None:
    threading.Thread(target=_hook_thread, name="mouse-hook", daemon=True).start()


# --------------------------------------------------------------------------- #
# H.264 access-unit framing
# --------------------------------------------------------------------------- #

class AUFramer:
    MAX_BUFFER = 8 * 1024 * 1024

    def __init__(self) -> None:
        self.buf = bytearray()
        self.sps: bytes | None = None
        self.pps: bytes | None = None

    @staticmethod
    def _start_codes(buf: bytearray) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        i = 0
        n = len(buf)
        while True:
            j = buf.find(b"\x00\x00\x01", i)
            if j < 0 or j + 3 >= n:
                break
            out.append((j, buf[j + 3] & 0x1F))
            i = j + 3
        return out

    def feed(self, data: bytes) -> list[tuple[bytes, bool]]:
        self.buf += data
        if len(self.buf) > self.MAX_BUFFER:
            print("[enc] buffer overflow, resync", file=sys.stderr)
            self.buf.clear()
            return []

        nals = self._start_codes(self.buf)
        if not nals:
            return []

        units: list[tuple[bytes, bool]] = []
        au_start = 0
        have_vcl = False
        for idx, (pos, nal_type) in enumerate(nals[:-1]):
            if nal_type == 9 and have_vcl:
                chunk = bytes(self.buf[au_start:pos])
                if chunk:
                    units.append(self._finalize(chunk))
                au_start = pos
                have_vcl = False
                continue
            if nal_type in (1, 5):
                have_vcl = True
            if nal_type in (7, 8):
                nxt = nals[idx + 1][0] if idx + 1 < len(nals) else len(self.buf)
                nal = bytes(self.buf[pos:nxt])
                if nal_type == 7:
                    self.sps = nal
                else:
                    self.pps = nal

        if au_start:
            del self.buf[:au_start]
        return units

    def _finalize(self, chunk: bytes) -> tuple[bytes, bool]:
        has_idr = False
        has_sps = False
        i = 0
        while True:
            j = chunk.find(b"\x00\x00\x01", i)
            if j < 0 or j + 3 >= len(chunk):
                break
            t = chunk[j + 3] & 0x1F
            if t == 5:
                has_idr = True
            elif t == 7:
                has_sps = True
            i = j + 3
        if has_idr and not has_sps and self.sps and self.pps:
            chunk = self.sps + self.pps + chunk
        return chunk, has_idr

    def drain(self) -> list[tuple[bytes, bool]]:
        if not self.buf:
            return []
        chunk = bytes(self.buf)
        self.buf.clear()
        return [self._finalize(chunk)]


# --------------------------------------------------------------------------- #
# encoder + hub
# --------------------------------------------------------------------------- #

def encoder_cmd(monitor: int, fps: int, bitrate: str, width: int, kind: str) -> list[str]:
    src = f"ddagrab=output_idx={monitor}:framerate={fps}:draw_mouse=0:dup_frames=0"
    vf = "hwdownload,format=bgra"
    if width and width < 1920:
        vf += f",scale={width}:-2:flags=fast_bilinear"
    base = [CFG["ffmpeg"], "-hide_banner", "-loglevel", "warning",
            "-f", "lavfi", "-i", src, "-vf", vf]
    if kind == "amf":
        ve = ["-c:v", "h264_amf", "-usage", "lowlatency", "-quality", "speed",
              "-rc", "cbr", "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", "1M",
              "-g", str(max(8, fps)), "-bf", "0", "-profile:v", "main", "-latency", "1"]
    else:
        ve = ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
              "-profile:v", "main", "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", "1M",
              "-g", str(max(8, fps)), "-bf", "0",
              "-x264-params", f"aud=1:keyint={max(8, fps)}:bframes=0:scenecut=0"]
    return base + ve + ["-f", "h264", "pipe:1"]


class Hub:
    def __init__(self) -> None:
        self.clients: dict[web.WebSocketResponse, bool] = {}
        self.frame_id = 0
        self.last_key: tuple[bytes, bool] | None = None
        self.last_key_at = 0.0
        self.last_restart_at = 0.0
        self.enc_task: asyncio.Task | None = None
        self.stop_task: asyncio.Task | None = None
        self.kind = str(CFG.get("encoder", "amf"))
        self.preset = str(CFG.get("preset", "hd"))
        self.monitor = int(CFG.get("monitor", 0))

    @property
    def fps(self) -> int:
        return int(PRESETS.get(self.preset, PRESETS["hd"])["fps"])

    @property
    def bitrate(self) -> str:
        return str(PRESETS.get(self.preset, PRESETS["hd"])["bitrate"])

    @property
    def width(self) -> int:
        return int(PRESETS.get(self.preset, PRESETS["hd"])["width"])

    def info(self) -> dict:
        return {"preset": self.preset, "monitor": self.monitor,
                "fps": self.fps, "bitrate": self.bitrate, "encoder": self.kind}

    async def broadcast_text(self, payload: dict) -> None:
        data = json.dumps(payload)
        for ws in list(self.clients):
            try:
                await ws.send_str(data)
            except Exception:  # noqa: BLE001
                self.clients.pop(ws, None)

    async def push(self, unit: tuple[bytes, bool]) -> None:
        data, key = unit
        self.frame_id += 1
        if key:
            self.last_key = unit
            self.last_key_at = time.monotonic()
        payload = bytes([1 if key else 0]) + data
        for ws in list(self.clients):
            try:
                await ws.send_bytes(payload)
            except Exception:  # noqa: BLE001
                self.clients.pop(ws, None)

    def ensure_fresh_key(self) -> None:
        """A viewer that joins mid-GOP sees nothing until the next IDR.

        With dup_frames=0 a static desktop may not produce a keyframe for
        minutes, so when the newest IDR is stale the encoder is restarted to
        force one. Guarded against restart storms.
        """
        if not self.clients:
            return
        if self.enc_task is None or self.enc_task.done():
            return
        now = time.monotonic()
        if now - self.last_key_at < 1.5:
            return
        if now - self.last_restart_at < 3.0:
            return
        self.last_restart_at = now
        print("[enc] stale keyframe, restarting for fresh IDR", flush=True)
        asyncio.create_task(self.restart_encoder())

    def ensure_encoder(self) -> None:
        if self.stop_task and not self.stop_task.done():
            self.stop_task.cancel()
            self.stop_task = None
        if self.enc_task and not self.enc_task.done():
            return
        self.enc_task = asyncio.create_task(encoder_loop())

    async def restart_encoder(self) -> None:
        await self.stop_encoder()
        if self.clients:
            self.ensure_encoder()

    async def stop_encoder(self) -> None:
        task = self.enc_task
        self.enc_task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    def schedule_idle_stop(self) -> None:
        if self.stop_task and not self.stop_task.done():
            self.stop_task.cancel()

        async def _later() -> None:
            try:
                await asyncio.sleep(float(CFG.get("idle_stop", 12)))
            except asyncio.CancelledError:
                return
            if not self.clients:
                print("[enc] no viewers, encoder stopped", flush=True)
                await self.stop_encoder()

        self.stop_task = asyncio.create_task(_later())


HUB = Hub()


async def encoder_loop() -> None:
    order = ["amf", "x264"] if HUB.kind != "x264" else ["x264"]
    attempt = 0
    while True:
        kind = order[min(attempt, len(order) - 1)]
        cmd = encoder_cmd(HUB.monitor, HUB.fps, HUB.bitrate, HUB.width, kind)
        started = time.time()
        proc = None
        print(f"[enc] start {kind} mon={HUB.monitor} {HUB.fps}fps {HUB.bitrate} w={HUB.width}", flush=True)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.DEVNULL, creationflags=NO_WINDOW)
            framer = AUFramer()
            stderr_task = asyncio.create_task(_drain_stderr(proc))
            assert proc.stdout is not None
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                for unit in framer.feed(chunk):
                    await HUB.push(unit)
            for unit in framer.drain():
                await HUB.push(unit)
            stderr_task.cancel()
            await proc.wait()
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"[enc] {kind} died: {exc}", file=sys.stderr)
        lived = time.time() - started
        print(f"[enc] {kind} exited after {lived:.1f}s", flush=True)
        attempt = 0 if lived > 20 else attempt + 1
        await asyncio.sleep(1.0)


async def _drain_stderr(proc) -> None:
    assert proc.stderr is not None
    while True:
        line = await proc.stderr.readline()
        if not line:
            return
        text = line.decode("utf-8", "replace").rstrip()
        if text:
            print(f"[ffmpeg] {text}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- #
# cursor broadcaster (60 Hz diff)
# --------------------------------------------------------------------------- #

async def cursor_loop() -> None:
    last = None
    while True:
        await asyncio.sleep(1 / 60)
        if not HUB.clients:
            continue
        snap = (CUR.x, CUR.y, CUR.shape, CUR.visible)
        if snap == last:
            continue
        last = snap
        await HUB.broadcast_text({
            "t": "cur", "x": CUR.x, "y": CUR.y,
            "s": CUR.shape, "v": CUR.visible,
        })


# --------------------------------------------------------------------------- #
# cloudflared quick tunnel
# --------------------------------------------------------------------------- #

TUNNEL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

# children must never flash a console window on the user's desktop
NO_WINDOW = 0x08000000


class Tunnel:
    def __init__(self) -> None:
        self.url: str | None = None
        self.proc = None
        self.enabled = bool(CFG.get("tunnel", True))

    async def run(self) -> None:
        exe = str(CFG.get("cloudflared") or "")
        if not self.enabled:
            return
        if not Path(exe).exists():
            print(f"[tun] cloudflared not found: {exe}", file=sys.stderr)
            return
        target = f"http://127.0.0.1:{int(CFG['port'])}"
        backoff = 3.0
        while True:
            print(f"[tun] starting quick tunnel -> {target}", flush=True)
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    exe, "tunnel", "--no-autoupdate", "--url", target,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                    stdin=asyncio.subprocess.DEVNULL, creationflags=NO_WINDOW)
                assert self.proc.stderr is not None
                while True:
                    line = await self.proc.stderr.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", "replace").rstrip()
                    m = TUNNEL_RE.search(text)
                    if m and m.group(0) != self.url:
                        self.url = m.group(0)
                        write_link()
                await self.proc.wait()
            except asyncio.CancelledError:
                if self.proc and self.proc.returncode is None:
                    self.proc.kill()
                raise
            except Exception as exc:  # noqa: BLE001
                print(f"[tun] died: {exc}", file=sys.stderr)
            self.url = None
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 2)


TUNNEL = Tunnel()


# --------------------------------------------------------------------------- #
# access: secret path prefix + cookie session + lockout
# --------------------------------------------------------------------------- #

SESSION_COOKIE = "wd"
COOKIE_MAX_AGE = 86400 * 365


def cookie_value() -> str:
    """The cookie is derived from the token, never the token itself."""
    return hmac.new(str(CFG["token"]).encode(), b"h264desk-cookie", hashlib.sha256).hexdigest()


def link_url() -> str:
    base = TUNNEL.url or f"http://127.0.0.1:{CFG['port']}"
    return f"{base}/{CFG['path']}/?k={CFG['token']}"


def write_link() -> None:
    url = link_url()
    (ROOT / "current_url.txt").write_text(url + "\n", encoding="utf-8")
    with open(ROOT / "url_history.log", "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {url}\n")
    print(f"[web] link {url}", flush=True)


class Auth:
    """The secret lives in the path; a cookie keeps it out of the address bar.

    Guessing is hopeless against 80 random bits, so this is not about "they will
    get in": it is about noise, self-protection and not punishing the owner.

    * localhost is never counted - that is you, the tunnel and every health check;
    * a single IP gets 20 misses in 5 minutes before a 10 minute ban;
    * rotation only on a real wave (150 misses/minute or 600/10 minutes) and at
      most once per 30 minutes, so a leaked link does not flap your own access.
    """

    IP_WINDOW = 300.0
    IP_LIMIT = 20
    IP_BAN = 600.0
    BURST_WINDOW = 60.0
    BURST_LIMIT = 150
    TOTAL_WINDOW = 600.0
    TOTAL_LIMIT = 600
    ROTATE_COOLDOWN = 1800.0
    LOCAL = {"127.0.0.1", "::1", ""}

    def __init__(self) -> None:
        self.ip_events: dict[str, deque] = {}
        self.banned: dict[str, float] = {}
        self.events: deque = deque()
        self.last_rotate = 0.0
        self.rotating = False

    @staticmethod
    def ok_token(value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(str(value), str(CFG["token"]))

    @staticmethod
    def ok_cookie(value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(str(value), cookie_value())

    def is_banned(self, ip: str) -> bool:
        if ip in self.LOCAL:
            return False
        until = self.banned.get(ip, 0.0)
        if until and time.monotonic() < until:
            return True
        if until:
            self.banned.pop(ip, None)
            self.ip_events.pop(ip, None)
        return False

    def fail(self, ip: str) -> None:
        if ip in self.LOCAL:
            return
        now = time.monotonic()

        q = self.ip_events.setdefault(ip, deque())
        q.append(now)
        while q and now - q[0] > self.IP_WINDOW:
            q.popleft()
        if len(q) >= self.IP_LIMIT:
            self.banned[ip] = now + self.IP_BAN
            q.clear()
            print(f"[auth] {ip} banned for {int(self.IP_BAN // 60)} min", flush=True)

        self.events.append(now)
        while self.events and now - self.events[0] > self.TOTAL_WINDOW:
            self.events.popleft()

        if self.rotating or now - self.last_rotate < self.ROTATE_COOLDOWN:
            return
        burst = sum(1 for t in self.events if now - t <= self.BURST_WINDOW)
        if burst >= self.BURST_LIMIT or len(self.events) >= self.TOTAL_LIMIT:
            self.rotating = True
            self.last_rotate = now
            print(f"[auth] wave detected ({burst}/min, {len(self.events)}/10min): rotating", flush=True)
            asyncio.get_running_loop().create_task(rotate_now())


AUTH = Auth()


def client_ip(request: web.Request) -> str:
    cf = request.headers.get("CF-Connecting-IP")
    if cf:
        return cf.strip()
    xff = request.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.remote or "?"


async def rotate_now() -> None:
    CFG["path"] = secrets.token_hex(10)
    CFG["token"] = secrets.token_hex(16)
    try:
        CONFIG_PATH.write_text(json.dumps(CFG, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[auth] cannot save config: {exc}", file=sys.stderr)
    print(f"[auth] new path /{CFG['path']}/", flush=True)
    proc = TUNNEL.proc
    if proc is not None and proc.returncode is None:
        proc.kill()          # the tunnel loop restarts it and writes the new link
    else:
        write_link()
    await HUB.broadcast_text({"t": "hello", "reload": True, **HUB.info()})
    AUTH.rotating = False


# --------------------------------------------------------------------------- #
# web app
# --------------------------------------------------------------------------- #

ALLOWED_EXT = {".js", ".css", ".png", ".svg", ".ico", ".woff2", ".webmanifest"}


async def index(request: web.Request) -> web.Response:
    resp = web.FileResponse(ROOT / "static" / "index.html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def static_file(request: web.Request, rel: str) -> web.Response:
    base = (ROOT / "static").resolve()
    if not rel or ".." in rel or rel.startswith(("/", "\\")):
        raise web.HTTPNotFound()
    path = (base / rel).resolve()
    if base not in path.parents or not path.is_file():
        raise web.HTTPNotFound()
    if path.suffix.lower() not in ALLOWED_EXT:
        raise web.HTTPNotFound()
    resp = web.FileResponse(path)
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=0)
    await ws.prepare(request)
    HUB.clients[ws] = True
    print(f"[ws] client in ({len(HUB.clients)})", flush=True)
    HUB.ensure_encoder()
    HUB.ensure_fresh_key()
    try:
        await ws.send_json({"t": "hello", **HUB.info()})
        CUR.update_from_system()
        await ws.send_str(json.dumps({"t": "cur", "x": CUR.x, "y": CUR.y,
                                      "s": CUR.shape, "v": CUR.visible}))
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    handle_input(json.loads(msg.data), ws)
                except Exception as exc:  # noqa: BLE001
                    print(f"[in] {exc}: {msg.data[:120]}", file=sys.stderr)
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        HUB.clients.pop(ws, None)
        print(f"[ws] client out ({len(HUB.clients)})", flush=True)
        if not HUB.clients:
            HUB.schedule_idle_stop()
    return ws


async def health(request: web.Request) -> web.Response:
    return web.json_response({
        "ok": True,
        "clients": len(HUB.clients),
        "frames": HUB.frame_id,
        "encoder_running": bool(HUB.enc_task and not HUB.enc_task.done()),
        "tunnel": TUNNEL.url,
        **HUB.info(),
    })


async def route(request: web.Request, rest: str) -> web.StreamResponse:
    if rest in ("", "index.html"):
        return await index(request)
    if rest == "ws":
        return await ws_handler(request)
    if rest == "health":
        return await health(request)
    if rest.startswith("static/"):
        return await static_file(request, rest[len("static/"):])
    raise web.HTTPNotFound()


async def dispatcher(request: web.Request) -> web.StreamResponse:
    """Everything lives under /<secret>/. Any other path is a plain 404, so a
    scanner cannot even tell what this service is."""
    prefix = "/" + str(CFG["path"])
    path = request.path
    if not (path == prefix or path.startswith(prefix + "/")):
        raise web.HTTPNotFound()

    if AUTH.is_banned(client_ip(request)):
        raise web.HTTPTooManyRequests()

    rest = path[len(prefix):].strip("/")
    token = request.query.get("k")
    cookie = request.cookies.get(SESSION_COOKIE)

    if token is not None:
        if not AUTH.ok_token(token):
            AUTH.fail(client_ip(request))
            raise web.HTTPForbidden()
        if rest in ("", "index.html"):
            # the key must not stay in the address bar, history or Referer
            resp: web.StreamResponse = web.HTTPFound(prefix + "/")
        else:
            resp = await route(request, rest)
        resp.set_cookie(SESSION_COOKIE, cookie_value(), max_age=COOKIE_MAX_AGE,
                        httponly=True, samesite="Lax")
        return resp

    if not AUTH.ok_cookie(cookie):
        AUTH.fail(client_ip(request))
        raise web.HTTPForbidden()

    return await route(request, rest)


async def _strip_server_header(request: web.Request, response: web.StreamResponse) -> None:
    response.headers.pop("Server", None)


def build_app() -> web.Application:
    app = web.Application()
    app.on_response_prepare.append(_strip_server_header)
    app.router.add_route("*", "/{tail:.*}", dispatcher)
    return app


async def main() -> None:
    if not single_instance():
        print("[web] another instance is already running, exiting", flush=True)
        return
    start_hook()
    app = build_app()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", int(CFG["port"]))
    await site.start()
    print(f"[web] listening on 127.0.0.1:{CFG['port']} path /{CFG['path']}/", flush=True)
    if TUNNEL.enabled:
        (ROOT / "current_url.txt").write_text("starting…\n", encoding="utf-8")

    tasks = [asyncio.create_task(cursor_loop()), asyncio.create_task(TUNNEL.run())]
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
        await HUB.stop_encoder()
        await runner.cleanup()


def handle_input(msg: dict, ws: web.WebSocketResponse | None = None) -> None:
    t = msg.get("t")
    if t == "m":
        INP.move(int(msg["x"]), int(msg["y"]))
    elif t == "c":
        b, d = str(msg.get("b", "l")), bool(msg.get("d"))
        if d and b == "l":
            activate_under(CUR.x, CUR.y)
        INP.button(b, d)
    elif t == "click":
        activate_under(CUR.x, CUR.y)
        INP.click(str(msg.get("b", "l")))
    elif t == "w":
        INP.wheel(int(msg.get("dy", 0)), int(msg.get("dx", 0)))
    elif t == "t":
        INP.text(str(msg.get("s", "")))
    elif t == "k":
        INP.key(int(msg["vk"]), bool(msg.get("d")))
    elif t == "kk":
        INP.key(int(msg["vk"]), True)
        INP.key(int(msg["vk"]), False)
    elif t == "combo":
        INP.chord([int(m) for m in msg.get("mods", [])], int(msg["vk"]))
    elif t == "clip":
        text = str(msg.get("s", ""))
        ok = clipboard_set(text)
        print(f"[clip] set {len(text)} chars ok={ok}", flush=True)
        if ok and msg.get("paste"):
            INP.chord([0x11], 0x56)
        if ws is not None:
            asyncio.create_task(ws.send_str(json.dumps({"t": "clipok", "ok": ok})))
    elif t == "getclip":
        text = clipboard_get()
        print(f"[clip] get {len(text)} chars", flush=True)
        if ws is not None:
            asyncio.create_task(ws.send_str(json.dumps({"t": "clipdata", "s": text})))
    elif t == "preset":
        p = str(msg.get("p", "hd"))
        if p in PRESETS:
            HUB.preset = p
            asyncio.create_task(_apply_settings())
    elif t == "monitor":
        HUB.monitor = int(msg.get("i", 0))
        INP.refresh()
        asyncio.create_task(_apply_settings())


async def _apply_settings() -> None:
    await HUB.broadcast_text({"t": "hello", **HUB.info()})
    await HUB.restart_encoder()


    tasks = [asyncio.create_task(cursor_loop()), asyncio.create_task(TUNNEL.run())]
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
        await HUB.stop_encoder()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
