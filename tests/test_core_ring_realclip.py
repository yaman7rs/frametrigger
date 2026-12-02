"""The stun ring from a real 7DS Origin recording (Akumu, 1080p, 51 fps Medal clip).

Fixture: the 100x100 circle area (screen x 1232, y 95) every 0.2 s from 1.0 to 14.2 s,
plus a few frames after the ult cutscene. Facts measured from the full clip:
circle appears 1.608 s; ring ~24 deg/s; ult cutscene 14.176-16.078 s; ring shows
empty at 16.08 s; circle gone at 16.294 s (not extended).
"""

import os
from pathlib import Path

import numpy as np
import pytest

from frametrigger.core.ring import RingReader, RingTracker, detect_ring
from frametrigger.core.tracker import robust_line

FIX = Path(__file__).parent / "fixtures" / "akumu_ring_clip.npz"


@pytest.fixture(scope="module")
def clip():
    d = np.load(FIX)
    return d["t"], d["frames"]


def _frame_at(clip, t):
    ts, fr = clip
    return fr[int(np.argmin(abs(ts - t)))]


def test_detects_real_ring(clip):
    cfg, diag = detect_ring(_frame_at(clip, 3.0))
    assert 47 <= cfg.cx <= 52 and 47 <= cfg.cy <= 52
    assert 19 <= cfg.radius <= 23.5
    assert 85 <= diag["left_pct"] <= 97


def test_real_ring_speed_and_end(clip):
    ts, fr = clip
    ref = _frame_at(clip, 3.0)
    cfg, _ = detect_ring(ref)
    rd = RingReader(cfg, ref)
    pts = []
    for t, f in zip(ts, fr):
        if 2.0 <= t <= 14.15:
            present, e, q = rd.read(f)
            if present >= cfg.present_min and q >= 0.85:
                pts.append((t, e))
    assert len(pts) >= 45
    k, b, rms, used = robust_line(*zip(*pts))
    assert 23.0 <= k <= 25.0, k                      # deg/s: one full ring = ~15 s
    end = (360 - b) / k
    assert 16.0 <= end <= 16.35, end                 # the HUD showed it empty at 16.08 s


def test_real_ring_tracker_round(clip):
    ts, fr = clip
    ref = _frame_at(clip, 3.0)
    cfg, _ = detect_ring(ref)
    tr = RingTracker(cfg, ref, lead_ms=2060, countdown_lead_s=0.6)
    events = []
    for t, f in zip(ts, fr):
        if t > 14.2 and t < 16.0:
            continue  # the ult cutscene hides the HUD
        events += [(t, n, d) for n, d in tr.update(t, f).events]
    names = [n for _, n, _ in events]
    assert names[0] == "cycle_start" and abs(events[0][0] - 1.6) < 0.25
    assert "arm" in names and "moment" in names
    moment = next(d for _, n, d in events if n == "moment")
    assert 16.0 <= moment["end_t"] <= 16.35
    result = [d["extended_guess"] for _, n, d in events if n == "result"]
    assert result == [False]                         # the circle vanished right after: not extended


@pytest.mark.skipif(not os.environ.get("FRAMETRIGGER_TEST_VIDEO"), reason="full clip not available")
def test_full_clip_prediction_is_stable():
    from frametrigger.core.frames import video_frames, video_frame_at
    v = os.environ["FRAMETRIGGER_TEST_VIDEO"]
    region = [1232, 95, 100, 100]
    ref = video_frame_at(v, 3.0)[95:195, 1232:1332]
    cfg, _ = detect_ring(ref)
    tr = RingTracker(cfg, ref, lead_ms=2060, countdown_lead_s=0.6)
    late = []
    for t, f in video_frames(v, region):
        u = tr.update(t, f)
        if 12.0 <= t <= 14.1 and u.end_t is not None:
            late.append(u.end_t)
    assert max(late) - min(late) < 0.1               # the last 2 s before pressing barely move
    assert 16.0 <= late[-1] <= 16.35
