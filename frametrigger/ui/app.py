"""The main window: sidebar, screens, and the controller that runs the engine."""

from __future__ import annotations

import queue
import statistics
import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from frametrigger import APP_NAME, CREDIT, VERSION
from frametrigger.core import screen
from frametrigger.core.assist import Countdown, SoundPlayer
from frametrigger.core.engine import Engine
from frametrigger.core.keys import EdgeDetector, key_is_down
from frametrigger.core.scaling import fit_bundle_to_screen, same_shape
from frametrigger.core.timing import clock
from frametrigger.services import attempts, settings
from frametrigger.ui import theme as T
from frametrigger.ui.flash import Flash
from frametrigger.ui.views import (AssistantView, DashboardView, HelpView, OfficialView, SettingsView,
                                   SetupsView)
from frametrigger.ui.wizard import SetupWizard

NAV = [("dashboard", "Dashboard", "⌂"), ("assistant", "Timing Assistant", "◎"), ("setups", "My Setups", "☰"),
       ("official", "FrameTrigger Setups", "★"), ("settings", "Settings", "⚙"), ("help", "Help & Tutorials", "?")]


class MainWindow(ctk.CTk):
    def __init__(self, store, key_reader=None, sound=None, press_fn=None):
        self.prefs = settings.load()
        T.apply_theme(self.prefs["appearance"])
        super().__init__(fg_color=T.BG)
        self.title(f"{APP_NAME} {VERSION}")
        self.geometry("1180x760")
        self.minsize(1000, 640)
        T.apply_icon(self)
        self.store = store
        self.key_reader = key_reader or key_is_down
        self.sound = sound
        self.press_fn = press_fn
        self.events: queue.Queue = queue.Queue()
        self.engine: Engine | None = None
        self.wizard: SetupWizard | None = None
        self.last_attempt: dict | None = None
        self._hotkeys = EdgeDetector(self.key_reader)
        self._official = None
        self._screen = None
        self.available_update = None
        self.update_status = ""
        # layout
        self.sidebar = ctk.CTkFrame(self, fg_color=T.SIDEBAR, corner_radius=0, width=230)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        ctk.CTkLabel(self.sidebar, text="FrameTrigger", font=T.font(22, "bold"), text_color=T.TEXT).pack(
            anchor="w", padx=20, pady=(22, 0))
        T.label(self.sidebar, CREDIT, 11).pack(anchor="w", padx=20, pady=(0, 18))
        self.nav_buttons = {}
        for key, text, icon in NAV:
            b = ctk.CTkButton(self.sidebar, text=f"  {icon}   {text}", anchor="w", height=40, corner_radius=8,
                              fg_color="transparent", hover_color=T.CARD, text_color=T.TEXT_2,
                              font=T.font(14), command=lambda k=key: self.show(k))
            b.pack(fill="x", padx=12, pady=2)
            self.nav_buttons[key] = b
        self.engine_pill = T.StatusPill(self.sidebar)
        self.engine_pill.pack(side="bottom", anchor="w", padx=20, pady=20)
        self.engine_pill.set("stopped", "Stopped")
        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.pack(side="left", fill="both", expand=True, padx=28, pady=22)
        self.views = {"dashboard": DashboardView(self), "assistant": AssistantView(self),
                      "setups": SetupsView(self), "official": OfficialView(self),
                      "settings": SettingsView(self), "help": HelpView(self)}
        self.current = None
        self.flash = Flash(self)
        self.attributes("-topmost", bool(self.prefs["keep_on_top"]))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.show("dashboard" if self.prefs.get("onboarded") else "help")
        if not self.prefs.get("onboarded"):
            self.set_pref("onboarded", True)
        self.after(20, self._tick_hotkeys)
        self.after(15, self._tick_events)
        self.after(33, self._tick_view)
        if self.prefs.get("auto_update_check"):
            self.after(3000, lambda: self.check_updates(quiet=True))

    # ---- helpers for the views
    def show(self, key: str):
        if self.current:
            self.views[self.current].pack_forget()
        for k, b in self.nav_buttons.items():
            b.configure(fg_color=T.CARD if k == key else "transparent", text_color=T.TEXT if k == key else T.TEXT_2)
        self.current = key
        self.views[key].pack(fill="both", expand=True)
        self.views[key].on_show()

    def refresh(self):
        if self.current:
            self.views[self.current].on_show()

    def toast(self, text: str, color: str = T.TEXT):
        lab = ctk.CTkLabel(self, text=text, fg_color=T.CARD_HOVER, corner_radius=10, text_color=color,
                           font=T.font(13), padx=16, pady=8)
        lab.place(relx=0.5, rely=0.96, anchor="s")
        self.after(2800, lab.destroy)

    def screen_size(self):
        if self._screen is None:
            self._screen = screen.primary_monitor()
        return self._screen

    def compatibility(self, setup) -> tuple[str, bool]:
        _, _, pw, ph = self.screen_size()
        sw, sh = setup.screen
        if (sw, sh) == (pw, ph):
            return f"made for your {pw}x{ph} screen", True
        if same_shape((sw, sh), (pw, ph)):
            return f"made for {sw}x{sh}, scaled to your {pw}x{ph}", True
        return f"made for {sw}x{sh}: doesn't fit your {pw}x{ph} screen", False

    def active_bundle(self):
        sid = self.store.get_active_id()
        if not sid:
            return None
        try:
            return self.store.load(sid)
        except Exception:
            return None

    def set_pref(self, key, value):
        self.prefs = settings.clean({**self.prefs, key: value}, self.prefs)
        settings.save(self.prefs)
        if key == "keep_on_top":
            self.attributes("-topmost", bool(self.prefs["keep_on_top"]))
        elif key == "appearance":
            T.apply_theme(self.prefs["appearance"])
        if self.engine and key in ("beeps", "beep_gap_ms", "flash", "sound", "volume", "offset_ms", "practice_key"):
            self.toast("Applies the next time you press Start.")

    def official(self):
        if self._official is None:
            try:
                from frametrigger.official.catalog import OfficialLibrary
                self._official = OfficialLibrary()
            except Exception:
                return None
        return self._official

    # ---- setups
    def open_wizard(self, snapshot=None):
        if self.wizard is not None and self.wizard.winfo_exists():
            self.wizard.lift()
            return
        self.stop_engine()
        self.wizard = SetupWizard(self, self._setup_saved)

    def _setup_saved(self, setup):
        self.toast(f"Saved '{setup.name}'. It's your active setup now.", T.SUCCESS)
        self.show("assistant")

    def set_active(self, sid):
        self.stop_engine()
        self.store.set_active_id(sid)
        self.refresh()

    def import_setup(self):
        path = filedialog.askopenfilename(parent=self, title="Import a setup",
                                          filetypes=[("FrameTrigger setup", "*.ftsetup"),
                                                     ("Ult Trigger profile", "*.ultprofile"), ("All files", "*.*")])
        if not path:
            return
        try:
            bundles = self.store.preview_import(Path(path))
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self)
            return
        names = "\n".join(f"• {b.setup.name} ({b.setup.mode}, made for {b.setup.screen[0]}x{b.setup.screen[1]})"
                          for b in bundles)
        if not messagebox.askyesno(APP_NAME, f"Import this into My Setups?\n\n{names}\n\nSetups are only "
                                             "settings and pictures; they can't run anything on your PC.", parent=self):
            return
        try:
            created = self.store.import_file(Path(path))
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self)
            return
        if created and not self.store.get_active_id():
            self.store.set_active_id(created[0].id)
        self.toast(f"Imported {len(created)} setup(s).", T.SUCCESS)
        self.show("setups")

    def export_setup(self, sid):
        b = self.store.load(sid)
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in b.setup.name).strip() or "setup"
        path = filedialog.asksaveasfilename(parent=self, title="Export setup", initialfile=f"{safe}.ftsetup",
                                            defaultextension=".ftsetup", filetypes=[("FrameTrigger setup", "*.ftsetup")])
        if path:
            try:
                self.store.export_file(sid, Path(path))
                self.toast("Exported. Share the file with your friends.", T.SUCCESS)
            except Exception as e:
                messagebox.showerror(APP_NAME, str(e), parent=self)

    def duplicate_setup(self, sid):
        self.store.duplicate(sid)
        self.refresh()

    def delete_setup(self, sid):
        b = self.store.load(sid)
        if messagebox.askyesno(APP_NAME, f"Delete '{b.setup.name}'?\nIts backups are kept, so you can restore it "
                                         "later.", parent=self):
            if self.engine and self.engine.bundle.setup.id == sid:
                self.stop_engine()
            self.store.delete(sid)
            if self.store.get_active_id() == sid:
                self.store.set_active_id(None)
            self.refresh()

    def edit_setup(self, sid):
        EditDialog(self, sid)

    def backups_dialog(self, sid):
        BackupsDialog(self, sid)

    def copy_official(self, official_id):
        lib = self.official()
        try:
            s = lib.copy_to_personal(official_id, self.store)
            if not self.store.get_active_id():
                self.store.set_active_id(s.id)
            self.toast(f"Copied '{s.name}' to My Setups.", T.SUCCESS)
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self)

    def install_official(self, entry):
        lib = self.official()

        def work():
            try:
                lib.install(entry)
                msg, col = "Downloaded. Copy it to My Setups to use it.", T.SUCCESS
            except Exception as e:
                msg, col = f"Couldn't download: {e}", T.ERROR
            self.after(0, lambda: (self.toast(msg, col), self.refresh()))

        threading.Thread(target=work, daemon=True).start()

    # ---- engine
    def quick_start(self):
        self.show("assistant")
        if not self.engine:
            self.start_engine()

    def toggle_engine(self):
        self.stop_engine() if self.engine else self.start_engine()

    def start_engine(self):
        if self.engine:
            return
        bundle = self.active_bundle()
        if not bundle:
            messagebox.showinfo(APP_NAME, "Create a setup first (Dashboard → Create setup).", parent=self)
            return
        _, _, pw, ph = self.screen_size()
        try:
            bundle, note = fit_bundle_to_screen(bundle, (pw, ph))
        except ValueError as e:
            messagebox.showwarning(APP_NAME, str(e), parent=self)
            return
        prefs = {k: self.prefs[k] for k in ("beeps", "beep_gap_ms", "flash", "sound", "volume", "offset_ms",
                                            "practice_key", "action", "hold_ms")}
        if prefs["action"] == "auto" and not prefs["practice_key"]:
            messagebox.showinfo(APP_NAME, "Auto mode needs your ult key: Settings → Your ult key.", parent=self)
            return
        sound = self.sound or SoundPlayer(prefs["sound"], prefs["volume"])
        self.engine = Engine(bundle, prefs, self.events, sound=sound, key_reader=self.key_reader,
                             press_fn=self.press_fn)
        self.engine.start()
        self.engine_pill.set("tracking", "Running · Auto" if prefs["action"] == "auto" else "Running")
        who = (f"FrameTrigger presses {prefs['practice_key']} for you" if prefs["action"] == "auto"
               else "you press on the last beep")
        self.views["assistant"].write_log(f"Started: {bundle.setup.name} ({who}). {note}".strip())
        self.refresh()

    def stop_engine(self):
        e, self.engine = self.engine, None
        if e:
            e.stop()
            self.engine_pill.set("stopped", "Stopped")
            self.refresh()

    def test_countdown(self):
        p = self.prefs
        sound = self.sound or SoundPlayer(p["sound"], p["volume"])
        target = clock() + 3.0
        auto = p["action"] == "auto"
        key = p["practice_key"] or "R"
        presser = None
        if auto:
            from frametrigger.core.presser import press_key
            fn = self.press_fn or press_key
            presser = lambda: fn(key, p["hold_ms"])  # noqa: E731
            self.views["assistant"].write_log(f"Test: switch to the game. FrameTrigger presses {key} in 3 seconds.")
        else:
            self.views["assistant"].write_log("Test: the last beep comes in 3 seconds. Press your ult key on it.")
        cd = Countdown(lambda: target, p["beeps"], p["beep_gap_ms"], sound,
                       (lambda: self.events.put(("flash", None))) if p["flash"] else None,
                       0 if auto else p["offset_ms"], presser=presser)
        cd.start()

        def report():
            if cd.is_alive():
                self.after(200, report)
            elif auto:
                self.views["assistant"].write_log(
                    f"Key press failed: {cd.error}" if cd.error else
                    f"Pressed {key}. Did Gowther ult? If not, the game may run as admin: Settings → Restart as admin.")
        self.after(3300, report)

    # ---- app updates
    def update_url(self) -> str:
        from frametrigger.services import updater
        return self.prefs.get("update_url") or updater.default_url()

    def check_updates(self, quiet: bool = False):
        from frametrigger.services import updater

        def work():
            try:
                info = updater.check(self.update_url())
                msg = (f"Version {info.version} is available." if info else "You have the newest version.")
            except updater.UpdateError as e:
                info, msg = None, str(e)
            self.after(0, lambda: done(info, msg))

        def done(info, msg):
            self.available_update, self.update_status = info, msg
            if info and quiet:
                self.toast(f"FrameTrigger {info.version} is available: Settings → App updates.", T.SUCCESS)
            if self.current == "settings":
                self.refresh()

        self.update_status = "Checking…"
        if not quiet and self.current == "settings":
            self.refresh()
        threading.Thread(target=work, daemon=True).start()

    def install_update(self):
        from frametrigger.services import updater
        info = self.available_update
        if not info:
            return
        if not updater.can_self_update():
            messagebox.showinfo(APP_NAME, f"Download the new FrameTrigger.exe here:\n{info.url}", parent=self)
            return
        self.stop_engine()
        exe = updater.current_exe()

        def progress(done, total):
            self.after(0, lambda: self._set_update_status(f"Downloading… {done * 100 // max(1, total)}%"))

        def work():
            try:
                new = updater.download(info, exe.with_name(exe.stem + ".new" + exe.suffix), progress=progress)
                updater.install(new, exe)
                updater.restart(exe)
                self.after(0, self.on_close)
            except Exception as e:
                self.after(0, lambda: self._set_update_status(f"Update failed: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def _set_update_status(self, text: str):
        self.update_status = text
        if self.current == "settings":
            self.refresh()

    def restart_as_admin(self):
        from frametrigger.core.presser import relaunch_as_admin
        if relaunch_as_admin():
            self.on_close()

    def adjust_timing(self, delta_ms: int):
        sid = self.store.get_active_id()
        if not sid:
            return
        b = self.store.load(sid)
        t = b.setup.timing
        if b.setup.mode == "ring":
            t.lead_ms = max(0, min(10000, t.lead_ms + delta_ms))
            kw = {"lead_ms": t.lead_ms}
        else:
            t.shift_ms = max(-2000, min(2000, t.shift_ms + delta_ms))
            kw = {"shift_ms": t.shift_ms}
        self.store.save(b)
        if self.engine:
            self.engine.set_timing(**kw)
        self.views["assistant"].on_show()

    def apply_suggestion(self):
        b = self.active_bundle()
        if not b:
            return
        sug = attempts.suggest_lead(b.setup.id)["suggested_lead_ms"]
        if sug:
            self.adjust_timing(sug - b.setup.timing.lead_ms)
            self.toast(f"Timing set to {sug} ms before the ring is empty.", T.SUCCESS)

    def mark_last(self, extended: bool):
        if self.last_attempt:
            attempts.mark(self.last_attempt["id"], extended)
            self.views["assistant"].att_text.configure(
                text=self.views["assistant"].att_text.cget("text").replace(" Correct?", "")
                + f" Saved as {'EXTENDED' if extended else 'not extended'}.")
            self.views["assistant"].refresh_suggestion()

    def find_my_timing(self):
        FindMyTimingDialog(self)

    # ---- timers
    def _tick_hotkeys(self):
        p = self.prefs
        if self._hotkeys.pressed(p["toggle_hotkey"]):
            self.toggle_engine()
        if self._hotkeys.pressed(p["setup_hotkey"]):
            img, origin = screen.grab_all_screens()  # take it NOW, before the moment passes
            self.open_wizard()
            w = self.wizard
            if w.step != 2:
                if w.step in (0, 1):
                    w._collect()  # keep what was typed/chosen so far
                w.step = 2
                w.show()
            w.capture_screen(img, origin)
        self.after(20, self._tick_hotkeys)

    def _tick_events(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "log":
                    self.views["assistant"].write_log(data)
                elif kind == "flash" and self.engine:
                    x, y, w, h = self.engine.bundle.setup.region
                    px, py, _, ph = self.screen_size()
                    self.flash.show((px + x, py + y, w, h), ph)
                elif kind == "attempt":
                    rec = attempts.add(data)
                    self.last_attempt = rec
                    self.views["assistant"].show_attempt(rec)
                elif kind == "error":
                    self.views["assistant"].write_log(data)
                    self.toast(data, T.ERROR)
                elif kind == "stopped" and data is self.engine:
                    self.engine = None
                    self.engine_pill.set("stopped", "Stopped")
                    self.refresh()
        except queue.Empty:
            pass
        self.after(15, self._tick_events)

    def _tick_view(self):
        if self.current == "assistant":
            self.views["assistant"].tick()
        self.after(33, self._tick_view)

    def on_close(self):
        self.stop_engine()
        self.destroy()


# ---------------------------------------------------------------- dialogs
class EditDialog(ctk.CTkToplevel):
    def __init__(self, app: MainWindow, sid: str):
        super().__init__(app)
        self.app, self.sid = app, sid
        self.bundle = app.store.load(sid)
        s = self.bundle.setup
        self.title("Edit setup")
        T.apply_icon(self)
        self.geometry("520x520")
        self.configure(fg_color=T.BG)
        self.transient(app)
        self.vars = {}
        fields = [("name", "Name", s.name), ("category", "Category", s.category),
                  ("description", "Description", s.description)]
        if s.mode == "ring":
            fields.append(("lead_ms", "Press R this many ms before the ring is empty", s.timing.lead_ms))
        if s.mode == "cue":
            fields.append(("cue_delay_ms", "Moment: ms after the cue appears", s.timing.cue_delay_ms))
        fields += [("shift_ms", "Fine shift (ms, minus = earlier)", s.timing.shift_ms),
                   ("cooldown_ms", "Wait at least (ms) before the next one", s.timing.cooldown_ms)]
        for key, text, val in fields:
            T.label(self, text, 13, T.TEXT).pack(anchor="w", padx=20, pady=(10, 2))
            v = ctk.StringVar(value=str(val))
            ctk.CTkEntry(self, textvariable=v, height=34).pack(fill="x", padx=20)
            self.vars[key] = v
        self.msg = T.label(self, "", 12, T.ERROR)
        self.msg.pack(anchor="w", padx=20, pady=6)
        T.primary(self, "Save", self.save, width=140).pack(anchor="e", padx=20, pady=10)

    def save(self):
        s = self.bundle.setup
        try:
            name = self.vars["name"].get().strip()
            if not name:
                raise ValueError("Give your setup a name.")
            s.name, s.category = name[:60], self.vars["category"].get().strip()[:40] or "Other"
            s.description = self.vars["description"].get().strip()[:500]
            limits = {"lead_ms": (0, 10000), "cue_delay_ms": (0, 60000), "shift_ms": (-2000, 2000),
                      "cooldown_ms": (0, 600000)}
            for key, (lo, hi) in limits.items():
                if key in self.vars:
                    setattr(s.timing, key, max(lo, min(hi, int(float(self.vars[key].get())))))
            self.app.store.save(self.bundle)
        except Exception as e:
            self.msg.configure(text=str(e) if str(e) else "Please check the numbers.")
            return
        if self.app.engine and self.app.engine.bundle.setup.id == self.sid:
            self.app.engine.set_timing(lead_ms=s.timing.lead_ms, shift_ms=s.timing.shift_ms)
        self.destroy()
        self.app.refresh()


class BackupsDialog(ctk.CTkToplevel):
    def __init__(self, app: MainWindow, sid: str):
        super().__init__(app)
        self.app, self.sid = app, sid
        self.title("Backups")
        T.apply_icon(self)
        self.geometry("480x420")
        self.configure(fg_color=T.BG)
        self.transient(app)
        T.title(self, "Earlier versions", 18).pack(anchor="w", padx=20, pady=(16, 4))
        T.label(self, "FrameTrigger keeps the last 10 versions of each setup.", 12).pack(anchor="w", padx=20)
        box = ctk.CTkScrollableFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=12, pady=10)
        try:
            from frametrigger.profiles import backups
            revs = backups.list_revisions(sid)
        except Exception as e:
            revs = []
            T.label(box, f"Couldn't read backups: {e}", 12, T.ERROR).pack(anchor="w")
        if not revs:
            T.label(box, "No earlier versions yet.", 13, T.TEXT).pack(anchor="w", pady=10)
        for rev_id, when in revs:
            r = T.Card(box)
            r.pack(fill="x", pady=3)
            T.label(r, when.strftime("%Y-%m-%d %H:%M:%S"), 13, T.TEXT).pack(side="left", padx=12, pady=8)
            T.secondary(r, "Restore", lambda rid=rev_id: self.restore(rid), width=90).pack(side="right", padx=8)

    def restore(self, rev_id):
        from frametrigger.profiles import backups
        try:
            backups.restore(self.app.store, self.sid, rev_id)
            self.app.toast("Restored.", T.SUCCESS)
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self)
        self.destroy()
        self.app.refresh()


class FindMyTimingDialog(ctk.CTkToplevel):
    """Plays a steady beat; you press your ult key on each beat; we measure your delay."""

    BEATS, GAP = 10, 0.6

    def __init__(self, app: MainWindow):
        super().__init__(app)
        self.app = app
        self.title("Find my timing")
        T.apply_icon(self)
        self.geometry("520x330")
        self.configure(fg_color=T.BG)
        self.transient(app)
        key = app.prefs.get("practice_key") or "R"
        T.title(self, "Find my timing", 20).pack(anchor="w", padx=20, pady=(18, 4))
        T.label(self, f"You'll hear {self.BEATS} steady beeps. Press {key} exactly on each beep, like a rhythm "
                "game. Use the headphones/speakers you play with. FrameTrigger then moves the countdown by "
                "your personal delay.", 13, T.TEXT, wraplength=470).pack(anchor="w", padx=20)
        self.msg = T.label(self, "", 14, T.TEXT, wraplength=470)
        self.msg.pack(anchor="w", padx=20, pady=14)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=20)
        self.go = T.primary(row, "Start", self.start, width=120)
        self.go.pack(side="left")
        self.save_btn = T.secondary(row, "Use this offset", self.save, width=150)
        self.result = None

    def start(self):
        self.go.configure(state="disabled")
        self.msg.configure(text="Get ready…", text_color=T.TEXT)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        p = self.app.prefs
        key = p.get("practice_key") or "R"
        sound = self.app.sound or SoundPlayer(True, p["volume"])
        detector = EdgeDetector(self.app.key_reader)
        t0 = clock() + 1.5
        beats = [t0 + i * self.GAP for i in range(self.BEATS)]
        presses, i = [], 0
        end = beats[-1] + 0.5
        while clock() < end:
            now = clock()
            if i < len(beats) and now >= beats[i]:
                sound.play("go" if i == len(beats) - 1 else "tick")
                i += 1
            if detector.pressed(key):
                presses.append(now)
            threading.Event().wait(0.002)
        diffs = []
        for b in beats[2:]:  # the first beats are for finding the rhythm
            near = [p_ - b for p_ in presses if abs(p_ - b) < self.GAP / 2]
            if near:
                diffs.append(min(near, key=abs))
        self.after(0, lambda: self._done(diffs))

    def _done(self, diffs):
        self.go.configure(state="normal", text="Again")
        if len(diffs) < 5:
            self.msg.configure(text="Not enough presses were caught. Try again (it needs Windows and your ult "
                                    "key set in Settings).", text_color=T.WARNING)
            return
        off = round(statistics.median(diffs) * 1000)
        spread = round((max(diffs) - min(diffs)) * 1000)
        self.result = off
        self.msg.configure(text=f"You press {abs(off)} ms {'after' if off >= 0 else 'before'} the beep on average "
                                f"(spread {spread} ms). The countdown will be moved by {off:+d} ms.",
                           text_color=T.SUCCESS)
        self.save_btn.pack(side="left", padx=8)

    def save(self):
        if self.result is not None:
            self.app.set_pref("offset_ms", self.result)
            self.app.toast(f"Your timing offset is now {self.result:+d} ms.", T.SUCCESS)
        self.destroy()
        self.app.refresh()
