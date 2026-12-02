"""Precise waiting. All times are time.perf_counter() seconds."""

from __future__ import annotations

import sys
import threading
import time

clock = time.perf_counter


def enable_precise_timers() -> None:
    """Ask Windows for 1 ms timer accuracy (no effect elsewhere)."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass


class AnyOf:
    """Counts as set as soon as any of the given events is set."""

    def __init__(self, *events: threading.Event):
        self.events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)


def wait_until(get_t, stop=None) -> bool:
    """Wait until clock() reaches get_t(); get_t may change while waiting.

    Returns False if `stop` was set first.
    """
    while True:
        remaining = get_t() - clock()
        if remaining <= 0:
            return True
        if stop is not None and stop.is_set():
            return False
        if remaining > 0.004:
            time.sleep(min(remaining - 0.003, 0.005))  # short naps pick up new estimates
        else:
            time.sleep(0)  # spin for the last few ms


def sleep_until(t: float, stop=None) -> bool:
    return wait_until(lambda: t, stop)
