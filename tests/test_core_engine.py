"""The real-time engine against a live simulated ring (fast ring so the test is short)."""

import io
import queue
import time

import numpy as np
from PIL import Image

from frametrigger.core.assist import Countdown, make_tone
from frametrigger.core.engine import Engine
from frametrigger.core.ring import detect_ring
from frametrigger.core.timing import clock
from frametrigger.profiles.model import Setup, SetupBundle, Timing
from tests.ringsim import bgra, draw_circle

SPEED = 120.0  # deg/s -> a 3 s stun


class FakeSound:
    def __init__(self):
        self.played = []

    def play(self, kind):
        self.played.append((kind, clock()))


class SimRingSource:
    """A live 'game': draws the ring at 60 fps game frames, emptying from start_s."""

    def __init__(self, start_s=0.4, hold_s=0.2):
        self.t0 = clock()
        self.start, self.hold = start_s, hold_s
        self.end = start_s + 360 / SPEED

    def grab(self):
        t = clock() - self.t0
        if t > self.end + self.hold + 1.0:
            return None
        game_t = np.floor(t * 60) / 60
        if self.start <= game_t < self.end + self.hold:
            img = draw_circle(min(360.0, (game_t - self.start) * SPEED), seed=int(game_t * 60))
        else:
            img = np.zeros((100, 100, 3), np.uint8) + 40
        return bgra(img)


def _bundle(lead_ms=500):
    ref = draw_circle(30)
    cfg, _ = detect_ring(ref)
    buf = io.BytesIO()
    Image.fromarray(ref[:, :, ::-1]).save(buf, "PNG")
    s = Setup(name="Test ring", mode="ring", screen=[1920, 1080], region=[0, 0, 100, 100], ring=cfg,
              timing=Timing(lead_ms=lead_ms, cooldown_ms=0))
    return SetupBundle(s, {"ring.png": buf.getvalue()})


def test_make_tone_is_wav():
    data = make_tone(880, 50, 0.5)
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE" and len(data) > 44 + 2 * 44100 * 0.05 * 0.9


def test_countdown_final_beep_on_target():
    snd = FakeSound()
    target = clock() + 0.5
    cd = Countdown(lambda: target, beeps=3, gap_ms=150, sound=snd)
    cd.start()
    cd.join(2)
    kinds = [k for k, _ in snd.played]
    assert kinds == ["tick", "tick", "go"]
    assert abs(snd.played[-1][1] - target) < 0.004
    assert abs(snd.played[0][1] - (target - 0.3)) < 0.004


def test_engine_live_round_with_practice_press():
    out = queue.Queue()
    snd = FakeSound()
    src = SimRingSource()
    press_at = {"t": None}

    def keys(name):  # the 'player' presses R 30 ms after the last beep
        go = [t for k, t in snd.played if k == "go"]
        if go and press_at["t"] is None:
            press_at["t"] = go[0] + 0.03
        return name == "R" and press_at["t"] is not None and press_at["t"] <= clock() <= press_at["t"] + 0.05

    eng = Engine(_bundle(), {"beeps": 3, "beep_gap_ms": 150, "practice_key": "R"}, out,
                 source=src, sound=snd, key_reader=keys)
    eng.start()
    eng.join(10)
    msgs = []
    while not out.empty():
        msgs.append(out.get())
    attempts = [m[1] for m in msgs if m[0] == "attempt"]
    assert [k for k, _ in snd.played] == ["tick", "tick", "go"], snd.played
    assert len(attempts) == 1, msgs
    a = attempts[0]
    assert abs(a["beep_error_ms"]) < 5
    assert 20 <= a["press_vs_target_ms"] <= 60
    assert a["extended_guess"] is False
    true_end = src.t0 + src.end
    go_t = snd.played[-1][1]
    # the last beep lands lead_ms before the (predicted) ring end; prediction carries a small constant offset
    assert abs((true_end - go_t) - 0.5) < 0.1
    assert any(m[0] == "stopped" for m in msgs)
