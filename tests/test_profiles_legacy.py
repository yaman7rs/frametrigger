import base64
import io
import json
import os

import pytest
from PIL import Image

from frametrigger.profiles.errors import SetupError
from frametrigger.profiles.legacy import (
    BAR_SETUP_NAME,
    CUE_SETUP_NAME,
    LEGACY_DEFAULTS,
    MIGRATION_MARKER,
    PROFILE_KEYS_V1,
    PROFILE_KEYS_V2,
    migrate_legacy_settings,
    read_ultprofile,
)
from frametrigger.profiles.store import SetupStore
from frametrigger.services import paths
from tests.profiles_helpers import b64png, home  # noqa: F401


def v02_config(**over) -> dict:
    """A config dict the way Ult Trigger 0.2 kept it (DEFAULTS + a finished setup)."""
    cfg = dict(LEGACY_DEFAULTS)
    cfg.update({
        "screen": [2560, 1440], "profile_note": "Gowther stun, R at the swirl",
        "cooldown_ms": 3000, "beeps": 4, "beep_gap_ms": 250, "key": "T", "flash": False,
        "toggle_hotkey": "F7", "snapshot_hotkey": "F10",
        # cue
        "region": [100, 200, 64, 48], "reference": b64png(64, 48), "threshold": 0.9,
        "match_mode": "Color", "confirm_frames": 3, "wait_disappear": False, "delay_ms": 450,
        # stun bar
        "bar_marker": b64png(24, 24), "bar_track": [800, 1200, 900, 40],
        "bar_track_img": b64png(900, 40), "bar_target_x": 1500, "bar_offset_ms": -35,
        "bar_min_score": 0.7,
    })
    cfg.update(over)
    return cfg


def write_profile(path, fmt: int, cfg: dict) -> None:
    keys = PROFILE_KEYS_V1 if fmt == 1 else PROFILE_KEYS_V2
    data = {"app": "UltTrigger", "format": fmt, **{k: cfg[k] for k in keys}}
    with open(path, "w", encoding="utf-8") as f:  # exactly like 0.1/0.2 export_profile
        json.dump(data, f, indent=1)


def test_format1_cue_only(tmp_path):
    p = tmp_path / "boss cue.ultprofile"
    write_profile(p, 1, v02_config())
    (b,) = read_ultprofile(p)
    s = b.setup
    assert s.mode == "cue" and s.name == "boss cue (cue)"
    assert s.region == [100, 200, 64, 48] and s.screen == [2560, 1440]
    assert s.cue.threshold == 0.9 and s.cue.match_mode == "Color"
    assert s.cue.confirm_frames == 3 and s.cue.wait_disappear is False
    assert s.timing.cue_delay_ms == 450 and s.timing.cooldown_ms == 3000
    assert s.description == "Gowther stun, R at the swirl"
    with Image.open(io.BytesIO(b.images["cue.png"])) as im:
        assert im.format == "PNG" and im.size == (64, 48)


def test_format1_ignores_bar_keys(tmp_path):
    p = tmp_path / "x.ultprofile"
    cfg = v02_config()
    data = {"app": "UltTrigger", "format": 1, **{k: cfg[k] for k in PROFILE_KEYS_V2}}
    p.write_text(json.dumps(data))
    assert [b.setup.mode for b in read_ultprofile(p)] == ["cue"]


def test_format2_both_parts(tmp_path):
    p = tmp_path / "gowther.ultprofile"
    write_profile(p, 2, v02_config(watch="Bar"))
    bundles = read_ultprofile(p)
    assert [b.setup.mode for b in bundles] == ["bar", "cue"]
    bar = bundles[0]
    s = bar.setup
    assert s.name == "gowther (stun bar)"
    assert s.region == [800, 1200, 900, 40] and s.bar.target_x == 1500
    assert s.bar.min_score == 0.7 and s.timing.shift_ms == -35 and s.timing.cooldown_ms == 3000
    assert set(bar.images) == {"marker.png", "track.png"}
    with Image.open(io.BytesIO(bar.images["track.png"])) as im:
        assert im.size == (900, 40)
    write_profile(p, 2, v02_config(watch="Cue"))
    assert [b.setup.mode for b in read_ultprofile(p)] == ["cue", "bar"]


def test_format2_bar_only_and_missing_screen(tmp_path):
    p = tmp_path / "bar.ultprofile"
    write_profile(p, 2, v02_config(reference=None, region=None, screen=None))
    (b,) = read_ultprofile(p)
    assert b.setup.mode == "bar" and b.setup.screen == [1920, 1080]
    assert "1920x1080" in b.setup.source.note


def test_values_are_cleaned_like_02(tmp_path):
    p = tmp_path / "odd.ultprofile"
    write_profile(p, 2, v02_config(threshold=5, confirm_frames="7", match_mode="Nope",
                                   bar_offset_ms=-99999, reference=None))
    (b,) = read_ultprofile(p)
    assert b.setup.timing.shift_ms == -2000  # clamped like 0.2 did
    write_profile(p, 1, v02_config(threshold=5, confirm_frames="7", match_mode="Nope"))
    (c,) = read_ultprofile(p)
    assert c.setup.cue.threshold == 0.999 and c.setup.cue.confirm_frames == 7
    assert c.setup.cue.match_mode == "Shape"


def test_bad_profiles(tmp_path):
    p = tmp_path / "x.ultprofile"
    p.write_text(json.dumps({"app": "Something", "format": 2}))
    with pytest.raises(SetupError, match="isn't a FrameTrigger setup"):
        read_ultprofile(p)
    p.write_text(json.dumps({"app": "UltTrigger", "format": 3}))
    with pytest.raises(SetupError, match="newer"):
        read_ultprofile(p)
    p.write_text(json.dumps({"app": "UltTrigger", "format": 2}))
    with pytest.raises(SetupError, match="doesn't have"):
        read_ultprofile(p)
    p.write_text("{broken")
    with pytest.raises(SetupError, match="damaged"):
        read_ultprofile(p)
    p.write_bytes(b"{" + b" " * (10 * 1024 * 1024 + 1) + b"}")
    with pytest.raises(SetupError, match="too big"):
        read_ultprofile(p)


def test_bad_legacy_pictures(tmp_path):
    p = tmp_path / "x.ultprofile"
    write_profile(p, 1, v02_config(reference=b64png(1100, 20)))
    with pytest.raises(SetupError, match="cue picture is too big"):
        read_ultprofile(p)
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    write_profile(p, 1, v02_config(reference=base64.b64encode(gif.getvalue()).decode()))
    with pytest.raises(SetupError, match="cue picture is damaged"):
        read_ultprofile(p)
    write_profile(p, 1, v02_config(region=[1, 2, "x", 4]))
    with pytest.raises(SetupError, match="area"):
        read_ultprofile(p)
    # one broken part of a format 2 file doesn't block the other
    write_profile(p, 2, v02_config(bar_target_x=5000))
    assert [b.setup.mode for b in read_ultprofile(p)] == ["cue"]


def test_import_file_saves_legacy_as_imported(home, tmp_path):  # noqa: F811
    p = tmp_path / "share.ultprofile"
    write_profile(p, 2, v02_config())
    store = SetupStore()
    assert len(store.preview_import(p)) == 2 and store.list() == []
    added = store.import_file(p)
    assert sorted(s.mode for s in added) == ["bar", "cue"]
    assert all(s.source.kind == "imported" for s in added)
    assert len(store.list()) == 2


# ------------------------------------------------------------------ migration

def _snapshot(folder):
    out = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            p = os.path.join(root, name)
            st = os.stat(p)
            with open(p, "rb") as f:
                out[p] = (f.read(), st.st_mtime_ns)
    return out


def _write_legacy_settings(cfg: dict):
    folder = paths.legacy_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "settings.json", "w", encoding="utf-8") as f:  # like save_config
        json.dump(cfg, f, indent=1)
    (folder / "other.txt").write_text("keep me")
    return folder


def test_migration(home):  # noqa: F811
    folder = _write_legacy_settings(v02_config(watch="Bar"))
    before = _snapshot(folder)
    store = SetupStore()
    setups, prefs = migrate_legacy_settings(store)
    assert sorted(s.name for s in setups) == sorted([BAR_SETUP_NAME, CUE_SETUP_NAME])
    assert all(s.source.kind == "migrated" for s in setups)
    bar = next(s for s in setups if s.mode == "bar")
    assert store.get_active_id() == bar.id
    assert prefs == {"key": "T", "beeps": 4, "beep_gap_ms": 250, "flash": False,
                     "cooldown_ms": 3000, "toggle_hotkey": "F7", "snapshot_hotkey": "F10"}
    assert (paths.app_dir() / MIGRATION_MARKER).is_file()
    # idempotent
    assert migrate_legacy_settings(store) == ([], {})
    assert len(store.list()) == 2
    # the old folder was only read
    assert _snapshot(folder) == before
    assert sorted(os.listdir(folder)) == ["other.txt", "settings.json"]


def test_migration_cue_watch_and_v01_settings(home):  # noqa: F811
    _write_legacy_settings(v02_config(watch="Cue"))
    store = SetupStore()
    setups, _ = migrate_legacy_settings(store)
    cue = next(s for s in setups if s.mode == "cue")
    assert store.get_active_id() == cue.id


def test_migration_only_cue_configured(home):  # noqa: F811
    cfg = {k: v for k, v in v02_config().items() if not k.startswith("bar_") and k != "watch"}
    _write_legacy_settings(cfg)  # a 0.1 settings file: no stun bar, no "watch"
    store = SetupStore()
    setups, prefs = migrate_legacy_settings(store)
    assert [s.name for s in setups] == [CUE_SETUP_NAME]
    assert store.get_active_id() == setups[0].id
    assert prefs["beeps"] == 4


def test_migration_nothing_there(home):  # noqa: F811
    store = SetupStore()
    assert migrate_legacy_settings(store) == ([], {})
    assert not (paths.app_dir() / MIGRATION_MARKER).exists()
    assert not paths.legacy_dir().exists()


def test_migration_broken_settings(home):  # noqa: F811
    folder = paths.legacy_dir()
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text("{oops")
    store = SetupStore()
    assert migrate_legacy_settings(store) == ([], {})
    assert (paths.app_dir() / MIGRATION_MARKER).is_file()
    assert (folder / "settings.json").read_text() == "{oops"


def test_migration_keeps_existing_active(home):  # noqa: F811
    from tests.profiles_helpers import ring_bundle
    store = SetupStore()
    mine = store.create(ring_bundle())
    store.set_active_id(mine.id)
    _write_legacy_settings(v02_config())
    migrate_legacy_settings(store)
    assert store.get_active_id() == mine.id
