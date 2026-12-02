#!/usr/bin/env python3
"""Ult Trigger - times your ult from what the game shows on screen.

What it can watch
-----------------
* Stun bar: a marker that moves along a bar, like the swirl icon at the end of a boss
  stun bar. It follows the marker about 200 times a second, works out how fast it moves,
  and predicts the exact moment it reaches the spot you picked. Because it predicts the
  moment instead of reacting to it, the countdown can start before the moment arrives.
* Cue: a picture that shows up (an icon, a flash, a number). It acts a set time after
  the cue appears.

What it does at the right moment
--------------------------------
* Assist mode: plays a countdown beep (and a flash) so YOU press the ult on the last
  beep. Nothing is pressed for you. It also tells you how early or late your press was.
* Auto mode: presses your ult key through Windows, the way a keyboard macro does.

It only reads pixels from the screen, the way screenshot and streaming tools do. It does
not open, read or change the game's process, memory, files or network traffic.
"""

from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, messagebox, ttk

import cv2
import mss
import numpy as np
from PIL import Image, ImageDraw, ImageTk

APP_NAME = "Ult Trigger"
VERSION = "0.2.0"
IS_WIN = sys.platform == "win32"
MAX_CHECKS_PER_SEC = 240  # how often the screen area is checked
MIN_BEEP_GAP_MS = 150
_MSS = getattr(mss, "MSS", None) or mss.mss  # newer mss renamed the class

# Stun bar tracking
FIT_WINDOW_S = 0.6      # how much recent movement is used to work out the speed
FIT_MIN_SAMPLES = 10
FIT_MIN_SPAN_S = 0.12
MIN_SPEED_PX_S = 5.0    # slower than this counts as standing still
LOST_AFTER_S = 0.25     # marker unseen this long = it is gone (stun over)
MAX_FIT_RMS_PX = 3.0    # jumpier movement than this (+ one 60 fps step) is not trusted
ARM_MARGIN_S = 0.3      # start the countdown this much earlier than strictly needed

if IS_WIN:
    import winsound

    try:  # use real pixels, so screen grabs and window positions agree
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    try:  # 1 ms timer accuracy for precise delays
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass

# --------------------------------------------------------------------------- keys

VK = {chr(c): c for c in range(ord("A"), ord("Z") + 1)}
VK.update({str(d): 0x30 + d for d in range(10)})
VK.update({f"F{i}": 0x6F + i for i in range(1, 13)})
VK.update({f"Num {d}": 0x60 + d for d in range(10)})
VK.update({
    "Space": 0x20, "Tab": 0x09, "Enter": 0x0D, "Shift": 0x10, "Ctrl": 0x11,
    "Alt": 0x12, "Esc": 0x1B, "Backspace": 0x08, "Caps Lock": 0x14,
    "Pause": 0x13, "Scroll Lock": 0x91, "Up": 0x26, "Down": 0x28,
    "Left": 0x25, "Right": 0x27, "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24,
    "End": 0x23, "Page Up": 0x21, "Page Down": 0x22, "`": 0xC0, "-": 0xBD,
    "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC,
    ".": 0xBE, "/": 0xBF, "\\": 0xDC,
})
EXTENDED_KEYS = {"Up", "Down", "Left", "Right", "Insert", "Delete", "Home",
                 "End", "Page Up", "Page Down"}
# name: (down flag, up flag, mouseData, virtual key used to read its state)
MOUSE_BUTTONS = {
    "Mouse Left": (0x0002, 0x0004, 0, 0x01),
    "Mouse Right": (0x0008, 0x0010, 0, 0x02),
    "Mouse Middle": (0x0020, 0x0040, 0, 0x04),
    "Mouse 4": (0x0080, 0x0100, 1, 0x05),
    "Mouse 5": (0x0080, 0x0100, 2, 0x06),
}
KEY_CHOICES = list(VK) + list(MOUSE_BUTTONS)
HOTKEY_CHOICES = [f"F{i}" for i in range(1, 13)] + [
    "Insert", "Home", "End", "Page Up", "Page Down", "Pause", "Scroll Lock",
    "Mouse 4", "Mouse 5"]
MATCH_MODES = ["Shape", "Color", "Shape + Color"]


def vk_of(name: str) -> int:
    return MOUSE_BUTTONS[name][3] if name in MOUSE_BUTTONS else VK[name]


# Windows SendInput structures (fixed-width types so the layout matches 64-bit Windows).
class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32),
                ("mouseData", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("dwExtraInfo", ctypes.c_size_t)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16),
                ("wParamH", ctypes.c_uint16)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x0001, 0x0002, 0x0008

if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = (ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int)
    _user32.SendInput.restype = ctypes.c_uint
    _user32.MapVirtualKeyW.argtypes = (ctypes.c_uint, ctypes.c_uint)
    _user32.MapVirtualKeyW.restype = ctypes.c_uint
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short


def _input_for(name: str, up: bool) -> _INPUT:
    inp = _INPUT()
    if name in MOUSE_BUTTONS:
        down_flag, up_flag, data, _ = MOUSE_BUTTONS[name]
        inp.type = 0
        inp.mi = _MOUSEINPUT(0, 0, data, up_flag if up else down_flag, 0, 0)
        return inp
    vk = VK[name]
    scan = _user32.MapVirtualKeyW(vk, 0) if IS_WIN else 0
    flags = KEYEVENTF_KEYUP if up else 0
    inp.type = 1
    if scan:  # games read scan codes, so send those when Windows knows one
        flags |= KEYEVENTF_SCANCODE
        if name in EXTENDED_KEYS:
            flags |= KEYEVENTF_EXTENDEDKEY
        inp.ki = _KEYBDINPUT(0, scan, flags, 0, 0)
    else:
        inp.ki = _KEYBDINPUT(vk, 0, flags, 0, 0)
    return inp


def _send(inp: _INPUT) -> None:
    if _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) != 1:
        raise OSError(f"Windows refused the key press (error {ctypes.get_last_error()}).")


def send_press(name: str, hold_ms: int) -> None:
    """Press and release a key or mouse button, like a keyboard macro does."""
    if not IS_WIN:
        return
    down, up = _input_for(name, False), _input_for(name, True)
    _send(down)
    try:
        precise_sleep_until(time.perf_counter() + max(10, hold_ms) / 1000)
    finally:
        _send(up)


def key_is_down(name: str) -> bool:
    return IS_WIN and bool(_user32.GetAsyncKeyState(vk_of(name)) & 0x8000)


def is_admin() -> bool:
    if not IS_WIN:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, ""
    else:
        exe, params = sys.executable, f'"{os.path.abspath(__file__)}"'
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32


def beep(freq: int, ms: int) -> None:
    if IS_WIN:
        winsound.Beep(freq, ms)
    else:
        sys.stdout.write("\a")
        sys.stdout.flush()
        time.sleep(ms / 1000)


class AnyOf:
    """Counts as set as soon as any of the given events is set."""

    def __init__(self, *events: threading.Event):
        self.events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)


def wait_until(get_t, stop=None) -> bool:
    """Wait until perf_counter() reaches get_t(), which may change while waiting.

    Returns False if `stop` was set first.
    """
    while True:
        remaining = get_t() - time.perf_counter()
        if remaining <= 0:
            return True
        if stop is not None and stop.is_set():
            return False
        if remaining > 0.004:
            time.sleep(min(remaining - 0.003, 0.005))  # short naps pick up new estimates
        else:
            time.sleep(0)  # spin for the last few ms


def precise_sleep_until(t: float, stop=None) -> bool:
    return wait_until(lambda: t, stop)


# ------------------------------------------------------------------------ screen

def primary_monitor() -> tuple[int, int, int, int]:
    with _MSS() as s:
        m = s.monitors[1]
        return m["left"], m["top"], m["width"], m["height"]


def grab_all_screens() -> tuple[Image.Image, tuple[int, int]]:
    with _MSS() as s:
        m = s.monitors[0]
        shot = s.grab(m)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return img, (m["left"], m["top"])


def img_to_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def b64_to_img(data: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")


def same_shape(a, b) -> bool:
    return abs(a[0] / a[1] - b[0] / b[1]) < 0.01


def scale_rect(r, sx: float, sy: float) -> list[int]:
    x, y, w, h = r
    return [round(x * sx), round(y * sy), max(2, round(w * sx)), max(2, round(h * sy))]


def fit_to_screen(p: dict, src, dst) -> dict:
    """Rescale the cue / stun bar layout in p from a src-sized screen to a dst-sized one.

    Games scale their HUD with the resolution, so this works for screens of the same shape.
    """
    sx, sy = dst[0] / src[0], dst[1] / src[1]
    p = dict(p)
    if p.get("region") and p.get("reference"):
        r = scale_rect(p["region"], sx, sy)
        p["region"] = r
        p["reference"] = img_to_b64(b64_to_img(p["reference"]).resize((r[2], r[3]), Image.LANCZOS))
    if p.get("bar_track"):
        r = scale_rect(p["bar_track"], sx, sy)
        p["bar_track"] = r
        if p.get("bar_track_img"):
            p["bar_track_img"] = img_to_b64(
                b64_to_img(p["bar_track_img"]).resize((r[2], r[3]), Image.LANCZOS))
        if p.get("bar_marker"):
            m = b64_to_img(p["bar_marker"])
            size = (min(r[2], max(2, round(m.width * sx))), min(r[3], max(2, round(m.height * sy))))
            p["bar_marker"] = img_to_b64(m.resize(size, Image.LANCZOS))
    if p.get("bar_target_x") is not None:
        p["bar_target_x"] = round(p["bar_target_x"] * sx)
    p["screen"] = [dst[0], dst[1]]
    return p


def _gray(bgr: np.ndarray) -> np.ndarray:
    return bgr @ np.array([0.114, 0.587, 0.299], np.float32)


class Matcher:
    """Scores how much the live screen area looks like the saved cue (0 to 1)."""

    def __init__(self, ref_bgr: np.ndarray):
        self.ref = ref_bgr.astype(np.float32)
        g = _gray(self.ref)
        self.ref_g = g - g.mean()
        self.ref_gn = float(np.sqrt((self.ref_g ** 2).sum()))

    def shape(self, f: np.ndarray) -> float:
        # Pattern match that ignores overall brightness (normalized correlation).
        if self.ref_gn < 1e-3:  # a flat single-colour cue has no pattern: use colour
            return self.color(f)
        g = _gray(f)
        g -= g.mean()
        n = float(np.sqrt((g * g).sum()))
        if n < 1e-3:
            return 0.0
        return max(0.0, float((g * self.ref_g).sum() / (n * self.ref_gn)))

    def color(self, f: np.ndarray) -> float:
        # Average colour difference; 64 levels off on average counts as no match.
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


def subpixel_peak(row: np.ndarray, i: int) -> float:
    """Refine a peak position to a fraction of a pixel with a parabola through its neighbours."""
    if 0 < i < len(row) - 1:
        a, b, c = float(row[i - 1]), float(row[i]), float(row[i + 1])
        d = a - 2 * b + c
        if d < 0:
            return i + 0.5 * (a - c) / d
    return float(i)


class MarkerFinder:
    """Finds the moving marker (e.g. the stun swirl) inside the bar area."""

    def __init__(self, marker: Image.Image):
        self.tmpl = np.asarray(marker.convert("L"), dtype=np.uint8)
        self.half_w = self.tmpl.shape[1] / 2

    def find(self, bgra: np.ndarray) -> tuple[float, float]:
        """Returns (match score 0-1, marker centre x in bar pixels)."""
        g = cv2.cvtColor(bgra, cv2.COLOR_BGRA2GRAY)
        if g.shape[0] < self.tmpl.shape[0] or g.shape[1] < self.tmpl.shape[1]:
            return 0.0, 0.0
        res = cv2.matchTemplate(g, self.tmpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, (lx, ly) = cv2.minMaxLoc(res)
        if not np.isfinite(score):
            return 0.0, 0.0
        return float(score), subpixel_peak(res[ly], lx) + self.half_w


def fit_line(samples) -> tuple[float, float, float]:
    """Straight-line fit through (time, x) samples.

    Returns (speed in px/s, x at the newest sample's time, rms error in px).
    """
    arr = np.asarray(samples, dtype=np.float64)
    t = arr[:, 0] - arr[-1, 0]
    x = arr[:, 1]
    tm, xm = t.mean(), x.mean()
    var = float(((t - tm) ** 2).sum())
    if var <= 0:
        return 0.0, float(x[-1]), 0.0
    v = float(((t - tm) * (x - xm)).sum() / var)
    x_now = xm - v * tm
    rms = float(np.sqrt(((x - (xm + v * (t - tm))) ** 2).mean()))
    return v, x_now, rms


# ------------------------------------------------------------------------ actions

def run_action(cfg: dict, get_target, stop, events: queue.Queue):
    """Do the Assist countdown or the Auto press so it lands exactly at get_target().

    get_target() may be refined while waiting. Returns (description, time of the final
    beep or press), or None if stopped first.
    """
    if cfg["mode"] == "Auto":
        if not wait_until(get_target, stop):
            return None
        t_final = time.perf_counter()
        late = (t_final - get_target()) * 1000
        send_press(cfg["key"], cfg["hold_ms"])
        return f"pressed {cfg['key']}" + (f" ({late:.0f} ms late)" if late > 5 else ""), t_final
    beeps = max(1, cfg["beeps"])
    gap = max(MIN_BEEP_GAP_MS, cfg["beep_gap_ms"]) / 1000
    played, t_final = 0, 0.0
    for i in range(beeps):
        last = i == beeps - 1
        lead = gap * (beeps - 1 - i)
        if not last and get_target() - lead < time.perf_counter():
            continue  # not enough time before the moment for this beep
        if not wait_until(lambda lead=lead: get_target() - lead, stop):
            return None
        if last:
            t_final = time.perf_counter()
            if cfg["flash"]:
                events.put(("flash", None))
        beep(1760 if last else 880, 110 if last else 60)
        played += 1
    return f"countdown ({played} beep{'s' if played != 1 else ''})", t_final


class WatcherBase(threading.Thread):
    """Checks one screen area many times a second (runs in the background)."""

    def __init__(self, cfg: dict, area_abs, events: queue.Queue):
        super().__init__(daemon=True)
        self.cfg = cfg  # shared with the window, so setting changes apply live
        x, y, w, h = area_abs
        self.mon = {"left": x, "top": y, "width": w, "height": h}
        self.events = events
        self.stop_event = threading.Event()
        self.latest = None
        self.fps = 0.0
        self.triggers = 0
        self._frames, self._fps_t0 = 0, time.perf_counter()
        self._black_since, self._warned_black = None, False

    def run(self) -> None:
        try:
            self._loop()
        except Exception as e:  # report instead of dying silently
            self.events.put(("log", f"Stopped because of an error: {e}"))
        finally:
            self.events.put(("stopped", self))

    def _stats(self, t: float, frame: np.ndarray) -> None:
        self._frames += 1
        if t - self._fps_t0 >= 1.0:
            self.fps, self._frames, self._fps_t0 = self._frames / (t - self._fps_t0), 0, t
        if frame[:, :, :3].max() < 8:
            self._black_since = self._black_since or t
            if not self._warned_black and t - self._black_since > 3:
                self._warned_black = True
                self.events.put(("log", "The watched area is pure black. If the game is in "
                                 "exclusive Fullscreen, switch it to Borderless."))
        else:
            self._black_since = None

    def _loop(self) -> None:
        period = 1.0 / MAX_CHECKS_PER_SEC
        with _MSS() as sct:
            next_t = time.perf_counter()
            while not self.stop_event.is_set():
                t = time.perf_counter()
                frame = np.asarray(sct.grab(self.mon))
                self._stats(t, frame)
                self._check(t, frame)
                next_t += period
                wait = next_t - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                else:
                    next_t = time.perf_counter()

    def _check(self, t: float, frame: np.ndarray) -> None:
        raise NotImplementedError


class CueWatcher(WatcherBase):
    """Acts a set time after a cue picture appears."""

    def __init__(self, cfg, region_abs, ref_img: Image.Image, events):
        super().__init__(cfg, region_abs, events)
        self.matcher = Matcher(np.asarray(ref_img.convert("RGB"))[:, :, ::-1])
        self.streak, self.first_seen = 0, 0.0
        self.cue_gone, self.last_done = True, -1e9

    def _check(self, t, frame):
        c = self.cfg
        bgr = frame[:, :, :3]
        score = self.matcher.score(bgr, c["match_mode"])
        self.latest = (score, bgr)
        if score >= c["threshold"]:
            if self.streak == 0:
                self.first_seen = t
            self.streak += 1
        else:
            self.streak, self.cue_gone = 0, True
        cooled = (t - self.last_done) * 1000 >= c["cooldown_ms"]
        if (self.streak >= max(1, c["confirm_frames"]) and cooled
                and (self.cue_gone or not c["wait_disappear"])):
            self.triggers += 1
            target = self.first_seen + c["delay_ms"] / 1000
            res = run_action(c, lambda: target, self.stop_event, self.events)
            if res:
                self.events.put(("log", f"#{self.triggers} cue seen (match {score:.2f}) -> "
                                 f"{res[0]} {c['delay_ms']} ms after it appeared"))
            self.last_done, self.cue_gone, self.streak = time.perf_counter(), False, 0


class BarWatcher(WatcherBase):
    """Follows the stun bar marker and fires at the predicted moment it reaches the spot."""

    def __init__(self, cfg, track_abs, track_x_rel: int, marker: Image.Image, events):
        super().__init__(cfg, track_abs, events)
        self.track_x_rel = track_x_rel
        self.finder = MarkerFinder(marker)
        self.target_t = 0.0      # predicted moment; the countdown thread reads it live
        self.hist: deque = deque()
        self.last_seen = -1e9
        self.state = "wait"      # wait -> armed (countdown running) -> done (until marker leaves)
        self.cancel: threading.Event | None = None
        self.action: threading.Thread | None = None
        self.result = None       # (description, time of final beep/press)
        self.cross_t = None      # when the marker really reached the spot
        self.reported = True
        self.prev = None
        self.last_done = -1e9
        self.key_prev = False

    def target_px(self) -> float:
        return self.cfg["bar_target_x"] - self.track_x_rel

    def _check(self, t, frame):
        c = self.cfg
        score, x = self.finder.find(frame)
        seen = score >= c["bar_min_score"]
        target = self.target_px()
        offset = c["bar_offset_ms"] / 1000
        v = eta = None

        if seen:
            if t - self.last_seen > LOST_AFTER_S:  # a new stun: forget the old movement
                self.hist.clear()
                self.prev = None
            self.last_seen = t
            self.hist.append((t, x))
            while t - self.hist[0][0] > FIT_WINDOW_S:
                self.hist.popleft()
            if len(self.hist) >= FIT_MIN_SAMPLES and t - self.hist[0][0] >= FIT_MIN_SPAN_S:
                v, x_now, rms = fit_line(self.hist)
                if abs(v) >= MIN_SPEED_PX_S and rms <= MAX_FIT_RMS_PX + abs(v) / 60:
                    eta = (target - x_now) / v
            # note when the marker really passes the spot, to report the accuracy
            if (self.cross_t is None and self.prev is not None and self.state != "wait"
                    and (self.prev[1] - target) * (x - target) <= 0 and x != self.prev[1]):
                p_t, p_x = self.prev
                self.cross_t = p_t + (target - p_x) * (t - p_t) / (x - p_x)
            self.prev = (t, x)
        elif t - self.last_seen > LOST_AFTER_S:
            if self.state == "armed":
                self.cancel.set()
                self.events.put(("log", f"#{self.triggers} the marker disappeared before the "
                                 "moment, so nothing happened."))
            if self.state != "wait":
                self.state, self.last_done = "wait", time.perf_counter()

        if self.state == "wait" and eta is not None and (t - self.last_done) * 1000 >= c["cooldown_ms"]:
            lead = 0.0 if c["mode"] == "Auto" else (
                (max(1, c["beeps"]) - 1) * max(MIN_BEEP_GAP_MS, c["beep_gap_ms"]) / 1000)
            act_in = eta + offset
            if 0 <= act_in <= lead + ARM_MARGIN_S:
                self.target_t = t + act_in
                self._start_action()
        elif self.state == "armed":
            if eta is not None:
                self.target_t = t + eta + offset  # keep refining right up to the moment
            if not self.action.is_alive():
                self.state = "done"
        if self.state == "done" and not self.reported and self.result and self.cross_t:
            self.reported = True
            err = (self.result[1] - (self.cross_t + offset)) * 1000
            self.events.put(("log", f"#{self.triggers} the marker reached the spot; the "
                             f"{'press' if c['mode'] == 'Auto' else 'last beep'} was "
                             f"{err:+.0f} ms off the moment."))

        if IS_WIN and c["mode"] == "Assist":  # practice feedback: how close was YOUR press
            down = key_is_down(c["key"])
            if down and not self.key_prev and self.state != "wait" and abs(t - self.target_t) < 1.0:
                ms = (t - self.target_t) * 1000
                self.events.put(("log", f"You pressed {c['key']} {abs(ms):.0f} ms "
                                 f"{'late' if ms > 0 else 'early'}."))
            self.key_prev = down

        self.latest = {"score": score, "x": x, "seen": seen, "v": v, "eta": eta,
                       "frame": frame, "target": target}

    def _start_action(self) -> None:
        self.triggers += 1
        n = self.triggers
        self.cancel = threading.Event()
        self.result, self.cross_t, self.reported = None, None, False
        cancel = self.cancel

        def act():
            try:
                res = run_action(self.cfg, lambda: self.target_t,
                                 AnyOf(cancel, self.stop_event), self.events)
            except Exception as e:
                self.events.put(("log", f"#{n} failed: {e}"))
                return
            self.result = res
            if res:
                self.events.put(("log", f"#{n} {res[0]}"))

        self.action = threading.Thread(target=act, daemon=True)
        self.action.start()
        self.state = "armed"


# ------------------------------------------------------------------------ config

DEFAULTS = {
    "watch": "Bar",            # "Bar" = stun bar marker, "Cue" = a picture that shows up
    "mode": "Assist",          # "Assist" = countdown beeps, you press. "Auto" = presses for you.
    "key": "R",
    "hold_ms": 50,
    "beeps": 3,
    "beep_gap_ms": 300,
    "flash": True,
    "cooldown_ms": 2000,
    "toggle_hotkey": "F8",
    "snapshot_hotkey": "F9",
    "keep_on_top": False,
    "screen": None,            # [w, h] of the main screen when the setup was made
    "profile_note": "",
    # Cue mode
    "delay_ms": 0,             # time from the cue appearing to the ult moment
    "threshold": 0.85,
    "match_mode": "Shape",
    "confirm_frames": 2,
    "wait_disappear": True,
    "region": None,            # [x, y, w, h] relative to the main screen's top-left
    "reference": None,         # the cue picture, PNG as base64
    # Stun bar mode
    "bar_marker": None,        # picture of the moving marker
    "bar_track": None,         # [x, y, w, h] of the bar area, relative to the main screen
    "bar_track_img": None,     # picture of the bar area, for the preview
    "bar_target_x": None,      # x of the ult spot on screen (marker centre)
    "bar_offset_ms": 0,        # shift the moment; minus = earlier
    "bar_min_score": 0.6,      # how sure it must be that it found the marker
}
PROFILE_KEYS = ["watch", "screen", "profile_note", "cooldown_ms", "beeps", "beep_gap_ms",
                "region", "reference", "match_mode", "threshold", "confirm_frames",
                "wait_disappear", "delay_ms", "bar_marker", "bar_track", "bar_track_img",
                "bar_target_x", "bar_offset_ms", "bar_min_score"]
LIMITS = {  # key: (type, min, max)
    "hold_ms": (int, 10, 1000), "delay_ms": (int, 0, 60000), "beeps": (int, 1, 5),
    "beep_gap_ms": (int, MIN_BEEP_GAP_MS, 2000), "threshold": (float, 0.3, 0.999),
    "confirm_frames": (int, 1, 20), "cooldown_ms": (int, 0, 600000),
    "bar_offset_ms": (int, -2000, 2000), "bar_min_score": (float, 0.3, 0.99),
    "bar_target_x": (int, -100000, 100000),
}
CHOICES = {"watch": ["Bar", "Cue"], "mode": ["Assist", "Auto"], "key": KEY_CHOICES,
           "match_mode": MATCH_MODES, "toggle_hotkey": HOTKEY_CHOICES,
           "snapshot_hotkey": HOTKEY_CHOICES}


def config_path() -> str:
    base = os.environ.get("APPDATA") if IS_WIN else os.path.expanduser("~/.config")
    folder = os.path.join(base or os.path.expanduser("~"), "UltTrigger")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "settings.json")


def clean_config(raw: dict, base: dict) -> dict:
    cfg = dict(base)
    for k, v in raw.items():
        if k not in DEFAULTS:
            continue
        if k in LIMITS:
            kind, lo, hi = LIMITS[k]
            try:
                v = min(hi, max(lo, kind(v)))
            except (TypeError, ValueError):
                continue
        elif k in CHOICES and v not in CHOICES[k]:
            continue
        cfg[k] = v
    return cfg


def load_config() -> dict:
    try:
        with open(config_path(), encoding="utf-8") as f:
            return clean_config(json.load(f), DEFAULTS)
    except Exception:
        return dict(DEFAULTS)


def save_config(cfg: dict) -> None:
    path = config_path()
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)
    os.replace(path + ".tmp", path)


def _as_text(v) -> str:
    return "" if v is None else str(v)


# ---------------------------------------------------------------------- the window

class RegionPicker(tk.Toplevel):
    """Shows a frozen screenshot and walks you through boxes / clicks on it."""

    def __init__(self, master, image: Image.Image, placement, scale: float, steps, on_done):
        super().__init__(master)
        self.image, self.scale, self.steps, self.on_done = image, scale, steps, on_done
        self.results: list = []
        x, y, w, h = placement
        self.h = h
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.geometry(f"{w}x{h}{x:+d}{y:+d}")
        self.shown = image if scale == 1 else image.resize((w, h), Image.LANCZOS)
        dim = Image.blend(self.shown, Image.new("RGB", self.shown.size), 0.45)
        self._bg = ImageTk.PhotoImage(dim)
        self._crop_photo = None
        self.c = tk.Canvas(self, width=w, height=h, highlightthickness=0, cursor="crosshair")
        self.c.pack()
        self.c.create_image(0, 0, anchor="nw", image=self._bg)
        self.crop_item = self.c.create_image(0, 0, anchor="nw")
        self.rect = self.c.create_rectangle(0, 0, 0, 0, outline="#ff3355", width=2)
        self.msg_bg = self.c.create_rectangle(0, 0, 0, 0, fill="#111", outline="")
        self.msg = self.c.create_text(w // 2, 40, fill="white", font=("Segoe UI", 15, "bold"))
        self.start = None
        self.c.bind("<ButtonPress-1>", self._down)
        self.c.bind("<B1-Motion>", self._move)
        self.c.bind("<ButtonRelease-1>", self._up)
        self.bind("<Escape>", lambda e: self.destroy())
        self._show_step()
        self.focus_force()
        self.after(30, self._grab)

    def _grab(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _say(self, text: str) -> None:
        self.c.itemconfigure(self.msg, text=text)
        x0, y0, x1, y1 = self.c.bbox(self.msg)
        self.c.coords(self.msg_bg, x0 - 12, y0 - 8, x1 + 12, y1 + 8)

    def _show_step(self) -> None:
        n = len(self.results)
        prefix = f"Step {n + 1} of {len(self.steps)}: " if len(self.steps) > 1 else ""
        self._say(prefix + self.steps[n][1] + "   (Esc = cancel)")

    def _box(self, e):
        x0, y0 = self.start
        return min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)

    def _down(self, e):
        self.start = (e.x, e.y)

    def _move(self, e):
        if not self.start or self.steps[len(self.results)][0] != "box":
            return
        x0, y0, x1, y1 = self._box(e)
        self.c.coords(self.rect, x0, y0, x1, y1)
        if x1 - x0 > 1 and y1 - y0 > 1:  # show the selected part undimmed
            self._crop_photo = ImageTk.PhotoImage(self.shown.crop((x0, y0, x1, y1)))
            self.c.itemconfigure(self.crop_item, image=self._crop_photo)
            self.c.coords(self.crop_item, x0, y0)
            self.c.tag_raise(self.rect)

    def _up(self, e):
        if not self.start:
            return
        kind = self.steps[len(self.results)][0]
        if kind == "point":
            self.results.append((round(e.x / self.scale), round(e.y / self.scale)))
            self.c.create_line(e.x, 0, e.x, self.h, fill="#22c55e", width=2)
        else:
            cx0, cy0, cx1, cy1 = self._box(e)
            x0, y0, x1, y1 = (round(v / self.scale) for v in (cx0, cy0, cx1, cy1))
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(self.image.width, x1), min(self.image.height, y1)
            if x1 - x0 < 4 or y1 - y0 < 4:
                self.start = None
                self._say("Too small - drag a bigger box.   (Esc = cancel)")
                return
            self.results.append(((x0, y0, x1 - x0, y1 - y0), self.image.crop((x0, y0, x1, y1))))
            self.c.create_rectangle(cx0, cy0, cx1, cy1, outline="#facc15", width=2)
            self.c.coords(self.rect, 0, 0, 0, 0)
        self.start = None
        if len(self.results) == len(self.steps):
            results = self.results
            self.destroy()
            self.on_done(results)
        else:
            self._show_step()


class App(tk.Tk):
    THUMB = (200, 110)

    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {VERSION}")
        self.resizable(False, False)
        self.cfg = load_config()
        self.events: queue.Queue = queue.Queue()
        self.watcher: WatcherBase | None = None
        self.vars: dict[str, tk.Variable] = {}
        self._hk_prev: dict[str, bool] = {}
        self._save_job = None
        self._photos: dict[str, ImageTk.PhotoImage] = {}
        self._flash_win = None
        self._picker = None
        self._preview_idle = False
        self._build()
        self._make_flash()
        self._show_watch()
        self._apply_on_top()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(20, self._tick_hotkeys)
        self.after(10, self._tick_events)
        self.after(100, self._tick_preview)
        self.log(f"{APP_NAME} {VERSION} ready. Settings: {config_path()}")
        if not IS_WIN:
            self.log("Not on Windows: hotkeys and key presses are disabled (test build).")

    # ---- small helpers
    def log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", time.strftime("%H:%M:%S ") + text + "\n")
        lines = int(self.log_box.index("end-1c").split(".")[0])
        if lines > 300:
            self.log_box.delete("1.0", f"{lines - 300}.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def report_callback_exception(self, exc, val, tb):
        self.log(f"Error: {val}")
        messagebox.showerror(APP_NAME, str(val))

    def _save_soon(self) -> None:
        if self._save_job:
            self.after_cancel(self._save_job)
        self._save_job = self.after(400, lambda: save_config(self.cfg))

    def _var(self, key: str):
        val = self.cfg[key]
        v = tk.BooleanVar(value=val) if isinstance(val, bool) else tk.StringVar(value=_as_text(val))

        def changed(*_):
            try:
                new = clean_config({key: v.get()}, self.cfg)[key]
            except tk.TclError:
                return
            if key in ("toggle_hotkey", "snapshot_hotkey"):
                other = "snapshot_hotkey" if key == "toggle_hotkey" else "toggle_hotkey"
                if new == self.cfg[other]:
                    self.log("Start/stop and setup can't use the same hotkey.")
                    v.set(self.cfg[key])
                    return
            if new == self.cfg[key]:
                return
            self.cfg[key] = new
            self._save_soon()
            if key == "mode":
                self._show_mode_box()
            elif key == "watch":
                self.stop()
                self._show_watch()
            elif key == "keep_on_top":
                self._apply_on_top()
            elif key in ("toggle_hotkey", "snapshot_hotkey"):
                self._update_hint()
            elif key == "bar_target_x" and not self.watcher:
                self._refresh_setup()

        v.trace_add("write", changed)
        self.vars[key] = v
        return v

    def _spin(self, parent, key, lo, hi, step, width=7, fmt=None):
        extra = {"format": fmt} if fmt else {}
        return ttk.Spinbox(parent, from_=lo, to=hi, increment=step, width=width,
                           textvariable=self._var(key), **extra)

    def _combo(self, parent, key, values, width=12):
        return ttk.Combobox(parent, values=values, state="readonly", width=width,
                            textvariable=self._var(key))

    def _rows(self, parent, rows, start=0):
        for i, (text, widget) in enumerate(rows, start):
            ttk.Label(parent, text=text).grid(row=i, column=0, sticky="w", padx=8, pady=2)
            widget.grid(row=i, column=1, sticky="w", padx=8, pady=2)

    # ---- layout
    def _build(self) -> None:
        pad = {"padx": 8, "pady": 4}
        root = ttk.Frame(self, padding=8)
        root.grid(sticky="nsew")

        top = ttk.Frame(root)
        top.grid(row=0, column=0, sticky="ew")
        self.status = tk.Label(top, text="STOPPED", width=12, font=("Segoe UI", 12, "bold"),
                               bg="#555", fg="white", padx=8, pady=4)
        self.status.pack(side="left")
        self.start_btn = ttk.Button(top, text="Start", command=self.toggle, width=12)
        self.start_btn.pack(side="left", padx=8)
        self.hotkey_hint = ttk.Label(top, text="")
        self.hotkey_hint.pack(side="left")

        # 1. what to watch
        sec = ttk.LabelFrame(root, text=" 1. What to watch ")
        sec.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        watch_var = self._var("watch")
        radios = ttk.Frame(sec)
        radios.grid(row=0, column=0, sticky="w", padx=8, pady=(4, 0))
        ttk.Radiobutton(radios, text="Stun bar - a marker moving along a bar (like Gowther's stun)",
                        value="Bar", variable=watch_var).pack(anchor="w")
        ttk.Radiobutton(radios, text="Cue - a picture that shows up",
                        value="Cue", variable=watch_var).pack(anchor="w")

        w, h = self.THUMB
        self.cue_box = ttk.Frame(sec)
        ttk.Label(self.cue_box, text="Saved cue").grid(row=0, column=0, padx=8)
        ttk.Label(self.cue_box, text="Live screen").grid(row=0, column=1, padx=8)
        self.ref_canvas = tk.Canvas(self.cue_box, width=w, height=h, bg="#222", highlightthickness=0)
        self.live_canvas = tk.Canvas(self.cue_box, width=w, height=h, bg="#222", highlightthickness=0)
        self.ref_canvas.grid(row=1, column=0, **pad)
        self.live_canvas.grid(row=1, column=1, **pad)

        self.bar_box = ttk.Frame(sec)
        ttk.Label(self.bar_box, text="Marker").grid(row=0, column=0, padx=8)
        ttk.Label(self.bar_box, text="Bar   (red = ult spot, green = marker now)").grid(row=0, column=1, padx=8)
        self.marker_canvas = tk.Canvas(self.bar_box, width=80, height=80, bg="#222", highlightthickness=0)
        self.track_canvas = tk.Canvas(self.bar_box, width=2 * w + 16 - 96, height=80, bg="#222",
                                      highlightthickness=0)
        self.marker_canvas.grid(row=1, column=0, **pad)
        self.track_canvas.grid(row=1, column=1, **pad)
        spot = ttk.Frame(self.bar_box)
        spot.grid(row=2, column=0, columnspan=2, sticky="w", padx=8)
        ttk.Label(spot, text="Ult spot (x on screen, arrows nudge 1 px)").pack(side="left")
        self._spin(spot, "bar_target_x", -10000, 10000, 1, 8).pack(side="left", padx=8)

        self.match_bar = ttk.Progressbar(sec, maximum=100, length=2 * w + 16)
        self.match_bar.grid(row=2, column=0, padx=8, pady=(4, 0))
        self.match_label = ttk.Label(sec, text="")
        self.match_label.grid(row=3, column=0, **pad)
        btns = ttk.Frame(sec)
        btns.grid(row=4, column=0, **pad)
        self.capture_btn = ttk.Button(btns, command=self.capture_from_screen)
        self.capture_btn.pack(side="left", padx=4)
        ttk.Button(btns, text="From screenshot file...",
                   command=self.capture_from_file).pack(side="left", padx=4)
        self.area_label = ttk.Label(sec, text="", foreground="#666", wraplength=2 * w + 16)
        self.area_label.grid(row=5, column=0, padx=8, pady=(0, 6))

        # 2. action
        act = ttk.LabelFrame(root, text=" 2. What happens at the right moment ")
        act.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        mode_var = self._var("mode")
        ttk.Radiobutton(act, text="Assist - beeps a countdown, YOU press ult (recommended)",
                        value="Assist", variable=mode_var).grid(row=0, column=0, sticky="w", **pad)
        ttk.Radiobutton(act, text="Auto - presses the ult key for you",
                        value="Auto", variable=mode_var).grid(row=1, column=0, sticky="w", **pad)
        self.assist_box = ttk.Frame(act)
        ttk.Label(self.assist_box, text="Beeps").pack(side="left")
        self._spin(self.assist_box, "beeps", 1, 5, 1, 3).pack(side="left", padx=(4, 12))
        ttk.Label(self.assist_box, text="Gap ms").pack(side="left")
        self._spin(self.assist_box, "beep_gap_ms", MIN_BEEP_GAP_MS, 2000, 50).pack(side="left", padx=(4, 12))
        ttk.Checkbutton(self.assist_box, text="Flash on screen",
                        variable=self._var("flash")).pack(side="left")
        self.auto_box = ttk.Frame(act)
        ttk.Label(self.auto_box, text="Hold ms").pack(side="left")
        self._spin(self.auto_box, "hold_ms", 10, 1000, 10).pack(side="left", padx=4)
        keyrow = ttk.Frame(act)
        keyrow.grid(row=3, column=0, sticky="w", **pad)
        ttk.Label(keyrow, text="Ult key").pack(side="left")
        self._combo(keyrow, "key", KEY_CHOICES, 12).pack(side="left", padx=(4, 12))
        ttk.Button(keyrow, text="Test it in 3 seconds", command=self.test_action).pack(side="left")
        self._show_mode_box()

        # 3. timing
        tim = ttk.LabelFrame(root, text=" 3. Timing ")
        tim.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.cue_timing = ttk.Frame(tim)
        self._rows(self.cue_timing, [
            ("Ult moment: ms after the cue appears", self._spin(self.cue_timing, "delay_ms", 0, 60000, 10)),
            ("Counts as a match at (0.30 - 0.99)",
             self._spin(self.cue_timing, "threshold", 0.3, 0.99, 0.01, fmt="%.2f")),
            ("Match by", self._combo(self.cue_timing, "match_mode", MATCH_MODES, 13)),
            ("Must match this many checks in a row", self._spin(self.cue_timing, "confirm_frames", 1, 20, 1)),
        ])
        ttk.Checkbutton(self.cue_timing, text="Only fire again after the cue has gone away",
                        variable=self._var("wait_disappear")).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=8, pady=2)
        self.bar_timing = ttk.Frame(tim)
        self._rows(self.bar_timing, [
            ("Shift the moment (ms, minus = earlier)",
             self._spin(self.bar_timing, "bar_offset_ms", -2000, 2000, 5)),
            ("Marker counts as found at (0.30 - 0.99)",
             self._spin(self.bar_timing, "bar_min_score", 0.3, 0.99, 0.01, fmt="%.2f")),
        ])
        shared = ttk.Frame(tim)
        shared.grid(row=1, column=0, sticky="w", pady=(0, 6))
        self._rows(shared, [("Wait at least (ms) before the next one",
                             self._spin(shared, "cooldown_ms", 0, 600000, 250))])

        # 4. extras
        ext = ttk.LabelFrame(root, text=" Hotkeys, profiles and window ")
        ext.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        r1 = ttk.Frame(ext)
        r1.pack(fill="x", **pad)
        ttk.Label(r1, text="Start/stop").pack(side="left")
        self._combo(r1, "toggle_hotkey", HOTKEY_CHOICES, 10).pack(side="left", padx=(4, 12))
        ttk.Label(r1, text="Set up from screen").pack(side="left")
        self._combo(r1, "snapshot_hotkey", HOTKEY_CHOICES, 10).pack(side="left", padx=4)
        r2 = ttk.Frame(ext)
        r2.pack(fill="x", **pad)
        ttk.Button(r2, text="Import profile...", command=self.import_profile).pack(side="left")
        ttk.Button(r2, text="Export profile...", command=self.export_profile).pack(side="left", padx=4)
        ttk.Checkbutton(r2, text="Keep this window on top",
                        variable=self._var("keep_on_top")).pack(side="left", padx=8)
        if IS_WIN and not is_admin():
            ttk.Button(r2, text="Restart as admin", command=self._restart_admin).pack(side="right")

        self.log_box = tk.Text(root, height=6, width=70, state="disabled", wrap="word",
                               font=("Consolas", 9))
        self.log_box.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        self._update_hint()

    def _show_mode_box(self) -> None:
        auto = self.cfg["mode"] == "Auto"
        (self.assist_box if auto else self.auto_box).grid_remove()
        (self.auto_box if auto else self.assist_box).grid(row=2, column=0, sticky="w", padx=28, pady=4)

    def _show_watch(self) -> None:
        bar = self.cfg["watch"] == "Bar"
        (self.cue_box if bar else self.bar_box).grid_remove()
        (self.bar_box if bar else self.cue_box).grid(row=1, column=0)
        (self.cue_timing if bar else self.bar_timing).grid_remove()
        (self.bar_timing if bar else self.cue_timing).grid(row=0, column=0, sticky="w", pady=(4, 0))
        self._update_hint()
        self._refresh_setup()
        self._preview_idle = False

    def _update_hint(self) -> None:
        tk_, sk = self.cfg["toggle_hotkey"], self.cfg["snapshot_hotkey"]
        if IS_WIN:
            self.hotkey_hint.configure(text=f"{tk_} = start/stop    {sk} = set up (works in game)")
        what = "stun bar" if self.cfg["watch"] == "Bar" else "cue"
        self.capture_btn.configure(text=f"Set up {what} from screen ({sk})")

    def _apply_on_top(self) -> None:
        self.attributes("-topmost", bool(self.cfg["keep_on_top"]))

    def _set_running(self, running: bool) -> None:
        self.status.configure(text="WATCHING" if running else "STOPPED",
                              bg="#16a34a" if running else "#555")
        self.start_btn.configure(text="Stop" if running else "Start")
        self._preview_idle = False

    def _thumb(self, canvas: tk.Canvas, slot: str, img: Image.Image | None, text: str = "") -> None:
        canvas.delete("all")
        w, h = int(canvas["width"]), int(canvas["height"])
        if img is None:
            canvas.create_text(w // 2, h // 2, text=text, fill="#aaa", width=w - 20, justify="center")
            return
        s = min(w / img.width, h / img.height)
        size = (max(1, int(img.width * s)), max(1, int(img.height * s)))
        resample = Image.NEAREST if s > 1 else Image.LANCZOS
        self._photos[slot] = ImageTk.PhotoImage(img.resize(size, resample))
        canvas.create_image(w // 2, h // 2, image=self._photos[slot])

    def _bar_picture(self, img: Image.Image, target_px: float, marker_px: float | None) -> Image.Image:
        pic = img.copy()
        d = ImageDraw.Draw(pic)
        lw = max(2, round(pic.width / 300))
        if marker_px is not None:
            d.line([(marker_px, 0), (marker_px, pic.height)], fill=(40, 220, 90), width=lw)
        d.line([(target_px, 0), (target_px, pic.height)], fill=(255, 40, 60), width=lw)
        return pic

    def _refresh_setup(self) -> None:
        c = self.cfg
        sw, sh = c["screen"] or ("?", "?")
        note = f"  -  {c['profile_note']}" if c["profile_note"] else ""
        if c["watch"] == "Bar":
            if c["bar_marker"] and c["bar_track"] and c["bar_track_img"] and c["bar_target_x"] is not None:
                x, y, w, h = c["bar_track"]
                spot = c["bar_target_x"] - x
                self._thumb(self.marker_canvas, "marker", b64_to_img(c["bar_marker"]))
                self._thumb(self.track_canvas, "track",
                            self._bar_picture(b64_to_img(c["bar_track_img"]), spot, None))
                self.area_label.configure(text=(
                    f"Bar: x {x}, y {y}, {w}x{h} px. Ult spot at x {c['bar_target_x']} "
                    f"({spot / max(1, w) * 100:.1f}% along the bar) on a {sw}x{sh} screen{note}"))
            else:
                self._thumb(self.marker_canvas, "marker", None, "-")
                self._thumb(self.track_canvas, "track", None,
                            "Not set up yet. In a fight, while the stun bar shows, press the "
                            "set-up key and follow the 3 steps.")
                self.area_label.configure(text="")
        else:
            if c["reference"] and c["region"]:
                self._thumb(self.ref_canvas, "ref", b64_to_img(c["reference"]))
                x, y, w, h = c["region"]
                self.area_label.configure(text=f"Cue: x {x}, y {y}, {w}x{h} px on a {sw}x{sh} screen{note}")
            else:
                self._thumb(self.ref_canvas, "ref", None,
                            "No cue yet.\nPress the set-up key in game when the cue is showing.")
                self.area_label.configure(text="")

    # ---- setup from the screen or a screenshot
    def _picker_open(self) -> bool:
        return self._picker is not None and self._picker.winfo_exists()

    def _steps(self):
        if self.cfg["watch"] == "Bar":
            return [("box", "Drag a tight box around the moving marker (the swirl icon at the end of the stun bar)."),
                    ("box", "Drag a box along the WHOLE bar - the full path the marker travels."),
                    ("point", "Click the spot where the marker's centre should be when you ult.")]
        return [("box", "Drag a tight box around the cue (the thing that tells you to ult).")]

    def _setup_from_picks(self, img: Image.Image, results, to_rel) -> dict:
        if self.cfg["watch"] == "Cue":
            (x, y, w, h), crop = results[0]
            rx, ry = to_rel(x, y)
            return {"region": [rx, ry, w, h], "reference": img_to_b64(crop)}
        (mx, my, mw, mh), marker = results[0]
        (tx, ty, tw, th), _ = results[1]
        spot_x, _ = results[2]
        # the bar area must fully contain the marker so it can always be searched for
        x0, x1 = max(0, min(tx, mx)), min(img.width, max(tx + tw, mx + mw))
        y0, y1 = max(0, min(ty, my) - 2), min(img.height, max(ty + th, my + mh) + 2)
        if not x0 <= spot_x <= x1:
            self.log("Note: the ult spot you clicked is outside the bar box.")
        rx, ry = to_rel(x0, y0)
        return {"bar_marker": img_to_b64(marker), "bar_track": [rx, ry, x1 - x0, y1 - y0],
                "bar_track_img": img_to_b64(img.crop((x0, y0, x1, y1))),
                "bar_target_x": to_rel(spot_x, 0)[0]}

    def _open_picker(self, img, placement, scale, to_rel, file_size=None) -> None:
        def done(results):
            px, py, pw, ph = primary_monitor()
            p = self._setup_from_picks(img, results, to_rel)
            if file_size and file_size != (pw, ph):
                if same_shape(file_size, (pw, ph)):
                    p = fit_to_screen(p, file_size, (pw, ph))
                    self.log(f"Screenshot is {file_size[0]}x{file_size[1]}; scaled it to your {pw}x{ph} screen.")
                else:
                    messagebox.showwarning(APP_NAME, (
                        f"The screenshot is {file_size[0]}x{file_size[1]} but your screen is {pw}x{ph} "
                        "(a different shape), so it may not line up. Setting up in game "
                        "with the set-up key is more reliable."))
            p.update(screen=[pw, ph], profile_note="")
            self.cfg.update(p)
            for k in ("bar_target_x",):
                self.vars[k].set(_as_text(self.cfg[k]))
            save_config(self.cfg)
            self._refresh_setup()
            self.log("Stun bar saved." if self.cfg["watch"] == "Bar" else "Cue saved.")

        self._picker = RegionPicker(self, img, placement, scale, self._steps(), done)

    def capture_from_screen(self) -> None:
        if self._picker_open():
            return
        self.stop()
        img, origin = grab_all_screens()  # taken right now, before anything moves
        px, py, _, _ = primary_monitor()
        self._open_picker(img, (origin[0], origin[1], img.width, img.height), 1.0,
                          lambda x, y: (origin[0] + x - px, origin[1] + y - py))

    def capture_from_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Pick a full-screen screenshot of the game",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp"), ("All files", "*.*")])
        if not path or self._picker_open():
            return
        self.stop()
        img = Image.open(path).convert("RGB")
        px, py, pw, ph = primary_monitor()
        s = min(1.0, 0.92 * pw / img.width, 0.88 * ph / img.height)
        dw, dh = int(img.width * s), int(img.height * s)
        placement = (px + (pw - dw) // 2, py + (ph - dh) // 2, dw, dh)
        self._open_picker(img, placement, s, lambda x, y: (x, y), file_size=img.size)

    # ---- profiles
    def export_profile(self) -> None:
        if not (self.cfg["reference"] or self.cfg["bar_marker"]):
            messagebox.showinfo(APP_NAME, "Set it up first, then export.")
            return
        path = filedialog.asksaveasfilename(
            title="Save profile to share", defaultextension=".ultprofile",
            filetypes=[("Ult Trigger profile", "*.ultprofile")])
        if path:
            data = {"app": "UltTrigger", "format": 2, **{k: self.cfg[k] for k in PROFILE_KEYS}}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            self.log(f"Profile saved: {path}")

    def import_profile(self) -> None:
        path = filedialog.askopenfilename(
            title="Open a profile", filetypes=[("Ult Trigger profile", "*.ultprofile"), ("All files", "*.*")])
        if not path:
            return
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        usable = (data.get("reference") and data.get("region")) or (
            data.get("bar_marker") and data.get("bar_track"))
        if data.get("app") != "UltTrigger" or not usable:
            messagebox.showerror(APP_NAME, "That file isn't an Ult Trigger profile.")
            return
        self.stop()
        prof = {k: data[k] for k in PROFILE_KEYS if k in data}
        px, py, pw, ph = primary_monitor()
        src = tuple(prof.get("screen") or (pw, ph))
        if src != (pw, ph):
            if same_shape(src, (pw, ph)):
                prof = fit_to_screen(prof, src, (pw, ph))
                self.log(f"Profile was made on {src[0]}x{src[1]}; scaled it to your {pw}x{ph} screen.")
            elif not messagebox.askyesno(APP_NAME, (
                    f"This profile was made on a {src[0]}x{src[1]} screen and yours is {pw}x{ph} "
                    "(a different shape), so it may not line up. Import anyway?")):
                return
        prof["screen"] = [pw, ph]
        self.cfg = clean_config(prof, self.cfg)
        for k, v in self.vars.items():
            v.set(self.cfg[k] if isinstance(self.cfg[k], bool) else _as_text(self.cfg[k]))
        save_config(self.cfg)
        self._show_watch()
        self.log(f"Profile loaded: {os.path.basename(path)}")

    # ---- run / stop
    def start(self) -> None:
        if self.watcher:
            return
        c = self.cfg
        px, py, pw, ph = primary_monitor()
        if c["screen"] and tuple(c["screen"]) != (pw, ph):
            self.log(f"Warning: this was set up on a {c['screen'][0]}x{c['screen'][1]} screen, "
                     f"but yours is {pw}x{ph} now. Set it up again if it never finds anything.")
        if c["watch"] == "Bar":
            if not (c["bar_marker"] and c["bar_track"] and c["bar_target_x"] is not None):
                messagebox.showinfo(APP_NAME, (
                    f"First set up the stun bar: in a fight, while the stun bar is showing, press "
                    f"{c['snapshot_hotkey']} and follow the 3 steps."))
                return
            x, y, w, h = c["bar_track"]
            self.watcher = BarWatcher(c, (px + x, py + y, w, h), x, b64_to_img(c["bar_marker"]), self.events)
        else:
            if not (c["reference"] and c["region"]):
                messagebox.showinfo(APP_NAME, (
                    f"First teach it the cue: in the game, when the cue is showing, press "
                    f"{c['snapshot_hotkey']} and drag a box around it."))
                return
            x, y, w, h = c["region"]
            ref = b64_to_img(c["reference"])
            if ref.size != (w, h):
                ref = ref.resize((w, h), Image.LANCZOS)
            self.watcher = CueWatcher(c, (px + x, py + y, w, h), ref, self.events)
        self.watcher.start()
        self._set_running(True)
        self.log(f"Watching the {'stun bar' if c['watch'] == 'Bar' else 'cue'} ({c['mode']} mode). "
                 f"{c['toggle_hotkey']} or the Stop button to stop.")

    def stop(self) -> None:
        w, self.watcher = self.watcher, None
        if w:
            w.stop_event.set()
            self._set_running(False)
            self.log(f"Stopped. It fired {w.triggers} time(s).")
            self._refresh_setup()

    def toggle(self) -> None:
        self.stop() if self.watcher else self.start()

    def test_action(self) -> None:
        c = dict(self.cfg)
        what = f"press {c['key']}" if c["mode"] == "Auto" else "play the countdown"
        self.log(f"Switch to the game: I'll {what} in 3 seconds.")
        target = time.perf_counter() + 3

        def run():
            try:
                res = run_action(c, lambda: target, threading.Event(), self.events)
                tip = (" Did the ult go off? If not, try 'Restart as admin'."
                       if c["mode"] == "Auto" and IS_WIN else "")
                self.events.put(("log", f"Test done: {res[0] if res else 'stopped'}.{tip}"))
            except Exception as e:
                self.events.put(("log", f"Test failed: {e}"))

        threading.Thread(target=run, daemon=True).start()

    # ---- flash
    def _make_flash(self) -> None:
        """Made once at startup: creating a window mid-fight could take focus from the game."""
        fw = tk.Toplevel(self)
        fw.overrideredirect(True)
        fw.attributes("-topmost", True)
        tk.Label(fw, text="ULT NOW", bg="#e11d48", fg="white",
                 font=("Segoe UI", 28, "bold"), padx=30, pady=10).pack()
        fw.update_idletasks()
        if IS_WIN:
            fw.attributes("-alpha", 0.0)  # stays open but invisible until it flashes
            try:  # never take focus, hide from the taskbar, let clicks pass through
                u = ctypes.windll.user32
                hwnd = u.GetParent(fw.winfo_id())
                style = u.GetWindowLongW(hwnd, -20)
                u.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x80 | 0x20 | 0x80000)
            except Exception:
                pass
        else:
            fw.withdraw()
        self._flash_win = fw

    def _flash(self) -> None:
        fw = self._flash_win
        px, py, pw, ph = primary_monitor()
        fw_w, fw_h = fw.winfo_reqwidth(), fw.winfo_reqheight()
        area = self.cfg["bar_track"] if self.cfg["watch"] == "Bar" else self.cfg["region"]
        x, y, w, h = area or (pw // 2, ph // 4, 0, 0)
        fx = px + x + w // 2 - fw_w // 2
        fy = py + y + h + 20 if y + h + 20 + fw_h < ph else py + y - 20 - fw_h
        fw.geometry(f"+{max(px, fx)}+{max(py, fy)}")
        if IS_WIN:
            fw.attributes("-alpha", 0.9)
            self.after(350, lambda: fw.attributes("-alpha", 0.0))
        else:
            fw.deiconify()
            self.after(350, fw.withdraw)

    # ---- timers
    def _tick_hotkeys(self) -> None:
        if IS_WIN:
            for name, action in ((self.cfg["toggle_hotkey"], self.toggle),
                                 (self.cfg["snapshot_hotkey"], self.capture_from_screen)):
                down = key_is_down(name)
                if down and not self._hk_prev.get(name):
                    action()
                self._hk_prev[name] = down
        self.after(20, self._tick_hotkeys)

    def _tick_events(self) -> None:
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "log":
                    self.log(data)
                elif kind == "flash":
                    self._flash()
                elif kind == "stopped" and data is self.watcher:
                    self.watcher = None
                    self._set_running(False)
                    self._refresh_setup()
        except queue.Empty:
            pass
        self.after(10, self._tick_events)

    def _tick_preview(self) -> None:
        w = self.watcher
        if isinstance(w, BarWatcher) and w.latest:
            d = w.latest
            rgb = Image.fromarray(np.ascontiguousarray(d["frame"][:, :, 2::-1]))
            self._thumb(self.track_canvas, "track",
                        self._bar_picture(rgb, d["target"], d["x"] if d["seen"] else None))
            self.match_bar["value"] = d["score"] * 100
            parts = [f"Marker: {'found' if d['seen'] else 'not found'} ({d['score']:.2f})"]
            if d["v"] is not None:
                parts.append(f"speed {abs(d['v']):.0f} px/s")
            if d["eta"] is not None and d["eta"] > 0:
                parts.append(f"reaches the spot in {d['eta']:.2f} s")
            parts.append(f"checks/sec {w.fps:.0f}")
            self.match_label.configure(text="    ".join(parts))
        elif isinstance(w, CueWatcher) and w.latest:
            score, frame = w.latest
            self.match_bar["value"] = score * 100
            self.match_label.configure(
                text=f"Match: {score:.2f}   (fires at {self.cfg['threshold']:.2f})    "
                     f"checks/sec: {w.fps:.0f}")
            self._thumb(self.live_canvas, "live", Image.fromarray(np.ascontiguousarray(frame[:, :, ::-1])))
        elif not w and not self._preview_idle:
            self._preview_idle = True
            self.match_bar["value"] = 0
            self.match_label.configure(text="Press Start to see the live view.")
            self._thumb(self.live_canvas, "live", None, "Live view shows here while running.")
        self.after(100, self._tick_preview)

    # ---- misc
    def _restart_admin(self) -> None:
        if relaunch_as_admin():
            self._on_close()

    def _on_close(self) -> None:
        if self.watcher:
            self.watcher.stop_event.set()
        try:
            save_config(self.cfg)
        finally:
            self.destroy()


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
