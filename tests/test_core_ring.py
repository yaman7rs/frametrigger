import numpy as np
import pytest

from frametrigger.core.ring import RingDetectError, RingReader, RingTracker, detect_ring
from frametrigger.core.tracker import State
from tests.ringsim import CX, CY, R_IN, bgra, draw_circle, effect_overlay

SPEED = 24.0  # deg/s, as measured in the real game


def test_detect_ring_finds_geometry():
    cfg, diag = detect_ring(draw_circle(60))
    assert abs(cfg.cx - CX) <= 1.0 and abs(cfg.cy - CY) <= 1.0
    assert abs(cfg.radius - R_IN) <= 1.5
    assert abs(diag["edge_deg"] - 60) <= 4


def test_detect_ring_refuses_no_gold():
    with pytest.raises(RingDetectError):
        detect_ring(np.full((100, 100, 3), 40, np.uint8))


@pytest.mark.parametrize("edge", list(range(10, 360, 23)))
def test_reader_edge_accuracy(edge):
    ref = draw_circle(40)
    cfg, _ = detect_ring(ref)
    present, e, q = RingReader(cfg, ref).read(draw_circle(edge, seed=edge))
    assert present > 0.8 and q > 0.9
    # an edge hidden under a segment separator can't be seen exactly (the fit averages it out)
    near_gap = min(abs(((edge - k * 72) + 180) % 360 - 180) for k in range(5)) <= 4
    assert abs(e - edge) <= (7 if near_gap else 3)


def _simulate(tracker, start=1.0, duration=15.0, end_hold=None, fps=60, check_hz=240, occlusion=0.1, seed=1):
    """Game draws at `fps`; the app checks at `check_hz`. Returns updates."""
    rng = np.random.default_rng(seed)
    ups = []
    t = 0.0
    hold = end_hold if end_hold is not None else 0.25
    while t < start + duration + hold + 1.0:
        game_t = np.floor(t * fps) / fps                   # the picture only changes per game frame
        if start <= game_t < start + duration + hold:
            edge = min(360.0, (game_t - start) * SPEED)
            img = draw_circle(edge, seed=int(game_t * fps))
            if rng.random() < occlusion:
                img = effect_overlay(img, int(t * 1000))
        else:
            img = np.zeros((100, 100, 3), np.uint8) + 40
        ups.append(tracker.update(t, bgra(img)))
        t += 1.0 / check_hz
    return ups


def test_tracker_predicts_ring_end_through_effects():
    """Precision is what matters: every stun must be predicted with the same offset.

    The reader has a small constant bias (the ring's soft edge; ~1 deg = ~50 ms here)
    plus half a game frame of display lag. A constant offset is cancelled by the
    player's calibration; the spread between stuns is what decides hits and misses.
    """
    ref = draw_circle(30)
    cfg, _ = detect_ring(ref)
    errors = []
    for run, start in enumerate((1.0, 1.37, 2.11, 1.83)):
        tr = RingTracker(cfg, ref, lead_ms=2000, countdown_lead_s=0.6)
        ups = _simulate(tr, start=start, seed=run + 3)
        events = [(u.t, n, d) for u in ups for n, d in u.events]
        names = [n for _, n, _ in events]
        assert names.count("cycle_start") == 1 and names.count("arm") == 1 and names.count("moment") == 1
        moment = next(d for _, n, d in events if n == "moment")
        assert abs(moment["target_t"] - (moment["end_t"] - 2.0)) < 1e-9
        arm_t = next(t for t, n, _ in events if n == "arm")
        assert 0 <= moment["target_t"] - arm_t <= 0.6 + 0.3 + 0.01
        errors.append(moment["end_t"] - (start + 15.0))
    assert abs(np.mean(errors)) < 0.1, errors
    assert max(errors) - min(errors) < 0.02, errors   # under ~1 game frame of spread


@pytest.mark.parametrize("hold,expected", [(3.0, True), (0.2, False)])
def test_tracker_judges_extension(hold, expected):
    ref = draw_circle(30)
    cfg, _ = detect_ring(ref)
    tr = RingTracker(cfg, ref, lead_ms=2000, countdown_lead_s=0.6)
    ups = _simulate(tr, end_hold=hold, occlusion=0.0)
    results = [d["extended_guess"] for u in ups for n, d in u.events if n == "result"]
    assert results == [expected]
    assert ups[-1].state == State.SEARCHING


def test_tracker_handles_two_stuns():
    ref = draw_circle(30)
    cfg, _ = detect_ring(ref)
    tr = RingTracker(cfg, ref, lead_ms=2000, countdown_lead_s=0.6, cooldown_ms=0)
    ups = _simulate(tr, occlusion=0.0) + [u for u in _simulate_again(tr)]
    assert sum(n == "moment" for u in ups for n, _ in u.events) == 2


def _simulate_again(tracker):
    # same fight, 30 s later (continuing the clock)
    out = []
    for u in _simulate(_Shift(tracker, 30.0), occlusion=0.0):
        out.append(u)
    return out


class _Shift:
    def __init__(self, tr, dt):
        self.tr, self.dt = tr, dt

    def update(self, t, frame):
        return self.tr.update(t + self.dt, frame)
