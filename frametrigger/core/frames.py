"""Frame sources that are not the live screen: recordings and test pictures.

The trackers only ever see (time, BGRA picture of the watched area), so a
recording behaves exactly like the screen. This is what the tests use.
"""

from __future__ import annotations

from collections.abc import Iterator

import cv2
import numpy as np


def video_frames(path: str, region: list[int], start: float = 0.0,
                 end: float | None = None) -> Iterator[tuple[float, np.ndarray]]:
    """Yield (time in seconds, BGRA crop of `region` [x, y, w, h]) from a video file."""
    x, y, w, h = region
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise OSError(f"Can't open the video: {path}")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if t < start:
                continue
            if end is not None and t > end:
                break
            crop = frame[y:y + h, x:x + w]
            yield t, cv2.cvtColor(crop, cv2.COLOR_BGR2BGRA)
    finally:
        cap.release()


def video_frame_at(path: str, t: float) -> np.ndarray:
    """Full BGR frame closest to time t (for setting things up from a recording)."""
    cap = cv2.VideoCapture(path)
    best, best_dt = None, 1e9
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            ft = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if abs(ft - t) < best_dt:
                best, best_dt = frame, abs(ft - t)
            elif ft > t:
                break
    finally:
        cap.release()
    if best is None:
        raise OSError("The video has no frames at that time.")
    return best
