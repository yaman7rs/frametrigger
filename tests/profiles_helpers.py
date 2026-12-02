"""Shared helpers for the setup-library and official-catalog tests."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import stat
import warnings
import zipfile

import pytest
from PIL import Image

from frametrigger.profiles.model import Setup, SetupBundle


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Point every FrameTrigger data folder (and the old Ult Trigger folder) at tmp dirs."""
    monkeypatch.setenv("FRAMETRIGGER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FRAMETRIGGER_LEGACY_HOME", str(tmp_path / "legacy"))
    return tmp_path


def png(w: int = 10, h: int = 10, color=(200, 150, 30), mode: str = "RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def b64png(w: int = 10, h: int = 10, color=(10, 200, 30)) -> str:
    return base64.b64encode(png(w, h, color)).decode("ascii")


def ring_dict(**over) -> dict:
    d = {
        "name": "Gowther ring", "mode": "ring", "screen": [1920, 1080],
        "region": [1232, 95, 100, 100],
        "ring": {"cx": 49.5, "cy": 50, "radius": 21, "thickness": 4},
    }
    d.update(over)
    return d


def bar_dict(**over) -> dict:
    d = {"name": "Stun bar", "mode": "bar", "screen": [1920, 1080],
         "region": [600, 900, 700, 40], "bar": {"target_x": 1200, "min_score": 0.6}}
    d.update(over)
    return d


def cue_dict(**over) -> dict:
    d = {"name": "Cue", "mode": "cue", "screen": [1920, 1080], "region": [100, 100, 50, 40],
         "cue": {"threshold": 0.85, "match_mode": "Shape", "confirm_frames": 2,
                 "wait_disappear": True}}
    d.update(over)
    return d


def ring_bundle(name: str = "Gowther ring", **over) -> SetupBundle:
    return SetupBundle(Setup.from_dict(ring_dict(name=name, **over)),
                       {"ring.png": png(100, 100)})


def bar_bundle(**over) -> SetupBundle:
    return SetupBundle(Setup.from_dict(bar_dict(**over)),
                       {"marker.png": png(20, 20), "track.png": png(700, 40, (90, 90, 90))})


def cue_bundle(**over) -> SetupBundle:
    return SetupBundle(Setup.from_dict(cue_dict(**over)), {"cue.png": png(50, 40)})


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def zinfo(name: str, mode: int = stat.S_IFREG | 0o644) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    info.external_attr = mode << 16
    return info


def make_zip(entries, method=zipfile.ZIP_STORED) -> bytes:
    """entries: list of (name or ZipInfo, bytes). Duplicates allowed."""
    buf = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in entries:
                info = name if isinstance(name, zipfile.ZipInfo) else zinfo(name)
                zf.writestr(info, data, compress_type=method)
    return buf.getvalue()


def manifest_for(files: dict[str, bytes], **over) -> bytes:
    m = {"app": "FrameTrigger", "kind": "setup", "format": 3,
         "created": "2026-01-01T00:00:00+00:00",
         "files": {n: sha(d) for n, d in files.items()}}
    m.update(over)
    return json.dumps(m).encode()


def build_ftsetup(setup: dict, images: dict[str, bytes], manifest: bytes | None = None,
                  extra: list | None = None, method=zipfile.ZIP_STORED) -> bytes:
    """A hand-made .ftsetup with a correct manifest unless one is given."""
    files = {"setup.json": json.dumps(setup).encode(), **images}
    entries = [("manifest.json", manifest if manifest is not None else manifest_for(files))]
    entries += list(files.items()) + list(extra or [])
    return make_zip(entries, method)
