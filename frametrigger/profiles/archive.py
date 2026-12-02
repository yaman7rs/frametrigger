"""The shareable `.ftsetup` file: a small zip with a manifest, the setup and its pictures.

Layout::

    manifest.json  {"app": "FrameTrigger", "kind": "setup", "format": 3, "created": "...",
                    "files": {"setup.json": "<sha256>", "<img>.png": "<sha256>", ...}}
    setup.json     the Setup as JSON (model.Setup.to_dict())
    *.png          pictures named as in model.IMAGE_LIMITS

Reading is defensive: the whole file is read into memory (never extracted to disk),
every entry is size/ratio/name checked, every hash must match the manifest, and the
result goes through validate_bundle. Every problem becomes a friendly SetupError.
"""

from __future__ import annotations

import hashlib
import io
import json
import stat
import zipfile
from pathlib import Path

from ..services import paths
from .errors import DAMAGED, NEWER_APP, NOT_A_SETUP, TOO_BIG, SetupError
from .model import FORMAT_VERSION, IMAGE_LIMITS, SetupBundle, now_iso
from .validate import MAX_JSON_BYTES, dump_setup_json, parse_json, validate_bundle

EXTENSION = ".ftsetup"
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ENTRIES = 8
MAX_TOTAL_UNCOMPRESSED = 20 * 1024 * 1024
MAX_RATIO = 100
MANIFEST = "manifest.json"
SETUP_JSON = "setup.json"
ALLOWED_NAMES = frozenset({MANIFEST, SETUP_JSON, *IMAGE_LIMITS})
_SHA_HEX = frozenset("0123456789abcdef")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ftsetup_bytes(bundle: SetupBundle) -> bytes:
    """Build a .ftsetup file in memory (the bundle is validated first)."""
    bundle = validate_bundle(bundle)
    files: dict[str, bytes] = {SETUP_JSON: dump_setup_json(bundle.setup)}
    for name in sorted(bundle.images):
        files[name] = bundle.images[name]
    manifest = {
        "app": "FrameTrigger", "kind": "setup", "format": FORMAT_VERSION, "created": now_iso(),
        "files": {name: sha256_hex(data) for name, data in files.items()},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(_info(MANIFEST), json.dumps(manifest, indent=1).encode("utf-8"),
                    compress_type=zipfile.ZIP_DEFLATED)
        for name, data in files.items():
            # PNGs are already compressed; storing them keeps ratios honest.
            method = zipfile.ZIP_DEFLATED if name.endswith(".json") else zipfile.ZIP_STORED
            zf.writestr(_info(name), data, compress_type=method)
    return buf.getvalue()


def _info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    return info


def export_ftsetup(bundle: SetupBundle, path: Path) -> None:
    """Write a bundle as a .ftsetup file (atomically)."""
    paths.atomic_write_bytes(Path(path), ftsetup_bytes(bundle))


def _read_file(path: Path) -> bytes:
    path = Path(path)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise SetupError(TOO_BIG, f"{path}: {path.stat().st_size} bytes")
        with open(path, "rb") as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except SetupError:
        raise
    except OSError as e:
        raise SetupError("This file couldn't be opened.", f"{path}: {e}")
    return data


def _check_entry(info: zipfile.ZipInfo, seen: set[str]) -> None:
    name = info.filename
    if (info.is_dir() or name.endswith("/") or "\\" in name or ".." in name
            or name.startswith("/") or ":" in name or "/" in name or "\x00" in name):
        raise SetupError(NOT_A_SETUP, f"unsafe entry name {name!r}"[:200])
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode) or stat.S_ISDIR(mode):
        raise SetupError(NOT_A_SETUP, f"link or folder entry {name!r}")
    if name not in ALLOWED_NAMES:
        raise SetupError(NOT_A_SETUP, f"unexpected entry {name!r}"[:200])
    if name in seen:
        raise SetupError(NOT_A_SETUP, f"duplicate entry {name!r}")
    seen.add(name)
    if info.flag_bits & 0x1:
        raise SetupError(NOT_A_SETUP, f"encrypted entry {name!r}")
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise SetupError(NOT_A_SETUP, f"compression {info.compress_type} in {name!r}")
    if info.file_size > max(1, info.compress_size) * MAX_RATIO:
        raise SetupError(DAMAGED, f"compression ratio too high in {name!r}")


def _read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    limit = MAX_JSON_BYTES if info.filename.endswith(".json") else MAX_TOTAL_UNCOMPRESSED
    if info.file_size > limit:
        raise SetupError(TOO_BIG, f"{info.filename}: {info.file_size} bytes")
    with zf.open(info) as f:
        # Never trust the header's size: read at most what it claims (+1 to notice lies).
        data = f.read(info.file_size + 1)
    if len(data) != info.file_size:
        raise SetupError(DAMAGED, f"{info.filename}: size doesn't match header")
    return data


def read_ftsetup(source: Path | str | bytes) -> SetupBundle:
    """Read and fully check a .ftsetup file (path or raw bytes)."""
    data = bytes(source) if isinstance(source, (bytes, bytearray)) else _read_file(Path(source))
    if len(data) > MAX_FILE_BYTES:
        raise SetupError(TOO_BIG, f"{len(data)} bytes")
    if not data.startswith(b"PK\x03\x04"):
        raise SetupError(NOT_A_SETUP, "not a zip file")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if not infos or len(infos) > MAX_ENTRIES:
                raise SetupError(NOT_A_SETUP, f"{len(infos)} entries")
            seen: set[str] = set()
            for info in infos:
                _check_entry(info, seen)
            if sum(i.file_size for i in infos) > MAX_TOTAL_UNCOMPRESSED:
                raise SetupError(TOO_BIG, "too much data inside")
            if MANIFEST not in seen or SETUP_JSON not in seen:
                raise SetupError(NOT_A_SETUP, "manifest.json or setup.json missing")
            files = {info.filename: _read_entry(zf, info) for info in infos}
    except SetupError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError,
            NotImplementedError, RuntimeError) as e:
        raise SetupError(DAMAGED, f"zip error: {type(e).__name__}: {e}"[:300])

    manifest = parse_json(files.pop(MANIFEST), MAX_JSON_BYTES)
    _check_manifest(manifest, files)
    setup_raw = parse_json(files.pop(SETUP_JSON), MAX_JSON_BYTES)
    if not isinstance(setup_raw, dict):
        raise SetupError(DAMAGED, "setup.json is not an object")
    return validate_bundle(SetupBundle(setup=setup_raw, images=files))


def _check_manifest(manifest, files: dict[str, bytes]) -> None:
    if not isinstance(manifest, dict) or manifest.get("app") != "FrameTrigger" \
            or manifest.get("kind") != "setup":
        raise SetupError(NOT_A_SETUP, "bad manifest header")
    fmt = manifest.get("format")
    if type(fmt) is not int:
        raise SetupError(NOT_A_SETUP, "manifest format missing")
    if fmt > FORMAT_VERSION:
        raise SetupError(NEWER_APP, f"manifest format {fmt}")
    if fmt != FORMAT_VERSION:
        raise SetupError("This setup's format isn't supported.", f"manifest format {fmt}")
    listed = manifest.get("files")
    if not isinstance(listed, dict) or set(listed) != set(files):
        raise SetupError(DAMAGED, "manifest file list doesn't match the zip")
    for name, data in files.items():
        want = listed[name]
        if not (isinstance(want, str) and len(want) == 64 and set(want) <= _SHA_HEX):
            raise SetupError(DAMAGED, f"bad hash for {name}")
        if sha256_hex(data) != want:
            raise SetupError(DAMAGED, f"hash mismatch for {name}")
