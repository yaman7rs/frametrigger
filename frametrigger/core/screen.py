"""Screen capture (physical pixels, relative to the main monitor)."""

from __future__ import annotations

import mss
import numpy as np
from PIL import Image

_MSS = getattr(mss, "MSS", None) or mss.mss  # newer mss renamed the class


def primary_monitor() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the main monitor."""
    with _MSS() as s:
        m = s.monitors[1]
        return m["left"], m["top"], m["width"], m["height"]


def grab_all_screens() -> tuple[Image.Image, tuple[int, int]]:
    """Screenshot of every monitor together, plus the top-left of that picture."""
    with _MSS() as s:
        m = s.monitors[0]
        shot = s.grab(m)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX"), (m["left"], m["top"])


class ScreenSource:
    """Grabs one screen area as a BGRA numpy array. Create it in the thread that uses it."""

    def __init__(self, region_rel: list[int]):
        px, py, _, _ = primary_monitor()
        x, y, w, h = region_rel
        self.mon = {"left": px + x, "top": py + y, "width": w, "height": h}
        self._sct = None

    def grab(self) -> np.ndarray:
        if self._sct is None:
            self._sct = _MSS()
        return np.asarray(self._sct.grab(self.mon))

    def close(self) -> None:
        if self._sct is not None:
            self._sct.close()
            self._sct = None
