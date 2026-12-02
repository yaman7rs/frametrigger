"""Frozen-screenshot overlay: drag boxes / click spots on it (same behaviour as 0.2).

Kept as a plain Tk window on purpose: it must use real screen pixels so that what
you select lines up exactly with what the engine captures.
"""

from __future__ import annotations

import tkinter as tk

from PIL import Image, ImageTk


class RegionPicker(tk.Toplevel):
    """steps: list of ("box" | "point", instruction). on_done(results) gets, per step,
    ((x, y, w, h), crop) for boxes or (x, y) for points, in image pixels."""

    def __init__(self, master, image: Image.Image, placement, scale: float, steps, on_done, on_cancel=None):
        super().__init__(master)
        self.image, self.scale, self.steps = image, scale, steps
        self.on_done, self.on_cancel = on_done, on_cancel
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
        self.rect = self.c.create_rectangle(0, 0, 0, 0, outline="#4D8DFF", width=2)
        self.msg_bg = self.c.create_rectangle(0, 0, 0, 0, fill="#17191D", outline="#343943")
        self.msg = self.c.create_text(w // 2, 44, fill="#F2F3F5", font=("Segoe UI", 15, "bold"))
        self.start = None
        self.c.bind("<ButtonPress-1>", self._down)
        self.c.bind("<B1-Motion>", self._move)
        self.c.bind("<ButtonRelease-1>", self._up)
        self.bind("<Escape>", lambda e: self._cancel())
        self._show_step()
        self.focus_force()
        self.after(30, self._grab)

    def _grab(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _cancel(self):
        self.destroy()
        if self.on_cancel:
            self.on_cancel()

    def _say(self, text: str) -> None:
        self.c.itemconfigure(self.msg, text=text)
        x0, y0, x1, y1 = self.c.bbox(self.msg)
        self.c.coords(self.msg_bg, x0 - 14, y0 - 9, x1 + 14, y1 + 9)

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
            self.c.create_line(e.x, 0, e.x, self.h, fill="#43B581", width=2)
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
            self.c.create_rectangle(cx0, cy0, cx1, cy1, outline="#E5AE55", width=2)
            self.c.coords(self.rect, 0, 0, 0, 0)
        self.start = None
        if len(self.results) == len(self.steps):
            results = self.results
            self.destroy()
            self.on_done(results)
        else:
            self._show_step()
