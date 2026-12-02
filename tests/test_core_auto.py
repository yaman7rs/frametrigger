"""Auto mode: FrameTrigger presses the ult key itself at the moment."""

import ctypes
import queue

from frametrigger.core import presser
from frametrigger.core.assist import Countdown
from frametrigger.core.engine import Engine
from frametrigger.core.timing import clock
from frametrigger.services import settings
from tests.test_core_engine import FakeSound, SimRingSource, _bundle


def test_sendinput_layout_matches_64bit_windows():
    assert ctypes.sizeof(presser._INPUT) == 40
    assert ctypes.sizeof(presser._KEYBDINPUT) == 24 and ctypes.sizeof(presser._MOUSEINPUT) == 32


def test_countdown_presses_exactly_on_target():
    presses = []
    target = clock() + 0.4
    cd = Countdown(lambda: target, beeps=3, gap_ms=150, sound=FakeSound(), presser=lambda: presses.append(clock()))
    cd.start()
    cd.join(2)
    assert len(presses) == 1 and abs(presses[0] - target) < 0.004 and cd.error is None


def test_countdown_reports_press_failure():
    def boom():
        raise OSError("Windows refused the key press")
    target = clock() + 0.05
    cd = Countdown(lambda: target, 1, 150, FakeSound(), presser=boom)
    cd.start()
    cd.join(2)
    assert "refused" in cd.error


def test_engine_auto_presses_and_logs_exact_time():
    out = queue.Queue()
    presses = []
    src = SimRingSource()
    eng = Engine(_bundle(), {"beeps": 2, "beep_gap_ms": 150, "practice_key": "R", "action": "auto",
                             "hold_ms": 30, "offset_ms": 120}, out, source=src, sound=FakeSound(),
                 press_fn=lambda key, hold: presses.append((key, hold, clock())))
    eng.start()
    eng.join(10)
    msgs = []
    while not out.empty():
        msgs.append(out.get())
    attempts = [m[1] for m in msgs if m[0] == "attempt"]
    assert [(k, h) for k, h, _ in presses] == [("R", 30)]
    a = attempts[0]
    assert a["action"] == "auto" and a["press_before_end_ms"] is not None
    assert abs(a["beep_error_ms"]) < 5            # the press is on target: the personal offset is NOT applied
    assert abs((src.t0 + src.end - presses[0][2]) - 0.5) < 0.1


def test_settings_action_choices():
    assert settings.clean({"action": "auto", "hold_ms": 9999})["action"] == "auto"
    assert settings.clean({"hold_ms": 9999})["hold_ms"] == 500
    assert settings.clean({"action": "cheat"})["action"] == "assist"
