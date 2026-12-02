import dataclasses
import io
import struct
import zlib

import pytest
from PIL import Image
from tests.profiles_helpers import (
    bar_bundle,
    bar_dict,
    cue_bundle,
    cue_dict,
    png,
    ring_bundle,
    ring_dict,
)

from frametrigger.profiles import model
from frametrigger.profiles.errors import SetupError
from frametrigger.profiles.model import Setup, SetupBundle
from frametrigger.profiles.validate import (
    SETUP_FIELDS,
    SPECS,
    validate_bundle,
    validate_image,
    validate_setup_dict,
)


def test_valid_ring_example():
    s = validate_setup_dict(ring_dict())
    assert s.mode == "ring" and s.ring.cx == 49.5 and isinstance(s.ring.cy, float)
    assert s.ring.radius == 21.0 and s.ring.segments == 5
    assert s.region == [1232, 95, 100, 100] and s.screen == [1920, 1080]
    assert len(s.id) == 32  # missing id -> new id


def test_valid_bar_and_cue():
    assert validate_setup_dict(bar_dict()).bar.target_x == 1200
    assert validate_setup_dict(cue_dict()).cue.match_mode == "Shape"


def test_specs_cover_the_whole_model():
    # If model.py gains a field, validate.py must learn it (or it would be dropped).
    for cls, spec in SPECS.items():
        assert set(spec) == {f.name for f in dataclasses.fields(cls)}, cls
    assert SETUP_FIELDS == {f.name for f in dataclasses.fields(Setup)}


def test_round_trip_through_to_dict():
    s = validate_setup_dict(ring_dict(description="hi\nthere", category="Akumu"))
    assert validate_setup_dict(s.to_dict()) == s


def test_unknown_keys_are_ignored():
    d = ring_dict(evil="x", timing={"lead_ms": 100, "zzz": 1})
    d["ring"]["extra"] = 5
    s = validate_setup_dict(d)
    assert s.timing.lead_ms == 100
    assert "evil" not in s.to_dict()


@pytest.mark.parametrize("change", [
    {"screen": ["1920", 1080]},
    {"screen": [1920.0, 1080]},
    {"screen": [True, 1080]},
    {"region": [1, 2, 3]},
    {"name": 5},
    {"timing": {"lead_ms": 1.5}},
    {"timing": {"cooldown_ms": True}},
    {"ring": {"cx": "49", "cy": 50, "radius": 21, "thickness": 4}},
    {"ring": {"cx": float("nan"), "cy": 50, "radius": 21, "thickness": 4}},
    {"cue": {"wait_disappear": 1}},
    {"source": {"kind": "personal", "official_version": "2"}},
    {"source": "personal"},
])
def test_wrong_types_rejected(change):
    d = cue_dict() if "cue" in change else ring_dict()
    d.update(change)
    with pytest.raises(SetupError):
        validate_setup_dict(d)


@pytest.mark.parametrize("change", [
    {"screen": [100, 1080]},
    {"region": [0, 0, 2, 100]},
    {"timing": {"lead_ms": 20000}},
    {"timing": {"shift_ms": -5000}},
    {"ring": {"cx": 49.5, "cy": 50, "radius": 21, "thickness": 4, "segments": 13}},
    {"ring": {"cx": 49.5, "cy": 50, "radius": 21, "thickness": 4, "hue_lo": 180}},
    {"ring": {"cx": 49.5, "cy": 50, "radius": 21, "thickness": 4, "present_min": 1.0}},
    {"ring": {"cx": 49.5, "cy": 50, "radius": 2, "thickness": 4}},
    {"ring": {"cx": 49.5, "cy": 50, "radius": 21, "thickness": 4, "target_deg": 0.5}},
])
def test_out_of_range_rejected(change):
    d = ring_dict()
    d.update(change)
    with pytest.raises(SetupError, match="out of range"):
        validate_setup_dict(d)


def test_unknown_mode_and_enums():
    with pytest.raises(SetupError, match="doesn't know"):
        validate_setup_dict(ring_dict(mode="laser"))
    d = ring_dict()
    d["ring"]["direction"] = "up"
    with pytest.raises(SetupError):
        validate_setup_dict(d)
    with pytest.raises(SetupError):
        validate_setup_dict(ring_dict(source={"kind": "hacked"}))
    c = cue_dict()
    c["cue"]["match_mode"] = "Magic"
    with pytest.raises(SetupError):
        validate_setup_dict(c)


def test_required_parts():
    for key in ("name", "mode", "screen", "region"):
        d = ring_dict()
        del d[key]
        with pytest.raises(SetupError, match="missing"):
            validate_setup_dict(d)
    with pytest.raises(SetupError, match="ring settings"):
        validate_setup_dict(ring_dict(ring=None))
    with pytest.raises(SetupError, match="stun bar settings"):
        validate_setup_dict(bar_dict(bar=None))
    with pytest.raises(SetupError, match="missing"):
        validate_setup_dict(ring_dict(ring={"cx": 1, "cy": 1, "radius": 3}))
    with pytest.raises(SetupError):
        validate_setup_dict(["not", "a", "dict"])


def test_other_mode_config_is_kept_but_not_geometry_checked():
    s = validate_setup_dict(ring_dict(bar={"target_x": 5}))
    assert s.bar.target_x == 5


def test_geometry():
    with pytest.raises(SetupError, match="bigger than the screen"):
        validate_setup_dict(ring_dict(region=[0, 0, 2000, 100]))
    with pytest.raises(SetupError, match="centre is outside"):
        validate_setup_dict(ring_dict(ring={"cx": 150, "cy": 50, "radius": 21, "thickness": 4}))
    with pytest.raises(SetupError, match="doesn't fit"):
        validate_setup_dict(ring_dict(ring={"cx": 20, "cy": 50, "radius": 21, "thickness": 4}))
    with pytest.raises(SetupError, match="doesn't fit"):
        validate_setup_dict(ring_dict(ring={"cx": 50, "cy": 50, "radius": 45, "thickness": 10}))
    # touching the edge is fine
    validate_setup_dict(ring_dict(ring={"cx": 50, "cy": 50, "radius": 45, "thickness": 5}))
    with pytest.raises(SetupError, match="ult spot"):
        validate_setup_dict(bar_dict(bar={"target_x": 1400}))
    validate_setup_dict(bar_dict(bar={"target_x": 600}))
    validate_setup_dict(bar_dict(bar={"target_x": 1300}))


def test_text_rules():
    with pytest.raises(SetupError, match="too long"):
        validate_setup_dict(ring_dict(name="x" * 61))
    with pytest.raises(SetupError, match="too long"):
        validate_setup_dict(ring_dict(description="x" * 501))
    with pytest.raises(SetupError, match="needs a name"):
        validate_setup_dict(ring_dict(name="   "))
    with pytest.raises(SetupError, match="aren't allowed"):
        validate_setup_dict(ring_dict(name="a\nb"))
    with pytest.raises(SetupError, match="aren't allowed"):
        validate_setup_dict(ring_dict(category="a\x00b"))
    assert validate_setup_dict(ring_dict(name="Gowther 🌀 é")).name == "Gowther 🌀 é"


def test_ids_and_dates_and_format():
    for bad in ("../x", "a/b", "x" * 65, "-abc", "a b", "C:", "CON", "nul", "Com1", 7):
        with pytest.raises(SetupError, match="invalid ID"):
            validate_setup_dict(ring_dict(id=bad))
    assert len(validate_setup_dict(ring_dict(id="")).id) == 32  # empty = new setup
    assert validate_setup_dict(ring_dict(id="abc-1_2")).id == "abc-1_2"
    with pytest.raises(SetupError, match="date"):
        validate_setup_dict(ring_dict(created="yesterday"))
    with pytest.raises(SetupError, match="newer FrameTrigger"):
        validate_setup_dict(ring_dict(format_version=4))
    with pytest.raises(SetupError, match="format"):
        validate_setup_dict(ring_dict(format_version=2))
    with pytest.raises(SetupError, match="invalid ID"):
        validate_setup_dict(ring_dict(source={"kind": "imported", "original_id": "../../etc"}))


# ------------------------------------------------------------------ images

def _png_claiming(w: int, h: int) -> bytes:
    """A tiny PNG whose header claims a huge picture (decompression bomb shape)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00" * 100)) + chunk(b"IEND", b""))


def test_validate_image_ok():
    validate_image("ring.png", png(100, 100))
    validate_image("track.png", png(3840, 400))
    validate_image("cue.png", png(30, 30, mode="RGBA", color=(1, 2, 3, 4)))


def test_validate_image_rejects():
    with pytest.raises(SetupError, match="doesn't use"):
        validate_image("evil.png", png())
    with pytest.raises(SetupError, match="marker picture is too big"):
        validate_image("marker.png", png(513, 10))
    with pytest.raises(SetupError, match="isn't a PNG"):
        validate_image("cue.png", b"GIF89a" + b"\x00" * 100)
    jpeg = io.BytesIO()
    Image.new("RGB", (10, 10)).save(jpeg, "JPEG")
    with pytest.raises(SetupError, match="isn't a PNG"):
        validate_image("cue.png", jpeg.getvalue())  # a JPEG renamed .png
    with pytest.raises(SetupError, match="too big"):
        validate_image("cue.png", _png_claiming(100000, 100000))
    with pytest.raises(SetupError, match="damaged"):
        validate_image("cue.png", png(50, 50)[:-30])  # cut off
    with pytest.raises(SetupError, match="damaged"):
        validate_image("cue.png", _png_claiming(50, 50))  # not enough pixel data
    with pytest.raises(SetupError):
        validate_image("cue.png", "not bytes")


def test_validate_bundle():
    for b in (ring_bundle(), bar_bundle(), cue_bundle()):
        out = validate_bundle(b)
        assert out.setup.mode == b.setup.mode and out.images == b.images
    with pytest.raises(SetupError, match="track picture is missing|stun bar picture is missing"):
        b = bar_bundle()
        del b.images["track.png"]
        validate_bundle(b)
    with pytest.raises(SetupError, match="ring picture is missing"):
        validate_bundle(SetupBundle(Setup.from_dict(ring_dict()), {"cue.png": png()}))
    with pytest.raises(SetupError, match="too big"):
        validate_bundle(SetupBundle(Setup.from_dict(ring_dict()), {"ring.png": png(600, 600)}))
    with pytest.raises(SetupError):
        validate_bundle("nope")
    # a Setup object holding bad values is caught too
    s = Setup.from_dict(ring_dict())
    s.timing.lead_ms = -5
    with pytest.raises(SetupError, match="out of range"):
        validate_bundle(SetupBundle(s, {"ring.png": png(100, 100)}))


def test_error_messages_are_plain():
    try:
        validate_setup_dict(ring_dict(timing={"lead_ms": 99999}))
    except SetupError as e:
        assert str(e) == "This setup has a setting that is out of range (lead time)."
        assert "lead_ms" in e.detail
    assert model.FORMAT_VERSION == 3
