"""Shared pieces for the trackers.

A tracker is a pure calculator: `update(t, frame)` takes the time and a BGRA
picture of the watched area and returns an `Update`. It never sleeps, plays
sounds or reads the clock, so it behaves the same on the live screen, on a
recording and in tests. The engine does the real-time work around it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import numpy as np

ARM_MARGIN_S = 0.3  # start the countdown this much earlier than strictly needed


class State(str, Enum):
    SEARCHING = "searching"      # the thing to watch is not on screen
    TRACKING = "tracking"        # seen; measuring / predicting
    APPROACHING = "approaching"  # countdown running towards the moment
    COMPLETED = "completed"      # the moment has passed; waiting for this round to end
    LOST = "lost"                # was approaching but lost sight before the moment


@dataclass
class Update:
    t: float
    state: State
    target_t: float | None = None   # when the player should press (same clock as t)
    end_t: float | None = None      # predicted end of the watched thing (ring empty, bar crossing)
    score: float = 0.0              # how sure the detection is, 0..1
    info: dict = field(default_factory=dict)
    events: list[tuple[str, dict]] = field(default_factory=list)


def robust_line(ts, xs, rounds: int = 2) -> tuple[float, float, float, int]:
    """Least-squares line x = k*t + b, dropping far-off points (glitches) a couple of times.

    Returns (k, b, rms error, points used).
    """
    t = np.asarray(ts, dtype=np.float64)
    x = np.asarray(xs, dtype=np.float64)
    keep = np.ones(len(t), bool)
    k = b = rms = 0.0
    for _ in range(rounds + 1):
        if keep.sum() < 3:
            break
        tt, xx = t[keep], x[keep]
        t0 = tt.mean()
        var = float(((tt - t0) ** 2).sum())
        if var <= 0:
            break
        k = float(((tt - t0) * (xx - xx.mean())).sum() / var)
        b = float(xx.mean() - k * t0)
        res = x - (k * t + b)
        rms = float(np.sqrt((res[keep] ** 2).mean()))
        mad = float(np.median(np.abs(res[keep]))) or 1e-9
        new_keep = np.abs(res) <= max(3.0 * 1.4826 * mad, 1e-6)
        if (new_keep == keep).all():
            break
        keep = new_keep
    return k, b, rms, int(keep.sum())


def countdown_lead_s(beeps: int, gap_ms: int) -> float:
    """How long before the moment the countdown starts."""
    return max(0, beeps - 1) * max(0, gap_ms) / 1000.0
