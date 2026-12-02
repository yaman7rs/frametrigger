import json
import os
import time

import pytest

from frametrigger.profiles import backups
from frametrigger.profiles.archive import ftsetup_bytes, read_ftsetup
from frametrigger.profiles.errors import SetupError
from frametrigger.profiles.store import SetupStore
from frametrigger.services import paths
from tests.profiles_helpers import bar_bundle, cue_bundle, home, png, ring_bundle  # noqa: F401


@pytest.fixture
def store(home):  # noqa: F811
    return SetupStore()


def test_default_location(store):
    assert store.root == paths.setups_dir()
    assert store.list() == []
    assert store.get_active_id() is None


def test_create_load_list(store):
    a = store.create(ring_bundle("A"))
    b = store.create(bar_bundle())
    c = store.create(cue_bundle())
    assert {s.id for s in store.list()} == {a.id, b.id, c.id}
    loaded = store.load(a.id)
    assert loaded.setup == a and loaded.images == ring_bundle().images
    assert (store.root / a.id / "setup.json").is_file()
    assert (store.root / a.id / "ring.png").is_file()
    assert a.created == a.modified
    assert not list(store.root.rglob("*.tmp")) and not list(store.root.glob(".*"))


def test_list_newest_modified_first(store):
    a = store.create(ring_bundle("A"))
    b = store.create(cue_bundle())
    time.sleep(1.01)  # times are stored to the second
    store.rename(a.id, "A2")
    assert [s.id for s in store.list()] == [a.id, b.id]
    time.sleep(1.01)
    store.save(store.load(b.id))
    assert [s.id for s in store.list()] == [b.id, a.id]


def test_create_gives_new_id_when_taken(store):
    b = ring_bundle()
    first = store.create(b)
    second = store.create(b)
    assert first.id == b.setup.id and second.id != first.id
    assert len(store.list()) == 2


def test_create_rejects_bad_setup(store):
    b = ring_bundle()
    b.setup.timing.cooldown_ms = -1
    with pytest.raises(SetupError):
        store.create(b)
    assert store.list() == []


def test_save_bumps_modified_and_backs_up(store):
    s = store.create(ring_bundle())
    b = store.load(s.id)
    b.setup.timing.lead_ms = 1500
    time.sleep(1.01)
    saved = store.save(b)
    assert saved.modified > s.modified and saved.created == s.created
    assert store.load(s.id).setup.timing.lead_ms == 1500
    revs = backups.list_revisions(s.id)
    assert len(revs) == 1
    old = backups.read_revision(s.id, revs[0][0])
    assert old.setup.timing.lead_ms == 2060


def test_save_changes_mode_and_drops_unused_pictures(store):
    s = store.create(ring_bundle())
    c = cue_bundle(id=s.id, name="now a cue")
    store.save(c)
    folder = store.root / s.id
    assert (folder / "cue.png").is_file() and not (folder / "ring.png").exists()
    assert store.load(s.id).setup.mode == "cue"


def test_backups_keep_10_and_restore_after_delete(store):
    s = store.create(ring_bundle())
    for i in range(12):
        b = store.load(s.id)
        b.setup.timing.lead_ms = 100 + i
        store.save(b)
    revs = backups.list_revisions(s.id)
    assert len(revs) == backups.MAX_REVISIONS
    assert [r[1] for r in revs] == sorted((r[1] for r in revs), reverse=True)
    assert backups.read_revision(s.id, revs[0][0]).setup.timing.lead_ms == 110  # previous
    store.set_active_id(s.id)
    store.delete(s.id)
    assert store.list() == [] and store.get_active_id() is None
    revs = backups.list_revisions(s.id)  # the deleted version itself was backed up too
    assert backups.read_revision(s.id, revs[0][0]).setup.timing.lead_ms == 111
    restored = backups.restore(store, s.id, revs[0][0])
    assert restored.id == s.id and store.load(s.id).setup.timing.lead_ms == 111
    older = backups.restore(store, s.id, revs[3][0])
    assert store.load(older.id).setup.timing.lead_ms == 108
    # restoring over an existing setup backed it up first (so it can be undone)
    assert backups.read_revision(s.id, backups.list_revisions(s.id)[0][0]) \
        .setup.timing.lead_ms == 111


def test_identical_saves_dont_fill_history(store):
    s = store.create(ring_bundle())
    for _ in range(3):
        store.save(store.load(s.id))
    assert len(backups.list_revisions(s.id)) == 1


def test_restore_errors(store):
    s = store.create(ring_bundle())
    with pytest.raises(SetupError):
        backups.restore(store, s.id, "20260101T000000000000Z")
    with pytest.raises(SetupError):
        backups.restore(store, s.id, "../../x")
    with pytest.raises(SetupError):
        backups.list_revisions("../x")


def test_duplicate(store):
    s = store.create(ring_bundle("Akumu"))
    d = store.duplicate(s.id)
    assert d.id != s.id and d.name == "Akumu (copy)" and d.source.kind == "personal"
    assert store.load(d.id).images == store.load(s.id).images
    named = store.duplicate(s.id, "Mine")
    assert named.name == "Mine"
    long = store.create(ring_bundle("x" * 60))
    assert len(store.duplicate(long.id).name) <= 60


def test_rename(store):
    s = store.create(ring_bundle("Old"))
    r = store.rename(s.id, "  New name ")
    assert r.name == "New name" and store.load(s.id).setup.name == "New name"
    with pytest.raises(SetupError, match="needs a name"):
        store.rename(s.id, "  ")
    with pytest.raises(SetupError, match="too long"):
        store.rename(s.id, "y" * 61)


def test_delete_and_missing(store):
    s = store.create(ring_bundle())
    store.delete(s.id)
    assert not (store.root / s.id).exists()
    with pytest.raises(SetupError, match="couldn't be found"):
        store.load(s.id)
    with pytest.raises(SetupError, match="couldn't be found"):
        store.delete(s.id)
    with pytest.raises(SetupError):
        store.load("../../etc")


def test_active(store):
    a = store.create(ring_bundle())
    b = store.create(cue_bundle())
    store.set_active_id(a.id)
    assert store.get_active_id() == a.id
    assert json.loads((store.root / "active.json").read_text()) == {"active": a.id}
    store.set_active_id(b.id)
    assert SetupStore().get_active_id() == b.id
    store.set_active_id(None)
    assert store.get_active_id() is None
    with pytest.raises(SetupError):
        store.set_active_id("doesnotexist")
    (store.root / "active.json").write_text("garbage")
    assert store.get_active_id() is None


def test_list_skips_broken_folders(store, caplog):
    good = store.create(ring_bundle())
    (store.root / "brokenjson").mkdir()
    (store.root / "brokenjson" / "setup.json").write_text("{nope")
    (store.root / "emptyfolder").mkdir()
    wrong = store.root / "wrongid"
    wrong.mkdir()
    (wrong / "setup.json").write_bytes((store.root / good.id / "setup.json").read_bytes())
    (store.root / ".new-temp").mkdir()
    assert [s.id for s in store.list()] == [good.id]
    assert "brokenjson" in caplog.text


def test_custom_root(tmp_path, home):  # noqa: F811
    st = SetupStore(tmp_path / "elsewhere")
    s = st.create(ring_bundle())
    assert (tmp_path / "elsewhere" / s.id / "setup.json").is_file()


# ---------------------------------------------------------------- import/export

def test_export_import_round_trip(store, tmp_path):
    s = store.create(bar_bundle())
    path = tmp_path / "share.ftsetup"
    store.export_file(s.id, path)
    preview = store.preview_import(path)
    assert len(preview) == 1 and preview[0].setup.id == s.id
    assert len(store.list()) == 1  # preview saves nothing
    imported = store.import_file(path)
    assert len(imported) == 1
    new = imported[0]
    assert new.id != s.id and new.source.kind == "imported" and new.source.original_id == s.id
    assert store.load(new.id).images == store.load(s.id).images
    again = store.import_file(path)  # importing twice never overwrites
    assert again[0].id not in (s.id, new.id)
    assert len(store.list()) == 3
    assert store.load(s.id).setup == s  # original untouched


def test_import_never_overwrites_existing_folder(store, tmp_path):
    s = store.create(ring_bundle())
    path = tmp_path / "same.ftsetup"
    path.write_bytes(ftsetup_bytes(store.load(s.id)))
    before = (store.root / s.id / "setup.json").read_bytes()
    store.import_file(path)
    assert (store.root / s.id / "setup.json").read_bytes() == before


def test_import_rejects_garbage(store, tmp_path):
    p = tmp_path / "x.ftsetup"
    p.write_bytes(b"\x00\x01garbage")
    with pytest.raises(SetupError, match="isn't a FrameTrigger setup"):
        store.import_file(p)
    p.write_text('{"app": "Other"}')
    with pytest.raises(SetupError, match="isn't a FrameTrigger setup"):
        store.import_file(p)
    with pytest.raises(SetupError, match="couldn't be opened"):
        store.preview_import(tmp_path / "missing.ftsetup")
    assert store.list() == []


def test_export_writes_valid_file(store, tmp_path):
    s = store.create(cue_bundle())
    out = tmp_path / "out.ftsetup"
    store.export_file(s.id, out)
    assert read_ftsetup(out).setup.name == s.name
    assert not (tmp_path / "out.ftsetup.tmp").exists()


def test_load_detects_tampered_picture(store):
    s = store.create(ring_bundle())
    (store.root / s.id / "ring.png").write_bytes(png(900, 900))
    with pytest.raises(SetupError, match="too big"):
        store.load(s.id)
    assert [x.id for x in store.list()] == [s.id]  # list only reads setup.json
    os.remove(store.root / s.id / "ring.png")
    with pytest.raises(SetupError, match="missing"):
        store.load(s.id)


def test_disk_errors_are_friendly(store, tmp_path):
    s = store.create(ring_bundle())
    target = tmp_path / "a_folder"
    target.mkdir()
    with pytest.raises(SetupError, match="Try another folder"):
        store.export_file(s.id, target)  # can't write a file over a folder
