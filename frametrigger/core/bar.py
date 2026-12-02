"""Stun bar mode (from Ult Trigger 0.2): a marker moving along a straight bar.

The detection and prediction maths are unchanged from 0.2: OpenCV template
matching with sub-pixel refinement, a straight-line fit over the last 0.6 s,
and a live-refined prediction of when the marker reaches the spot.
"""

from __future__ import annotations

from collections import deque

import cv2
import numpy as np
from PIL import Image

from frametrigger.core.tracker import ARM_MARGIN_S, State, Update

FIT_WINDOW_S = 0.6
FIT_MIN_SAMPLES = 10
FIT_MIN_SPAN_S = 0.12
MIN_SPEED_PX_S = 5.0
LOST_AFTER_S = 0.25
MAX_FIT_RMS_PX = 3.0      # jumpier than this (+ one 60 fps step) is not trusted


def subpixel_peak(row: np.ndarray, i: int) -> float:
    """Refine a peak position to a fraction of a pixel with a parabola through its neighbours."""
    if 0 < i < len(row) - 1:
        a, b, c = float(row[i - 1]), float(row[i]), float(row[i + 1])
        d = a - 2 * b + c
        if d < 0:
            return i + 0.5 * (a - c) / d
    return float(i)


class MarkerFinder:
    """Finds the moving marker inside the bar area."""

    def __init__(self, marker: Image.Image):
        self.tmpl = np.asarray(marker.convert("L"), dtype=np.uint8)
        self.half_w = self.tmpl.shape[1] / 2

    def find(self, bgra: np.ndarray) -> tuple[float, float]:
        """Returns (match score 0-1, marker centre x in bar pixels)."""
        g = cv2.cvtColor(np.ascontiguousarray(bgra), cv2.COLOR_BGRA2GRAY)
        if g.shape[0] < self.tmpl.shape[0] or g.shape[1] < self.tmpl.shape[1]:
            return 0.0, 0.0
        res = cv2.matchTemplate(g, self.tmpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, (lx, ly) = cv2.minMaxLoc(res)
        if not np.isfinite(score):
            return 0.0, 0.0
        return float(score), subpixel_peak(res[ly], lx) + self.half_w


def fit_line(samples) -> tuple[float, float, float]:
    """Straight-line fit through (time, x). Returns (speed px/s, x at newest time, rms px)."""
    arr = np.asarray(samples, dtype=np.float64)
    t = arr[:, 0] - arr[-1, 0]
    x = arr[:, 1]
    tm, xm = t.mean(), x.mean()
    var = float(((t - tm) ** 2).sum())
    if var <= 0:
        return 0.0, float(x[-1]), 0.0
    v = float(((t - tm) * (x - xm)).sum() / var)
    x_now = xm - v * tm
    rms = float(np.sqrt(((x - (xm + v * (t - tm))) ** 2).mean()))
    return v, x_now, rms


class BarTracker:
    def __init__(self, marker: Image.Image, target_px: float, min_score: float, shift_ms: int = 0,
                 countdown_lead_s: float = 0.6, cooldown_ms: int = 2000):
        self.finder = MarkerFinder(marker)
        self.target_px = target_px
        self.min_score = min_score
        self.shift_s = shift_ms / 1000.0
        self.countdown_lead_s = countdown_lead_s
        self.cooldown_s = cooldown_ms / 1000.0
        self.state = State.SEARCHING
        self.hist: deque = deque()
        self.last_seen = -1e9
        self.target_t = None
        self.end_t = None
        self.prev = None
        self.cross_seen = True
        self.done_at = -1e9
        self.cycle = 0

    def set_timing(self, shift_ms: int | None = None, **_) -> None:
        if shift_ms is not None:
            self.shift_s = shift_ms / 1000.0

    def update(self, t: float, frame: np.ndarray) -> Update:
        score, x = self.finder.find(frame)
        seen = score >= self.min_score
        events: list[tuple[str, dict]] = []
        v = eta = None
        if seen:
            if t - self.last_seen > LOST_AFTER_S:  # a new stun: forget the old movement
                self.hist.clear()
                self.prev = None
                if self.state == State.SEARCHING:
                    self.cycle += 1
                    self.state = State.TRACKING
                    events.append(("cycle_start", {"cycle": self.cycle, "t": t}))
            self.last_seen = t
            self.hist.append((t, x))
            while t - self.hist[0][0] > FIT_WINDOW_S:
                self.hist.popleft()
            if len(self.hist) >= FIT_MIN_SAMPLES and t - self.hist[0][0] >= FIT_MIN_SPAN_S:
                v, x_now, rms = fit_line(self.hist)
                if abs(v) >= MIN_SPEED_PX_S and rms <= MAX_FIT_RMS_PX + abs(v) / 60:
                    eta = (self.target_px - x_now) / v
            if (not self.cross_seen and self.prev is not None
                    and (self.prev[1] - self.target_px) * (x - self.target_px) <= 0 and x != self.prev[1]):
                p_t, p_x = self.prev
                cross = p_t + (self.target_px - p_x) * (t - p_t) / (x - p_x)
                self.cross_seen = True
                events.append(("observed", {"cycle": self.cycle, "moment_t": cross + self.shift_s}))
            self.prev = (t, x)
        elif t - self.last_seen > LOST_AFTER_S:
            if self.state == State.APPROACHING:
                events.append(("cancel", {"cycle": self.cycle, "reason": "marker gone before the moment"}))
            if self.state != State.SEARCHING:
                self.state, self.done_at = State.SEARCHING, t

        if eta is not None:
            self.end_t = t + eta
            if self.state in (State.TRACKING, State.APPROACHING):
                self.target_t = self.end_t + self.shift_s
        if (self.state == State.TRACKING and eta is not None and t - self.done_at >= self.cooldown_s):
            act_in = self.target_t - t
            if 0 <= act_in <= self.countdown_lead_s + ARM_MARGIN_S:
                self.state = State.APPROACHING
                self.cross_seen = False
                events.append(("arm", {"cycle": self.cycle}))
        if self.state == State.APPROACHING and self.target_t is not None and t >= self.target_t:
            self.state, self.done_at = State.COMPLETED, t
            events.append(("moment", {"cycle": self.cycle, "target_t": self.target_t, "end_t": self.end_t}))
        info = {"x": round(x, 2), "speed_px_s": round(v, 1) if v is not None else None,
                "eta_s": round(eta, 3) if eta is not None else None, "target_px": self.target_px,
                "cycle": self.cycle}
        return Update(t=t, state=self.state, target_t=self.target_t, end_t=self.end_t,
                      score=score, info=info, events=events)
