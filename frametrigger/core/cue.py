"""Cue mode (from Ult Trigger 0.1/0.2): act a set time after a picture appears."""

from __future__ import annotations

import numpy as np

from frametrigger.core.tracker import ARM_MARGIN_S, State, Update


def _gray(bgr: np.ndarray) -> np.ndarray:
    return bgr @ np.array([0.114, 0.587, 0.299], np.float32)


class Matcher:
    """Scores how much the live screen area looks like the saved cue (0 to 1). Same maths as 0.2."""

    def __init__(self, ref_bgr: np.ndarray):
        self.ref = ref_bgr.astype(np.float32)
        g = _gray(self.ref)
        self.ref_g = g - g.mean()
        self.ref_gn = float(np.sqrt((self.ref_g ** 2).sum()))

    def shape(self, f: np.ndarray) -> float:
        if self.ref_gn < 1e-3:  # a flat single-colour cue has no pattern: use colour
            return self.color(f)
        g = _gray(f)
        g -= g.mean()
        n = float(np.sqrt((g * g).sum()))
        if n < 1e-3:
            return 0.0
        return max(0.0, float((g * self.ref_g).sum() / (n * self.ref_gn)))

    def color(self, f: np.ndarray) -> float:
        return max(0.0, 1.0 - float(np.abs(f - self.ref).mean()) / 64.0)

    def score(self, frame_bgr: np.ndarray, mode: str) -> float:
        f = frame_bgr.astype(np.float32)
        if f.shape != self.ref.shape:
            return 0.0
        if mode == "Color":
            return self.color(f)
        if mode == "Shape + Color":
            return min(self.shape(f), self.color(f))
        return self.shape(f)


class CueTracker:
    def __init__(self, ref_bgr: np.ndarray, threshold: float, match_mode: str, confirm_frames: int,
                 wait_disappear: bool, delay_ms: int, shift_ms: int = 0, countdown_lead_s: float = 0.6,
                 cooldown_ms: int = 2000):
        self.matcher = Matcher(ref_bgr)
        self.threshold, self.match_mode = threshold, match_mode
        self.confirm, self.wait_disappear = max(1, confirm_frames), wait_disappear
        self.delay_s, self.shift_s = delay_ms / 1000.0, shift_ms / 1000.0
        self.countdown_lead_s = countdown_lead_s
        self.cooldown_s = cooldown_ms / 1000.0
        self.state = State.SEARCHING
        self.streak, self.first_seen = 0, 0.0
        self.cue_gone, self.done_at = True, -1e9
        self.target_t = None
        self.cycle = 0

    def set_timing(self, shift_ms: int | None = None, cue_delay_ms: int | None = None, **_) -> None:
        if shift_ms is not None:
            self.shift_s = shift_ms / 1000.0
        if cue_delay_ms is not None:
            self.delay_s = cue_delay_ms / 1000.0

    def update(self, t: float, frame: np.ndarray) -> Update:
        bgr = frame[..., :3]
        score = self.matcher.score(bgr, self.match_mode)
        events: list[tuple[str, dict]] = []
        if score >= self.threshold:
            if self.streak == 0:
                self.first_seen = t
            self.streak += 1
        else:
            self.streak, self.cue_gone = 0, True  # like 0.2: once confirmed, the countdown still plays
        cooled = t - self.done_at >= self.cooldown_s
        if self.state == State.COMPLETED and cooled and (self.cue_gone or not self.wait_disappear):
            self.state = State.SEARCHING
        if (self.state == State.SEARCHING and self.streak >= self.confirm and cooled
                and (self.cue_gone or not self.wait_disappear)):
            self.cycle += 1
            self.state = State.TRACKING
            self.target_t = self.first_seen + self.delay_s + self.shift_s
            self.cue_gone = False
            events.append(("cycle_start", {"cycle": self.cycle, "t": self.first_seen}))
        if self.state == State.TRACKING and self.target_t - t <= self.countdown_lead_s + ARM_MARGIN_S:
            self.state = State.APPROACHING
            events.append(("arm", {"cycle": self.cycle}))
        if self.state == State.APPROACHING and t >= self.target_t:
            self.state, self.done_at, self.streak = State.COMPLETED, t, 0
            events.append(("moment", {"cycle": self.cycle, "target_t": self.target_t, "end_t": None}))
        return Update(t=t, state=self.state, target_t=self.target_t, end_t=None, score=score,
                      info={"score": round(score, 3), "cycle": self.cycle}, events=events)
