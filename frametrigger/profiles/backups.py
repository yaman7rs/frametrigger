"""Earlier versions of each setup, so changes and deletions can be undone.

Every time a setup is overwritten or deleted, the version on disk is first saved as
``<backups_dir>/<setup_id>/<revision_id>.ftsetup``. The newest `MAX_REVISIONS` are
kept. A revision id is the UTC time the backup was made (``20261201T210233123456Z``),
so `list_revisions` returns "when this version was replaced", newest first.
Backups survive deleting the setup, so a deleted setup can be restored.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from ..services import paths
from .archive import EXTENSION, ftsetup_bytes, read_ftsetup
from .errors import SetupError
from .model import Setup, SetupBundle
from .validate import check_id

if TYPE_CHECKING:
    from .store import SetupStore

log = logging.getLogger(__name__)

MAX_REVISIONS = 10
REVISION_RE = re.compile(r"^\d{8}T\d{12}Z(-\d{4})?$")
_TIME_FORMAT = "%Y%m%dT%H%M%S%fZ"


def _folder(setup_id: str, root: Path | None) -> Path:
    check_id(setup_id)
    return Path(root if root is not None else paths.backups_dir()) / setup_id


def _revision_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    files = [p for p in folder.glob("*" + EXTENSION) if REVISION_RE.match(p.stem)]
    return sorted(files, key=lambda p: p.stem, reverse=True)


def same_content(a: SetupBundle, b: SetupBundle) -> bool:
    """True if two bundles differ at most in their `modified` time."""
    da, db = a.setup.to_dict(), b.setup.to_dict()
    da.pop("modified", None)
    db.pop("modified", None)
    return da == db and a.images == b.images


def add_revision(setup_id: str, bundle: SetupBundle, root: Path | None = None) -> str:
    """Save `bundle` as the newest revision of `setup_id`; returns the revision id."""
    folder = _folder(setup_id, root)
    existing = _revision_files(folder)
    if existing:  # don't fill the history with identical copies
        try:
            if same_content(read_ftsetup(existing[0]), bundle):
                return existing[0].stem
        except SetupError:
            pass
    data = ftsetup_bytes(bundle)
    rev = datetime.now(timezone.utc).strftime(_TIME_FORMAT)
    if existing and rev <= existing[0].stem:
        # Same microsecond, or the clock went backwards: sort just after the newest.
        base, _, suffix = existing[0].stem.partition("-")
        rev = f"{base}-{int(suffix or 0) + 1:04d}"
    paths.atomic_write_bytes(folder / (rev + EXTENSION), data)
    for old in _revision_files(folder)[MAX_REVISIONS:]:
        try:
            old.unlink()
        except OSError as e:
            log.warning("Couldn't remove old backup %s: %s", old, e)
    return rev


def list_revisions(setup_id: str, root: Path | None = None) -> list[tuple[str, datetime]]:
    """(revision_id, time the backup was made in UTC), newest first."""
    out = []
    for p in _revision_files(_folder(setup_id, root)):
        out.append((p.stem, datetime.strptime(p.stem[:22], _TIME_FORMAT)
                    .replace(tzinfo=timezone.utc)))
    return out


def read_revision(setup_id: str, revision_id: str, root: Path | None = None) -> SetupBundle:
    if not isinstance(revision_id, str) or not REVISION_RE.match(revision_id):
        raise SetupError("That earlier version couldn't be found.",
                         f"bad revision {revision_id!r}"[:200])
    path = _folder(setup_id, root) / (revision_id + EXTENSION)
    if not path.is_file():
        raise SetupError("That earlier version couldn't be found.", str(path))
    return read_ftsetup(path)


def restore(store: "SetupStore", setup_id: str, revision_id: str) -> Setup:
    """Put an earlier version back. Works even if the setup was deleted.

    If the setup still exists, its current version is backed up first, so a restore
    can itself be undone.
    """
    bundle = read_revision(setup_id, revision_id, store.backups_root)
    bundle.setup.id = setup_id
    return store.save(bundle)
