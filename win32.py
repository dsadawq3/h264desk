# SPDX-License-Identifier: AGPL-3.0-or-later
"""Thin, boring Win32 layer: only what h264desk needs.

Everything here is one-screen obvious: input injection, the low-level mouse hook,
the clipboard and DPI awareness. No business logic, so the server stays readable.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

# mouse
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOVE, LDOWN, LUP = 0x0001, 0x0002, 0x0004
RDOWN, RUP, MDOWN, MUP = 0x0008, 0x0010, 0x0020, 0x0040
WHEEL, HWHEEL, ABSOLUTE, VIRTUALDESK = 0x0800, 0x1000, 0x8000, 0x4000
KEYUP, UNICODE = 0x0002, 0x0004

VX, VY, VW, VH = 76, 77, 78, 79          # SM_{X,Y}VIRTUALSCREEN, SM_C{V,H}VIRTUALSCREEN
CURSOR_SHOWING = 0x0001
WH_MOUSE_LL = 14
CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002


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


# --------------------------------------------------------------------------- #
# cursor: WH_MOUSE_LL hook keeps position and shape without polling the screen
# --------------------------------------------------------------------------- #

SHAPES = {
    32512: "arrow", 32513: "ibeam", 32514: "wait", 32515: "cross", 32516: "up",
    32640: "size", 32641: "icon", 32642: "nwse", 32643: "nesw", 32644: "ew",
    32645: "ns", 32646: "move", 32648: "no", 32649: "hand", 32650: "progress",
    32651: "help",
}


class Cursor:
    HIDE_DELAY = 0.35

    def __init__(self) -> None:
        self.x = self.y = 0
        self.shape = "arrow"
        self.visible = True
        self._hidden_at: float | None = None
        self._shape_at = 0.0
        self._by_handle = {}
        for ident, name in SHAPES.items():
            handle = user32.LoadCursorW(None, ctypes.cast(ident, w.LPCWSTR))
            if handle:
                self._by_handle[int(handle)] = name

    def sync(self) -> None:
        info = CURSORINFO()
        info.cbSize = ctypes.sizeof(CURSORINFO)
        if not user32.GetCursorInfo(ctypes.byref(info)):
            return
        self.x, self.y = info.ptScreenPos.x, info.ptScreenPos.y
        now = time.monotonic()
        # Windows blinks the pointer while typing; only a sustained hide counts,
        # otherwise the drawn cursor flickers on the phone.
        if info.flags & CURSOR_SHOWING:
            self._hidden_at = None
            self.visible = True
        elif self._hidden_at is None:
            self._hidden_at = now
        elif now - self._hidden_at > self.HIDE_DELAY:
            self.visible = False
        if now - self._shape_at > 0.1:
            self._shape_at = now
            self.shape = self._by_handle.get(int(info.hCursor or 0), self.shape)


CUR = Cursor()
HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)

user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, w.HMODULE, w.DWORD)
user32.SetWindowsHookExW.restype = w.HANDLE
user32.CallNextHookEx.argtypes = (w.HANDLE, ctypes.c_int, w.WPARAM, w.LPARAM)
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.GetMessageW.argtypes = (ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
user32.TranslateMessage.argtypes = (ctypes.POINTER(w.MSG),)
user32.DispatchMessageW.argtypes = (ctypes.POINTER(w.MSG),)
user32.DispatchMessageW.restype = ctypes.c_ssize_t

_BUTTONS = {0x0201, 0x0202, 0x0204, 0x0205, 0x020A, 0x020E}


@HOOKPROC
def _hook(n_code, w_param, l_param):  # noqa: ANN001
    if n_code >= 0:
        try:
            pt = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents.pt
            CUR.x, CUR.y = int(pt.x), int(pt.y)
            if w_param in _BUTTONS:
                CUR.sync()
        except Exception:  # noqa: BLE001
            pass
    return user32.CallNextHookEx(None, n_code, w_param, l_param)


def start_hook() -> None:
    def run() -> None:
        if not user32.SetWindowsHookExW(WH_MOUSE_LL, _hook, None, 0):
            print(f"[hook] install failed, err={ctypes.get_last_error()}", file=sys.stderr)
            return
        print("[hook] WH_MOUSE_LL up", flush=True)
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    threading.Thread(target=run, name="mouse-hook", daemon=True).start()


# --------------------------------------------------------------------------- #
# clipboard
# --------------------------------------------------------------------------- #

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
