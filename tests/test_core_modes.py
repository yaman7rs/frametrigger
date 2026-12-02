"""Stun bar and cue modes (same maths as Ult Trigger 0.2), plus shared helpers."""

import io

import numpy as np
from PIL import Image, ImageDraw

from frametrigger.core.bar import BarTracker, MarkerFinder, fit_line, subpixel_peak
from frametrigger.core.cue import CueTracker, Matcher
from frametrigger.core.tracker import robust_line


def test_subpixel_peak():
    row = np.array([-(i - 5.3) ** 2 for i in range(10)])
    assert abs(subpixel_peak(row, int(np.argmax(row))) - 5.3) < 1e-9


def test_fit_line_staircase():
    ts = np.arange(0, 0.6, 0.004)
    xs = 500 - 300 * (np.floor(ts * 60) / 60)
    v, x_now, rms = fit_line(list(zip(ts, xs)))
    assert abs(v + 300) < 5 and rms < 3 + 300 / 60


def test_robust_line_ignores_glitches():
    t = np.linspace(0, 10, 200)
    x = 24 * t + 3
    x[::17] += 150  # effect flashes misread as wild values
    k, b, rms, used = robust_line(t, x)
    assert abs(k - 24) < 0.05 and abs(b - 3) < 0.3 and used < 200


def _marker():
    m = Image.new("RGB", (36, 36), (90, 50, 20))
    d = ImageDraw.Draw(m)
    d.ellipse((2, 2, 33, 33), fill=(120, 70, 30), outline=(60, 30, 10), width=3)
    d.arc((9, 9, 27, 27), 30, 300, fill="white", width=3)
    d.line((12, 18, 24, 14), fill="white", width=2)
    return m


def _bar_frame(x, rng):
    bg = Image.fromarray(rng.integers(0, 255, (50, 600, 3), dtype=np.uint8))
    bg.paste(_marker(), (int(round(x - 18)), 7))
    return np.dstack([np.asarray(bg)[:, :, ::-1], np.full((50, 600), 255, np.uint8)])


def test_marker_finder_exact():
    rng = np.random.default_rng(3)
    f = MarkerFinder(_marker())
    for true_x in (60.0, 233.0, 517.0):
        score, x = f.find(_bar_frame(true_x, rng))
        assert score > 0.9 and abs(x - true_x) < 1.0


def test_bar_tracker_hits_spot():
    rng = np.random.default_rng(5)
    tr = BarTracker(_marker(), target_px=300, min_score=0.6, countdown_lead_s=0.6)
    bg = rng.integers(0, 255, (50, 600, 3), dtype=np.uint8)
    events, t = [], 0.0
    while t < 3.5:
        game_t = np.floor(t * 60) / 60
        x = 560 - 280 * max(0.0, game_t - 0.2)
        img = Image.fromarray(bg.copy())
        if x > 40:
            img.paste(_marker(), (int(round(x - 18)), 7))
        frame = np.dstack([np.asarray(img)[:, :, ::-1], np.full((50, 600), 255, np.uint8)])
        events += [(t, n, d) for n, d in tr.update(t, frame).events]
        t += 1 / 240
    names = [n for _, n, _ in events]
    assert "arm" in names and "moment" in names
    moment = next(d for _, n, d in events if n == "moment")
    true_cross = 0.2 + (560 - 300) / 280
    assert abs(moment["target_t"] - true_cross) < 0.03   # half a game frame of display lag


def test_matcher_scores():
    rng = np.random.default_rng(0)
    cue = rng.integers(0, 255, (40, 60, 3)).astype(np.uint8)
    m = Matcher(cue)
    assert m.score(cue, "Shape") > 0.99
    assert m.score(rng.integers(0, 255, cue.shape).astype(np.uint8), "Shape") < 0.3


def test_cue_tracker_fires_after_delay_even_if_cue_vanishes():
    rng = np.random.default_rng(1)
    cue = rng.integers(0, 255, (40, 60, 3)).astype(np.uint8)
    other = rng.integers(0, 255, cue.shape).astype(np.uint8)
    tr = CueTracker(cue, 0.85, "Shape", 2, True, delay_ms=500, countdown_lead_s=0.3)
    moments, t = [], 0.0
    while t < 2.0:
        shown = 1.0 <= t < 1.1          # the cue only flashes briefly
        img = cue if shown else other
        u = tr.update(t, np.dstack([img, np.full(img.shape[:2], 255, np.uint8)]))
        moments += [d["target_t"] for n, d in u.events if n == "moment"]
        t += 1 / 240
    assert len(moments) == 1 and abs(moments[0] - 1.5) < 0.01
