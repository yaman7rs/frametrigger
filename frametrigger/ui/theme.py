"""Colours, fonts and the reusable widgets every screen is built from."""

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path

import customtkinter as ctk

BG = "#17191D"
SIDEBAR = "#1D2025"
CARD = "#242830"
CARD_HOVER = "#2B303A"
BORDER = "#343943"
ACCENT = "#4D8DFF"
ACCENT_HOVER = "#3B78E7"
SUCCESS = "#43B581"
WARNING = "#E5AE55"
ERROR = "#E05C64"
TEXT = "#F2F3F5"
TEXT_2 = "#9DA4B0"

STATE_COLORS = {
    "not_configured": TEXT_2, "ready": TEXT_2, "searching": TEXT_2, "tracking": ACCENT,
    "approaching": WARNING, "ult_now": ERROR, "completed": SUCCESS, "lost": WARNING,
    "error": ERROR, "stopped": TEXT_2,
}
STATE_TEXT = {
    "not_configured": "Not set up", "ready": "Ready", "searching": "Searching…",
    "tracking": "Tracking", "approaching": "Get ready", "ult_now": "ULT NOW",
    "completed": "Done", "lost": "Lost sight", "error": "Error", "stopped": "Stopped",
}


ICON_DIR = Path(__file__).resolve().parent.parent / "resources"


def apply_icon(win) -> None:
    """Our icon on a window. CustomTkinter sets its own icon ~200 ms after a window
    opens, so ours is applied just after that."""
    def go():
        try:
            if sys.platform == "win32":
                win.iconbitmap(str(ICON_DIR / "icon.ico"))
            else:
                img = tk.PhotoImage(file=str(ICON_DIR / "icon.png"))
                win.iconphoto(False, img)
                win._ft_icon = img  # keep a reference so Tk doesn't drop it
        except Exception:
            pass
    win.after(260, go)


def font(size: int = 13, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family="Segoe UI", size=size, weight=weight)


def apply_theme(appearance: str = "dark") -> None:
    ctk.set_appearance_mode(appearance if appearance in ("dark", "light", "system") else "dark")
    ctk.set_default_color_theme("blue")


class Card(ctk.CTkFrame):
    def __init__(self, master, **kw):
        kw.setdefault("fg_color", CARD)
        kw.setdefault("corner_radius", 12)
        kw.setdefault("border_width", 1)
        kw.setdefault("border_color", BORDER)
        super().__init__(master, **kw)


def title(master, text: str, size: int = 22) -> ctk.CTkLabel:
    return ctk.CTkLabel(master, text=text, font=font(size, "bold"), text_color=TEXT, anchor="w")


def label(master, text: str = "", size: int = 13, color: str = TEXT_2, **kw) -> ctk.CTkLabel:
    kw.setdefault("anchor", "w")
    kw.setdefault("justify", "left")
    return ctk.CTkLabel(master, text=text, font=font(size), text_color=color, **kw)


def primary(master, text: str, command, **kw) -> ctk.CTkButton:
    kw.setdefault("height", 38)
    return ctk.CTkButton(master, text=text, command=command, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                         font=font(14, "bold"), corner_radius=8, **kw)


def secondary(master, text: str, command, **kw) -> ctk.CTkButton:
    kw.setdefault("height", 34)
    return ctk.CTkButton(master, text=text, command=command, fg_color="transparent", border_width=1,
                         border_color=BORDER, hover_color=CARD_HOVER, text_color=TEXT, font=font(13),
                         corner_radius=8, **kw)


def danger(master, text: str, command, **kw) -> ctk.CTkButton:
    kw.setdefault("height", 34)
    return ctk.CTkButton(master, text=text, command=command, fg_color="transparent", border_width=1,
                         border_color=ERROR, hover_color="#3A2226", text_color=ERROR, font=font(13),
                         corner_radius=8, **kw)


class StatusPill(ctk.CTkLabel):
    def __init__(self, master, **kw):
        super().__init__(master, text="", corner_radius=12, height=26, font=font(12, "bold"),
                         fg_color=CARD_HOVER, text_color=TEXT, padx=12, **kw)

    def set(self, state: str, text: str | None = None) -> None:
        self.configure(text=text or STATE_TEXT.get(state, state), fg_color=STATE_COLORS.get(state, CARD_HOVER),
                       text_color="#111317" if state in ("approaching", "completed", "ult_now", "tracking") else TEXT)


class Tooltip:
    """Small hover help for anything that needs a short explanation."""

    def __init__(self, widget, text: str):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _e=None):
        if self.tip:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tip = tk.Toplevel(self.widget)
        self.tip.overrideredirect(True)
        self.tip.attributes("-topmost", True)
        tk.Label(self.tip, text=self.text, bg="#0F1114", fg=TEXT, justify="left", wraplength=320,
                 font=("Segoe UI", 10), padx=10, pady=6).pack()
        self.tip.geometry(f"+{x}+{y}")

    def _hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


def row(master, text: str, widget_factory, tip: str | None = None) -> ctk.CTkFrame:
    """A settings row: description on the left, control on the right."""
    f = ctk.CTkFrame(master, fg_color="transparent")
    lab = label(f, text, 13, TEXT)
    lab.pack(side="left", padx=(0, 12))
    w = widget_factory(f)
    w.pack(side="right")
    if tip:
        Tooltip(lab, tip)
    return f
