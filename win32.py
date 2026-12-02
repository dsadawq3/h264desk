# SPDX-License-Identifier: AGPL-3.0-or-later
"""Win32 calls used by h264desk: SendInput, focus helpers, clipboard, DPI.

Hooks live in hooks.py, because they are event driven; this module is only
"call a function, get a result".
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOVE, LDOWN, LUP = 0x0001, 0x0002, 0x0004
RDOWN, RUP, MDOWN, MUP = 0x0008, 0x0010, 0x0020, 0x0040
WHEEL, HWHEEL, ABSOLUTE, VIRTUALDESK = 0x0800, 0x1000, 0x8000, 0x4000
KEYUP, UNICODE = 0x0002, 0x0004

VX, VY, VW, VH = 76, 77, 78, 79          # SM_{X,Y}VIRTUALSCREEN, SM_C{V,H}VIRTUALSCREEN
CURSOR_SHOWING = 0x0001
CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002

# OCR_* cursor ids -> the names the client knows
SHAPES = {
    32512: "arrow", 32513: "ibeam", 32514: "wait", 32515: "cross", 32516: "up",
    32640: "size", 32641: "icon", 32642: "nwse", 32643: "nesw", 32644: "ew",
    32645: "ns", 32646: "move", 32648: "no", 32649: "hand", 32650: "progress",
    32651: "help",
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
                ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", w.DWORD), ("wParamL", w.WORD), ("wParamH", w.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _U)]


class POINT(ctypes.Structure):
    _fields_ = [("x", w.LONG), ("y", w.LONG)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", POINT), ("mouseData", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD),
                ("hCursor", w.HANDLE), ("ptScreenPos", POINT)]


user32.SendInput.argtypes = (w.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = w.UINT
user32.GetCursorInfo.argtypes = (ctypes.POINTER(CURSORINFO),)
user32.GetCursorInfo.restype = w.BOOL
user32.GetCursorPos.argtypes = (ctypes.POINTER(POINT),)
user32.GetCursorPos.restype = w.BOOL
user32.LoadCursorW.restype = w.HANDLE


def dpi_aware() -> None:
    """Physical pixels everywhere: the same numbers ddagrab captures."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        try:
            user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def send(*items: INPUT) -> None:
    if not items:
        return
    arr = (INPUT * len(items))(*items)
    if user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)) != len(items):
        print(f"[input] SendInput failed, err={ctypes.get_last_error()}", file=sys.stderr)


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE, u=_U(mi=MOUSEINPUT(dx, dy, data, flags, 0, 0)))


def _key(vk: int, up: bool) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD, u=_U(ki=KEYBDINPUT(vk, 0, KEYUP if up else 0, 0, 0)))


class Input:
    """Absolute mouse + unicode text + virtual-key chords, over the virtual screen."""

    def __init__(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.vx, self.vy = user32.GetSystemMetrics(VX), user32.GetSystemMetrics(VY)
        self.vw = max(1, user32.GetSystemMetrics(VW))
        self.vh = max(1, user32.GetSystemMetrics(VH))

    def move(self, x: int, y: int) -> None:
        nx = (x - self.vx) * 65535 // max(1, self.vw - 1)
        ny = (y - self.vy) * 65535 // max(1, self.vh - 1)
        send(_mouse(MOVE | ABSOLUTE | VIRTUALDESK, max(0, min(65535, nx)), max(0, min(65535, ny))))

    def move_by(self, dx: int, dy: int) -> None:
        """Relative move from wherever the pointer really is right now.

        Touchpad mode has to be relative: the phone's idea of the absolute
        position is always one broadcast old, and applying the gesture to a
        stale anchor makes the pointer jump. GetCursorPos is the truth.
        """
        pt = POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return
        self.move(pt.x + int(dx), pt.y + int(dy))

    def button(self, name: str, down: bool) -> None:
        pair = {"l": (LDOWN, LUP), "r": (RDOWN, RUP), "m": (MDOWN, MUP)}.get(name, (LDOWN, LUP))
        send(_mouse(pair[0 if down else 1]))

    def click(self, name: str = "l") -> None:
        self.button(name, True)
        self.button(name, False)

    def wheel(self, dy: int, dx: int = 0) -> None:
        send(*([_mouse(WHEEL, data=ctypes.c_long(dy * 120).value)] if dy else []),
             *([_mouse(HWHEEL, data=ctypes.c_long(dx * 120).value)] if dx else []))

    def text(self, s: str) -> None:
        for ch in s:
            if ch in "\n\t":
                vk = 0x0D if ch == "\n" else 0x09
                send(_key(vk, False), _key(vk, True))
                continue
            units = ch.encode("utf-16-le")
            for i in range(0, len(units), 2):
                code = int.from_bytes(units[i:i + 2], "little")
                send(INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, code, UNICODE, 0, 0))),
                     INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, code, UNICODE | KEYUP, 0, 0))))

    def key(self, vk: int, down: bool) -> None:
        send(_key(vk, not down))

    def chord(self, mods: list[int], vk: int) -> None:
        for m in mods:
            send(_key(m, False))
        send(_key(vk, False), _key(vk, True))
        for m in reversed(mods):
            send(_key(m, True))


def activate_under(x: int, y: int) -> None:
    """Focus the window under the pointer first, else Windows eats the click."""
    hwnd = user32.WindowFromPoint(POINT(x, y))
    if not hwnd:
        return
    root = user32.GetAncestor(hwnd, 2) or hwnd          # GA_ROOT
    if user32.GetForegroundWindow() == root:
        return
    send(_key(0x12, False), _key(0x12, True))           # bare Alt releases the lock
    user32.SetForegroundWindow(root)


kernel32.GlobalAlloc.argtypes = (w.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = w.HGLOBAL
kernel32.GlobalLock.argtypes = (w.HGLOBAL,)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = (w.HGLOBAL,)
kernel32.GlobalFree.argtypes = (w.HGLOBAL,)
user32.SetClipboardData.argtypes = (w.UINT, w.HANDLE)
user32.SetClipboardData.restype = w.HANDLE
user32.GetClipboardData.argtypes = (w.UINT,)
user32.GetClipboardData.restype = w.HANDLE


def clipboard_set(text: str) -> bool:
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def clipboard_get() -> str:
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
