"""Draws a stun circle like 7DS Origin's (for tests and the simulated game).

Measured from the real game at 1080p: gold ring inner radius ~21.5 px, ~3.5 px
wide, 5 segments, empties clockwise from 12 o'clock at 24 deg/s (15 s total).
"""

from __future__ import annotations

import cv2
import numpy as np

SIZE = 100
CX = CY = 50
R_IN, R_OUT = 21.5, 25.0
GOLD = (80, 190, 238)        # BGR
EMPTY = (45, 75, 110)
DISC = (60, 95, 140)
SEGMENTS = 5


def _sector(img, cx, cy, r0, r1, a0, a1, color) -> None:
    """Fill the ring piece between radii r0..r1 and angles a0..a1 (deg, clockwise from 12 o'clock)
    with straight ends, like the game draws it (OpenCV's thick arcs have round ends)."""
    if a1 <= a0:
        return
    angs = np.deg2rad(np.linspace(a0, a1, max(2, int((a1 - a0) / 2) + 2)))
    outer = np.stack([cx + r1 * np.sin(angs), cy - r1 * np.cos(angs)], 1)
    inner = np.stack([cx + r0 * np.sin(angs[::-1]), cy - r0 * np.cos(angs[::-1])], 1)
    pts = np.round(np.concatenate([outer, inner]) * 16).astype(np.int32)
    cv2.fillPoly(img, [pts], color, cv2.LINE_AA, shift=4)


def draw_circle(edge_deg: float, size: int = SIZE, bg=None, seed: int = 0, scale: float = 1.0) -> np.ndarray:
    """BGR picture of the circle with the ring emptied up to `edge_deg` (0 = full, 360 = empty)."""
    s = scale
    rng = np.random.default_rng(seed)
    if bg is None:
        img = np.zeros((size, size, 3), np.uint8)
        img[:] = (70, 30, 55)
        img = cv2.add(img, rng.integers(0, 25, img.shape, dtype=np.uint8))
    else:
        img = bg.copy()
    c = (int(round(CX * s)), int(round(CY * s)))
    cv2.circle(img, c, int(33 * s), (245, 245, 250), max(1, int(3 * s)), cv2.LINE_AA)
    cv2.circle(img, c, int(30 * s), DISC, -1, cv2.LINE_AA)
    _sector(img, CX * s, CY * s, R_IN * s, R_OUT * s, 0, 360, EMPTY)
    if edge_deg < 360:
        _sector(img, CX * s, CY * s, R_IN * s, R_OUT * s, edge_deg, 360, GOLD)
    for k in range(SEGMENTS):  # thin dark separators between segments (about 1 px, like the game)
        a = k * 360 / SEGMENTS
        _sector(img, CX * s, CY * s, R_IN * s - 0.5, R_OUT * s + 0.5, a - 1.2, a + 1.2, (30, 50, 75))
    # the swirl symbol in the middle (never changes)
    cv2.drawMarker(img, (int(c[0] - 6 * s), int(c[1] - 5 * s)), (250, 250, 250), cv2.MARKER_STAR, int(12 * s), max(1, int(2 * s)))
    cv2.ellipse(img, (int(c[0] + 2 * s), int(c[1] + 2 * s)), (int(14 * s), int(5 * s)), -20, 0, 300, (240, 240, 245), max(1, int(2 * s)), cv2.LINE_AA)
    cv2.circle(img, (int(c[0] + 8 * s), int(c[1] + 8 * s)), max(1, int(2 * s)), (250, 250, 250), -1)
    cv2.rectangle(img, (int(c[0] - 4 * s), int(c[1] - 44 * s)), (int(c[0] + 4 * s), int(c[1] - 37 * s)), (240, 240, 240), -1)
    return img


def effect_overlay(img: np.ndarray, seed: int) -> np.ndarray:
    """A pink/white skill-effect flash over part of the picture (like ult effects)."""
    rng = np.random.default_rng(seed)
    out = img.copy()
    h, w = img.shape[:2]
    cx, cy = int(rng.integers(0, w)), int(rng.integers(0, h))
    layer = out.copy()
    cv2.circle(layer, (cx, cy), int(rng.integers(w // 4, w // 2)), (230, 120, 250), -1)
    return cv2.addWeighted(layer, float(rng.uniform(0.3, 0.7)), out, 1 - float(rng.uniform(0.3, 0.7)) + 0.3, 0)


def bgra(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
