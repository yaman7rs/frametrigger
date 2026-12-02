"""Where FrameTrigger keeps its files. Everything is local to this PC."""

from __future__ import annotations

import os
import sys
from pathlib import Path

IS_WIN = sys.platform == "win32"


def _base() -> Path:
    if IS_WIN:
        return Path(os.environ.get("APPDATA") or Path.home())
    return Path.home() / ".config"


def app_dir() -> Path:
    """Main data folder. FRAMETRIGGER_HOME overrides it (used by tests)."""
    override = os.environ.get("FRAMETRIGGER_HOME")
    path = Path(override) if override else _base() / "FrameTrigger"
    path.mkdir(parents=True, exist_ok=True)
    return path


def legacy_dir() -> Path:
    """Folder used by the old Ult Trigger 0.1/0.2 (read only, never modified)."""
    override = os.environ.get("FRAMETRIGGER_LEGACY_HOME")
    return Path(override) if override else _base() / "UltTrigger"


def sub(name: str) -> Path:
    path = app_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def setups_dir() -> Path:
    return sub("setups")


def backups_dir() -> Path:
    return sub("backups")


def official_dir() -> Path:
    return sub("official")


def cache_dir() -> Path:
    return sub("cache")


def logs_dir() -> Path:
    return sub("logs")


def settings_file() -> Path:
    return app_dir() / "settings.json"


def attempts_file() -> Path:
    return app_dir() / "attempts.jsonl"


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write a file so it is never left half-written (temp file + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))
