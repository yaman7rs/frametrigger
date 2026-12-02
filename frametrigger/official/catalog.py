"""Official setups, published ONLY by the developer (no uploads, no accounts).

The developer hosts a catalog and a detached Ed25519 signature next to it::

    <url>           catalog.json  {"format": 1, "generated": "<ISO time>", "setups": [
                        {"id", "name", "description", "category", "version": int,
                         "sha256", "url", "size", "min_app_version"}, ...]}
    <url>.sig       signature of the exact catalog.json bytes (hex text or 64 raw bytes)

The signature is checked BEFORE the catalog is parsed. Each setup download must match
the sha256 and size in the signed catalog and then passes the normal .ftsetup checks.
Installed official setups live in ``official_dir()/<official id>/`` (same layout as
personal setups). Personal copies are separate setups in the personal library: official
updates never touch them.

Everything is off (gracefully, no errors raised) when the url is empty or there is no
public key in `keys.PUBLIC_KEYS`.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from .. import VERSION
from ..profiles.archive import MAX_FILE_BYTES, read_ftsetup
from ..profiles.errors import SetupError
from ..profiles.model import TEXT_LIMITS, Setup, SetupBundle, Source, new_id
from ..profiles.store import SetupStore, read_setup_dir, write_new_setup_dir, write_setup_dir
from ..profiles.validate import (
    MAX_OFFICIAL_VERSION,
    is_valid_id,
    parse_json,
    strip_control,
    validate_bundle,
)
from ..services import paths
from . import keys
from .verify import sha256_hex, verify_signature

log = logging.getLogger(__name__)

CATALOG_FORMAT = 1
MAX_CATALOG_BYTES = 512 * 1024
MAX_SIGNATURE_BYTES = 1024
MAX_SETUP_BYTES = MAX_FILE_BYTES  # 5 MB
FETCH_TIMEOUT_S = 10
MAX_ENTRIES = 500
CACHE_FILE = "official_catalog.json"
CACHE_SIG_FILE = CACHE_FILE + ".sig"
BUNDLED_DIR = Path(__file__).resolve().parent / "bundled"
OFFICIAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_VERSION_RE = re.compile(r"^\d{1,4}(\.\d{1,4}){0,3}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")

MSG_OFF = "Official setups aren't available in this version."
MSG_HTTP = "Official setups can only be downloaded over a secure (https) link."
MSG_OFFLINE = "Couldn't reach the official setup list. Check your internet connection."
MSG_OFFLINE_CACHED = "Couldn't reach the official setup list. Showing the last saved copy."
MSG_BAD_SIGNATURE = "The official setup list failed its safety check, so it wasn't used."
MSG_BAD_CATALOG = "The official setup list couldn't be read."
MSG_NOT_LISTED = "This setup isn't in the official list. Check for official setups again."
MSG_DOWNLOAD = "Couldn't download this setup. Check your internet connection."
MSG_BAD_DOWNLOAD = "The download didn't pass its safety check, so it wasn't installed."
MSG_NEWER_APP = "This setup needs a newer version of FrameTrigger."
MSG_NOT_INSTALLED = "This official setup isn't installed."


class DownloadTooBig(ValueError):
    """A download was larger than allowed (not a network problem)."""


@dataclass(frozen=True)
class CatalogEntry:
    id: str
    name: str
    description: str
    category: str
    version: int
    sha256: str
    url: str
    size: int
    min_app_version: str

    @property
    def compatible(self) -> bool:
        """False if this app is too old for the setup."""
        return version_tuple(self.min_app_version) <= version_tuple(VERSION)


@dataclass
class CatalogResult:
    entries: list[CatalogEntry] = field(default_factory=list)
    updates: list[str] = field(default_factory=list)  # local official ids with a newer version
    from_cache: bool = False
    error: str | None = None  # friendly message for the UI, or None


def version_tuple(text: str) -> tuple[int, ...]:
    parts = tuple(int(p) for p in text.split("."))
    return parts + (0,) * (4 - len(parts))


def is_https(url: object) -> bool:
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) <= 32 for c in url):
        return False
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname)


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_https(newurl):
            raise urllib.error.URLError("redirect to a non-https address refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_fetch(url: str, max_bytes: int = MAX_SETUP_BYTES) -> bytes:
    """Default downloader: HTTPS only (also after redirects), 10 s timeout, size cap."""
    if not is_https(url):
        raise ValueError("only https addresses are allowed")
    opener = urllib.request.build_opener(_HttpsOnlyRedirects)
    request = urllib.request.Request(url, headers={"User-Agent": f"FrameTrigger/{VERSION}"})
    with opener.open(request, timeout=FETCH_TIMEOUT_S) as response:
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise DownloadTooBig(f"download over {max_bytes} bytes")
    return data


def _entry(raw: object) -> CatalogEntry:
    if not isinstance(raw, dict):
        raise ValueError("entry is not an object")

    def text(key: str, limit: int, newlines: bool = False) -> str:
        v = raw.get(key, "")
        if not isinstance(v, str) or len(v) > limit or strip_control(v, newlines) != v:
            raise ValueError(f"bad {key}")
        return v

    def number(key: str, lo: int, hi: int) -> int:
        v = raw.get(key)
        if type(v) is not int or not lo <= v <= hi:
            raise ValueError(f"bad {key}")
        return v

    entry = CatalogEntry(
        id=text("id", 64), name=text("name", TEXT_LIMITS["name"]),
        description=text("description", TEXT_LIMITS["description"], newlines=True),
        category=text("category", TEXT_LIMITS["category"]),
        version=number("version", 1, MAX_OFFICIAL_VERSION), sha256=text("sha256", 64),
        url=text("url", 2048), size=number("size", 1, MAX_SETUP_BYTES),
        min_app_version=text("min_app_version", 23) or "0",
    )
    if not OFFICIAL_ID_RE.match(entry.id) or not is_valid_id(entry.id) or not entry.name.strip():
        raise ValueError("bad id or name")
    if not _SHA_RE.match(entry.sha256) or not is_https(entry.url):
        raise ValueError("bad sha256 or url")
    if not _VERSION_RE.match(entry.min_app_version):
        raise ValueError("bad min_app_version")
    return entry


def parse_catalog(data: bytes) -> tuple[datetime, list[CatalogEntry]]:
    """Parse VERIFIED catalog bytes. Bad entries are skipped (and logged)."""
    raw = parse_json(data, MAX_CATALOG_BYTES, "catalog")
    if not isinstance(raw, dict) or raw.get("format") != CATALOG_FORMAT \
            or type(raw.get("format")) is not int or not isinstance(raw.get("setups"), list):
        raise SetupError(MSG_BAD_CATALOG, "bad catalog header")
    try:
        generated = datetime.fromisoformat(raw.get("generated"))
    except (TypeError, ValueError):
        raise SetupError(MSG_BAD_CATALOG, "bad 'generated' time")
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)
    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    for i, item in enumerate(raw["setups"][:MAX_ENTRIES]):
        try:
            entry = _entry(item)
        except ValueError as e:
            log.warning("Skipping official catalog entry %d: %s", i, e)
            continue
        if entry.id in seen:
            log.warning("Skipping duplicate official catalog entry %s", entry.id)
            continue
        seen.add(entry.id)
        entries.append(entry)
    return generated, entries


class OfficialLibrary:
    """Bundled, downloaded and installed official setups."""

    def __init__(self, root: Path | None = None, bundled_dir: Path | None = None,
                 fetch: Callable[[str], bytes] | None = None,
                 public_keys: list[bytes] | None = None, cache_dir: Path | None = None):
        self.root = Path(root) if root is not None else paths.official_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.bundled_dir = Path(bundled_dir) if bundled_dir is not None else BUNDLED_DIR
        self.fetch = fetch or https_fetch
        self.public_keys = list(keys.PUBLIC_KEYS if public_keys is None else public_keys)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else paths.cache_dir()
        self._verified: dict[str, CatalogEntry] = {}

    @property
    def enabled(self) -> bool:
        """Downloads are possible only with at least one public key."""
        return bool(self.public_keys)

    # ---- local setups
    @staticmethod
    def _as_official(bundle: SetupBundle, official_id: str, version: int) -> SetupBundle:
        s = bundle.setup
        source = Source(kind="official", official_id=official_id, official_version=version,
                        note=s.source.note)
        return validate_bundle(SetupBundle(replace(s, id=official_id, source=source),
                                           bundle.images))

    def list_bundled(self) -> list[SetupBundle]:
        """Official setups shipped with the app (``bundled/*.ftsetup``)."""
        out = []
        if not self.bundled_dir.is_dir():
            return out
        for path in sorted(self.bundled_dir.glob("*.ftsetup")):
            try:
                b = read_ftsetup(path)
                oid = b.setup.source.official_id or b.setup.id
                if not OFFICIAL_ID_RE.match(oid):
                    raise SetupError("This official setup has an invalid ID.", oid)
                out.append(self._as_official(b, oid, max(1, b.setup.source.official_version)))
            except SetupError as e:
                log.warning("Skipping bundled official setup %s: %s (%s)", path, e, e.detail)
        return out

    def list_installed(self) -> list[SetupBundle]:
        """Official setups downloaded from the catalog, sorted by name."""
        out = []
        for child in sorted(self.root.iterdir()):
            if not child.is_dir() or not OFFICIAL_ID_RE.match(child.name):
                continue
            try:
                b = read_setup_dir(child)
                src = b.setup.source
                if src.kind != "official" or src.official_id != child.name \
                        or b.setup.id != child.name:
                    raise SetupError("This official setup is damaged.", "source mismatch")
                out.append(b)
            except SetupError as e:
                log.warning("Skipping installed official setup %s: %s (%s)", child, e, e.detail)
        return sorted(out, key=lambda b: b.setup.name.lower())

    def installed_versions(self) -> dict[str, int]:
        """official id -> newest version on this PC (installed or bundled with the app)."""
        versions: dict[str, int] = {}
        for b in self.list_bundled() + self.list_installed():
            v = b.setup.source.official_version
            versions[b.setup.id] = max(v, versions.get(b.setup.id, 0))
        return versions

    # ---- catalog
    def _get(self, url: str, limit: int) -> bytes:
        data = self.fetch(url)
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError("download returned no data")
        if len(data) > limit:
            raise DownloadTooBig(f"download too big ({len(data)} > {limit} bytes)")
        return bytes(data)

    def _load_cache(self) -> tuple[datetime, list[CatalogEntry]] | None:
        """The last catalog that passed the checks (verified again on every read)."""
        try:
            data = (self.cache_dir / CACHE_FILE).read_bytes()
            sig = (self.cache_dir / CACHE_SIG_FILE).read_bytes()
        except OSError:
            return None
        if len(data) > MAX_CATALOG_BYTES or len(sig) > MAX_SIGNATURE_BYTES \
                or not verify_signature(data, sig, self.public_keys):
            log.warning("Ignoring the cached official catalog: it failed verification")
            return None
        try:
            return parse_catalog(data)
        except SetupError:
            return None

    def _result(self, entries: list[CatalogEntry], from_cache: bool,
                error: str | None) -> CatalogResult:
        self._verified = {e.id: e for e in entries}
        installed = self.installed_versions()
        updates = [e.id for e in entries
                   if e.id in installed and installed[e.id] < e.version and e.compatible]
        return CatalogResult(entries=list(entries), updates=updates, from_cache=from_cache,
                             error=error)

    def _fallback(self, error_no_cache: str, error_cached: str) -> CatalogResult:
        cached = self._load_cache()
        if cached is None:
            return CatalogResult(error=error_no_cache)
        return self._result(cached[1], from_cache=True, error=error_cached)

    def check_catalog(self, url: str) -> CatalogResult:
        """Download and verify the official list. Never raises; problems go in `.error`."""
        if not url or not self.public_keys:
            return CatalogResult(error=MSG_OFF)
        if not is_https(url):
            return CatalogResult(error=MSG_HTTP)
        try:
            data = self._get(url, MAX_CATALOG_BYTES)
            sig = self._get(url + ".sig", MAX_SIGNATURE_BYTES)
        except DownloadTooBig as e:
            log.warning("Official catalog download refused: %s", e)
            return self._fallback(MSG_BAD_CATALOG, MSG_BAD_CATALOG)
        except Exception as e:  # any network/HTTP problem
            log.warning("Official catalog download failed: %s", e)
            return self._fallback(MSG_OFFLINE, MSG_OFFLINE_CACHED)
        if not verify_signature(data, sig, self.public_keys):  # BEFORE parsing anything
            log.warning("Official catalog signature check failed")
            return self._fallback(MSG_BAD_SIGNATURE, MSG_BAD_SIGNATURE)
        try:
            generated, entries = parse_catalog(data)
        except SetupError as e:
            log.warning("Official catalog unreadable: %s", e.detail)
            return self._fallback(MSG_BAD_CATALOG, MSG_BAD_CATALOG)
        cached = self._load_cache()
        if cached is not None and generated < cached[0]:
            # An older (replayed) catalog must not hide newer versions we already know.
            log.warning("Official catalog is older than the cached one; keeping the cache")
            return self._result(cached[1], from_cache=True, error=None)
        try:
            paths.atomic_write_bytes(self.cache_dir / CACHE_FILE, data)
            paths.atomic_write_bytes(self.cache_dir / CACHE_SIG_FILE, sig)
        except OSError as e:
            log.warning("Couldn't cache the official catalog: %s", e)
        return self._result(entries, from_cache=False, error=None)

    # ---- install / copy
    def _known_entry(self, entry: CatalogEntry | dict) -> CatalogEntry | None:
        """The matching entry of the last VERIFIED catalog, or None.

        Accepts a CatalogEntry or a plain dict with the same fields (e.g. its __dict__);
        only the id is used for the lookup, and every field must match exactly."""
        oid = entry.get("id") if isinstance(entry, dict) else getattr(entry, "id", None)
        if not isinstance(oid, str):
            return None
        known = self._verified.get(oid)
        if known is None:
            cached = self._load_cache()
            if cached is not None:
                known = {e.id: e for e in cached[1]}.get(oid)
        if known is None:
            return None
        fields = entry if isinstance(entry, dict) else getattr(entry, "__dict__", {})
        same = all(fields.get(f) == getattr(known, f) for f in CatalogEntry.__dataclass_fields__)
        return known if same else None

    def install(self, entry: CatalogEntry | dict) -> SetupBundle:
        """Download, check and install (or update) one official setup.

        `entry` must come from the last verified catalog (a CatalogEntry or its fields
        as a dict); anything else is refused."""
        if not self.public_keys:
            raise SetupError(MSG_OFF)
        known = self._known_entry(entry)
        if known is None:  # only entries from a verified catalog
            raise SetupError(MSG_NOT_LISTED, "entry not in the verified catalog")
        entry = known
        if not entry.compatible:
            raise SetupError(MSG_NEWER_APP, entry.min_app_version)
        if not is_https(entry.url):
            raise SetupError(MSG_HTTP, entry.url)
        try:
            data = self._get(entry.url, MAX_SETUP_BYTES)
        except DownloadTooBig as e:
            raise SetupError(MSG_BAD_DOWNLOAD, str(e))
        except Exception as e:
            raise SetupError(MSG_DOWNLOAD, f"{type(e).__name__}: {e}"[:300])
        if len(data) != entry.size or sha256_hex(data) != entry.sha256:
            raise SetupError(MSG_BAD_DOWNLOAD, f"size/sha256 mismatch for {entry.id}")
        bundle = self._as_official(read_ftsetup(data), entry.id, entry.version)
        try:
            self._write_installed(entry.id, bundle)
        except OSError as e:
            raise SetupError("Couldn't save this setup. Check that the disk isn't full.",
                             f"{type(e).__name__}: {e}"[:300]) from e
        return bundle

    def _write_installed(self, official_id: str, bundle: SetupBundle) -> None:
        final = self.root / official_id
        if not final.exists():
            write_new_setup_dir(self.root, official_id, bundle)
            return
        tag = uuid.uuid4().hex[:8]
        tmp, old = self.root / f".new-{official_id}-{tag}", self.root / f".old-{official_id}-{tag}"
        try:
            write_setup_dir(tmp, bundle)
            os.rename(final, old)
            os.rename(tmp, final)
        except BaseException:
            if old.exists() and not final.exists():
                os.rename(old, final)
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        shutil.rmtree(old, ignore_errors=True)

    def find(self, official_id: str) -> SetupBundle | None:
        """The newest local copy (installed or bundled) of an official setup."""
        candidates = [b for b in self.list_installed() + self.list_bundled()
                      if b.setup.id == official_id]
        if not candidates:
            return None
        return max(candidates, key=lambda b: b.setup.source.official_version)

    def copy_to_personal(self, official_id: str, store: SetupStore) -> Setup:
        """Make an editable personal copy (new id). Later official updates never change it."""
        bundle = self.find(official_id)
        if bundle is None:
            raise SetupError(MSG_NOT_INSTALLED, str(official_id)[:100])
        src = bundle.setup.source
        source = Source(kind="official", official_id=official_id,
                        official_version=src.official_version)
        return store.create(SetupBundle(replace(bundle.setup, id=new_id(), source=source),
                                        dict(bundle.images)))
