"""Auto mode: press the ult key through Windows, like a keyboard macro.

This is an ordinary Windows key press (SendInput with the key's scan code, which
games read), exactly like v0.2's Auto mode. Nothing here hides it from anything.
"""

from __future__ import annotations

import ctypes
import os
import sys

from frametrigger.core.keys import VK
from frametrigger.core.timing import sleep_until, clock

IS_WIN = sys.platform == "win32"
EXTENDED_KEYS = {"Insert", "Delete", "Home", "End", "Page Up", "Page Down"}
# name: (down flag, up flag, mouseData)
MOUSE_BUTTONS = {
    "Mouse Left": (0x0002, 0x0004, 0), "Mouse Right": (0x0008, 0x0010, 0),
    "Mouse Middle": (0x0020, 0x0040, 0), "Mouse 4": (0x0080, 0x0100, 1), "Mouse 5": (0x0080, 0x0100, 2),
}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x0001, 0x0002, 0x0008


# Windows SendInput structures (fixed-width types so the layout matches 64-bit Windows).
class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16), ("wParamH", ctypes.c_uint16)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = (ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int)
    _user32.SendInput.restype = ctypes.c_uint
    _user32.MapVirtualKeyW.argtypes = (ctypes.c_uint, ctypes.c_uint)
    _user32.MapVirtualKeyW.restype = ctypes.c_uint


def _input_for(name: str, up: bool) -> _INPUT:
    inp = _INPUT()
    if name in MOUSE_BUTTONS:
        down_flag, up_flag, data = MOUSE_BUTTONS[name]
        inp.type = 0
        inp.mi = _MOUSEINPUT(0, 0, data, up_flag if up else down_flag, 0, 0)
        return inp
    vk = VK[name]
    scan = _user32.MapVirtualKeyW(vk, 0) if IS_WIN else 0
    flags = KEYEVENTF_KEYUP if up else 0
    inp.type = 1
    if scan:  # games read scan codes, so send those when Windows knows one
        flags |= KEYEVENTF_SCANCODE
        if name in EXTENDED_KEYS:
            flags |= KEYEVENTF_EXTENDEDKEY
        inp.ki = _KEYBDINPUT(0, scan, flags, 0, 0)
    else:
        inp.ki = _KEYBDINPUT(vk, 0, flags, 0, 0)
    return inp


def _send(inp: _INPUT) -> None:
    if _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) != 1:
        raise OSError(f"Windows refused the key press (error {ctypes.get_last_error()}).")


def press_key(name: str, hold_ms: int = 50) -> float:
    """Press and release a key or mouse button. Returns the time it went down."""
    if not IS_WIN:
        raise OSError("Auto mode needs Windows.")
    if name not in VK and name not in MOUSE_BUTTONS:
        raise OSError(f"Unknown key: {name}")
    down, up = _input_for(name, False), _input_for(name, True)
    _send(down)
    t_down = clock()
    try:
        sleep_until(t_down + max(10, hold_ms) / 1000)
    finally:
        _send(up)
    return t_down


def is_admin() -> bool:
    if not IS_WIN:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """Start FrameTrigger again with admin rights (needed if the game runs as admin)."""
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, ""
    else:
        exe, params = sys.executable, f'"{os.path.abspath(sys.argv[0])}"'
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32
