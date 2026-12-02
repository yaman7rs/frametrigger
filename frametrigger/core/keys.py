"""Reading (never sending) key presses: used for hotkeys and practice feedback."""

from __future__ import annotations

import sys

IS_WIN = sys.platform == "win32"

VK = {chr(c): c for c in range(ord("A"), ord("Z") + 1)}
VK.update({str(d): 0x30 + d for d in range(10)})
VK.update({f"F{i}": 0x6F + i for i in range(1, 13)})
VK.update({f"Num {d}": 0x60 + d for d in range(10)})
VK.update({
    "Space": 0x20, "Tab": 0x09, "Enter": 0x0D, "Shift": 0x10, "Ctrl": 0x11, "Alt": 0x12,
    "Caps Lock": 0x14, "Pause": 0x13, "Scroll Lock": 0x91, "Insert": 0x2D, "Delete": 0x2E,
    "Home": 0x24, "End": 0x23, "Page Up": 0x21, "Page Down": 0x22,
    "Mouse Left": 0x01, "Mouse Right": 0x02, "Mouse Middle": 0x04, "Mouse 4": 0x05, "Mouse 5": 0x06,
})
KEY_CHOICES = list(VK)
HOTKEY_CHOICES = [f"F{i}" for i in range(1, 13)] + [
    "Insert", "Home", "End", "Page Up", "Page Down", "Pause", "Scroll Lock", "Mouse 4", "Mouse 5"]

if IS_WIN:
    import ctypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short


def key_is_down(name: str) -> bool:
    if not IS_WIN or name not in VK:
        return False
    return bool(_user32.GetAsyncKeyState(VK[name]) & 0x8000)


class EdgeDetector:
    """Turns 'is down' readings into single 'was just pressed' events."""

    def __init__(self, read=key_is_down):
        self.read = read
        self.prev: dict[str, bool] = {}

    def pressed(self, name: str) -> bool:
        down = self.read(name)
        was = self.prev.get(name, False)
        self.prev[name] = down
        return down and not was
