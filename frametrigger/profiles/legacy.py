"""Reading data from the old Ult Trigger 0.1 / 0.2 (READ ONLY: nothing there is ever changed).

* `.ultprofile` files: JSON ``{"app": "UltTrigger", "format": 1 | 2, ...}``.
  Format 1 (0.1) only knows the cue; format 2 (0.2) can hold a stun bar and a cue,
  which become one setup each.
* ``<legacy_dir>/settings.json``: 0.2's settings (same keys as `LEGACY_DEFAULTS`),
  turned into setups once by `migrate_legacy_settings`.

Values are cleaned the way 0.2 itself did (`clean_config`: clamp numbers, drop bad
choices) and then checked strictly like any other setup.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from ..services import paths
from .errors import NOT_A_SETUP, SetupError
from .model import IMAGE_LIMITS, TEXT_LIMITS, Setup, SetupBundle, now_iso
from .validate import (
    IMAGE_LABELS,
    MAX_IMAGE_BYTES,
    NOTE_LIMIT,
    parse_json,
    strip_control,
    validate_bundle,
    validate_image,
)

if TYPE_CHECKING:
    from .store import SetupStore

log = logging.getLogger(__name__)

MAX_LEGACY_BYTES = 10 * 1024 * 1024
MIGRATION_MARKER = "migrated_from_ulttrigger.json"
DEFAULT_SCREEN = [1920, 1080]
BAR_SETUP_NAME = "Stun bar (from Ult Trigger 0.2)"
CUE_SETUP_NAME = "Cue (from Ult Trigger 0.2)"
PREF_KEYS = ("key", "beeps", "beep_gap_ms", "flash", "cooldown_ms", "toggle_hotkey",
             "snapshot_hotkey")
SCREEN_NOTE = "The old profile didn't say its screen size, so 1920x1080 was assumed."

# --- copied from ult_trigger.py 0.2 (DEFAULTS, PROFILE_KEYS, LIMITS, CHOICES)
LEGACY_DEFAULTS: dict[str, Any] = {
    "watch": "Bar", "mode": "Assist", "key": "R", "hold_ms": 50, "beeps": 3,
    "beep_gap_ms": 300, "flash": True, "cooldown_ms": 2000, "toggle_hotkey": "F8",
    "snapshot_hotkey": "F9", "keep_on_top": False, "screen": None, "profile_note": "",
    "delay_ms": 0, "threshold": 0.85, "match_mode": "Shape", "confirm_frames": 2,
    "wait_disappear": True, "region": None, "reference": None, "bar_marker": None,
    "bar_track": None, "bar_track_img": None, "bar_target_x": None, "bar_offset_ms": 0,
    "bar_min_score": 0.6,
}
PROFILE_KEYS_V1 = ["region", "screen", "reference", "match_mode", "threshold",
                   "confirm_frames", "wait_disappear", "cooldown_ms", "delay_ms",
                   "beeps", "beep_gap_ms", "profile_note"]
PROFILE_KEYS_V2 = ["watch", "screen", "profile_note", "cooldown_ms", "beeps", "beep_gap_ms",
                   "region", "reference", "match_mode", "threshold", "confirm_frames",
                   "wait_disappear", "delay_ms", "bar_marker", "bar_track", "bar_track_img",
                   "bar_target_x", "bar_offset_ms", "bar_min_score"]
LEGACY_LIMITS = {
    "hold_ms": (int, 10, 1000), "delay_ms": (int, 0, 60000), "beeps": (int, 1, 5),
    "beep_gap_ms": (int, 150, 2000), "threshold": (float, 0.3, 0.999),
    "confirm_frames": (int, 1, 20), "cooldown_ms": (int, 0, 600000),
    "bar_offset_ms": (int, -2000, 2000), "bar_min_score": (float, 0.3, 0.99),
    "bar_target_x": (int, -100000, 100000),
}
_VK_NAMES = ([chr(c) for c in range(ord("A"), ord("Z") + 1)] + [str(d) for d in range(10)]
             + [f"F{i}" for i in range(1, 13)] + [f"Num {d}" for d in range(10)]
             + ["Space", "Tab", "Enter", "Shift", "Ctrl", "Alt", "Esc", "Backspace",
                "Caps Lock", "Pause", "Scroll Lock", "Up", "Down", "Left", "Right", "Insert",
                "Delete", "Home", "End", "Page Up", "Page Down", "`", "-", "=", "[", "]",
                ";", "'", ",", ".", "/", "\\"])
KEY_CHOICES = _VK_NAMES + ["Mouse Left", "Mouse Right", "Mouse Middle", "Mouse 4", "Mouse 5"]
HOTKEY_CHOICES = [f"F{i}" for i in range(1, 13)] + [
    "Insert", "Home", "End", "Page Up", "Page Down", "Pause", "Scroll Lock", "Mouse 4", "Mouse 5"]
LEGACY_CHOICES = {"watch": ["Bar", "Cue"], "mode": ["Assist", "Auto"], "key": KEY_CHOICES,
                  "match_mode": ["Shape", "Color", "Shape + Color"],
                  "toggle_hotkey": HOTKEY_CHOICES, "snapshot_hotkey": HOTKEY_CHOICES}
_BOOL_KEYS = ("flash", "keep_on_top", "wait_disappear")


def clean_legacy_config(raw: dict) -> dict:
    """Same rules as 0.2's clean_config(raw, DEFAULTS), plus type checks for flags."""
    cfg = dict(LEGACY_DEFAULTS)
    for k, v in raw.items():
        if k not in LEGACY_DEFAULTS:
            continue
        if k in LEGACY_LIMITS:
            kind, lo, hi = LEGACY_LIMITS[k]
            if v is None and k == "bar_target_x":
                cfg[k] = None
                continue
            try:
                v = min(hi, max(lo, kind(v)))
            except (TypeError, ValueError, OverflowError):
                continue
        elif k in LEGACY_CHOICES:
            if not isinstance(v, str) or v not in LEGACY_CHOICES[k]:
                continue
        elif k in _BOOL_KEYS and not isinstance(v, bool):
            continue
        cfg[k] = v
    return cfg


# ------------------------------------------------------------------ conversion

def _png(b64: Any, name: str) -> bytes:
    """A 0.2 base64 picture -> clean PNG bytes for slot `name` (re-encoded, checked)."""
    label = IMAGE_LABELS[name]
    if not isinstance(b64, str) or not b64:
        raise SetupError(f"The {label} picture is missing.", f"{name}: no data")
    try:
        raw = base64.b64decode(b64)
    except (binascii.Error, ValueError) as e:
        raise SetupError(f"The {label} picture is damaged.", f"{name}: {e}")
    if len(raw) > MAX_IMAGE_BYTES:
        raise SetupError(f"The {label} picture is too big.", f"{name}: {len(raw)} bytes")
    max_w, max_h = IMAGE_LIMITS[name]
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as im:
            if im.width > max_w or im.height > max_h:  # checked before decoding pixels
                raise SetupError(f"The {label} picture is too big.",
                                 f"{name}: {im.width}x{im.height}")
            rgb = im.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, "PNG")
    except SetupError:
        raise
    except Exception as e:
        raise SetupError(f"The {label} picture is damaged.", f"{name}: {type(e).__name__}: {e}")
    data = buf.getvalue()
    validate_image(name, data)
    return data


def _rect(value: Any, what: str) -> list[int]:
    error = SetupError(f"The {what} area in this old profile is damaged.",
                       f"rect {value!r}"[:200])
    if (not isinstance(value, list) or len(value) != 4
            or not all(type(v) in (int, float) for v in value)):
        raise error
    try:
        return [round(v) for v in value]
    except (ValueError, OverflowError):
        raise error


def _screen(value: Any) -> list[int] | None:
    if (isinstance(value, list) and len(value) == 2
            and all(type(v) in (int, float) and v == v and abs(v) < 1e6 for v in value)):
        return [round(v) for v in value]
    return None


def _note(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return strip_control(value, allow_newlines=True)[: TEXT_LIMITS["description"]]


def has_bar(cfg: dict) -> bool:
    return bool(cfg.get("bar_marker") and cfg.get("bar_track")
                and cfg.get("bar_target_x") is not None)


def has_cue(cfg: dict) -> bool:
    return bool(cfg.get("reference") and cfg.get("region"))


def _base(cfg: dict, name: str, kind: str, mode: str) -> dict:
    screen = _screen(cfg.get("screen"))
    note = ""
    if screen is None:
        screen, note = list(DEFAULT_SCREEN), SCREEN_NOTE
    return {"name": name, "mode": mode, "screen": screen,
            "description": _note(cfg["profile_note"]),
            "source": {"kind": kind, "note": note[:NOTE_LIMIT]}}


def bar_bundle(cfg: dict, name: str, kind: str) -> SetupBundle:
    """Stun bar part of a cleaned 0.2 config -> a 'bar' setup."""
    d = _base(cfg, name, kind, "bar")
    d["region"] = _rect(cfg["bar_track"], "stun bar")
    d["bar"] = {"target_x": cfg["bar_target_x"], "min_score": cfg["bar_min_score"]}
    d["timing"] = {"shift_ms": cfg["bar_offset_ms"], "cooldown_ms": cfg["cooldown_ms"]}
    images = {"marker.png": _png(cfg["bar_marker"], "marker.png"),
              "track.png": _png(cfg["bar_track_img"], "track.png")}
    return validate_bundle(SetupBundle(setup=d, images=images))


def cue_bundle(cfg: dict, name: str, kind: str) -> SetupBundle:
    """Cue part of a cleaned 0.1/0.2 config -> a 'cue' setup."""
    d = _base(cfg, name, kind, "cue")
    d["region"] = _rect(cfg["region"], "cue")
    d["cue"] = {"threshold": cfg["threshold"], "match_mode": cfg["match_mode"],
                "confirm_frames": cfg["confirm_frames"], "wait_disappear": cfg["wait_disappear"]}
    d["timing"] = {"cue_delay_ms": cfg["delay_ms"], "cooldown_ms": cfg["cooldown_ms"]}
    images = {"cue.png": _png(cfg["reference"], "cue.png")}
    return validate_bundle(SetupBundle(setup=d, images=images))


def _convert(cfg: dict, names: dict[str, str], kind: str) -> tuple[list[tuple[str, SetupBundle]],
                                                                   list[SetupError]]:
    """Both parts of a cleaned config; the part matching `watch` comes first."""
    order = ["bar", "cue"] if cfg.get("watch", "Bar") == "Bar" else ["cue", "bar"]
    makers = {"bar": (has_bar, bar_bundle), "cue": (has_cue, cue_bundle)}
    done, errors = [], []
    for mode in order:
        present, make = makers[mode]
        if not present(cfg):
            continue
        try:
            done.append((mode, make(cfg, names[mode], kind)))
        except SetupError as e:
            log.warning("Couldn't convert the old %s setup: %s (%s)", mode, e, e.detail)
            errors.append(e)
    return done, errors


def _read_json_file(path: Path, what: str) -> Any:
    try:
        size = path.stat().st_size
        if size > MAX_LEGACY_BYTES:
            raise SetupError(f"This {what} file is too big.", f"{path}: {size} bytes")
        with open(path, "rb") as f:
            data = f.read(MAX_LEGACY_BYTES + 1)
    except OSError as e:
        raise SetupError("This file couldn't be opened.", f"{path}: {e}")
    return parse_json(data, MAX_LEGACY_BYTES, what)


def _profile_name(stem: str, kind_label: str) -> str:
    stem = strip_control(stem).strip()
    suffix = f" ({kind_label})"
    stem = stem[: TEXT_LIMITS["name"] - len(suffix)].rstrip() or "Ult Trigger profile"
    return stem + suffix


def read_ultprofile(path: Path) -> list[SetupBundle]:
    """An old .ultprofile file -> one checked bundle per configured part (not saved)."""
    path = Path(path)
    data = _read_json_file(path, "profile")
    if not isinstance(data, dict) or data.get("app") != "UltTrigger":
        raise SetupError(NOT_A_SETUP, "not an UltTrigger profile")
    fmt = data.get("format")
    if type(fmt) is int and fmt > 2:
        raise SetupError("This profile was made with a newer Ult Trigger and can't be read.",
                         f"format {fmt}")
    if fmt not in (1, 2) or type(fmt) is not int:
        raise SetupError(NOT_A_SETUP, f"format {fmt!r}"[:100])
    keys = PROFILE_KEYS_V1 if fmt == 1 else PROFILE_KEYS_V2  # format 1 = cue only
    cfg = clean_legacy_config({k: data[k] for k in keys if k in data})
    if fmt == 1:
        cfg["watch"] = "Cue"
    names = {"bar": _profile_name(path.stem, "stun bar"), "cue": _profile_name(path.stem, "cue")}
    done, errors = _convert(cfg, names, "imported")
    if not done:
        if errors:
            raise errors[0]
        raise SetupError("This old profile doesn't have a stun bar or cue set up.", "empty")
    return [b for _, b in done]


def migrate_legacy_settings(store: "SetupStore") -> tuple[list[Setup], dict]:
    """Turn Ult Trigger 0.2's settings into setups, once.

    Returns (new setups, app preferences {key, beeps, beep_gap_ms, flash, cooldown_ms,
    toggle_hotkey, snapshot_hotkey}). Returns ([], {}) when there is nothing to do or it
    already ran. The legacy folder is only read, never written.
    The new setup matching the old "watch" choice becomes active, unless a setup is
    already active.
    """
    marker = paths.app_dir() / MIGRATION_MARKER
    if marker.exists():
        return [], {}
    settings = paths.legacy_dir() / "settings.json"
    if not settings.is_file():
        return [], {}
    record: dict[str, Any] = {"migrated": now_iso(), "from": str(settings), "setups": [],
                              "errors": []}
    try:
        raw = _read_json_file(settings, "settings")
        if not isinstance(raw, dict):
            raise SetupError("The old settings file is damaged.", "not an object")
    except SetupError as e:
        log.warning("Old Ult Trigger settings can't be read: %s (%s)", e, e.detail)
        record["errors"].append(str(e))
        paths.atomic_write_text(marker, json.dumps(record, indent=1))
        return [], {}

    cfg = clean_legacy_config(raw)
    prefs = {k: cfg[k] for k in PREF_KEYS}
    done, errors = _convert(cfg, {"bar": BAR_SETUP_NAME, "cue": CUE_SETUP_NAME}, "migrated")
    created: dict[str, Setup] = {}
    for mode, bundle in done:
        try:
            created[mode] = store.create(bundle)
        except (SetupError, OSError) as e:
            log.warning("Couldn't save the migrated %s setup: %s", mode, e)
            errors.append(SetupError(str(e)))
    if created and store.get_active_id() is None:
        want = "cue" if cfg["watch"] == "Cue" else "bar"
        active = created.get(want) or next(iter(created.values()))
        store.set_active_id(active.id)
    record["setups"] = [s.id for s in created.values()]
    record["errors"] = [str(e) for e in errors]
    paths.atomic_write_text(marker, json.dumps(record, indent=1))
    return list(created.values()), prefs
