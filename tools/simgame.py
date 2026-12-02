"""Simulated boss fight to test FrameTrigger end to end without the real game.

Runs the REAL app (wizard, engine, countdown, attempt log) against a fake game
window that follows the stun-ring rules measured from a real 7DS Origin clip,
plus the hypothesised extension rule:

  * the stun circle shows at the real HUD position, the gold ring empties at a
    steady speed (default 60 deg/s here so a run is quick; the real game is 24)
  * pressing R: the game waits a random 2-6 frames (60 fps), then Gowther's ult
    cutscene hides the HUD for 1.90 s, then the effect lands
  * if the effect lands in the last WINDOW_FRAMES frames before the ring is
    empty, the stun is extended (the circle stays 3 s); otherwise it runs out
  * the simulated player presses R on the last beep with a small human error

Usage (needs a display; e.g. Xvfb at 1920x1080):
    python tools/simgame.py --attempts 18 --shots /path/to/screenshots
"""

from __future__ import annotations

import argparse
import os
import random
import statistics
import sys
import tempfile
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image, ImageTk  # noqa: E402

from frametrigger.core.timing import clock  # noqa: E402
from tests.ringsim import draw_circle  # noqa: E402

REGION = (1232, 95, 100, 100)
FPS = 60
CUTSCENE_S = 1.90
WINDOW_FRAMES = 2.5
EXTEND_S = 3.0


class FakeSound:
    def __init__(self, on_go):
        self.on_go = on_go

    def play(self, kind):
        if kind == "go":
            self.on_go(clock())


class Player:
    """Presses R on the last beep, like a practised human (small timing error)."""

    def __init__(self, game, err_mean_ms=15, err_sd_ms=10, rng=None):
        self.game, self.rng = game, rng or random.Random(7)
        self.mean, self.sd = err_mean_ms / 1000, err_sd_ms / 1000
        self.press_t = None

    def on_go(self, t):
        self.press_t = t + self.rng.gauss(self.mean, self.sd)
        self.game.press(self.press_t)

    def key_reader(self, name):
        return name == "R" and self.press_t is not None and self.press_t <= clock() <= self.press_t + 0.05


class Game:
    def __init__(self, root, speed, rng):
        self.root, self.speed, self.rng = root, speed, rng
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.geometry("1920x1080+0+0")
        self.win.lower()
        self.c = tk.Canvas(self.win, width=1920, height=1080, highlightthickness=0, bg="#2a1a30")
        self.c.pack()
        self.img_item = self.c.create_image(REGION[0], REGION[1], anchor="nw")
        self.c.create_text(960, 540, text="(simulated boss fight)", fill="#6b5a70", font=("Segoe UI", 30))
        self._photo = None
        self.results = []
        self.next_stun = clock() + 1.5
        self.stun = None
        self.cutscene = None
        self.pending_effect = None

    def press(self, t_press):
        delay = self.rng.randint(2, 6) / FPS          # the game's own random input delay
        start = t_press + delay
        self.cutscene = (start, start + CUTSCENE_S)
        self.pending_effect = (start + CUTSCENE_S, t_press)

    def tick(self):
        now = clock()
        s = self.stun
        if s is None and now >= self.next_stun:
            s = self.stun = {"t0": now, "end": now + 360 / self.speed, "extended": False, "gone_at": None}
        if s and self.pending_effect and now >= self.pending_effect[0]:
            effect_t, press_t = self.pending_effect
            left_frames = (s["end"] - effect_t) * FPS
            hit = 0 <= left_frames <= WINDOW_FRAMES and not s["extended"]
            if hit:
                s["extended"] = True
                s["gone_at"] = max(s["end"], effect_t) + EXTEND_S
            self.results.append({"hit": hit, "left_frames": left_frames,
                                 "press_before_end_ms": (s["end"] - press_t) * 1000})
            self.pending_effect = None
        if s and s["gone_at"] is None and now >= s["end"]:
            s["gone_at"] = s["end"] + 0.2
        if s and s["gone_at"] is not None and now >= s["gone_at"]:
            self.stun = s = None
            self.next_stun = now + 2.0
        # draw what the HUD shows at this game frame
        game_t = np.floor(now * FPS) / FPS
        hidden = self.cutscene and self.cutscene[0] <= now < self.cutscene[1]
        if hidden:
            img = np.zeros((100, 100, 3), np.uint8)
            img[:] = (200, 120, 230)                    # the cutscene covers the HUD
        elif s:
            edge = 360.0 if s["extended"] else min(360.0, (game_t - s["t0"]) * self.speed)
            img = draw_circle(edge, seed=int(game_t * FPS))
        else:
            img = np.zeros((100, 100, 3), np.uint8)
            img[:] = (48, 26, 42)
        self._photo = ImageTk.PhotoImage(Image.fromarray(img[:, :, ::-1]))
        self.c.itemconfigure(self.img_item, image=self._photo)
        self.root.after(1000 // FPS, self.tick)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--attempts", type=int, default=18)
    ap.add_argument("--speed", type=float, default=60.0, help="ring speed, deg/s (real game: 24)")
    ap.add_argument("--shots", default="")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--auto", action="store_true", help="FrameTrigger presses the key itself (Auto mode)")
    args = ap.parse_args()
    os.environ.setdefault("FRAMETRIGGER_HOME", tempfile.mkdtemp(prefix="ft_sim_"))

    from frametrigger.profiles.store import SetupStore
    from frametrigger.services import attempts as attempt_log
    from frametrigger.ui.app import MainWindow

    rng = random.Random(args.seed)
    holder = {}
    player = Player(None, rng=rng)
    if args.auto:
        from frametrigger.services import settings as app_settings
        prefs = app_settings.load()
        prefs["action"] = "auto"
        app_settings.save(prefs)
        app = MainWindow(SetupStore(), key_reader=lambda name: False, sound=FakeSound(lambda t: None),
                         press_fn=lambda key, hold: game.press(clock()))   # the game receives the key press
    else:
        app = MainWindow(SetupStore(), key_reader=player.key_reader, sound=FakeSound(lambda t: player.on_go(t)))
    app.geometry("1180x760+0+300")
    game = Game(app, args.speed, rng)
    player.game = game
    holder["log"] = []
    shots = Path(args.shots) if args.shots else None

    def shot(name):
        if not shots:
            return
        import mss
        shots.mkdir(parents=True, exist_ok=True)
        with (getattr(mss, "MSS", None) or mss.mss)() as s:
            g = s.grab({"left": 0, "top": 300, "width": 1180, "height": 760})
            Image.frombytes("RGB", g.size, g.bgra, "raw", "BGRX").save(shots / f"{name}.png")

    def step_wizard():
        shot("1_help_first_start")
        app.show("dashboard")
        app.update()
        shot("2_dashboard_empty")
        app.open_wizard()
        w = app.wizard
        w.name_var.set("Gowther stun ring (sim)")
        w.next()                       # basics -> mode
        w.next()                       # mode (ring) -> pick
        app.after(400, pick)

    def pick():
        # wait until the circle is on screen and mostly gold, like a player pressing F9 in a fight
        if not game.stun or clock() - game.stun["t0"] > 1.0 or clock() - game.stun["t0"] < 0.3:
            app.after(50, pick)
            return
        from frametrigger.core import screen
        img, origin = screen.grab_all_screens()
        w = app.wizard
        w.capture_screen(img, origin)
        app.update()
        c = w.picker.c
        x, y, ww, hh = REGION
        c.event_generate("<ButtonPress-1>", x=x - 6, y=y - 6)
        c.event_generate("<B1-Motion>", x=x + 50, y=y + 50)
        c.event_generate("<ButtonRelease-1>", x=x + ww + 6, y=y + hh + 6)
        app.update()
        shot("3_wizard_ring_found")
        holder["wizard_msg"] = w.msg.cget("text")
        w.next()                       # pick -> timing (default 2060 ms)
        w.next()                       # timing -> check
        w.check_now()
        holder["check_msg"] = w.msg.cget("text")
        w.next()                       # save
        app.after(300, start)

    def start():
        app.show("assistant")
        app.start_engine()
        holder["started"] = clock()
        app.after(200, watch)

    def watch():
        # after each result, tell the app what really happened, then adjust like a player would
        while app.last_attempt and app.last_attempt.get("id") not in [r.get("id") for r in holder["log"]]:
            rec = app.last_attempt
            truth = game.results[len(holder["log"])] if len(game.results) > len(holder["log"]) else None
            if truth is None:
                break
            holder["log"].append({**rec, "truth": truth})
            app.mark_last(truth["hit"])
            n = len(holder["log"])
            if n == 3:
                shot("4_assistant_after_attempts")
            sug = attempt_log.suggest_lead(rec["setup_id"])
            if not truth["hit"] and not sug["suggested_lead_ms"]:
                # scanning: the ult landed too early (ring still had time) -> press a bit later
                app.adjust_timing(-10 if truth["left_frames"] > WINDOW_FRAMES else +10)
            elif sug["suggested_lead_ms"] and not holder.get("applied"):
                app.apply_suggestion()
                holder["applied"] = n
        if len(holder["log"]) >= args.attempts:
            finish()
            return
        app.after(100, watch)

    def finish():
        shot("5_assistant_final")
        app.show("setups")
        app.update()
        shot("6_my_setups")
        app.show("settings")
        app.update()
        shot("7_settings")
        app.stop_engine()
        log = holder["log"]
        a = holder.get("applied") or len(log)
        after = log[a:]
        guess_ok = sum(1 for r in log if r.get("extended_guess") == r["truth"]["hit"])
        print(f"wizard: {holder.get('wizard_msg')!r}")
        print(f"check:  {holder.get('check_msg')!r}")
        print(f"attempts: {len(log)}; scanning phase {a}, after using the suggestion {len(after)}")
        for i, r in enumerate(log, 1):
            t = r["truth"]
            print(f"  #{i:2d} lead {r['lead_ms']:4d} ms | pressed {r.get('press_before_end_ms')} ms before predicted end"
                  f" | ult landed with {t['left_frames']:+5.1f} frames left -> {'EXTENDED' if t['hit'] else 'miss'}"
                  f" | app's guess {r.get('extended_guess')} | beep error {r.get('beep_error_ms')} ms")
        if after:
            hits = sum(r["truth"]["hit"] for r in after)
            print(f"hit rate after calibration: {hits}/{len(after)} = {hits / len(after):.0%}")
        print(f"app judged extended/not correctly: {guess_ok}/{len(log)}")
        errs = [r["beep_error_ms"] for r in log if r.get("beep_error_ms") is not None]
        if errs:
            print(f"last-beep timing error: mean {statistics.mean(errs):+.1f} ms, max {max(map(abs, errs)):.1f} ms")
        app.after(300, app.destroy)

    app.after(800, step_wizard)
    app.after(1000 // FPS, game.tick)
    app.mainloop()


if __name__ == "__main__":
    main()
