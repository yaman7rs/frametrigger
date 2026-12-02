"""The "ULT NOW" flash. Made once at startup and only made visible/invisible:
creating a window mid-fight could take keyboard focus away from the game."""

from __future__ import annotations

import sys
import tkinter as tk

IS_WIN = sys.platform == "win32"


class Flash:
    def __init__(self, root: tk.Misc):
        self.root = root
        fw = tk.Toplevel(root)
        fw.overrideredirect(True)
        fw.attributes("-topmost", True)
        tk.Label(fw, text="ULT NOW", bg="#E05C64", fg="white", font=("Segoe UI", 28, "bold"),
                 padx=30, pady=10).pack()
        fw.update_idletasks()
        if IS_WIN:
            fw.attributes("-alpha", 0.0)  # stays open but invisible until it flashes
            try:  # never take focus, hide from the taskbar, let clicks pass through
                import ctypes
                u = ctypes.windll.user32
                hwnd = u.GetParent(fw.winfo_id())
                style = u.GetWindowLongW(hwnd, -20)
                u.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x80 | 0x20 | 0x80000)
            except Exception:
                pass
        else:
            fw.withdraw()
        self.win = fw

    def show(self, area_abs: tuple[int, int, int, int], screen_h: int) -> None:
        """Flash just below (or above) the watched area so the eyes don't have to move."""
        fw = self.win
        x, y, w, h = area_abs
        fw_w, fw_h = fw.winfo_reqwidth(), fw.winfo_reqheight()
        fx = x + w // 2 - fw_w // 2
        fy = y + h + 20 if y + h + 20 + fw_h < screen_h else y - 20 - fw_h
        fw.geometry(f"+{max(0, fx)}+{max(0, fy)}")
        if IS_WIN:
            fw.attributes("-alpha", 0.9)
            self.root.after(350, lambda: fw.attributes("-alpha", 0.0))
        else:
            fw.deiconify()
            self.root.after(350, fw.withdraw)
