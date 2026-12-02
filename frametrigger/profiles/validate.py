"""Strict checks for setups that come from disk, files or other people.

Everything a setup file contains is untrusted until it passes through here.

Rules
-----
* Types are exact: whole numbers must be JSON integers (``true``/``false`` are not
  numbers), decimals may be integers or floats (JSON doesn't tell them apart) but
  never NaN/infinity, flags must be ``true``/``false``, text must be strings.
* Every number must be inside ``model.LIMITS``, text inside ``model.TEXT_LIMITS``.
* UNKNOWN KEYS ARE IGNORED AND DROPPED (never kept, never written back). This lets a
  slightly newer app's file load in an older app; incompatible changes must bump
  ``format_version``, which is checked strictly (newer -> "please update").
* Missing keys that have a default in the model get that default; missing keys
  without one (name, mode, screen, region, ring.cx ...) are an error. A missing
  ``id`` gets a new random id.
* The config for the setup's ``mode`` (ring/bar/cue) is required. Configs for the
  other modes may be present; they are type/range checked and kept, but only the
  active mode's geometry is checked against the watched area.
* Ring geometry: the centre must be inside the watched area and the outer circle
  (radius + thickness) must fit inside it, with 1 px of slack for rounding.
* Setup ids are used as folder names, so they must match ``ID_RE`` and must not be a
  reserved Windows name (CON, NUL, ...). A missing/empty id gets a new random id.
"""

from __future__ import annotations

import dataclasses
import io
import json
import math
import re
import struct
from datetime import datetime, timezone
from typing import Any

from PIL import Image

from .errors import NEWER_APP, SetupError
from .model import (
    DIRECTIONS,
    FORMAT_VERSION,
    IMAGE_LIMITS,
    LIMITS,
    MATCH_MODES,
    MODES,
    REQUIRED_IMAGES,
    SOURCE_KINDS,
    TEXT_LIMITS,
    BarConfig,
    CueConfig,
    RingConfig,
    Setup,
    SetupBundle,
    Source,
    Timing,
    new_id,
)

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
# Names Windows won't allow as a folder name.
_WINDOWS_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)),
                               *(f"LPT{i}" for i in range(10))})
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_JSON_BYTES = 256 * 1024
NOTE_LIMIT = 500
DATE_LIMIT = 40
MAX_OFFICIAL_VERSION = 1_000_000
RING_SLACK_PX = 1.0

IMAGE_LABELS = {
    "ring.png": "ring",
    "marker.png": "marker",
    "track.png": "stun bar",
    "cue.png": "cue",
    "preview.png": "preview",
}
MODE_LABELS = {"ring": "ring", "bar": "stun bar", "cue": "cue"}

# Plain words for each setting, used in error messages.
_LABELS = {
    "name": "name", "mode": "type", "screen": "screen size", "region": "watched area",
    "description": "description", "category": "category", "id": "ID",
    "created": "date", "modified": "date", "format_version": "format",
    "cx": "ring centre", "cy": "ring centre", "radius": "ring size",
    "thickness": "ring thickness", "segments": "ring segments", "start_deg": "ring start",
    "direction": "ring direction", "target_deg": "ring target", "hue_lo": "ring colour",
    "hue_hi": "ring colour", "sat_min": "ring colour", "val_min": "ring colour",
    "present_min": "ring sensitivity", "target_x": "ult spot", "min_score": "marker sensitivity",
    "threshold": "cue sensitivity", "match_mode": "match type", "confirm_frames": "confirm frames",
    "wait_disappear": "wait for the cue to go away", "lead_ms": "lead time",
    "shift_ms": "timing shift", "cue_delay_ms": "cue delay", "cooldown_ms": "cooldown",
    "kind": "source", "official_id": "source", "official_version": "source",
    "original_id": "source", "note": "note",
}

# field -> (kind, argument). kinds: int/float (argument = LIMITS key or (lo, hi)),
# bool, enum (argument = choices), text (argument = max length), optid.
_RING_SPEC = {
    "cx": ("float", "cx"), "cy": ("float", "cy"), "radius": ("float", "radius"),
    "thickness": ("float", "thickness"), "segments": ("int", "segments"),
    "start_deg": ("float", "start_deg"), "direction": ("enum", DIRECTIONS),
    "target_deg": ("float", "target_deg"), "hue_lo": ("int", "hue"), "hue_hi": ("int", "hue"),
    "sat_min": ("int", "sat_min"), "val_min": ("int", "val_min"),
    "present_min": ("float", "present_min"),
}
_BAR_SPEC = {"target_x": ("int", "target_x"), "min_score": ("float", "min_score")}
_CUE_SPEC = {
    "threshold": ("float", "threshold"), "match_mode": ("enum", MATCH_MODES),
    "confirm_frames": ("int", "confirm_frames"), "wait_disappear": ("bool", None),
}
_TIMING_SPEC = {k: ("int", k) for k in ("lead_ms", "shift_ms", "cue_delay_ms", "cooldown_ms")}
_SOURCE_SPEC = {
    "kind": ("enum", SOURCE_KINDS), "official_id": ("optid", None),
    "official_version": ("int", (0, MAX_OFFICIAL_VERSION)), "original_id": ("optid", None),
    "note": ("text", NOTE_LIMIT),
}
SPECS = {RingConfig: _RING_SPEC, BarConfig: _BAR_SPEC, CueConfig: _CUE_SPEC,
         Timing: _TIMING_SPEC, Source: _SOURCE_SPEC}
SETUP_FIELDS = {"name", "mode", "screen", "region", "id", "description", "category", "created",
                "modified", "format_version", "source", "timing", "ring", "bar", "cue"}


def _label(field: str) -> str:
    return _LABELS.get(field, field.replace("_", " "))


def _bad(field: str, where: str, detail: str = "") -> SetupError:
    return SetupError(f"This setup has a setting with the wrong kind of value ({_label(field)}).",
                      f"{where}{field}: {detail}")


def _range(field: str, where: str, value: Any) -> SetupError:
    return SetupError(f"This setup has a setting that is out of range ({_label(field)}).",
                      f"{where}{field} = {value!r}")


def _bounds(arg) -> tuple:
    return LIMITS[arg] if isinstance(arg, str) else arg


def check_int(value: Any, arg, field: str, where: str = "") -> int:
    if type(value) is not int:
        raise _bad(field, where, f"expected a whole number, got {type(value).__name__}")
    lo, hi = _bounds(arg)
    if not lo <= value <= hi:
        raise _range(field, where, value)
    return value


def check_float(value: Any, arg, field: str, where: str = "") -> float:
    if type(value) not in (int, float):
        raise _bad(field, where, f"expected a number, got {type(value).__name__}")
    value = float(value)
    lo, hi = _bounds(arg)
    if not math.isfinite(value) or not lo <= value <= hi:
        raise _range(field, where, value)
    return value


_LINE_SEPARATORS = (chr(0x2028), chr(0x2029))


def _is_control(ch: str, allow_newlines: bool) -> bool:
    if allow_newlines and ch in "\n\t":
        return False
    o = ord(ch)
    return o < 32 or 0x7F <= o < 0xA0 or ch in _LINE_SEPARATORS


def _has_control(text: str, allow_newlines: bool) -> bool:
    return any(_is_control(ch, allow_newlines) for ch in text)


def strip_control(text: str, allow_newlines: bool = False) -> str:
    """Remove characters `check_text` would refuse (for text from old files)."""
    return "".join(ch for ch in text if not _is_control(ch, allow_newlines))


def check_text(value: Any, limit: int, field: str, where: str = "",
               allow_newlines: bool = False) -> str:
    if not isinstance(value, str):
        raise _bad(field, where, "expected text")
    if len(value) > limit:
        raise SetupError(f"The {_label(field)} is too long (at most {limit} characters).",
                         f"{where}{field}: {len(value)} chars")
    if _has_control(value, allow_newlines):
        raise SetupError(f"The {_label(field)} contains characters that aren't allowed.",
                         f"{where}{field}")
    return value


def is_valid_id(value: Any) -> bool:
    """Safe to use as a folder name on every OS."""
    return (isinstance(value, str) and bool(ID_RE.match(value))
            and value.upper() not in _WINDOWS_RESERVED)


def check_id(value: Any, field: str = "id", where: str = "") -> str:
    if not is_valid_id(value):
        raise SetupError("This setup has an invalid ID.", f"{where}{field} = {value!r}"[:200])
    return value


def _check_field(spec: tuple, value: Any, field: str, where: str) -> Any:
    kind, arg = spec
    if kind == "int":
        return check_int(value, arg, field, where)
    if kind == "float":
        return check_float(value, arg, field, where)
    if kind == "bool":
        if type(value) is not bool:
            raise _bad(field, where, "expected true/false")
        return value
    if kind == "enum":
        if not isinstance(value, str):
            raise _bad(field, where, "expected text")
        if value not in arg:
            raise SetupError(f"This setup has a setting this app doesn't know ({_label(field)}).",
                             f"{where}{field} = {value!r}"[:200])
        return value
    if kind == "text":
        return check_text(value, arg, field, where, allow_newlines=True)
    if kind == "optid":
        if value == "":
            return value
        return check_id(value, field, where)
    raise AssertionError(kind)


def _build(cls, raw: Any, where: str):
    """Make a model dataclass from untrusted data. Unknown keys are dropped."""
    if not isinstance(raw, dict):
        raise SetupError("This setup is damaged.", f"{where.rstrip('.')}: expected an object")
    spec = SPECS[cls]
    values = {}
    for f in dataclasses.fields(cls):
        if f.name not in raw:
            if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                raise SetupError(f"This setup is missing a setting ({_label(f.name)}).",
                                 f"{where}{f.name} missing")
            continue
        values[f.name] = _check_field(spec[f.name], raw[f.name], f.name, where)
    return cls(**values)


def _int_list(value: Any, n: int, keys: tuple[str, ...], field: str) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != n:
        raise _bad(field, "", f"expected {n} numbers")
    return [check_int(v, k, field) for v, k in zip(value, keys)]


def _check_date(value: Any, field: str) -> str:
    check_text(value, DATE_LIMIT, field)
    parse_date(value, field)
    return value


def parse_date(value: str, field: str = "date") -> datetime:
    """ISO date -> aware datetime (no zone = UTC)."""
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise SetupError("This setup has a date that can't be read.", f"{field} = {value!r}"[:200])
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def validate_setup_dict(d: dict) -> Setup:
    """Check an untrusted setup dict and return a clean `Setup` (see module notes)."""
    if not isinstance(d, dict):
        raise SetupError("This setup is damaged.", "setup: expected an object")
    fmt = d.get("format_version", FORMAT_VERSION)
    if type(fmt) is not int:
        raise _bad("format_version", "")
    if fmt > FORMAT_VERSION:
        raise SetupError(NEWER_APP, f"format_version = {fmt}")
    if fmt != FORMAT_VERSION:
        raise SetupError("This setup's format isn't supported.", f"format_version = {fmt}")

    for key in ("name", "mode", "screen", "region"):
        if key not in d:
            raise SetupError(f"This setup is missing a setting ({_label(key)}).", f"{key} missing")
    name = check_text(d["name"], TEXT_LIMITS["name"], "name")
    if not name.strip():
        raise SetupError("The setup needs a name.", "empty name")
    mode = _check_field(("enum", MODES), d["mode"], "mode", "")
    screen = _int_list(d["screen"], 2, ("screen_w", "screen_h"), "screen")
    region = _int_list(d["region"], 4, ("region_xy", "region_xy", "region_wh", "region_wh"),
                       "region")
    kwargs: dict[str, Any] = {
        "name": name, "mode": mode, "screen": screen, "region": region,
        # A missing or empty id means "new setup": it gets a fresh id.
        "id": check_id(d["id"]) if d.get("id") not in (None, "") else new_id(),
        "format_version": fmt,
    }
    if "description" in d:
        kwargs["description"] = check_text(d["description"], TEXT_LIMITS["description"],
                                           "description", allow_newlines=True)
    if "category" in d:
        kwargs["category"] = check_text(d["category"], TEXT_LIMITS["category"], "category")
    for key in ("created", "modified"):
        if key in d:
            kwargs[key] = _check_date(d[key], key)
    if d.get("source") is not None:
        kwargs["source"] = _build(Source, d["source"], "source.")
    if d.get("timing") is not None:
        kwargs["timing"] = _build(Timing, d["timing"], "timing.")
    for key, cls in (("ring", RingConfig), ("bar", BarConfig), ("cue", CueConfig)):
        if d.get(key) is not None:
            kwargs[key] = _build(cls, d[key], f"{key}.")
    setup = Setup(**kwargs)
    _check_geometry(setup)
    return setup


def _check_geometry(s: Setup) -> None:
    sw, sh = s.screen
    x, _y, w, h = s.region
    if w > sw or h > sh:
        raise SetupError("The watched area is bigger than the screen.",
                         f"region {s.region} screen {s.screen}")
    cfg = getattr(s, s.mode)
    if cfg is None:
        raise SetupError(f"This setup is missing its {MODE_LABELS[s.mode]} settings.",
                         f"{s.mode} config missing")
    if s.mode == "ring":
        r = s.ring
        if not (0 <= r.cx <= w and 0 <= r.cy <= h):
            raise SetupError("The ring's centre is outside the watched area.",
                             f"cx={r.cx} cy={r.cy} region {s.region}")
        outer = r.radius + r.thickness
        if (r.cx - outer < -RING_SLACK_PX or r.cx + outer > w + RING_SLACK_PX
                or r.cy - outer < -RING_SLACK_PX or r.cy + outer > h + RING_SLACK_PX):
            raise SetupError("The ring doesn't fit inside the watched area.",
                             f"ring {r} region {s.region}")
    elif s.mode == "bar":
        if not x <= s.bar.target_x <= x + w:
            raise SetupError("The ult spot is outside the stun bar.",
                             f"target_x={s.bar.target_x} region {s.region}")


def validate_image(name: str, data: bytes) -> None:
    """Check that `data` is a safe, sane PNG for picture slot `name`."""
    if name not in IMAGE_LIMITS:
        raise SetupError("This setup contains a picture this app doesn't use.",
                         f"image name {name!r}"[:200])
    label = IMAGE_LABELS.get(name, name)
    if not isinstance(data, (bytes, bytearray)):
        raise SetupError(f"The {label} picture is damaged.", "not bytes")
    if len(data) > MAX_IMAGE_BYTES:
        raise SetupError(f"The {label} picture is too big.", f"{len(data)} bytes")
    if not data.startswith(PNG_SIGNATURE):
        raise SetupError(f"The {label} picture isn't a PNG picture.", "bad signature")
    # Read the size from the header ourselves BEFORE Pillow decodes anything, so a
    # tiny file claiming a huge picture (decompression bomb) never gets decoded.
    if len(data) < 33 or data[12:16] != b"IHDR":
        raise SetupError(f"The {label} picture is damaged.", "no IHDR")
    width, height = struct.unpack(">II", data[16:24])
    max_w, max_h = IMAGE_LIMITS[name]
    if width == 0 or height == 0:
        raise SetupError(f"The {label} picture is damaged.", "zero size")
    if width > max_w or height > max_h:
        raise SetupError(f"The {label} picture is too big.",
                         f"{width}x{height} > {max_w}x{max_h}")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
            if im.size != (width, height):
                raise SetupError(f"The {label} picture is damaged.", "size mismatch")
            if getattr(im, "n_frames", 1) != 1:
                raise SetupError(f"The {label} picture can't be a moving picture.", "APNG")
            im.verify()
        with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
            im.load()  # decode every pixel: catches cut-off or corrupt data
    except SetupError:
        raise
    except Exception as e:  # Pillow raises many kinds of errors for bad data
        raise SetupError(f"The {label} picture is damaged.", f"{type(e).__name__}: {e}"[:300])


def validate_bundle(bundle: SetupBundle) -> SetupBundle:
    """Check a setup and its pictures (incl. the pictures its mode needs)."""
    if not isinstance(bundle, SetupBundle):
        raise SetupError("This setup is damaged.", f"not a SetupBundle: {type(bundle).__name__}")
    raw = bundle.setup
    if isinstance(raw, Setup):
        try:
            raw = raw.to_dict()
        except Exception as e:
            raise SetupError("This setup is damaged.", f"to_dict failed: {e}"[:300])
    setup = validate_setup_dict(raw)
    images = bundle.images
    if not isinstance(images, dict):
        raise SetupError("This setup is damaged.", "images is not a dict")
    clean: dict[str, bytes] = {}
    for name, data in images.items():
        if not isinstance(name, str):
            raise SetupError("This setup contains a picture this app doesn't use.", "name type")
        validate_image(name, data)
        clean[name] = bytes(data)
    for name in REQUIRED_IMAGES[setup.mode]:
        if name not in clean:
            raise SetupError(f"The {IMAGE_LABELS[name]} picture is missing.", f"{name} missing")
    return SetupBundle(setup=setup, images=clean)


def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"duplicate key {k!r}")
        out[k] = v
    return out


def _no_constant(name):
    raise ValueError(f"{name} is not allowed")


def parse_json(data: bytes, limit: int = MAX_JSON_BYTES, what: str = "setup") -> Any:
    """Parse untrusted JSON: size-capped, UTF-8, no duplicate keys, no NaN/Infinity."""
    if len(data) > limit:
        raise SetupError(f"This {what} file is too big.", f"{len(data)} > {limit} bytes")
    try:
        text = data.decode("utf-8-sig")
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise SetupError(f"This {what} file is damaged.", f"bad JSON: {e}"[:300])


def dump_setup_json(setup: Setup) -> bytes:
    return json.dumps(setup.to_dict(), indent=1, ensure_ascii=False).encode("utf-8")
