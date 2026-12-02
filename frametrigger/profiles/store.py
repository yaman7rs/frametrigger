"""The player's setup library on this PC.

Layout (under paths.setups_dir())::

    setups/<id>/setup.json      the Setup (model.Setup.to_dict())
    setups/<id>/*.png           its pictures (names from model.IMAGE_LIMITS)
    setups/active.json          {"active": "<id>" | null}

Every file is written atomically. A new setup folder is first written under a hidden
temporary name and then renamed into place, so a half-made setup never shows up.
Overwriting or deleting a setup first saves the old version in `backups`.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import shutil
import uuid
from dataclasses import replace
from pathlib import Path

from ..services import paths
from . import backups
from .archive import export_ftsetup, read_ftsetup
from .errors import NOT_A_SETUP, NOT_FOUND, SetupError
from .legacy import read_ultprofile
from .model import IMAGE_LIMITS, TEXT_LIMITS, Setup, SetupBundle, Source, new_id, now_iso
from .validate import (
    is_valid_id,
    MAX_IMAGE_BYTES,
    MAX_JSON_BYTES,
    check_id,
    check_text,
    dump_setup_json,
    parse_date,
    parse_json,
    validate_bundle,
    validate_setup_dict,
)

log = logging.getLogger(__name__)

SETUP_FILE = "setup.json"
ACTIVE_FILE = "active.json"
COPY_SUFFIX = " (copy)"


# ----------------------------------------------------------------- folder helpers
# (also used by official.catalog, which keeps installed official setups the same way)

def _read_capped(path: Path, limit: int) -> bytes:
    with open(path, "rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise SetupError("This setup is too big.", f"{path}: over {limit} bytes")
    return data


def read_setup_json(folder: Path) -> Setup:
    """Read and validate only setup.json of a setup folder (fast, for lists)."""
    try:
        data = _read_capped(folder / SETUP_FILE, MAX_JSON_BYTES)
    except OSError as e:
        raise SetupError("This setup couldn't be opened.", f"{folder}: {e}")
    return validate_setup_dict(parse_json(data))


def read_setup_dir(folder: Path) -> SetupBundle:
    """Read and fully validate a setup folder (setup.json + pictures)."""
    setup = read_setup_json(folder)
    images = {}
    for name in IMAGE_LIMITS:
        p = folder / name
        if p.is_file():
            try:
                images[name] = _read_capped(p, MAX_IMAGE_BYTES)
            except OSError as e:
                raise SetupError("This setup couldn't be opened.", f"{p}: {e}")
    return validate_bundle(SetupBundle(setup=setup, images=images))


def write_setup_dir(folder: Path, bundle: SetupBundle) -> None:
    """Write a VALIDATED bundle into a folder: pictures first, setup.json last."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in bundle.images.items():
        paths.atomic_write_bytes(folder / name, data)
    paths.atomic_write_bytes(folder / SETUP_FILE, dump_setup_json(bundle.setup))
    for name in IMAGE_LIMITS:  # pictures the setup no longer uses
        if name not in bundle.images:
            try:
                (folder / name).unlink(missing_ok=True)
            except OSError as e:
                log.warning("Couldn't remove %s: %s", folder / name, e)


def write_new_setup_dir(root: Path, folder_name: str, bundle: SetupBundle) -> None:
    """Create root/folder_name from a VALIDATED bundle; fails if it already exists."""
    root.mkdir(parents=True, exist_ok=True)
    final = root / folder_name
    if final.exists():
        raise SetupError("A setup with this ID already exists.", str(final))
    tmp = root / f".new-{folder_name}-{uuid.uuid4().hex[:8]}"
    try:
        write_setup_dir(tmp, bundle)
        os.rename(tmp, final)  # atomic; fails if `final` appeared meanwhile
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def remove_dir(root: Path, folder: Path) -> None:
    """Remove a setup folder: rename it away first (atomic), then delete it."""
    trash = root / f".deleted-{folder.name}-{uuid.uuid4().hex[:8]}"
    os.rename(folder, trash)
    shutil.rmtree(trash, ignore_errors=True)


def _disk_errors(message: str):
    """Turn disk problems (full disk, no permission, file in use) into a friendly SetupError."""
    def decorate(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except OSError as e:
                raise SetupError(message, f"{type(e).__name__}: {e}"[:300]) from e
        return wrapper
    return decorate


SAVE_FAILED = "Couldn't save the setup. Check that the disk isn't full."
DELETE_FAILED = "Couldn't delete the setup. Close anything using its files and try again."
EXPORT_FAILED = "Couldn't save the file there. Try another folder."


def copy_name(name: str) -> str:
    base = name[: TEXT_LIMITS["name"] - len(COPY_SUFFIX)].rstrip()
    return base + COPY_SUFFIX


# ---------------------------------------------------------------------- the store

class SetupStore:
    """The personal setup library.

    Every problem (bad data, missing setup, disk errors) is raised as SetupError with a
    message that can be shown to the player as is.
    """

    def __init__(self, root: Path | None = None, backups_root: Path | None = None):
        self.root = Path(root) if root is not None else paths.setups_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.backups_root = Path(backups_root) if backups_root is not None \
            else paths.backups_dir()

    # ---- helpers
    def _dir(self, setup_id: str) -> Path:
        try:
            check_id(setup_id)
        except SetupError:
            raise SetupError(NOT_FOUND, f"invalid id {setup_id!r}"[:200])
        return self.root / setup_id

    def exists(self, setup_id: str) -> bool:
        return is_valid_id(setup_id) and (self.root / setup_id / SETUP_FILE).is_file()

    def _backup(self, setup_id: str, folder: Path) -> SetupBundle | None:
        """Back up the version on disk; returns it (None if it couldn't be read)."""
        try:
            current = read_setup_dir(folder)
        except SetupError as e:
            log.warning("Not backing up unreadable setup %s: %s (%s)", setup_id, e, e.detail)
            return None
        try:
            backups.add_revision(setup_id, current, self.backups_root)
        except (SetupError, OSError) as e:
            log.warning("Couldn't back up setup %s: %s", setup_id, e)
        return current

    # ---- library
    def list(self) -> list[Setup]:
        """All readable setups, newest modified first. Broken folders are logged and skipped."""
        found = []
        for child in self.root.iterdir():
            if not child.is_dir() or not is_valid_id(child.name):
                continue  # active.json, hidden temp folders, ...
            try:
                setup = read_setup_json(child)
                if setup.id != child.name:
                    raise SetupError("This setup is damaged.", "id doesn't match folder name")
                mtime = (child / SETUP_FILE).stat().st_mtime_ns
            except (SetupError, OSError) as e:
                log.warning("Skipping broken setup folder %s: %s (%s)", child, e,
                            getattr(e, "detail", ""))
                continue
            found.append((parse_date(setup.modified), mtime, setup))
        found.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return [t[2] for t in found]

    def load(self, setup_id: str) -> SetupBundle:
        folder = self._dir(setup_id)
        if not (folder / SETUP_FILE).is_file():
            raise SetupError(NOT_FOUND, str(folder))
        bundle = read_setup_dir(folder)
        if bundle.setup.id != setup_id:
            raise SetupError("This setup is damaged.", "id doesn't match folder name")
        return bundle

    @_disk_errors(SAVE_FAILED)
    def create(self, bundle: SetupBundle) -> Setup:
        """Add a new setup. Gets a new id if it has none or its id is taken."""
        b = validate_bundle(bundle)
        sid = b.setup.id
        if not sid or (self.root / sid).exists():
            sid = new_id()
        now = now_iso()
        setup = replace(b.setup, id=sid, created=now, modified=now)
        write_new_setup_dir(self.root, sid, SetupBundle(setup, b.images))
        return setup

    @_disk_errors(SAVE_FAILED)
    def save(self, bundle: SetupBundle) -> Setup:
        """Overwrite an existing setup (its previous version is backed up first).

        If the setup no longer exists (e.g. deleted meanwhile) it is written again
        under the same id.
        """
        b = validate_bundle(bundle)
        folder = self._dir(b.setup.id)
        if (folder / SETUP_FILE).is_file():
            current = self._backup(b.setup.id, folder)
            created = current.setup.created if current else b.setup.created
            setup = replace(b.setup, created=created, modified=now_iso())
            write_setup_dir(folder, SetupBundle(setup, b.images))
        else:
            setup = replace(b.setup, modified=now_iso())
            if folder.exists():  # leftover broken folder without setup.json
                remove_dir(self.root, folder)
            write_new_setup_dir(self.root, setup.id, SetupBundle(setup, b.images))
        return setup

    def duplicate(self, setup_id: str, name: str | None = None) -> Setup:
        src = self.load(setup_id)
        new_name = copy_name(src.setup.name) if name is None else name
        setup = replace(src.setup, id=new_id(), name=new_name, source=Source(kind="personal"))
        return self.create(SetupBundle(setup, src.images))

    def rename(self, setup_id: str, name: str) -> Setup:
        if not isinstance(name, str) or not name.strip():
            raise SetupError("The setup needs a name.", f"rename to {name!r}"[:200])
        name = check_text(name.strip(), TEXT_LIMITS["name"], "name")
        b = self.load(setup_id)
        b.setup.name = name
        return self.save(b)

    @_disk_errors(DELETE_FAILED)
    def delete(self, setup_id: str) -> None:
        """Delete a setup. Its backups (incl. the current version) are kept for restoring."""
        folder = self._dir(setup_id)
        if not folder.is_dir():
            raise SetupError(NOT_FOUND, str(folder))
        self._backup(setup_id, folder)
        remove_dir(self.root, folder)
        if self._read_active() == setup_id:
            self.set_active_id(None)

    # ---- active setup
    def _read_active(self) -> str | None:
        path = self.root / ACTIVE_FILE
        try:
            data = parse_json(_read_capped(path, 4096))
        except (OSError, SetupError):
            return None
        value = data.get("active") if isinstance(data, dict) else None
        return value if is_valid_id(value) else None

    def get_active_id(self) -> str | None:
        """The active setup's id, or None (also when that setup no longer exists)."""
        sid = self._read_active()
        return sid if sid and self.exists(sid) else None

    @_disk_errors(SAVE_FAILED)
    def set_active_id(self, setup_id: str | None) -> None:
        if setup_id is not None and not self.exists(setup_id):
            raise SetupError(NOT_FOUND, f"set_active_id({setup_id!r})"[:200])
        paths.atomic_write_text(self.root / ACTIVE_FILE, json.dumps({"active": setup_id}))

    # ---- files
    def preview_import(self, path: Path) -> list[SetupBundle]:
        """Read and check a .ftsetup or old .ultprofile file without saving anything."""
        return self._read_import(Path(path))[1]

    def _read_import(self, path: Path) -> tuple[bool, list[SetupBundle]]:
        """(is_ftsetup, bundles). The file type is decided by its content, not its name."""
        try:
            with open(path, "rb") as f:
                head = f.read(256)
        except OSError as e:
            raise SetupError("This file couldn't be opened.", f"{path}: {e}")
        if head.startswith(b"PK\x03\x04"):
            return True, [read_ftsetup(path)]
        if head.removeprefix(b"\xef\xbb\xbf").lstrip(b" \t\r\n").startswith(b"{"):
            return False, read_ultprofile(path)  # old Ult Trigger JSON profile
        raise SetupError(NOT_A_SETUP, f"{path}: unknown file type")

    @_disk_errors(SAVE_FAILED)
    def import_file(self, path: Path) -> list[Setup]:
        """Add every setup in a file as NEW setups (never overwrites anything)."""
        is_ftsetup, bundles = self._read_import(Path(path))
        added = []
        for b in bundles:
            s = b.setup
            source = replace(s.source, kind="imported",
                             original_id=s.id if is_ftsetup else s.source.original_id)
            added.append(self.create(SetupBundle(replace(s, id=new_id(), source=source),
                                                 b.images)))
        return added

    @_disk_errors(EXPORT_FAILED)
    def export_file(self, setup_id: str, path: Path) -> None:
        """Save a setup as a .ftsetup file to share."""
        export_ftsetup(self.load(setup_id), Path(path))
