"""Stun ring mode: the boss stun circle with a gold countdown ring.

Measured on a real 7DS Origin clip (Akumu, 1080p): the gold ring is split into
5 segments, empties clockwise starting at 12 o'clock at a steady 24.07 deg/s
(one full ring = 15.0 s, one segment = 3.0 s), and keeps running during
Gowther's ult cutscene. If the ult's effect lands in the last moment before the
ring is empty, the stun is extended.

Angles here are "progress" angles: 0 = where the ring starts emptying, growing
in the direction it empties. The empty part of the ring is [0, edge) and the
gold part is [edge, 360).
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace

import cv2
import numpy as np

from frametrigger.core.tracker import ARM_MARGIN_S, State, Update, robust_line
from frametrigger.profiles.model import RingConfig

GAP_HALF_DEG = 2.5        # ignore this much around each segment separator
FIT_WINDOW_S = 30.0       # the ring empties at a constant speed, so use the whole round
FIT_MIN_SAMPLES = 12
FIT_MIN_SPAN_S = 0.6
QUALITY_MIN = 0.85        # frames read worse than this (effects on top) are skipped
LOST_AFTER_S = 0.6        # circle unseen this long = gone
SPEED_RANGE = (2.0, 200.0)  # plausible emptying speeds, deg/s
JUDGE_AFTER_S = 0.8       # circle still there this long after the end = stun extended
JUDGE_GIVE_UP_S = 4.0
REFILL_CONFIRM_S = 0.3   # a refilled ring must stay refilled this long to count as a new stun


class RingDetectError(ValueError):
    pass


def gold_mask_hsv(hsv: np.ndarray, cfg: RingConfig) -> np.ndarray:
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    return (h >= cfg.hue_lo) & (h <= cfg.hue_hi) & (s >= cfg.sat_min) & (v >= cfg.val_min)


def _bgr(img: np.ndarray) -> np.ndarray:
    return img[..., :3] if img.shape[-1] == 4 else img


def detect_ring(img: np.ndarray, base: RingConfig | None = None) -> tuple[RingConfig, dict]:
    """Find the gold ring in a picture of the circle area (BGR or BGRA).

    The ring must be at least partly gold. Returns the ring settings (geometry in
    the picture's pixels, gold colour tuned to this picture) and some diagnostics.
    """
    bgr = np.ascontiguousarray(_bgr(img))
    h, w = bgr.shape[:2]
    cfg0 = base or RingConfig(cx=w / 2, cy=h / 2, radius=min(w, h) / 4, thickness=4)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    gold = gold_mask_hsv(hsv, cfg0)
    if gold.sum() < 25:
        raise RingDetectError("I can't see a gold ring there. Capture it while the ring still has gold left.")
    size = min(w, h)
    ang = np.deg2rad(np.arange(0, 360, 2.0))

    def score(cxs: np.ndarray, cys: np.ndarray, r: float) -> np.ndarray:
        th = max(3.0, 0.17 * r)
        radii = np.array([r + 0.25 * th, r + 0.5 * th, r + 0.75 * th])
        dx = (radii[:, None] * np.sin(ang)[None, :]).ravel()
        dy = (-radii[:, None] * np.cos(ang)[None, :]).ravel()
        xs = np.clip(np.round(cxs[:, None] + dx[None, :]).astype(int), 0, w - 1)
        ys = np.clip(np.round(cys[:, None] + dy[None, :]).astype(int), 0, h - 1)
        g = gold[ys, xs].reshape(len(cxs), 3, len(ang))
        return (g.sum(axis=1) >= 2).sum(axis=1)  # number of gold angles

    best = (-1, 0.0, 0.0, 0.0)
    gx, gy = np.meshgrid(np.arange(0.3 * w, 0.7 * w + 0.01, 2.0), np.arange(0.3 * h, 0.7 * h + 0.01, 2.0))
    cxs, cys = gx.ravel(), gy.ravel()
    for r in np.arange(max(3.0, 0.10 * size), 0.48 * size, 1.0):
        sc = score(cxs, cys, r)
        i = int(np.argmax(sc))
        if sc[i] > best[0]:
            best = (int(sc[i]), float(cxs[i]), float(cys[i]), float(r))
    _, bx, by, br = best
    gx, gy = np.meshgrid(np.arange(bx - 2, bx + 2.01, 0.5), np.arange(by - 2, by + 2.01, 0.5))
    cxs, cys = gx.ravel(), gy.ravel()
    for r in np.arange(br - 1.5, br + 1.51, 0.5):
        sc = score(cxs, cys, r)
        i = int(np.argmax(sc))
        if sc[i] >= best[0]:
            best = (int(sc[i]), float(cxs[i]), float(cys[i]), float(r))
    n_gold, cx, cy, r = best
    if n_gold < 10:
        raise RingDetectError("I found gold, but not in a ring shape. Draw a tighter box around the circle.")
    # precise centre: least-squares circle through the gold pixels near the rough ring
    ys, xs = np.nonzero(gold)
    d = np.hypot(xs - cx, ys - cy)
    th0 = max(3.0, 0.17 * r)
    near = (d >= r - 3) & (d <= r + th0 + 3)
    if near.sum() >= 20:
        fx, fy = xs[near].astype(np.float64), ys[near].astype(np.float64)
        a = np.stack([fx, fy, np.ones_like(fx)], 1)
        sol, *_ = np.linalg.lstsq(a, fx ** 2 + fy ** 2, rcond=None)
        ncx, ncy = sol[0] / 2, sol[1] / 2
        if abs(ncx - cx) <= 3 and abs(ncy - cy) <= 3:
            cx, cy = ncx, ncy
        dist = np.hypot(fx - cx, fy - cy)
        r_in, r_out = np.percentile(dist, 5), np.percentile(dist, 95)
        r, th = float(r_in), float(max(2.0, r_out - r_in))
    else:
        th = th0
    cfg = replace(cfg0, cx=round(float(cx), 2), cy=round(float(cy), 2), radius=round(r, 2),
                  thickness=round(th, 2))
    # tune the gold colour to this picture (lighting/HDR differ between PCs)
    reader = RingReader(cfg, bgr)
    px = reader.sample_hsv(hsv)[reader._gold_angles(hsv)]
    if len(px) >= 10:
        mh, ms, mv = np.median(px.reshape(-1, 3), axis=0)
        cfg = replace(cfg, hue_lo=int(max(0, mh - 10)), hue_hi=int(min(179, mh + 10)),
                      sat_min=int(max(60, 0.6 * ms)), val_min=int(max(110, 0.7 * mv)))
    reader = RingReader(cfg, bgr)
    present, edge, quality = reader.read(bgr)
    return cfg, {"gold_angles": n_gold * 2, "edge_deg": edge, "quality": quality,
                 "left_pct": round((360 - edge) / 3.6, 1)}


class RingReader:
    """Reads one frame: is the circle there, and how far has the ring emptied?"""

    def __init__(self, cfg: RingConfig, ref_img: np.ndarray):
        self.cfg = cfg
        ref = np.ascontiguousarray(_bgr(ref_img))
        self.h, self.w = ref.shape[:2]
        phys = np.arange(0, 360, 1.0)  # physical angle, clockwise from 12 o'clock
        if cfg.direction == "cw":
            prog = (phys - cfg.start_deg) % 360
        else:
            prog = (cfg.start_deg - phys) % 360
        order = np.argsort(prog)
        phys = np.deg2rad(phys[order])
        # read only the core of the gold band; its soft edges have mixed colours
        radii = np.linspace(cfg.radius + 0.25 * cfg.thickness, cfg.radius + 0.75 * cfg.thickness, 5)
        if len(radii) == 0:
            radii = np.array([cfg.radius + cfg.thickness / 2])
        xs = np.round(cfg.cx + radii[:, None] * np.sin(phys)[None, :]).astype(int)
        ys = np.round(cfg.cy - radii[:, None] * np.cos(phys)[None, :]).astype(int)
        self.xs = np.clip(xs, 0, self.w - 1)
        self.ys = np.clip(ys, 0, self.h - 1)
        # segment separators are never gold: leave them out when reading
        p = np.arange(360)
        use = np.ones(360, bool)
        for k in range(max(1, cfg.segments)):
            centre = k * 360.0 / max(1, cfg.segments)
            d = np.abs(((p - centre) + 180) % 360 - 180)
            use &= d > GAP_HALF_DEG
        self.use = use
        # the circle's middle (symbol) never changes: use it to tell if the circle is shown
        yy, xx = np.mgrid[0:self.h, 0:self.w]
        self.inner = ((xx - cfg.cx) ** 2 + (yy - cfg.cy) ** 2) <= (0.8 * cfg.radius) ** 2
        g = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY).astype(np.float32)[self.inner]
        self.ref_inner = g - g.mean()
        self.ref_norm = float(np.sqrt((self.ref_inner ** 2).sum())) or 1.0

    def sample_hsv(self, hsv: np.ndarray) -> np.ndarray:
        return hsv[self.ys, self.xs]  # (n_radii, 360, 3) in progress order

    def _gold_angles(self, hsv: np.ndarray) -> np.ndarray:
        s = self.sample_hsv(hsv)
        g = gold_mask_hsv(s, self.cfg)
        return g  # (n_radii, 360)

    def present(self, bgr: np.ndarray) -> float:
        g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)[self.inner]
        g = g - g.mean()
        n = float(np.sqrt((g * g).sum()))
        return 0.0 if n < 1e-3 else float((g * self.ref_inner).sum() / (n * self.ref_norm))

    def read(self, img: np.ndarray) -> tuple[float, float, float]:
        """Returns (circle shown score, edge angle 0..360, read quality 0..1)."""
        bgr = np.ascontiguousarray(_bgr(img))
        if bgr.shape[0] != self.h or bgr.shape[1] != self.w:
            return 0.0, 0.0, 0.0
        present = self.present(bgr)
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        gold = self._gold_angles(hsv).mean(axis=0) >= 0.5   # per angle, progress order
        use = self.use
        g_used = (gold & use).astype(np.int32)
        n_used = ((~gold) & use).astype(np.int32)
        cum_g = np.concatenate([[0], np.cumsum(g_used)])           # gold before e
        cum_n = np.concatenate([[0], np.cumsum(n_used)])           # non-gold before e
        cost = cum_g + (cum_n[-1] - cum_n)                          # gold in [0,e) + non-gold in [e,360)
        ties = np.flatnonzero(cost == cost.min())
        e = int(ties[len(ties) // 2])  # edge hidden under a separator: take the middle
        quality = 1.0 - cost[e] / max(1, use.sum())
        return present, float(e), float(quality)


class RingTracker:
    """Predicts when the ring will be empty and when the player should press."""

    def __init__(self, cfg: RingConfig, ref_img: np.ndarray, lead_ms: int, shift_ms: int = 0,
                 countdown_lead_s: float = 0.6, cooldown_ms: int = 2000):
        self.cfg = cfg
        self.reader = RingReader(cfg, ref_img)
        self.lead_s = lead_ms / 1000.0
        self.shift_s = shift_ms / 1000.0
        self.countdown_lead_s = countdown_lead_s
        self.cooldown_s = cooldown_ms / 1000.0
        self.reset()

    def reset(self) -> None:
        self.state = State.SEARCHING
        self.hist: deque = deque()
        self.last_seen = -1e9
        self.fit = None            # (k, b) edge = k*t + b, deg
        self.end_t = None          # predicted time the ring reaches target_deg
        self.target_t = None       # predicted moment to press
        self.cycle = 0
        self.done_at = -1e9
        self.judge = None          # after the moment: watch whether the stun got extended
        self.max_edge = 0.0
        self.refill_since = None

    def set_timing(self, lead_ms: int | None = None, shift_ms: int | None = None) -> None:
        if lead_ms is not None:
            self.lead_s = lead_ms / 1000.0
        if shift_ms is not None:
            self.shift_s = shift_ms / 1000.0

    def update(self, t: float, frame: np.ndarray) -> Update:
        present, edge, quality = self.reader.read(frame)
        shown = present >= self.cfg.present_min
        events: list[tuple[str, dict]] = []
        good = shown and quality >= QUALITY_MIN

        if shown:
            due = self.state == State.APPROACHING and self.target_t is not None and t >= self.target_t
            if t - self.last_seen > LOST_AFTER_S and self.judge is None and not due:
                self._new_cycle(t, events)
            elif good and self.fit is not None and edge < self._edge_at(t) - 90 and self.state != State.COMPLETED:
                # the ring looks refilled: a new stun, unless it's just an effect flashing over it
                self.refill_since = self.refill_since if self.refill_since is not None else t
                if t - self.refill_since >= REFILL_CONFIRM_S:
                    self._new_cycle(t, events)
            elif good:
                self.refill_since = None
            self.last_seen = t
        if good and self.state in (State.TRACKING, State.APPROACHING):
            self.hist.append((t, edge))
            while self.hist and t - self.hist[0][0] > FIT_WINDOW_S:
                self.hist.popleft()
            self._refit()

        # predictions
        if self.fit is not None and self.state in (State.TRACKING, State.APPROACHING):
            k, b = self.fit
            self.end_t = (self.cfg.target_deg - b) / k
            self.target_t = self.end_t - self.lead_s + self.shift_s
        if self.state == State.TRACKING and self.target_t is not None and t - self.done_at >= self.cooldown_s:
            until = self.target_t - t
            if 0 <= until <= self.countdown_lead_s + ARM_MARGIN_S:
                self.state = State.APPROACHING
                events.append(("arm", {"cycle": self.cycle}))
        if self.state == State.APPROACHING:
            if t >= self.target_t:
                self.state = State.COMPLETED
                self.done_at = t
                self.judge = {"end_t": self.end_t, "seen_after": None}
                events.append(("moment", {"cycle": self.cycle, "target_t": self.target_t, "end_t": self.end_t}))
            elif not shown and t - self.last_seen > LOST_AFTER_S:
                self.state = State.LOST
                events.append(("cancel", {"cycle": self.cycle, "reason": "circle gone before the moment"}))
        if self.state == State.COMPLETED and self.judge is not None:
            self._judge(t, shown, events)
        if self.state == State.LOST and shown:
            self.state = State.TRACKING
        idle = self.state in (State.TRACKING, State.LOST) or (self.state == State.COMPLETED and self.judge is None)
        if idle and not shown and t - self.last_seen > LOST_AFTER_S:
            self.state = State.SEARCHING

        info = {"present": round(present, 3), "edge_deg": edge, "quality": round(quality, 3),
                "speed_deg_s": round(self.fit[0], 3) if self.fit else None,
                "samples": len(self.hist), "cycle": self.cycle}
        return Update(t=t, state=self.state, target_t=self.target_t, end_t=self.end_t,
                      score=present if shown else 0.0, info=info, events=events)

    # ---- internals
    def _new_cycle(self, t: float, events: list) -> None:
        self.cycle += 1
        self.hist.clear()
        self.fit = self.end_t = self.target_t = None
        self.refill_since = None
        self.state = State.TRACKING
        events.append(("cycle_start", {"cycle": self.cycle, "t": t}))

    def _edge_at(self, t: float) -> float:
        k, b = self.fit
        return k * t + b

    def _refit(self) -> None:
        if len(self.hist) < FIT_MIN_SAMPLES or self.hist[-1][0] - self.hist[0][0] < FIT_MIN_SPAN_S:
            return
        ts, es = zip(*self.hist)
        k, b, rms, used = robust_line(ts, es)
        if SPEED_RANGE[0] <= k <= SPEED_RANGE[1] and used >= FIT_MIN_SAMPLES:
            self.fit = (k, b)

    def _judge(self, t: float, shown: bool, events: list) -> None:
        j = self.judge
        end_t = j["end_t"]
        if shown and t >= end_t + JUDGE_AFTER_S:
            events.append(("result", {"cycle": self.cycle, "extended_guess": True}))
            self.judge = None
        elif not shown and t - self.last_seen > LOST_AFTER_S and self.last_seen >= end_t - 0.05:
            events.append(("result", {"cycle": self.cycle, "extended_guess": False}))
            self.judge = None
        elif t >= end_t + JUDGE_GIVE_UP_S:
            events.append(("result", {"cycle": self.cycle, "extended_guess": None}))
            self.judge = None
        if self.judge is None and not shown:
            self.state = State.SEARCHING
