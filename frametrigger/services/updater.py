"""Updates the installed FrameTrigger.exe from the developer's GitHub Releases.

Each release publishes `update.json` next to `FrameTrigger.exe`:
    {"app": "FrameTrigger", "version": "0.3.1", "url": "https://github.com/.../FrameTrigger.exe",
     "sha256": "<64 hex>", "size": 12345678, "notes": "What's new"}
plus `update.json.sig` when a signing key is set up. The app:
  * only talks HTTPS to GitHub's own hosts (redirects included),
  * requires a valid signature whenever official public keys are configured,
  * downloads the new exe next to the old one and checks its exact size and SHA-256,
  * swaps the files (a running exe can be renamed on Windows, not overwritten) and restarts.
Nothing is sent except the download requests themselves.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from frametrigger import VERSION

UPDATE_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
MAX_MANIFEST = 64 * 1024
MAX_SIG = 1024
MAX_EXE = 400 * 1024 * 1024
TIMEOUT_S = 20


class UpdateError(Exception):
    """Message is shown to the player."""


@dataclass
class UpdateInfo:
    version: str
    url: str
    sha256: str
    size: int
    notes: str = ""


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    if not nums:
        raise UpdateError("The update has an unreadable version number.")
    return tuple(int(n) for n in nums[:4])


def default_url() -> str:
    """Set by the release build (CI) to this repo's 'latest release' update.json."""
    try:
        from frametrigger._build_info import UPDATE_URL  # written by the GitHub build
        return UPDATE_URL
    except ImportError:
        return ""


def _check_url(url: str) -> None:
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or (p.hostname or "").lower() not in UPDATE_HOSTS:
        raise UpdateError("Updates can only come from GitHub over a secure connection.")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    _check_url(url)
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": f"FrameTrigger/{VERSION}"})
    return opener.open(req, timeout=TIMEOUT_S)


def fetch(url: str, limit: int) -> bytes:
    try:
        with _open(url) as r:
            data = r.read(limit + 1)
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError(f"Couldn't reach GitHub ({e.__class__.__name__}). Check your internet.") from e
    if len(data) > limit:
        raise UpdateError("The update information is too large.")
    return data


def check(url: str, fetch=fetch, public_keys=None) -> UpdateInfo | None:
    """Returns the newer version's info, or None if this one is up to date."""
    if not url:
        raise UpdateError("Updates aren't set up for this build yet.")
    _check_url(url)
    if public_keys is None:
        from frametrigger.official.keys import PUBLIC_KEYS as public_keys
    raw = fetch(url, MAX_MANIFEST)
    if public_keys:
        from frametrigger.official.verify import verify_signature
        sig = fetch(url + ".sig", MAX_SIG)
        if not verify_signature(raw, sig, public_keys):
            raise UpdateError("The update isn't signed by the FrameTrigger developer, so it was refused.")
    try:
        d = json.loads(raw.decode("utf-8"))
        info = UpdateInfo(version=str(d["version"]), url=str(d["url"]), sha256=str(d["sha256"]).lower(),
                          size=int(d["size"]), notes=str(d.get("notes", ""))[:2000])
        assert d.get("app") == "FrameTrigger"
    except Exception as e:
        raise UpdateError("The update information is damaged.") from e
    _check_url(info.url)
    if not re.fullmatch(r"[0-9a-f]{64}", info.sha256) or not 0 < info.size <= MAX_EXE:
        raise UpdateError("The update information is damaged.")
    if parse_version(info.version) <= parse_version(VERSION):
        return None
    return info


def download(info: UpdateInfo, dest: Path, opener=_open, progress=None) -> Path:
    """Download to `dest` and verify size + SHA-256. Deletes the file if anything is off."""
    h = hashlib.sha256()
    done = 0
    tmp = dest.with_name(dest.name + ".part")
    try:
        with opener(info.url) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                done += len(chunk)
                if done > info.size:
                    raise UpdateError("The download is bigger than expected, so it was refused.")
                h.update(chunk)
                f.write(chunk)
                if progress:
                    progress(done, info.size)
        if done != info.size or h.hexdigest() != info.sha256:
            raise UpdateError("The download doesn't match the update's fingerprint, so it was refused.")
        os.replace(tmp, dest)
        return dest
    except UpdateError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise UpdateError(f"The download failed ({e.__class__.__name__}).") from e


def can_self_update() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def current_exe() -> Path:
    return Path(sys.executable).resolve()


def install(new_exe: Path, exe: Path) -> Path:
    """Swap the files: exe -> FrameTrigger.old.exe, new -> exe. Returns the old file's path."""
    old = exe.with_name(exe.stem + ".old" + exe.suffix)
    if old.exists():
        old.unlink()
    os.replace(exe, old)          # allowed on Windows even while it runs
    try:
        os.replace(new_exe, exe)
    except Exception:
        os.replace(old, exe)      # put the working version back
        raise
    return old


def restart(exe: Path) -> None:
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen([str(exe)], close_fds=True, creationflags=flags)


def cleanup_old() -> None:
    """After an update: remove the previous version's file."""
    if not can_self_update():
        return
    exe = current_exe()
    old = exe.with_name(exe.stem + ".old" + exe.suffix)
    try:
        old.unlink(missing_ok=True)
    except OSError:
        pass
