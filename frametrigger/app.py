"""Start FrameTrigger: logging, crash reports (local only), first-run migration, window."""

from __future__ import annotations

import logging
import logging.handlers
import sys
import traceback

from frametrigger import APP_NAME, VERSION


def _setup_logging() -> logging.Logger:
    from frametrigger.services import paths
    log = logging.getLogger("frametrigger")
    log.setLevel(logging.INFO)
    h = logging.handlers.RotatingFileHandler(paths.logs_dir() / "frametrigger.log", maxBytes=1_000_000,
                                             backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    return log


def _dpi_aware() -> None:
    """Use real pixels so screen grabs and window positions agree (Windows)."""
    if sys.platform != "win32":
        return
    import ctypes
    try:  # show FrameTrigger's own icon in the taskbar (not Python's)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FrameTrigger.App")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    _dpi_aware()
    log = _setup_logging()
    log.info("%s %s starting", APP_NAME, VERSION)
    sys.excepthook = lambda t, v, tb: log.error("Unhandled error:\n%s", "".join(traceback.format_exception(t, v, tb)))

    from frametrigger.core.timing import enable_precise_timers
    from frametrigger.profiles.store import SetupStore
    from frametrigger.services import settings
    from frametrigger.ui.app import MainWindow

    enable_precise_timers()
    from frametrigger.services import updater
    updater.cleanup_old()  # remove the previous version's file after an update
    store = SetupStore()
    try:  # first run after Ult Trigger 0.2: bring the old setup and preferences over (read-only)
        from frametrigger.profiles.legacy import migrate_legacy_settings
        migrated, prefs = migrate_legacy_settings(store)
        if migrated or prefs:
            current = settings.load()
            rename = {"snapshot_hotkey": "setup_hotkey", "key": "practice_key"}
            current.update({rename.get(k, k): v for k, v in (prefs or {}).items()})
            settings.save(current)
            log.info("Migrated %d setup(s) from Ult Trigger", len(migrated))
    except Exception:
        log.exception("Migration from Ult Trigger failed")

    app = MainWindow(store)
    app.report_callback_exception = lambda t, v, tb: (
        log.error("UI error:\n%s", "".join(traceback.format_exception(t, v, tb))),
        app.toast(f"Something went wrong: {v}"))
    app.mainloop()


if __name__ == "__main__":
    main()
