"""App self-update: only from GitHub over HTTPS, exact size + SHA-256, optional signature."""

import hashlib
import io
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from frametrigger.services import updater
from frametrigger.services.updater import UpdateError, UpdateInfo

EXE = b"MZ" + b"\x00" * 5000
URL = "https://github.com/someone/frametrigger/releases/latest/download/update.json"


def manifest(version="99.0.0", url="https://github.com/someone/frametrigger/releases/download/v99.0.0/FrameTrigger.exe",
             data=EXE, **over):
    d = {"app": "FrameTrigger", "version": version, "url": url, "sha256": hashlib.sha256(data).hexdigest(),
         "size": len(data), "notes": "New stuff"}
    d.update(over)
    return json.dumps(d).encode()


def fake_fetch(files):
    def f(url, limit):
        return files[url]
    return f


def test_newer_version_found():
    info = updater.check(URL, fetch=fake_fetch({URL: manifest()}), public_keys=[])
    assert info.version == "99.0.0" and info.size == len(EXE)


def test_same_or_older_version_is_up_to_date():
    assert updater.check(URL, fetch=fake_fetch({URL: manifest(version="0.0.1")}), public_keys=[]) is None


@pytest.mark.parametrize("bad", [
    {"url": "http://github.com/x/FrameTrigger.exe"},              # not HTTPS
    {"url": "https://evil.example.com/FrameTrigger.exe"},         # not GitHub
    {"sha256": "abc"}, {"size": 0}, {"app": "Other"},
])
def test_bad_manifests_refused(bad):
    with pytest.raises(UpdateError):
        updater.check(URL, fetch=fake_fetch({URL: manifest(**bad)}), public_keys=[])


def test_manifest_url_must_be_github():
    with pytest.raises(UpdateError):
        updater.check("https://example.com/update.json", fetch=fake_fetch({}), public_keys=[])


def test_signature_required_when_keys_configured():
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    raw = manifest()
    good = {URL: raw, URL + ".sig": key.sign(raw).hex().encode()}
    assert updater.check(URL, fetch=fake_fetch(good), public_keys=[pub]).version == "99.0.0"
    forged = {URL: raw, URL + ".sig": Ed25519PrivateKey.generate().sign(raw).hex().encode()}
    with pytest.raises(UpdateError):
        updater.check(URL, fetch=fake_fetch(forged), public_keys=[pub])


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def test_download_checks_fingerprint(tmp_path):
    info = UpdateInfo("99.0.0", "https://github.com/x", hashlib.sha256(EXE).hexdigest(), len(EXE))
    out = updater.download(info, tmp_path / "new.exe", opener=lambda url: _Resp(EXE))
    assert out.read_bytes() == EXE
    tampered = EXE[:-1] + b"\x01"
    with pytest.raises(UpdateError):
        updater.download(info, tmp_path / "bad.exe", opener=lambda url: _Resp(tampered))
    assert not (tmp_path / "bad.exe").exists() and not (tmp_path / "bad.exe.part").exists()
    with pytest.raises(UpdateError):
        updater.download(info, tmp_path / "big.exe", opener=lambda url: _Resp(EXE + b"extra"))


def test_install_swaps_and_keeps_old(tmp_path):
    exe = tmp_path / "FrameTrigger.exe"
    exe.write_bytes(b"old")
    new = tmp_path / "FrameTrigger.new.exe"
    new.write_bytes(b"new")
    old = updater.install(new, exe)
    assert exe.read_bytes() == b"new" and old.read_bytes() == b"old" and not new.exists()


def test_versions_compare_as_numbers():
    assert updater.parse_version("0.10.0") > updater.parse_version("0.9.9")
    assert updater.parse_version("v1.2") == (1, 2)
