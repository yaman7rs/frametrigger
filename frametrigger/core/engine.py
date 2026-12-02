"""The real-time engine: screen → tracker → countdown, plus the attempt log.

The engine runs in its own thread so the window can never slow it down. It talks
to the window only through a queue of small messages:
  ("log", text) ("flash", None) ("attempt", record) ("error", text) ("stopped", engine)
and the `latest` attribute (last Update + picture) for the live preview.
"""

from __future__ import annotations

import io
import queue
import threading
import time
from datetime import datetime, timezone

import numpy as np
from PIL import Image

from frametrigger.core.assist import Countdown, SoundPlayer
from frametrigger.core.bar import BarTracker
from frametrigger.core.cue import CueTracker
from frametrigger.core.keys import EdgeDetector
from frametrigger.core.presser import press_key
from frametrigger.core.ring import RingTracker
from frametrigger.core.timing import AnyOf, clock
from frametrigger.core.tracker import Update, countdown_lead_s
from frametrigger.profiles.model import SetupBundle

MAX_CHECKS_PER_SEC = 240
PRESS_WINDOW_S = 1.5        # a key press this close to the moment counts as the attempt's press
FINALIZE_AFTER_S = 1.5      # bar/cue: write the attempt this long after the moment


def png_to_bgr(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))[:, :, ::-1].copy()


def png_to_pil(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def build_tracker(bundle: SetupBundle, prefs: dict):
    """Make the right tracker for a setup (pure calculator, no threads)."""
    s = bundle.setup
    lead = countdown_lead_s(prefs.get("beeps", 3), prefs.get("beep_gap_ms", 300))
    if s.mode == "ring":
        return RingTracker(s.ring, png_to_bgr(bundle.images["ring.png"]), lead_ms=s.timing.lead_ms,
                           shift_ms=s.timing.shift_ms, countdown_lead_s=lead, cooldown_ms=s.timing.cooldown_ms)
    if s.mode == "bar":
        return BarTracker(png_to_pil(bundle.images["marker.png"]), s.bar.target_x - s.region[0],
                          s.bar.min_score, s.timing.shift_ms, lead, s.timing.cooldown_ms)
    if s.mode == "cue":
        c = s.cue
        return CueTracker(png_to_bgr(bundle.images["cue.png"]), c.threshold, c.match_mode,
                          c.confirm_frames, c.wait_disappear, s.timing.cue_delay_ms, s.timing.shift_ms,
                          lead, s.timing.cooldown_ms)
    raise ValueError(f"Unknown mode: {s.mode}")


def run_offline(tracker, frames) -> list[Update]:
    """Feed (time, picture) pairs through a tracker with no real-time parts (tests, clips)."""
    return [tracker.update(t, f) for t, f in frames]


def _iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Engine(threading.Thread):
    def __init__(self, bundle: SetupBundle, prefs: dict, out: queue.Queue, source=None,
                 sound: SoundPlayer | None = None, key_reader=None, press_fn=None):
        super().__init__(daemon=True)
        self.bundle, self.prefs, self.out = bundle, dict(prefs), out
        self.tracker = build_tracker(bundle, prefs)
        self.source = source
        self.sound = sound or SoundPlayer(prefs.get("sound", True), prefs.get("volume", 80))
        self.keys = EdgeDetector(key_reader) if key_reader else EdgeDetector()
        self.auto = self.prefs.get("action") == "auto"
        self.press_fn = press_fn or press_key
        self.stop_event = threading.Event()
        self.latest: tuple[Update, np.ndarray] | None = None
        self.fps = 0.0
        self.countdown: Countdown | None = None
        self._cancel: threading.Event | None = None
        self.attempt: dict | None = None
        self.attempts_done = 0
        self._frames, self._fps_t0 = 0, clock()
        self._black_since, self._warned_black = None, False

    # ---- control (called from the window thread)
    def stop(self) -> None:
        self.stop_event.set()

    def set_timing(self, **kw) -> None:
        """Live changes, e.g. set_timing(lead_ms=2040) or set_timing(shift_ms=-10)."""
        self.tracker.set_timing(**kw)
        for k, v in kw.items():
            if v is not None and hasattr(self.bundle.setup.timing, k):
                setattr(self.bundle.setup.timing, k, v)

    # ---- thread
    def run(self) -> None:
        try:
            self._loop()
        except Exception as e:  # report instead of dying silently
            self.out.put(("error", f"Stopped because of an error: {e}"))
        finally:
            if self._cancel:
                self._cancel.set()
            if self.source is not None and hasattr(self.source, "close"):
                self.source.close()
            self.out.put(("stopped", self))

    def _loop(self) -> None:
        if self.source is None:
            from frametrigger.core.screen import ScreenSource
            self.source = ScreenSource(self.bundle.setup.region)
        period = 1.0 / MAX_CHECKS_PER_SEC
        next_t = clock()
        while not self.stop_event.is_set():
            t = clock()
            frame = self.source.grab()
            if frame is None:  # a finite source (recording/simulation) ran out
                break
            upd = self.tracker.update(t, frame)
            self.latest = (upd, frame)
            self._stats(t, frame)
            for name, data in upd.events:
                self._on_event(name, data, upd)
            self._practice(t, upd)
            if self.attempt and self.attempt.get("finalize_at") and t >= self.attempt["finalize_at"]:
                self._finish_attempt()
            next_t += period
            wait = next_t - clock()
            if wait > 0:
                time.sleep(wait)
            else:
                next_t = clock()

    def _stats(self, t: float, frame: np.ndarray) -> None:
        self._frames += 1
        if t - self._fps_t0 >= 1.0:
            self.fps, self._frames, self._fps_t0 = self._frames / (t - self._fps_t0), 0, t
        if frame[..., :3].max() < 8:
            self._black_since = self._black_since or t
            if not self._warned_black and t - self._black_since > 3:
                self._warned_black = True
                self.out.put(("log", "The watched area is pure black. If the game is in exclusive "
                              "Fullscreen, switch it to Borderless."))
        else:
            self._black_since = None

    def _on_event(self, name: str, data: dict, upd: Update) -> None:
        p = self.prefs
        if name == "arm":
            if self.attempt:
                self._finish_attempt()
            self._cancel = threading.Event()
            key, hold = p.get("practice_key") or "R", p.get("hold_ms", 50)
            presser = (lambda: self.press_fn(key, hold)) if self.auto else None
            self.countdown = Countdown(lambda: self.tracker.target_t or clock(), p.get("beeps", 3),
                                       p.get("beep_gap_ms", 300), self.sound,
                                       (lambda: self.out.put(("flash", None))) if p.get("flash", True) else None,
                                       0 if self.auto else p.get("offset_ms", 0),  # no human delay to make up for
                                       AnyOf(self._cancel, self.stop_event), presser)
            self.countdown.start()
            s = self.bundle.setup
            self.attempt = {"time": _iso(), "setup_id": s.id, "setup_name": s.name, "mode": s.mode,
                            "cycle": data.get("cycle"), "lead_ms": s.timing.lead_ms,
                            "shift_ms": s.timing.shift_ms, "offset_ms": p.get("offset_ms", 0),
                            "action": "auto" if self.auto else "assist",
                            "press_t": None, "extended_guess": None, "extended": None}
        elif name == "cancel":
            if self._cancel:
                self._cancel.set()
            self.out.put(("log", f"Countdown stopped: {data.get('reason', 'lost sight of it')}."))
            if self.attempt:
                self.attempt["cancelled"] = True
                self._finish_attempt()
        elif name == "moment" and self.attempt:
            self.attempt["target_t"] = data.get("target_t")
            self.attempt["end_t"] = data.get("end_t")
            if self.bundle.setup.mode != "ring":
                self.attempt["finalize_at"] = upd.t + FINALIZE_AFTER_S
        elif name == "observed" and self.attempt:
            self.attempt["observed_moment_t"] = data.get("moment_t")
        elif name == "result" and self.attempt:
            self.attempt["extended_guess"] = data.get("extended_guess")
            self._finish_attempt()

    def _practice(self, t: float, upd: Update) -> None:
        key = self.prefs.get("practice_key") or ""
        if self.auto or not key or not self.keys.pressed(key):
            return  # in Auto mode the exact press time is known already
        a = self.attempt
        if a and a.get("press_t") is None and upd.target_t is not None and abs(t - upd.target_t) < PRESS_WINDOW_S:
            a["press_t"] = t
            a["target_t_at_press"] = upd.target_t
            a["end_t_at_press"] = upd.end_t
            ms = (t - upd.target_t) * 1000
            msg = f"You pressed {key} {abs(ms):.0f} ms {'late' if ms > 0 else 'early'}"
            if self.bundle.setup.mode == "ring" and upd.end_t is not None:
                msg += f" ({(upd.end_t - t) * 1000:.0f} ms before the ring empties)"
            self.out.put(("log", msg + "."))

    def _finish_attempt(self) -> None:
        a, self.attempt = self.attempt, None
        if not a:
            return
        cd = self.countdown
        if cd and cd.error:
            self.out.put(("log", f"Auto press failed: {cd.error}"))
        if self.auto and cd and cd.final_t is not None and a.get("press_t") is None and not cd.error:
            a["press_t"] = cd.final_t
        rec = {k: v for k, v in a.items() if k not in ("finalize_at",)}
        if cd and cd.final_t is not None and cd.final_target is not None:
            rec["beep_error_ms"] = round((cd.final_t - cd.final_target) * 1000, 1)
        if a.get("press_t") is not None:
            if a.get("target_t") is not None:
                rec["press_vs_target_ms"] = round((a["press_t"] - a["target_t"]) * 1000, 1)
            end_t = a.get("end_t") or a.get("end_t_at_press")
            if end_t is not None:
                rec["press_before_end_ms"] = round((end_t - a["press_t"]) * 1000, 1)
        for k in ("press_t", "target_t", "end_t", "target_t_at_press", "end_t_at_press", "observed_moment_t"):
            rec.pop(k, None)  # raw clock values mean nothing outside this session
        self.attempts_done += 1
        self.out.put(("attempt", rec))
