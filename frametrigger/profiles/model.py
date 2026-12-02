"""The setup ("macro") data model, format version 3.

A setup describes WHAT to watch on screen and WHEN the player should press their
ult. It is pure data: numbers, text and PNG pictures. It never contains code.

Coordinates are physical screen pixels relative to the top-left corner of the
main (primary) monitor, exactly as in Ult Trigger 0.2.

Detection modes
---------------
ring  The boss stun circle with a gold countdown ring (Gowther / Akumu). The ring
      empties at a steady speed; the moment = when the ring reaches `target_deg`
      minus `timing.lead_ms` (the time the ult needs from key press to effect).
bar   A marker moving along a straight bar (Ult Trigger 0.2 "stun bar" mode).
cue   A picture that shows up; the moment = first sighting + timing.cue_delay_ms.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

FORMAT_VERSION = 3
MODES = ("ring", "bar", "cue")
SOURCE_KINDS = ("personal", "official", "imported", "migrated")
MATCH_MODES = ("Shape", "Color", "Shape + Color")
DIRECTIONS = ("cw", "ccw")

# Picture files a setup may carry, with their maximum size (width, height).
IMAGE_LIMITS = {
    "ring.png": (512, 512),      # ring mode: the circle area at setup time
    "marker.png": (512, 512),    # bar mode: the moving marker
    "track.png": (3840, 400),    # bar mode: the whole bar
    "cue.png": (1024, 1024),     # cue mode: the cue picture
    "preview.png": (1920, 1080),  # optional: picture shown in the library
}
REQUIRED_IMAGES = {"ring": ["ring.png"], "bar": ["marker.png", "track.png"], "cue": ["cue.png"]}

# (min, max) for every number. Anything outside is rejected on import/load.
LIMITS = {
    "screen_w": (640, 7680), "screen_h": (480, 4320),
    "region_xy": (-16384, 16384), "region_wh": (4, 3840),
    # ring
    "cx": (0.0, 3840.0), "cy": (0.0, 3840.0), "radius": (3.0, 1000.0), "thickness": (1.0, 200.0),
    "segments": (1, 12), "start_deg": (0.0, 359.999), "target_deg": (1.0, 360.0),
    "hue": (0, 179), "sat_min": (0, 255), "val_min": (0, 255), "present_min": (0.2, 0.99),
    # bar
    "target_x": (-16384, 16384), "min_score": (0.3, 0.99),
    # cue
    "threshold": (0.3, 0.999), "confirm_frames": (1, 20),
    # timing
    "lead_ms": (0, 10000), "shift_ms": (-2000, 2000), "cue_delay_ms": (0, 60000),
    "cooldown_ms": (0, 600000),
}
TEXT_LIMITS = {"name": 60, "description": 500, "category": 40}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class RingConfig:
    """Geometry of the gold countdown ring, in pixels relative to the region's top-left."""
    cx: float
    cy: float
    radius: float              # inner radius of the gold ring
    thickness: float           # ring width; gold is sampled from radius to radius+thickness
    segments: int = 5          # gaps between segments are ignored when reading
    start_deg: float = 0.0     # where the ring starts emptying (0 = 12 o'clock)
    direction: str = "cw"      # which way the empty part grows
    target_deg: float = 360.0  # 360 = the moment the ring is completely empty
    hue_lo: int = 12           # gold colour (OpenCV HSV: hue 0-179)
    hue_hi: int = 32
    sat_min: int = 90
    val_min: int = 170
    present_min: float = 0.6   # how alike the circle's centre must look to count as "shown"


@dataclass
class BarConfig:
    target_x: int              # screen x where the marker's centre should be at the moment
    min_score: float = 0.6


@dataclass
class CueConfig:
    threshold: float = 0.85
    match_mode: str = "Shape"
    confirm_frames: int = 2
    wait_disappear: bool = True


@dataclass
class Timing:
    lead_ms: int = 2060        # ring: press R this long before the ring reaches the target
    shift_ms: int = 0          # fine adjustment for every mode (minus = earlier)
    cue_delay_ms: int = 0      # cue: the moment is this long after the cue appears
    cooldown_ms: int = 2000    # wait at least this long before the next trigger


@dataclass
class Source:
    kind: str = "personal"     # personal | official | imported | migrated
    official_id: str = ""      # set when copied from an official setup
    official_version: int = 0
    original_id: str = ""      # id the setup had in the file it was imported from
    note: str = ""


@dataclass
class Setup:
    name: str
    mode: str
    screen: list[int]                    # [w, h] of the main screen it was made on
    region: list[int]                    # [x, y, w, h] watched area
    id: str = field(default_factory=new_id)
    description: str = ""
    category: str = "Gowther"
    created: str = field(default_factory=now_iso)
    modified: str = field(default_factory=now_iso)
    format_version: int = FORMAT_VERSION
    source: Source = field(default_factory=Source)
    timing: Timing = field(default_factory=Timing)
    ring: RingConfig | None = None
    bar: BarConfig | None = None
    cue: CueConfig | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Setup":
        """Build from a dict WITHOUT validation (use profiles.validate for untrusted data)."""
        d = dict(d)
        d["source"] = Source(**d.get("source") or {})
        d["timing"] = Timing(**d.get("timing") or {})
        for key, cls in (("ring", RingConfig), ("bar", BarConfig), ("cue", CueConfig)):
            d[key] = cls(**d[key]) if d.get(key) else None
        return Setup(**d)


@dataclass
class SetupBundle:
    """A setup plus its pictures (file name -> PNG bytes)."""
    setup: Setup
    images: dict[str, bytes] = field(default_factory=dict)
