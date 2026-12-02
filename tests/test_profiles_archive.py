import io
import json
import stat
import zipfile

import pytest

from frametrigger.profiles.archive import export_ftsetup, ftsetup_bytes, read_ftsetup
from frametrigger.profiles.errors import SetupError
from tests.profiles_helpers import (
    bar_bundle,
    bar_dict,
    build_ftsetup,
    cue_bundle,
    make_zip,
    manifest_for,
    png,
    ring_bundle,
    ring_dict,
    zinfo,
)

RING_IMG = {"ring.png": png(100, 100)}


@pytest.mark.parametrize("make", [ring_bundle, bar_bundle, cue_bundle])
def test_round_trip(tmp_path, make):
    b = make()
    path = tmp_path / "x.ftsetup"
    export_ftsetup(b, path)
    back = read_ftsetup(path)
    assert back.setup.to_dict() == read_ftsetup(path.read_bytes()).setup.to_dict()
    assert back.images == b.images
    assert back.setup.id == b.setup.id and back.setup.name == b.setup.name
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
    assert names[0] == "manifest.json" and "setup.json" in names
    assert manifest["app"] == "FrameTrigger" and manifest["kind"] == "setup"
    assert manifest["format"] == 3 and set(manifest["files"]) == set(names) - {"manifest.json"}


def test_hand_made_file_is_accepted():
    b = read_ftsetup(build_ftsetup(ring_dict(), RING_IMG))
    assert b.setup.ring.radius == 21


def _bad(data: bytes, match: str | None = None):
    with pytest.raises(SetupError, match=match) as e:
        read_ftsetup(data)
    assert "Traceback" not in str(e.value)
    return e.value


def _with_extra(name, data=b"x", info=None):
    files = {"setup.json": json.dumps(ring_dict()).encode(), **RING_IMG}
    return make_zip([("manifest.json", manifest_for({**files, name: data}))]
                    + list(files.items()) + [(info or name, data)])


@pytest.mark.parametrize("name", ["../x", "../../evil.png", "/etc/passwd", "a\\b.png",
                                  "C:evil.png", "sub/ring.png", "evil.exe", "preview.PNG"])
def test_unsafe_or_unknown_names(name):
    _bad(_with_extra(name), "isn't a FrameTrigger setup")


def test_symlink_entry():
    info = zinfo("preview.png", stat.S_IFLNK | 0o777)
    _bad(_with_extra("preview.png", b"/etc/passwd", info), "isn't a FrameTrigger setup")


def test_directory_entry():
    info = zinfo("preview.png/", stat.S_IFDIR | 0o755)
    _bad(_with_extra("preview.png/", b"", info))


def test_duplicate_names():
    files = {"setup.json": json.dumps(ring_dict()).encode(), **RING_IMG}
    data = make_zip([("manifest.json", manifest_for(files))] + list(files.items())
                    + [("ring.png", png(90, 90))])
    _bad(data, "isn't a FrameTrigger setup")


def test_too_many_entries():
    imgs = {n: png(5, 5) for n in ("ring.png", "marker.png", "track.png", "cue.png",
                                    "preview.png")}
    files = {"setup.json": json.dumps(ring_dict()).encode(), **imgs}
    entries = [("manifest.json", manifest_for(files))] + list(files.items())
    entries += [("ring.png", png(6, 6)), ("cue.png", png(6, 6))]  # 9 entries
    assert len(entries) == 9
    _bad(make_zip(entries), "isn't a FrameTrigger setup")


def test_zip_bomb_ratio():
    bomb = b"\x00" * (2 * 1024 * 1024)
    files = {"setup.json": json.dumps(ring_dict()).encode(), **RING_IMG, "preview.png": bomb}
    entries = [("manifest.json", manifest_for(files))] + list(files.items())
    _bad(make_zip(entries, zipfile.ZIP_DEFLATED), "damaged")


def test_file_too_big(tmp_path):
    big = b"PK\x03\x04" + b"\x00" * (5 * 1024 * 1024)
    _bad(big, "too big")
    path = tmp_path / "big.ftsetup"
    path.write_bytes(big)
    with pytest.raises(SetupError, match="too big"):
        read_ftsetup(path)


def test_not_a_zip_and_missing_file(tmp_path):
    _bad(b"hello", "isn't a FrameTrigger setup")
    _bad(b"PK\x03\x04garbage", "damaged")
    with pytest.raises(SetupError, match="couldn't be opened"):
        read_ftsetup(tmp_path / "nope.ftsetup")


def test_wrong_sha():
    files = {"setup.json": json.dumps(ring_dict()).encode(), **RING_IMG}
    m = json.loads(manifest_for(files))
    m["files"]["ring.png"] = "0" * 64
    _bad(build_ftsetup(ring_dict(), RING_IMG, manifest=json.dumps(m).encode()), "damaged")


def test_tampered_after_export():
    data = ftsetup_bytes(ring_bundle())
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        parts = {n: zf.read(n) for n in zf.namelist()}
    setup = json.loads(parts["setup.json"])
    setup["timing"]["lead_ms"] = 1
    parts["setup.json"] = json.dumps(setup).encode()  # manifest left unchanged
    _bad(make_zip(list(parts.items())), "damaged")


def test_manifest_problems():
    files = {"setup.json": json.dumps(ring_dict()).encode(), **RING_IMG}
    _bad(build_ftsetup(ring_dict(), RING_IMG, manifest=manifest_for(files, app="Other")),
         "isn't a FrameTrigger setup")
    _bad(build_ftsetup(ring_dict(), RING_IMG, manifest=manifest_for(files, format=4)),
         "newer FrameTrigger")
    extra = manifest_for({**files, "cue.png": png()})  # lists a file that isn't there
    _bad(build_ftsetup(ring_dict(), RING_IMG, manifest=extra), "damaged")
    _bad(build_ftsetup(ring_dict(), RING_IMG, manifest=b"{not json"), "damaged")
    no_manifest = make_zip(list(files.items()))
    _bad(no_manifest, "isn't a FrameTrigger setup")


def test_bad_setup_json():
    files = {"setup.json": b"{broken", **RING_IMG}
    data = make_zip([("manifest.json", manifest_for(files))] + list(files.items()))
    _bad(data, "damaged")
    dup = b'{"name": "a", "name": "b"}'
    files = {"setup.json": dup, **RING_IMG}
    _bad(make_zip([("manifest.json", manifest_for(files))] + list(files.items())), "damaged")


@pytest.mark.parametrize("setup,match", [
    (ring_dict(screen=["1920", "1080"]), "wrong kind"),
    (ring_dict(timing={"cooldown_ms": 10 ** 9}), "out of range"),
    (ring_dict(mode="laser"), "doesn't know"),
    (ring_dict(id="../../x"), "invalid ID"),
])
def test_bad_setup_values(setup, match):
    _bad(build_ftsetup(setup, RING_IMG), match)


def test_missing_required_image():
    _bad(build_ftsetup(bar_dict(), {"marker.png": png(20, 20)}), "picture is missing")


def test_image_too_large():
    _bad(build_ftsetup(ring_dict(), {"ring.png": png(1000, 1000)}), "ring picture is too big")


def test_non_png_renamed():
    _bad(build_ftsetup(ring_dict(), {"ring.png": b"MZ\x90\x00 this is an exe"}), "isn't a PNG")


def test_export_refuses_invalid_bundle(tmp_path):
    b = ring_bundle()
    b.setup.ring.radius = 9999
    with pytest.raises(SetupError):
        export_ftsetup(b, tmp_path / "x.ftsetup")
    assert not (tmp_path / "x.ftsetup").exists()
