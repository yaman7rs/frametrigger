"""The main screens shown next to the sidebar."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import numpy as np
from PIL import Image, ImageDraw

from frametrigger import APP_NAME, CREDIT, DISCLAIMER, VERSION
from frametrigger.core.keys import HOTKEY_CHOICES, KEY_CHOICES
from frametrigger.core.timing import clock
from frametrigger.services import attempts, paths
from frametrigger.ui import theme as T

MODE_NAMES = {"ring": "Stun ring", "bar": "Stun bar", "cue": "Cue"}
SOURCE_NAMES = {"personal": "Yours", "official": "From FrameTrigger Setups", "imported": "Imported",
                "migrated": "From Ult Trigger 0.2"}


class View(ctk.CTkFrame):
    def __init__(self, app):
        super().__init__(app.content, fg_color="transparent")
        self.app = app

    def on_show(self):
        pass

    def tick(self):
        pass


# ---------------------------------------------------------------- Dashboard
class DashboardView(View):
    def __init__(self, app):
        super().__init__(app)
        T.title(self, "Dashboard", 26).pack(anchor="w", pady=(0, 2))
        T.label(self, "Your timing assistant for The Seven Deadly Sins: Origin.", 13).pack(anchor="w", pady=(0, 14))
        self.setup_card = T.Card(self)
        self.setup_card.pack(fill="x")
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", pady=14)
        T.primary(actions, "▶  Quick Start", app.quick_start, width=170).pack(side="left", padx=(0, 8))
        T.secondary(actions, "Create setup", app.open_wizard, width=140).pack(side="left", padx=(0, 8))
        T.secondary(actions, "Import setup", app.import_setup, width=140).pack(side="left", padx=(0, 8))
        T.secondary(actions, "FrameTrigger Setups", lambda: app.show("official"), width=170).pack(side="left")
        self.status_card = T.Card(self)
        self.status_card.pack(fill="x")
        T.label(self, f"{APP_NAME} {VERSION} · {CREDIT} · {DISCLAIMER}", 11).pack(side="bottom", anchor="w", pady=6)

    def on_show(self):
        for w in self.setup_card.winfo_children():
            w.destroy()
        b = self.app.active_bundle()
        T.label(self.setup_card, "ACTIVE SETUP", 11).pack(anchor="w", padx=18, pady=(14, 0))
        if not b:
            T.title(self.setup_card, "No setup yet", 20).pack(anchor="w", padx=18)
            T.label(self.setup_card, "Create one in under a minute: press 'Create setup', then capture the "
                    "stun circle in a fight.", 13, wraplength=700).pack(anchor="w", padx=18, pady=(2, 16))
        else:
            s = b.setup
            T.title(self.setup_card, s.name, 20).pack(anchor="w", padx=18)
            compat, ok = self.app.compatibility(s)
            line = f"{MODE_NAMES.get(s.mode, s.mode)} · {s.category} · {compat}"
            T.label(self.setup_card, line, 13, T.SUCCESS if ok else T.WARNING).pack(anchor="w", padx=18, pady=(2, 4))
            if s.mode == "ring":
                T.label(self.setup_card, f"Press R {s.timing.lead_ms} ms before the ring is empty"
                        + (f", shift {s.timing.shift_ms:+d} ms" if s.timing.shift_ms else "") + ".",
                        13, T.TEXT).pack(anchor="w", padx=18, pady=(0, 16))
            else:
                T.label(self.setup_card, "Ready." if ok else "Set it up again on this PC.", 13, T.TEXT).pack(
                    anchor="w", padx=18, pady=(0, 16))
        for w in self.status_card.winfo_children():
            w.destroy()
        p = self.app.prefs
        _, _, pw, ph = self.app.screen_size()
        items = [
            ("Screen", f"{pw}x{ph} (main monitor)"),
            ("At the moment", f"Auto: FrameTrigger presses {p['practice_key'] or '?'}" if p["action"] == "auto"
             else "Assist: you press on the last beep"),
            ("Countdown", f"{p['beeps']} beeps, {p['beep_gap_ms']} ms apart · sound {'on' if p['sound'] else 'off'}"
                          f" · flash {'on' if p['flash'] else 'off'}"),
            ("Hotkeys", f"{p['toggle_hotkey']} start/stop · {p['setup_hotkey']} capture setup (work in game)"),
            ("Your timing offset", f"{p['offset_ms']:+d} ms (Settings → Find my timing)"),
            ("Privacy", "Everything stays on this PC. Nothing is uploaded."),
        ]
        T.label(self.status_card, "SYSTEM", 11).pack(anchor="w", padx=18, pady=(14, 4))
        for k, v in items:
            r = ctk.CTkFrame(self.status_card, fg_color="transparent")
            r.pack(fill="x", padx=18, pady=2)
            T.label(r, k, 13, T.TEXT, width=170).pack(side="left")
            T.label(r, v, 13).pack(side="left")
        ctk.CTkFrame(self.status_card, fg_color="transparent", height=10).pack()


# ---------------------------------------------------------------- Timing Assistant
class AssistantView(View):
    def __init__(self, app):
        super().__init__(app)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        T.title(top, "Timing Assistant", 26).pack(side="left")
        self.start_btn = T.primary(top, "▶  Start", app.toggle_engine, width=140)
        self.start_btn.pack(side="right")
        T.secondary(top, "Test countdown", app.test_countdown, width=150).pack(side="right", padx=8)
        self.setup_line = T.label(self, "", 13)
        self.setup_line.pack(anchor="w", pady=(2, 10))
        mid = ctk.CTkFrame(self, fg_color="transparent")
        mid.pack(fill="x")
        self.state_card = T.Card(mid, width=360, height=250)
        self.state_card.pack(side="left", fill="y")
        self.state_card.pack_propagate(False)
        self.pill = T.StatusPill(self.state_card)
        self.pill.pack(anchor="w", padx=16, pady=(16, 4))
        self.big = ctk.CTkLabel(self.state_card, text="—", font=T.font(48, "bold"), text_color=T.TEXT)
        self.big.pack(anchor="w", padx=16)
        self.sub = T.label(self.state_card, "", 13, wraplength=320)
        self.sub.pack(anchor="w", padx=16, pady=(0, 8))
        self.detail = T.label(self.state_card, "", 12, wraplength=320)
        self.detail.pack(anchor="w", padx=16)
        self.preview_card = T.Card(mid)
        self.preview_card.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.preview = ctk.CTkLabel(self.preview_card, text="Live view shows here while running.",
                                    text_color=T.TEXT_2)
        self.preview.pack(expand=True, padx=8, pady=8)
        self._photo = None
        # timing adjust
        adj = T.Card(self)
        adj.pack(fill="x", pady=12)
        r = ctk.CTkFrame(adj, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=12)
        self.adj_label = T.label(r, "", 13, T.TEXT)
        self.adj_label.pack(side="left")
        for d in (+10, +1, -1, -10):
            T.secondary(r, f"{d:+d} ms", lambda d=d: app.adjust_timing(d), width=70).pack(side="right", padx=3)
        T.Tooltip(self.adj_label, "Ring: how long before the ring is empty you press R (bigger = press earlier). "
                                  "Other modes: shift the moment (minus = earlier). Changes apply immediately.")
        self.suggest = T.label(adj, "", 12, T.TEXT_2, wraplength=820)
        self.suggest.pack(anchor="w", padx=16, pady=(0, 4))
        self.suggest_btn = T.secondary(adj, "Use suggested timing", app.apply_suggestion, width=200)
        # last attempt
        self.att_card = T.Card(self)
        self.att_card.pack(fill="x")
        self.att_text = T.label(self.att_card, "No attempts yet. Press Start, then ult on the last beep.", 13,
                                T.TEXT, wraplength=820)
        self.att_text.pack(anchor="w", padx=16, pady=(12, 6))
        bt = ctk.CTkFrame(self.att_card, fg_color="transparent")
        bt.pack(anchor="w", padx=16, pady=(0, 12))
        self.yes_btn = T.secondary(bt, "✓ Stun got extended", lambda: app.mark_last(True), width=190)
        self.no_btn = T.secondary(bt, "✗ Not extended", lambda: app.mark_last(False), width=150)
        self.log = ctk.CTkTextbox(self, height=110, font=ctk.CTkFont(family="Consolas", size=11))
        self.log.pack(fill="both", expand=True, pady=(12, 0))
        self.log.configure(state="disabled")

    def write_log(self, text: str):
        import time
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("%H:%M:%S ") + text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def on_show(self):
        b = self.app.active_bundle()
        running = self.app.engine is not None
        self.start_btn.configure(text="■  Stop" if running else "▶  Start",
                                 fg_color=T.ERROR if running else T.ACCENT)
        if not b:
            self.setup_line.configure(text="No active setup. Create or pick one first.")
            self.pill.set("not_configured")
            self.adj_label.configure(text="")
            return
        s = b.setup
        self.setup_line.configure(text=f"{s.name} · {MODE_NAMES.get(s.mode)} · {self.app.compatibility(s)[0]}")
        if s.mode == "ring":
            self.adj_label.configure(text=f"Press R {s.timing.lead_ms} ms before the ring is empty"
                                          + (f" (shift {s.timing.shift_ms:+d})" if s.timing.shift_ms else ""))
        elif s.mode == "cue":
            self.adj_label.configure(text=f"Moment: {s.timing.cue_delay_ms} ms after the cue, shift {s.timing.shift_ms:+d} ms")
        else:
            self.adj_label.configure(text=f"Shift the moment: {s.timing.shift_ms:+d} ms")
        if not running:
            self.pill.set("ready")
            self.big.configure(text="—", text_color=T.TEXT)
            self.sub.configure(text=f"Press Start (or {self.app.prefs['toggle_hotkey']} in game).")
        self.refresh_suggestion()

    def refresh_suggestion(self):
        b = self.app.active_bundle()
        if not b or b.setup.mode != "ring":
            self.suggest.configure(text="")
            self.suggest_btn.pack_forget()
            return
        sug = attempts.suggest_lead(b.setup.id)
        if sug["suggested_lead_ms"]:
            lo, hi = sug["window_ms"]
            self.suggest.configure(text=f"Your {sug['successes']} extended stun(s) came from presses "
                                        f"{lo}–{hi} ms before the ring emptied ({sug['fails']} misses). "
                                        f"Suggested: {sug['suggested_lead_ms']} ms.")
            self.suggest_btn.pack(anchor="w", padx=16, pady=(0, 12))
        else:
            self.suggest.configure(text="After each try, tell FrameTrigger whether the stun got extended. "
                                        "Once one works, it suggests the exact timing.")
            self.suggest_btn.pack_forget()

    def show_attempt(self, rec: dict):
        parts = []
        who = "FrameTrigger pressed" if rec.get("action") == "auto" else "You pressed"
        if rec.get("press_before_end_ms") is not None:
            parts.append(f"{who} {rec['press_before_end_ms'] / 1000:.3f} s before the ring emptied "
                         f"(aim {rec['lead_ms'] / 1000:.3f} s)")
        elif rec.get("press_vs_target_ms") is not None:
            ms = rec["press_vs_target_ms"]
            parts.append(f"You pressed {abs(ms):.0f} ms {'late' if ms > 0 else 'early'}")
        else:
            parts.append("No key press seen near the moment")
        guess = rec.get("extended_guess")
        if guess is not None:
            parts.append("looks EXTENDED" if guess else "looks NOT extended")
        if rec.get("cancelled"):
            parts.append("countdown stopped (lost sight)")
        self.att_text.configure(text=" · ".join(parts) + ". Correct?")
        self.yes_btn.pack(side="left", padx=(0, 8))
        self.no_btn.pack(side="left")

    def tick(self):
        e = self.app.engine
        if not e or not e.latest:
            return
        upd, frame = e.latest
        now = clock()
        state = upd.state.value
        big, sub = "—", ""
        if state == "approaching" and upd.target_t is not None:
            left = upd.target_t - self.app.prefs.get("offset_ms", 0) / 1000 - now
            auto = self.app.prefs.get("action") == "auto"
            key = self.app.prefs.get("practice_key") or "R"
            big, sub = ((f"{left:0.2f}s", f"FrameTrigger presses {key}" if auto else "Ult on the last beep")
                        if left > 0 else ("ULT NOW", ""))
            if left <= 0:
                state = "ult_now"
        elif state == "completed":
            big, sub = "✓", "Waiting for the result…"
        elif state == "tracking":
            big = f"{upd.target_t - now:0.1f}s" if upd.target_t else "…"
            sub = "until you press" if upd.target_t else "Measuring…"
        elif state == "searching":
            big, sub = "…", "Waiting for the stun circle" if e.bundle.setup.mode == "ring" else "Waiting"
        elif state == "lost":
            big, sub = "!", "Lost sight of it"
        self.pill.set(state)
        self.big.configure(text=big, text_color=T.STATE_COLORS.get(state, T.TEXT))
        self.sub.configure(text=sub)
        i = upd.info
        if e.bundle.setup.mode == "ring":
            left = "" if i.get("edge_deg") is None else f"ring {max(0, round((360 - i['edge_deg']) / 3.6))}% left"
            spd = f" · {i['speed_deg_s']:.2f}°/s" if i.get("speed_deg_s") else ""
            self.detail.configure(text=f"{left}{spd} · read {i.get('quality', 0):.0%} · {e.fps:.0f} checks/s")
        else:
            self.detail.configure(text=f"match {upd.score:.2f} · {e.fps:.0f} checks/s")
        self._draw_preview(e, upd, frame)

    def _draw_preview(self, e, upd, frame):
        s = e.bundle.setup
        rgb = Image.fromarray(np.ascontiguousarray(frame[:, :, 2::-1]))
        if s.mode == "ring":
            k = max(1, min(4, 260 // max(1, rgb.height)))
            pic = rgb.resize((rgb.width * k, rgb.height * k), Image.NEAREST)
            d = ImageDraw.Draw(pic)
            c = s.ring
            for r in (c.radius, c.radius + c.thickness):
                d.ellipse([(c.cx - r) * k, (c.cy - r) * k, (c.cx + r) * k, (c.cy + r) * k], outline=(77, 141, 255), width=1)
            edge = upd.info.get("edge_deg")
            if edge is not None and upd.info.get("present", 0) >= c.present_min:
                a = np.deg2rad(c.start_deg + (edge if c.direction == "cw" else -edge))
                r = c.radius + c.thickness + 3
                col = (67, 181, 129) if upd.info.get("quality", 0) >= 0.85 else (229, 174, 85)
                d.line([c.cx * k, c.cy * k, (c.cx + r * np.sin(a)) * k, (c.cy - r * np.cos(a)) * k], fill=col, width=3)
        else:
            pic = rgb.copy()
            pic.thumbnail((560, 240))
            if s.mode == "bar":
                f = pic.width / rgb.width
                d = ImageDraw.Draw(pic)
                tx = (s.bar.target_x - s.region[0]) * f
                d.line([tx, 0, tx, pic.height], fill=(224, 92, 100), width=2)
                if upd.info.get("x") is not None and upd.score >= s.bar.min_score:
                    mx = upd.info["x"] * f
                    d.line([mx, 0, mx, pic.height], fill=(67, 181, 129), width=2)
        self._photo = ctk.CTkImage(light_image=pic, dark_image=pic, size=pic.size)
        self.preview.configure(image=self._photo, text="")


# ---------------------------------------------------------------- My Setups
class SetupsView(View):
    def __init__(self, app):
        super().__init__(app)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        T.title(top, "My Setups", 26).pack(side="left")
        T.primary(top, "+ Create", app.open_wizard, width=120).pack(side="right")
        T.secondary(top, "Import…", app.import_setup, width=110).pack(side="right", padx=8)
        T.label(self, "Your own setups. They stay on this PC; export one to share it as a file.", 13).pack(
            anchor="w", pady=(2, 10))
        self.list = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.list.pack(fill="both", expand=True)

    def on_show(self):
        for w in self.list.winfo_children():
            w.destroy()
        try:
            setups = self.app.store.list()
        except Exception as e:
            T.label(self.list, f"Couldn't read your setups: {e}", 13, T.ERROR).pack(anchor="w")
            return
        active = self.app.store.get_active_id()
        if not setups:
            T.label(self.list, "No setups yet. Press '+ Create' to make one.", 14, T.TEXT).pack(anchor="w", pady=20)
        for s in setups:
            card = T.Card(self.list, border_color=T.ACCENT if s.id == active else T.BORDER)
            card.pack(fill="x", pady=5)
            left = ctk.CTkFrame(card, fg_color="transparent")
            left.pack(side="left", fill="x", expand=True, padx=16, pady=10)
            T.label(left, ("● " if s.id == active else "") + s.name, 15, T.TEXT).pack(anchor="w")
            info = f"{MODE_NAMES.get(s.mode)} · {s.category} · {SOURCE_NAMES.get(s.source.kind, s.source.kind)}" \
                   f" · changed {s.modified[:10]}"
            T.label(left, info, 12).pack(anchor="w")
            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.pack(side="right", padx=10)
            if s.id != active:
                T.primary(btns, "Use", lambda i=s.id: self.app.set_active(i), width=60, height=30).pack(side="left", padx=2)
            for text, fn in (("Edit", self.app.edit_setup), ("Duplicate", self.app.duplicate_setup),
                             ("Export", self.app.export_setup), ("Backups", self.app.backups_dialog)):
                T.secondary(btns, text, lambda i=s.id, fn=fn: fn(i), width=78, height=30).pack(side="left", padx=2)
            T.danger(btns, "Delete", lambda i=s.id: self.app.delete_setup(i), width=70, height=30).pack(side="left", padx=2)


# ---------------------------------------------------------------- FrameTrigger Setups
class OfficialView(View):
    def __init__(self, app):
        super().__init__(app)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        T.title(top, "FrameTrigger Setups", 26).pack(side="left")
        self.check_btn = T.secondary(top, "Check for updates", self.check, width=170)
        self.check_btn.pack(side="right")
        T.label(self, "Ready-made setups published by the FrameTrigger developer. Copy one to My Setups to use "
                "and change it; updates never touch your copies. " + DISCLAIMER, 13, wraplength=820).pack(
            anchor="w", pady=(2, 10))
        self.status = T.label(self, "", 12)
        self.status.pack(anchor="w")
        self.list = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.list.pack(fill="both", expand=True)
        self.catalog_entries = []
        self.catalog = None

    def on_show(self):
        for w in self.list.winfo_children():
            w.destroy()
        lib = self.app.official()
        bundles = []
        if lib:
            for getter in ("list_installed", "list_bundled"):
                try:
                    bundles += getattr(lib, getter)()
                except Exception as e:
                    self.status.configure(text=f"Couldn't read FrameTrigger Setups: {e}")
        seen = set()
        for b in bundles:
            oid = b.setup.source.official_id or b.setup.id
            if oid in seen:
                continue
            seen.add(oid)
            card = T.Card(self.list)
            card.pack(fill="x", pady=5)
            left = ctk.CTkFrame(card, fg_color="transparent")
            left.pack(side="left", fill="x", expand=True, padx=16, pady=10)
            T.label(left, b.setup.name, 15, T.TEXT).pack(anchor="w")
            T.label(left, f"{MODE_NAMES.get(b.setup.mode)} · {b.setup.category} · version "
                          f"{b.setup.source.official_version or 1} · {b.setup.description[:120]}", 12,
                    wraplength=600).pack(anchor="w")
            T.primary(card, "Copy to My Setups", lambda o=oid: self.app.copy_official(o), width=170, height=32).pack(
                side="right", padx=12)
        installed = {}
        if lib and hasattr(lib, "installed_versions"):
            try:
                installed = lib.installed_versions()
            except Exception:
                installed = {}
        updates = set(getattr(self.catalog, "updates", []) or [])
        for entry in self.catalog_entries:
            eid, ver = getattr(entry, "id", ""), getattr(entry, "version", 0)
            if eid in seen and eid not in updates:
                continue
            card = T.Card(self.list)
            card.pack(fill="x", pady=5)
            have = installed.get(eid)
            text = f"{getattr(entry, 'name', eid)} · online v{ver}" + (f" (you have v{have})" if have else "")
            T.label(card, text, 14, T.TEXT).pack(side="left", padx=16, pady=12)
            if not getattr(entry, "compatible", True):
                T.label(card, "Needs a newer FrameTrigger", 12, T.WARNING).pack(side="right", padx=12)
            else:
                T.secondary(card, "Update" if eid in updates and have else "Download",
                            lambda en=entry: self.app.install_official(en), width=110).pack(side="right", padx=12)
        if not seen and not self.catalog_entries:
            T.label(self.list, "No FrameTrigger Setups yet. They'll appear here once the developer publishes "
                    "some (and with each app update).", 14, T.TEXT, wraplength=760).pack(anchor="w", pady=20)

    def check(self):
        url = self.app.prefs.get("catalog_url") or ""
        lib = self.app.official()
        if not url or not lib:
            self.status.configure(text="Online updates aren't set up yet (Settings → Advanced → Online).")
            return
        self.status.configure(text="Checking…")

        def work():
            try:
                res = lib.check_catalog(url)
                msg = res.error or (f"{len(res.entries)} setup(s) online, {len(res.updates)} update(s)"
                                    + (" (offline copy)" if res.from_cache else ""))
            except Exception as e:
                res, msg = None, f"Couldn't check: {e}"
            self.app.after(0, lambda: self._checked(res, msg))

        threading.Thread(target=work, daemon=True).start()

    def _checked(self, res, msg):
        self.catalog = res
        self.catalog_entries = list(res.entries) if res else []
        self.status.configure(text=msg)
        self.on_show()


# ---------------------------------------------------------------- Settings
class SettingsView(View):
    def __init__(self, app):
        super().__init__(app)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        T.title(top, "Settings", 26).pack(side="left")
        self.level = ctk.CTkSegmentedButton(top, values=["Simple", "Advanced"], command=self._level)
        self.level.pack(side="right")
        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, pady=(10, 0))

    def _level(self, value):
        self.app.set_pref("level", value.lower())
        self.on_show()

    def section(self, text):
        T.label(self.body, text.upper(), 11).pack(anchor="w", pady=(16, 4))
        card = T.Card(self.body)
        card.pack(fill="x")
        return card

    def _row(self, card, text, factory, tip=None):
        T.row(card, text, factory, tip).pack(fill="x", padx=16, pady=7)

    def on_show(self):
        for w in self.body.winfo_children():
            w.destroy()
        p, app = self.app.prefs, self.app
        adv = p["level"] == "advanced"
        self.level.set("Advanced" if adv else "Simple")

        c = self.section("At the moment")
        seg = ctk.CTkSegmentedButton(c, values=["Assist: beep, I press", "Auto: FrameTrigger presses"],
                                     command=lambda v: (self.app.set_pref("action", "auto" if v.startswith("Auto") else "assist"),
                                                        self.on_show()))
        seg.set("Auto: FrameTrigger presses" if p["action"] == "auto" else "Assist: beep, I press")
        seg.pack(anchor="w", padx=16, pady=(12, 6))
        if p["action"] == "auto":
            T.label(c, f"Auto presses your ult key ({p['practice_key'] or 'not set'}) through Windows at the exact "
                    "moment, like a keyboard macro, while you play everything else. The game's terms forbid "
                    "automation and it can be detected; using it is your own risk.", 12, T.WARNING,
                    wraplength=760).pack(anchor="w", padx=16)
            r = ctk.CTkFrame(c, fg_color="transparent")
            r.pack(anchor="w", padx=16, pady=8)
            T.secondary(r, "Test the key press in 3 s", app.test_countdown, width=200).pack(side="left")
            from frametrigger.core.presser import IS_WIN, is_admin
            if IS_WIN and not is_admin():
                T.secondary(r, "Restart as admin", app.restart_as_admin, width=160).pack(side="left", padx=8)
                T.Tooltip(r, "If the test press does nothing in the game, the game probably runs as admin; "
                             "Windows then only lets admin apps press keys in it.")
            if adv:
                self._row(c, "Hold the key for (ms)", lambda m: self._entry(m, "hold_ms", int))
        else:
            T.label(c, "FrameTrigger beeps a countdown and you press your ult on the last beep. Nothing is "
                    "pressed for you.", 12, wraplength=760).pack(anchor="w", padx=16, pady=(0, 12))

        c = self.section("Sound & alerts")
        self._row(c, "Countdown sound", lambda m: self._switch(m, "sound"))
        self._row(c, "Volume", lambda m: self._slider(m, "volume", 0, 100))
        self._row(c, "Number of beeps", lambda m: self._menu(m, "beeps", [str(i) for i in range(1, 6)], int))
        self._row(c, "Time between beeps (ms)", lambda m: self._menu(
            m, "beep_gap_ms", ["200", "250", "300", "400", "500", "600"], int),
                  "The last beep is the moment to press. Earlier beeps help you get the rhythm.")
        self._row(c, "Flash 'ULT NOW' on screen", lambda m: self._switch(m, "flash"))

        c = self.section("Your timing")
        self._row(c, f"Your offset: {p['offset_ms']:+d} ms", lambda m: T.secondary(
            m, "Find my timing…", app.find_my_timing, width=170),
                  "Measures your own delay (headphones, how you react to beeps) and moves the beeps "
                  "earlier to make up for it.")
        if adv:
            self._row(c, "Offset (ms, plus = beeps earlier)", lambda m: self._entry(m, "offset_ms", int))

        c = self.section("Controls")
        self._row(c, "Start / stop hotkey", lambda m: self._menu(m, "toggle_hotkey", HOTKEY_CHOICES))
        self._row(c, "Capture setup hotkey", lambda m: self._menu(m, "setup_hotkey", HOTKEY_CHOICES))
        self._row(c, "Your ult key", lambda m: self._menu(m, "practice_key", KEY_CHOICES),
                  "Assist: FrameTrigger only reads this key to tell you how early or late you pressed. "
                  "Auto: this is the key FrameTrigger presses.")

        c = self.section("Window & appearance")
        self._row(c, "Keep this window on top", lambda m: self._switch(m, "keep_on_top"))
        self._row(c, "Appearance", lambda m: self._menu(m, "appearance", ["dark", "light", "system"]))

        c = self.section("Storage & privacy")
        self._row(c, "Open the data folder", lambda m: T.secondary(m, "Open", self.open_folder, width=90))
        self._row(c, "Delete attempt history", lambda m: T.danger(m, "Delete", self.clear_attempts, width=90))
        T.label(c, "FrameTrigger keeps everything on this PC: your setups, backups (10 per setup) and attempt "
                "history. No account, no tracking, nothing uploaded.", 12, wraplength=760).pack(
            anchor="w", padx=16, pady=(0, 12))

        if adv:
            c = self.section("Online (FrameTrigger Setups)")
            self._row(c, "Catalog address (https://…)", lambda m: self._entry(m, "catalog_url", str, width=360),
                      "Where FrameTrigger looks for new official setups. Checking reveals your IP address to "
                      "that website, like visiting any web page.")

        c = self.section("App updates")
        r = ctk.CTkFrame(c, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=(12, 4))
        T.label(r, f"You have FrameTrigger {VERSION}", 13, T.TEXT).pack(side="left")
        T.secondary(r, "Check for updates", app.check_updates, width=170).pack(side="right")
        if app.update_status:
            T.label(c, app.update_status, 12, T.TEXT_2, wraplength=760).pack(anchor="w", padx=16)
        info = app.available_update
        if info:
            if info.notes:
                T.label(c, info.notes, 12, wraplength=760).pack(anchor="w", padx=16, pady=(2, 0))
            T.primary(c, f"Update to {info.version} now", app.install_update, width=220).pack(
                anchor="w", padx=16, pady=8)
        self._row(c, "Check when FrameTrigger starts", lambda m: self._switch(m, "auto_update_check"),
                  "Asks GitHub whether a newer version exists. Like visiting a website, this shows your "
                  "IP address to GitHub.")
        if adv:
            self._row(c, "Update address (https://…)", lambda m: self._entry(m, "update_url", str, width=360))

        c = self.section("About")
        T.label(c, f"{APP_NAME} {VERSION}\n{CREDIT}\n{DISCLAIMER}\nIn Assist mode FrameTrigger never presses keys; "
                   "Auto mode presses your ult key. The game's terms forbid automation; use any third-party tool "
                   "at your own risk.",
                13, T.TEXT, wraplength=760).pack(anchor="w", padx=16, pady=12)

    # small control helpers that save immediately
    def _switch(self, master, key):
        var = ctk.BooleanVar(value=bool(self.app.prefs[key]))
        return ctk.CTkSwitch(master, text="", variable=var, command=lambda: self.app.set_pref(key, var.get()))

    def _slider(self, master, key, lo, hi):
        s = ctk.CTkSlider(master, from_=lo, to=hi, number_of_steps=hi - lo, width=200,
                          command=lambda v: self.app.set_pref(key, int(v)))
        s.set(self.app.prefs[key])
        return s

    def _menu(self, master, key, values, kind=str):
        var = ctk.StringVar(value=str(self.app.prefs[key]))
        return ctk.CTkOptionMenu(master, values=values, variable=var, width=140,
                                 command=lambda v: self.app.set_pref(key, kind(v)))

    def _entry(self, master, key, kind, width=120):
        var = ctk.StringVar(value=str(self.app.prefs[key]))
        e = ctk.CTkEntry(master, textvariable=var, width=width)

        def commit(_e=None):
            try:
                self.app.set_pref(key, kind(var.get().strip()))
            except ValueError:
                var.set(str(self.app.prefs[key]))
        e.bind("<Return>", commit)
        e.bind("<FocusOut>", commit)
        return e

    def open_folder(self):
        folder = str(paths.app_dir())
        if sys.platform == "win32":
            os.startfile(folder)  # noqa: S606 - opens Explorer on our own data folder
        else:
            subprocess.Popen(["xdg-open", folder])

    def clear_attempts(self):
        if messagebox.askyesno(APP_NAME, "Delete your whole attempt history?", parent=self):
            attempts.clear()
            self.app.toast("Attempt history deleted.")


# ---------------------------------------------------------------- Help
HELP = [
    ("Quick start (Gowther stun ring)", [
        "1. Set the game to Borderless or Windowed (exclusive Fullscreen can look black to FrameTrigger).",
        "2. Create setup → Stun ring → in a fight, while the boss is stunned, press F9 and drag a box around "
        "the stun circle. FrameTrigger finds the gold ring by itself.",
        "3. Press F8 (or Start). When the ring is about to run out, you hear tick, tick, BEEP: press R on the BEEP.",
        "4. After each try, click 'Stun got extended' or 'Not extended'. Once one works, FrameTrigger suggests "
        "the exact timing for you."]),
    ("How the stun ring works", [
        "The gold ring has 5 segments and empties at a steady speed (15 s for the whole ring, 3 s per segment), "
        "even during Gowther's ult cutscene. FrameTrigger measures the ring many times a second, predicts the "
        "exact moment it will be empty, and counts back the time your ult needs to land (about 2.06 s).",
        "Effects flashing over the circle are ignored automatically."]),
    ("Find my timing", [
        "Everyone hears and reacts a little differently (Bluetooth headphones add a lot). Settings → Find my "
        "timing plays a steady beat; press your ult key on each beat and FrameTrigger moves the countdown "
        "earlier by your personal delay."]),
    ("Good to know", [
        "Windows may warn 'Windows protected your PC' because the app is new: More info → Run anyway.",
        "Keep the game's FPS steady (cap it at a number your PC always holds); unsteady FPS adds randomness.",
        "The game itself adds a small random delay to key presses, so even perfect timing can't hit every time.",
        "Auto mode (Settings → At the moment) presses your ult key for you at the exact moment while you play "
        "everything else. If the test press does nothing in the game, use 'Restart as admin'.",
        "The game's terms forbid automation tools; using any third-party tool, and Auto mode in particular, is "
        "at your own risk. " + DISCLAIMER]),
]


class HelpView(View):
    def __init__(self, app):
        super().__init__(app)
        T.title(self, "Help & Tutorials", 26).pack(anchor="w", pady=(0, 10))
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        for head, paras in HELP:
            card = T.Card(body)
            card.pack(fill="x", pady=6)
            T.label(card, head, 16, T.TEXT).pack(anchor="w", padx=16, pady=(12, 4))
            for p in paras:
                T.label(card, p, 13, wraplength=780).pack(anchor="w", padx=16, pady=3)
            ctk.CTkFrame(card, fg_color="transparent", height=8).pack()
