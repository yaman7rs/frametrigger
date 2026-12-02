"""App preferences (personal; never part of a shared setup)."""

from __future__ import annotations

import json

from frametrigger.core.keys import HOTKEY_CHOICES, KEY_CHOICES
from frametrigger.services import paths

DEFAULTS = {
    "action": "assist",         # "assist": beeps, you press. "auto": FrameTrigger presses your ult key
    "hold_ms": 50,              # auto: how long the key is held down
    "beeps": 3, "beep_gap_ms": 300, "flash": True, "sound": True, "volume": 80,
    "offset_ms": 0,             # from "Find my timing": your own delay (headphones, habit)
    "practice_key": "R",        # the ult key, only READ to tell you how early/late you pressed
    "toggle_hotkey": "F8", "setup_hotkey": "F9",
    "keep_on_top": False, "appearance": "dark", "level": "simple",
    "catalog_url": "", "check_updates": False, "onboarded": False,
    "update_url": "",           # advanced: where app updates come from (release builds set it themselves)
    "auto_update_check": False, # ask GitHub for a newer version when FrameTrigger starts
}
LIMITS = {"hold_ms": (10, 500), "beeps": (1, 5), "beep_gap_ms": (150, 2000), "volume": (0, 100), "offset_ms": (-500, 500)}
CHOICES = {"action": ["assist", "auto"], "practice_key": KEY_CHOICES + [""], "toggle_hotkey": HOTKEY_CHOICES,
           "setup_hotkey": HOTKEY_CHOICES, "appearance": ["dark", "light", "system"],
           "level": ["simple", "advanced"]}


def clean(raw: dict, base: dict | None = None) -> dict:
    out = dict(base or DEFAULTS)
    for k, v in (raw or {}).items():
        if k not in DEFAULTS:
            continue
        d = DEFAULTS[k]
        if k in LIMITS:
            lo, hi = LIMITS[k]
            try:
                v = min(hi, max(lo, int(v)))
            except (TypeError, ValueError):
                continue
        elif isinstance(d, bool):
            if not isinstance(v, bool):
                continue
        elif k in CHOICES:
            if v not in CHOICES[k]:
                continue
        elif isinstance(d, str):
            if not isinstance(v, str) or len(v) > 500:
                continue
            if k in ("catalog_url", "update_url") and v and not v.startswith("https://"):
                continue
        out[k] = v
    if out["toggle_hotkey"] == out["setup_hotkey"]:
        out["setup_hotkey"] = DEFAULTS["setup_hotkey"] if out["toggle_hotkey"] != "F9" else "F10"
    return out


def load() -> dict:
    try:
        return clean(json.loads(paths.settings_file().read_text(encoding="utf-8")))
    except Exception:
        return dict(DEFAULTS)


def save(prefs: dict) -> None:
    paths.atomic_write_text(paths.settings_file(), json.dumps(clean(prefs), indent=1))
