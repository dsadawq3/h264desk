# SPDX-License-Identifier: AGPL-3.0-or-later
"""Windows hooks: cursor, focused window, local keyboard activity.

Three separate Windows mechanisms, one small module:

    WH_MOUSE_LL          low level mouse: exact cursor position, no polling
    SetWinEventHook      EVENT_SYSTEM_FOREGROUND: title of the active window
    WH_KEYBOARD_LL       real (non injected) keystrokes: is a human at the PC?

Both low level hooks report whether the event was injected, so our own SendInput
traffic is never mistaken for a human touching the machine.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes as w

from win32 import (CURSOR_SHOWING, CURSORINFO, MSLLHOOKSTRUCT, SHAPES, POINT,
                   user32)

WH_MOUSE_LL = 14
WH_KEYBOARD_LL = 13
EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002

LLMHF_INJECTED = 0x00000001
LLKHF_INJECTED = 0x00000010


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", w.DWORD), ("scanCode", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


# --------------------------------------------------------------------------- #
# cursor
# --------------------------------------------------------------------------- #

class Cursor:
    """Position and shape of the pointer, kept up to date by WH_MOUSE_LL."""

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


class Focus:
    """Title of the window that currently has the keyboard focus."""

    def __init__(self) -> None:
        self.title = ""
        self.hwnd = 0

    def _read(self, hwnd: int) -> None:
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            self.title, self.hwnd = "", 0
            return
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        self.hwnd = hwnd
        self.title = buf.value[:160]

    def sync(self) -> None:
        hwnd = user32.GetForegroundWindow()
        if hwnd and hwnd != self.hwnd:
            self._read(hwnd)


FG = Focus()


class LocalUser:
    """Real mouse/keyboard events, i.e. a human sitting at the PC."""

    def __init__(self) -> None:
        self.last_at = 0.0
        self.keystrokes = 0

    def touch(self) -> None:
        self.last_at = time.monotonic()

    @property
    def busy(self) -> bool:
        return time.monotonic() - self.last_at < 2.0


HUMAN = LocalUser()


# --------------------------------------------------------------------------- #
# hooks
# --------------------------------------------------------------------------- #

HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG,
                                  w.DWORD, w.DWORD)

user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, w.HMODULE, w.DWORD)
user32.SetWindowsHookExW.restype = w.HANDLE
user32.CallNextHookEx.argtypes = (w.HANDLE, ctypes.c_int, w.WPARAM, w.LPARAM)
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.GetMessageW.argtypes = (ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
user32.TranslateMessage.argtypes = (ctypes.POINTER(w.MSG),)
user32.DispatchMessageW.argtypes = (ctypes.POINTER(w.MSG),)
user32.DispatchMessageW.restype = ctypes.c_ssize_t
user32.SetWinEventHook.argtypes = (w.DWORD, w.DWORD, w.HMODULE, WINEVENTPROC,
                                   w.DWORD, w.DWORD, w.DWORD)
user32.SetWinEventHook.restype = w.HANDLE

_BUTTONS = {0x0201, 0x0202, 0x0204, 0x0205, 0x020A, 0x020E}


@HOOKPROC
def _mouse_proc(n_code, w_param, l_param):  # noqa: ANN001
    if n_code >= 0:
        try:
            info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            CUR.x, CUR.y = int(info.pt.x), int(info.pt.y)
            if not info.flags & LLMHF_INJECTED:
                HUMAN.touch()
            if w_param in _BUTTONS:
                CUR.sync()
        except Exception:  # noqa: BLE001
            pass
    return user32.CallNextHookEx(None, n_code, w_param, l_param)


@HOOKPROC
def _key_proc(n_code, w_param, l_param):  # noqa: ANN001
    if n_code >= 0:
        try:
            info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if not info.flags & LLKHF_INJECTED:
                HUMAN.keystrokes += 1
                HUMAN.touch()
        except Exception:  # noqa: BLE001
            pass
    return user32.CallNextHookEx(None, n_code, w_param, l_param)


@WINEVENTPROC
def _focus_proc(_hook, event, hwnd, _obj, _child, _thread, _time):  # noqa: ANN001
    if event == EVENT_SYSTEM_FOREGROUND and hwnd:
        try:
            FG._read(hwnd)
        except Exception:  # noqa: BLE001
            pass


def _pump() -> None:
    msg = w.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def _install(name: str, hook_id: int, proc) -> bool:  # noqa: ANN001
    handle = user32.SetWindowsHookExW(hook_id, proc, None, 0)
    if not handle:
        print(f"[hook] {name} failed, err={ctypes.get_last_error()}", file=sys.stderr)
        return False
    print(f"[hook] {name} up", flush=True)
    return True


def start() -> None:
    """One thread for the hook chain, one for the foreground WinEvent."""
    def hooks() -> None:
        _install("WH_MOUSE_LL", WH_MOUSE_LL, _mouse_proc)
        _install("WH_KEYBOARD_LL", WH_KEYBOARD_LL, _key_proc)
        _pump()

    def focus() -> None:
        handle = user32.SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, _focus_proc,
            0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
        if not handle:
            print(f"[hook] SetWinEventHook failed, err={ctypes.get_last_error()}",
                  file=sys.stderr)
            return
        print("[hook] EVENT_SYSTEM_FOREGROUND up", flush=True)
        FG.sync()
        _pump()

    threading.Thread(target=hooks, name="hooks", daemon=True).start()
    threading.Thread(target=focus, name="focus-hook", daemon=True).start()
