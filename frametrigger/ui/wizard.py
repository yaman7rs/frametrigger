"""The 5-step "Create setup" wizard."""

from __future__ import annotations

import io
from tkinter import filedialog

import customtkinter as ctk
import cv2
import numpy as np
from PIL import Image, ImageDraw

from frametrigger.core import screen
from frametrigger.core.ring import RingDetectError, RingReader, detect_ring
from frametrigger.core.scaling import fit_bundle_to_screen, same_shape
from frametrigger.profiles.model import BarConfig, CueConfig, Setup, SetupBundle, Timing
from frametrigger.ui import theme as T
from frametrigger.ui.picker import RegionPicker

MODES = [
    ("ring", "Stun ring", "The boss stun circle with the gold ring that empties (Gowther / Akumu). Recommended."),
    ("bar", "Stun bar", "A marker that moves along a straight bar."),
    ("cue", "Cue", "A picture that shows up; the moment is a set time after it appears."),
]
STEPS = ["Basics", "What to watch", "Pick it on screen", "Timing", "Check & save"]


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def ring_preview(crop: Image.Image, cfg, edge: float | None) -> Image.Image:
    """The circle, enlarged, with the detected ring and edge drawn on it."""
    s = 4
    big = crop.convert("RGB").resize((crop.width * s, crop.height * s), Image.NEAREST)
    d = ImageDraw.Draw(big)
    for r in (cfg.radius, cfg.radius + cfg.thickness):
        d.ellipse([(cfg.cx - r) * s, (cfg.cy - r) * s, (cfg.cx + r) * s, (cfg.cy + r) * s], outline=(77, 141, 255), width=2)
    if edge is not None:
        a = np.deg2rad(cfg.start_deg + (edge if cfg.direction == "cw" else -edge))
        r = cfg.radius + cfg.thickness + 4
        d.line([cfg.cx * s, cfg.cy * s, (cfg.cx + r * np.sin(a)) * s, (cfg.cy - r * np.cos(a)) * s], fill=(224, 92, 100), width=3)
    return big


class SetupWizard(ctk.CTkToplevel):
    def __init__(self, app, on_saved):
        super().__init__(app)
        self.app, self.on_saved = app, on_saved
        self.title("Create setup")
        T.apply_icon(self)
        self.geometry("720x620")
        self.minsize(640, 560)
        self.configure(fg_color=T.BG)
        self.transient(app)
        self.step = 0
        self.data = {"name": "Gowther stun ring", "category": "Gowther", "description": "", "mode": "ring"}
        self.bundle: SetupBundle | None = None
        self.picker = None
        self._photo = None
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=24, pady=(20, 6))
        self.step_label = T.label(head, "", 12, T.TEXT_2)
        self.step_label.pack(anchor="w")
        self.step_title = T.title(head, "", 22)
        self.step_title.pack(anchor="w")
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=24, pady=6)
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=24, pady=(6, 20))
        self.back_btn = T.secondary(foot, "Back", self.back, width=110)
        self.back_btn.pack(side="left")
        self.next_btn = T.primary(foot, "Next", self.next, width=150)
        self.next_btn.pack(side="right")
        self.show()
        self.after(100, self.lift)

    # ---- navigation
    def clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def show(self):
        self.clear()
        self.step_label.configure(text=f"Step {self.step + 1} of {len(STEPS)}")
        self.step_title.configure(text=STEPS[self.step])
        self.back_btn.configure(state="normal" if self.step > 0 else "disabled")
        self.next_btn.configure(text="Save setup" if self.step == len(STEPS) - 1 else "Next")
        [self.s_basics, self.s_mode, self.s_screen, self.s_timing, self.s_check][self.step]()

    def back(self):
        if self.step > 0:
            self.step -= 1
            self.show()

    def next(self):
        if not self._collect():
            return
        if self.step == len(STEPS) - 1:
            return self.save()
        self.step += 1
        self.show()

    def _collect(self) -> bool:
        if self.step == 0:
            name = self.name_var.get().strip()
            if not name:
                self.err("Give your setup a name.")
                return False
            self.data.update(name=name[:60], category=self.cat_var.get().strip()[:40] or "Other",
                             description=self.desc.get("1.0", "end").strip()[:500])
        elif self.step == 1:
            if self.data["mode"] != self.mode_var.get():
                self.bundle = None  # a different mode needs a new pick
            self.data["mode"] = self.mode_var.get()
        elif self.step == 2 and self.bundle is None:
            self.err("Pick it on screen first (step 3).")
            return False
        elif self.step == 3:
            try:
                t = self.bundle.setup.timing
                if self.data["mode"] == "ring":
                    t.lead_ms = max(0, min(10000, int(float(self.lead_var.get()))))
                elif self.data["mode"] == "cue":
                    t.cue_delay_ms = max(0, min(60000, int(float(self.delay_var.get()))))
                t.shift_ms = max(-2000, min(2000, int(float(self.shift_var.get()))))
            except ValueError:
                self.err("Please enter whole numbers (milliseconds).")
                return False
        return True

    def err(self, text: str):
        if hasattr(self, "msg") and self.msg.winfo_exists():
            self.msg.configure(text=text, text_color=T.ERROR)

    # ---- step 1
    def s_basics(self):
        T.label(self.body, "Name", 13, T.TEXT).pack(anchor="w")
        self.name_var = ctk.StringVar(value=self.data["name"])
        ctk.CTkEntry(self.body, textvariable=self.name_var, height=36, font=T.font(14)).pack(fill="x", pady=(4, 12))
        T.label(self.body, "Category", 13, T.TEXT).pack(anchor="w")
        self.cat_var = ctk.StringVar(value=self.data["category"])
        ctk.CTkComboBox(self.body, values=["Gowther", "Guild boss", "Other"], variable=self.cat_var,
                        height=34).pack(fill="x", pady=(4, 12))
        T.label(self.body, "Description (optional)", 13, T.TEXT).pack(anchor="w")
        self.desc = ctk.CTkTextbox(self.body, height=110)
        self.desc.pack(fill="x", pady=(4, 8))
        self.desc.insert("1.0", self.data["description"])
        self.msg = T.label(self.body, "")
        self.msg.pack(anchor="w")

    # ---- step 2
    def s_mode(self):
        self.mode_var = ctk.StringVar(value=self.data["mode"])
        for key, name, text in MODES:
            card = T.Card(self.body)
            card.pack(fill="x", pady=6)
            ctk.CTkRadioButton(card, text=name, variable=self.mode_var, value=key,
                               font=T.font(15, "bold")).pack(anchor="w", padx=16, pady=(12, 2))
            T.label(card, text, 12, T.TEXT_2, wraplength=600).pack(anchor="w", padx=46, pady=(0, 12))

    # ---- step 3
    def _steps_for_mode(self):
        m = self.data["mode"]
        if m == "ring":
            return [("box", "Drag a box around the stun circle (the round icon with the gold ring).")]
        if m == "bar":
            return [("box", "Drag a tight box around the moving marker."),
                    ("box", "Drag a box along the WHOLE bar - the full path the marker travels."),
                    ("point", "Click the spot where the marker's centre should be when you ult.")]
        return [("box", "Drag a tight box around the cue (the thing that tells you to ult).")]

    def s_screen(self):
        hk = self.app.prefs.get("setup_hotkey", "F9")
        tips = {
            "ring": f"In a fight, while the boss is stunned (gold ring showing), press {hk}. The screen "
                    "freezes; drag a box around the circle. Best when the ring is still mostly gold.",
            "bar": f"In a fight, while the stun bar is showing, press {hk} and follow the 3 steps.",
            "cue": f"In a fight, when the cue is showing, press {hk} and drag a box around it.",
        }
        T.label(self.body, tips[self.data["mode"]], 13, T.TEXT, wraplength=640).pack(anchor="w", pady=(0, 10))
        btns = ctk.CTkFrame(self.body, fg_color="transparent")
        btns.pack(anchor="w", pady=4)
        T.primary(btns, "Capture screen now", self.capture_screen, width=200).pack(side="left", padx=(0, 8))
        T.secondary(btns, "Use a screenshot file…", self.capture_file, width=200).pack(side="left")
        self.preview = ctk.CTkLabel(self.body, text="", fg_color=T.CARD, corner_radius=10, width=640, height=300)
        self.preview.pack(fill="x", pady=12)
        self.msg = T.label(self.body, "", 13, T.TEXT_2, wraplength=640)
        self.msg.pack(anchor="w")
        if self.bundle:
            self._show_pick_result()

    def capture_screen(self, img: Image.Image | None = None, origin=None):
        """Freeze the screen (or use a given picture, for the hotkey) and start picking."""
        if self.picker is not None and self.picker.winfo_exists():
            return
        if img is None:
            self.withdraw()
            self.app.withdraw()
            self.update()
            self.after(350, self._grab_and_pick)
            return
        self._pick(img, origin, file_size=None)

    def _grab_and_pick(self):
        img, origin = screen.grab_all_screens()
        self.app.deiconify()
        self.deiconify()
        self._pick(img, origin, file_size=None)

    def capture_file(self):
        path = filedialog.askopenfilename(parent=self, title="Pick a full-screen screenshot of the game",
                                          filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp")])
        if path:
            self._pick(Image.open(path).convert("RGB"), None, file_size=None, from_file=True)

    def _pick(self, img: Image.Image, origin, file_size, from_file=False):
        px, py, pw, ph = screen.primary_monitor()
        if from_file:
            s = min(1.0, 0.92 * pw / img.width, 0.88 * ph / img.height)
            dw, dh = int(img.width * s), int(img.height * s)
            placement = (px + (pw - dw) // 2, py + (ph - dh) // 2, dw, dh)
            to_rel = lambda x, y: (x, y)  # noqa: E731 - a screenshot is the main screen
            shot_screen = img.size
        else:
            s = 1.0
            placement = (origin[0], origin[1], img.width, img.height)
            to_rel = lambda x, y: (origin[0] + x - px, origin[1] + y - py)  # noqa: E731
            shot_screen = (pw, ph)
        self.picker = RegionPicker(self, img, placement, s, self._steps_for_mode(),
                                   lambda res: self._picked(img, res, to_rel, shot_screen),
                                   on_cancel=lambda: None)

    def _picked(self, img: Image.Image, results, to_rel, shot_screen):
        mode = self.data["mode"]
        d = self.data
        timing = Timing()
        try:
            if mode == "ring":
                (x, y, w, h), crop = results[0]
                cfg, diag = detect_ring(np.asarray(crop)[:, :, ::-1])
                rx, ry = to_rel(x, y)
                setup = Setup(name=d["name"], mode="ring", screen=list(shot_screen), region=[rx, ry, w, h],
                              category=d["category"], description=d["description"], ring=cfg, timing=timing)
                images = {"ring.png": png_bytes(crop)}
                self.ring_diag = diag
            elif mode == "bar":
                (mx, my, mw, mh), marker = results[0]
                (tx, ty, tw, th), _ = results[1]
                spot_x, _ = results[2]
                x0, x1 = max(0, min(tx, mx)), min(img.width, max(tx + tw, mx + mw))
                y0, y1 = max(0, min(ty, my) - 2), min(img.height, max(ty + th, my + mh) + 2)
                rx, ry = to_rel(x0, y0)
                setup = Setup(name=d["name"], mode="bar", screen=list(shot_screen), region=[rx, ry, x1 - x0, y1 - y0],
                              category=d["category"], description=d["description"],
                              bar=BarConfig(target_x=to_rel(spot_x, 0)[0]), timing=timing)
                images = {"marker.png": png_bytes(marker), "track.png": png_bytes(img.crop((x0, y0, x1, y1)))}
            else:
                (x, y, w, h), crop = results[0]
                rx, ry = to_rel(x, y)
                setup = Setup(name=d["name"], mode="cue", screen=list(shot_screen), region=[rx, ry, w, h],
                              category=d["category"], description=d["description"], cue=CueConfig(), timing=timing)
                images = {"cue.png": png_bytes(crop)}
            preview = img.copy()
            ImageDraw.Draw(preview).rectangle([results[0][0][0], results[0][0][1],
                                               results[0][0][0] + results[0][0][2], results[0][0][1] + results[0][0][3]],
                                              outline=(77, 141, 255), width=6)
            preview.thumbnail((480, 270))
            images["preview.png"] = png_bytes(preview)
            bundle = SetupBundle(setup, images)
            _, _, pw, ph = screen.primary_monitor()
            if tuple(shot_screen) != (pw, ph):
                if not same_shape(shot_screen, (pw, ph)):
                    raise ValueError(f"The screenshot is {shot_screen[0]}x{shot_screen[1]} but your screen is "
                                     f"{pw}x{ph} (a different shape). Capture it in the game instead.")
                bundle, _ = fit_bundle_to_screen(bundle, (pw, ph))
            self.bundle = bundle
            self._show_pick_result()
        except (RingDetectError, ValueError) as e:
            self.bundle = None
            if self.msg.winfo_exists():
                self.msg.configure(text=str(e), text_color=T.ERROR)

    def _show_pick_result(self):
        b = self.bundle
        s = b.setup
        if s.mode == "ring":
            crop = Image.open(io.BytesIO(b.images["ring.png"]))
            diag = getattr(self, "ring_diag", None) or {}
            pic = ring_preview(crop, s.ring, diag.get("edge_deg"))
            text = (f"Found the ring ({diag.get('left_pct', '?')}% gold left). The blue circles should sit on the "
                    "gold ring and the red line where the gold ends. If not, capture again.")
        else:
            pic = Image.open(io.BytesIO(b.images["preview.png"]))
            text = f"Saved the area: {s.region[2]}x{s.region[3]} px at ({s.region[0]}, {s.region[1]})."
        pic.thumbnail((640, 300))
        self._photo = ctk.CTkImage(light_image=pic, dark_image=pic, size=pic.size)
        if self.preview.winfo_exists():
            self.preview.configure(image=self._photo, height=pic.height + 10)
            self.msg.configure(text=text, text_color=T.SUCCESS)

    # ---- step 4
    def s_timing(self):
        t = self.bundle.setup.timing
        m = self.data["mode"]
        if m == "ring":
            T.label(self.body, "Press R this many milliseconds before the ring is empty", 14, T.TEXT).pack(anchor="w")
            T.label(self.body, "Gowther's ult needs about 2 seconds from your key press until it lands "
                    "(1.90 s cutscene + the game's own delay). 2060 ms is the measured starting point; "
                    "your attempts will fine-tune it.", 12, T.TEXT_2, wraplength=640).pack(anchor="w", pady=(2, 6))
            self.lead_var = ctk.StringVar(value=str(t.lead_ms))
            ctk.CTkEntry(self.body, textvariable=self.lead_var, width=140, height=34).pack(anchor="w", pady=(0, 14))
        elif m == "cue":
            T.label(self.body, "The moment is this many milliseconds after the cue appears", 14, T.TEXT).pack(anchor="w")
            self.delay_var = ctk.StringVar(value=str(t.cue_delay_ms))
            ctk.CTkEntry(self.body, textvariable=self.delay_var, width=140, height=34).pack(anchor="w", pady=(4, 14))
        else:
            T.label(self.body, "The moment is when the marker's centre reaches the spot you clicked.", 14,
                    T.TEXT, wraplength=640).pack(anchor="w", pady=(0, 14))
        T.label(self.body, "Fine shift (ms, minus = earlier)", 14, T.TEXT).pack(anchor="w")
        T.label(self.body, "Leave at 0 unless you know you're always a bit early or late.", 12, T.TEXT_2).pack(anchor="w")
        self.shift_var = ctk.StringVar(value=str(t.shift_ms))
        ctk.CTkEntry(self.body, textvariable=self.shift_var, width=140, height=34).pack(anchor="w", pady=(4, 8))
        self.msg = T.label(self.body, "")
        self.msg.pack(anchor="w")

    # ---- step 5
    def s_check(self):
        s = self.bundle.setup
        _, _, pw, ph = screen.primary_monitor()
        T.label(self.body, f"Screen: made for {s.screen[0]}x{s.screen[1]}; yours is {pw}x{ph}.", 13,
                T.SUCCESS if tuple(s.screen) == (pw, ph) else T.WARNING).pack(anchor="w")
        T.label(self.body, "With the game showing what this setup watches, press 'Check now' to make sure "
                "FrameTrigger can see it. You can also save right away and test it in the Timing Assistant.",
                12, T.TEXT_2, wraplength=640).pack(anchor="w", pady=(6, 10))
        T.secondary(self.body, "Check now", self.check_now, width=160).pack(anchor="w")
        self.msg = T.label(self.body, "", 13, T.TEXT, wraplength=640)
        self.msg.pack(anchor="w", pady=10)

    def check_now(self):
        b = self.bundle
        s = b.setup
        src = screen.ScreenSource(s.region)
        try:
            frame = src.grab()
        finally:
            src.close()
        if s.mode == "ring":
            ref = np.asarray(Image.open(io.BytesIO(b.images["ring.png"])).convert("RGB"))[:, :, ::-1]
            present, edge, q = RingReader(s.ring, ref).read(frame)
            ok = present >= s.ring.present_min
            text = (f"Circle found. Ring {round((360 - edge) / 3.6)}% left (read quality {q:.0%})." if ok else
                    "The circle isn't on screen right now (or something covers it). That's fine if the boss "
                    "isn't stunned at the moment.")
        elif s.mode == "bar":
            from frametrigger.core.bar import MarkerFinder
            score, _ = MarkerFinder(Image.open(io.BytesIO(b.images["marker.png"]))).find(frame)
            ok = score >= s.bar.min_score
            text = f"Marker {'found' if ok else 'not found'} (match {score:.2f})."
        else:
            from frametrigger.core.cue import Matcher
            ref = np.asarray(Image.open(io.BytesIO(b.images["cue.png"])).convert("RGB"))[:, :, ::-1]
            score = Matcher(ref).score(frame[..., :3], s.cue.match_mode)
            ok = score >= s.cue.threshold
            text = f"Cue {'found' if ok else 'not on screen'} (match {score:.2f})."
        self.msg.configure(text=text, text_color=T.SUCCESS if ok else T.WARNING)

    def save(self):
        try:
            setup = self.app.store.create(self.bundle)
            self.app.store.set_active_id(setup.id)
        except Exception as e:  # shown to the player
            self.msg.configure(text=f"Couldn't save: {e}", text_color=T.ERROR)
            return
        self.destroy()
        self.on_saved(setup)
