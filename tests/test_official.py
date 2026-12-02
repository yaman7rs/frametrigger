import json
from dataclasses import replace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from frametrigger.official import keys
from frametrigger.official.catalog import (
    MSG_BAD_CATALOG,
    MSG_BAD_SIGNATURE,
    MSG_HTTP,
    MSG_OFF,
    MSG_OFFLINE,
    MSG_OFFLINE_CACHED,
    CatalogEntry,
    OfficialLibrary,
    https_fetch,
)
from frametrigger.official.verify import sha256_hex, verify_signature
from frametrigger.profiles.archive import export_ftsetup, ftsetup_bytes
from frametrigger.profiles.errors import SetupError
from frametrigger.profiles.store import SetupStore
from frametrigger.services import paths
from tests.profiles_helpers import home, ring_bundle  # noqa: F401

URL = "https://example.invalid/official/catalog.json"


class FakeNet:
    """url -> bytes; anything else (or offline) raises like a network error."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.offline = False
        self.calls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        if self.offline or url not in self.files:
            raise OSError("network unreachable")
        return self.files[url]


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


def pub(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw,
                                         serialization.PublicFormat.Raw)


def official_file(version: int, lead_ms: int = 2060) -> bytes:
    return ftsetup_bytes(ring_bundle("Akumu ring", timing={"lead_ms": lead_ms},
                                     description=f"v{version}"))


def entry_for(data: bytes, version: int, oid: str = "akumu-ring", **over) -> dict:
    e = {"id": oid, "name": "Akumu ring", "description": "Official", "category": "Akumu",
         "version": version, "sha256": sha256_hex(data),
         "url": f"https://example.invalid/official/{oid}-{version}.ftsetup",
         "size": len(data), "min_app_version": "0.3.0"}
    e.update(over)
    return e


def publish(net: FakeNet, key, entries: list[dict], generated="2026-12-01T10:00:00+00:00",
            files: dict[str, bytes] | None = None) -> bytes:
    catalog = json.dumps({"format": 1, "generated": generated, "setups": entries}).encode()
    net.files[URL] = catalog
    net.files[URL + ".sig"] = (key.sign(catalog).hex() + "\n").encode()
    for url, data in (files or {}).items():
        net.files[url] = data
    return catalog


@pytest.fixture
def lib(home, key):  # noqa: F811
    net = FakeNet()
    library = OfficialLibrary(fetch=net, public_keys=[pub(key)])
    library.net = net
    return library


def publish_v(lib, key, version, **kw):
    data = official_file(version, **kw)
    e = entry_for(data, version)
    publish(lib.net, key, [e], generated=f"2026-12-0{version}T10:00:00+00:00",
            files={e["url"]: data})
    return e


# ----------------------------------------------------------------- signatures

def test_verify_signature(key):
    data = b"hello"
    sig = key.sign(data)
    assert verify_signature(data, sig, [pub(key)])
    assert verify_signature(data, sig.hex().encode(), [pub(key)])
    assert not verify_signature(b"hellO", sig, [pub(key)])
    assert not verify_signature(data, sig, [pub(Ed25519PrivateKey.generate())])
    assert verify_signature(data, sig, [pub(Ed25519PrivateKey.generate()), pub(key)])
    assert not verify_signature(data, b"junk", [pub(key)])
    assert not verify_signature(data, sig, [b"short"])
    assert not verify_signature(data, sig, [])


def test_shipped_keys_are_public_only():
    assert isinstance(keys.PUBLIC_KEYS, list)
    assert all(isinstance(k, bytes) and len(k) == 32 for k in keys.PUBLIC_KEYS)


# ----------------------------------------------------------------- catalog

def test_valid_catalog(lib, key):
    publish_v(lib, key, 1)
    r = lib.check_catalog(URL)
    assert r.error is None and not r.from_cache and r.updates == []
    assert [e.id for e in r.entries] == ["akumu-ring"] and r.entries[0].version == 1
    assert (paths.cache_dir() / "official_catalog.json").is_file()


def test_disabled(home, key):  # noqa: F811
    net = FakeNet()
    assert OfficialLibrary(fetch=net, public_keys=[]).check_catalog(URL).error == MSG_OFF
    assert OfficialLibrary(fetch=net, public_keys=[pub(key)]).check_catalog("").error == MSG_OFF
    assert not OfficialLibrary(fetch=net, public_keys=[]).enabled
    assert net.calls == []


def test_http_rejected(lib, key):
    r = lib.check_catalog("http://example.invalid/catalog.json")
    assert r.error == MSG_HTTP and r.entries == [] and lib.net.calls == []
    with pytest.raises(ValueError):
        https_fetch("http://example.invalid/x")
    with pytest.raises(ValueError):
        https_fetch("file:///etc/passwd")


def test_http_entries_are_skipped(lib, key):
    data = official_file(1)
    good = entry_for(data, 1)
    bad = entry_for(data, 1, oid="plain", url="http://example.invalid/plain.ftsetup")
    evil = entry_for(data, 1, oid="../evil")
    publish(lib.net, key, [good, bad, evil])
    assert [e.id for e in lib.check_catalog(URL).entries] == ["akumu-ring"]


def test_tampered_catalog(lib, key):
    catalog = publish(lib.net, key, [entry_for(official_file(1), 1)])
    lib.net.files[URL] = catalog.replace(b"Akumu ring", b"Evil ring!")
    r = lib.check_catalog(URL)
    assert r.error == MSG_BAD_SIGNATURE and r.entries == []
    lib.net.files[URL + ".sig"] = b"0" * 128
    assert lib.check_catalog(URL).entries == []
    # signed by someone else
    other = Ed25519PrivateKey.generate()
    publish(lib.net, other, [entry_for(official_file(1), 1)])
    assert lib.check_catalog(URL).error == MSG_BAD_SIGNATURE


def test_tampered_catalog_falls_back_to_cache(lib, key):
    publish_v(lib, key, 1)
    assert lib.check_catalog(URL).error is None
    lib.net.files[URL] = lib.net.files[URL] + b" "
    r = lib.check_catalog(URL)
    assert r.from_cache and r.error == MSG_BAD_SIGNATURE and len(r.entries) == 1


def test_offline_cache_fallback(lib, key):
    assert lib.check_catalog(URL).error == MSG_OFFLINE  # nothing cached yet
    publish_v(lib, key, 1)
    lib.check_catalog(URL)
    lib.net.offline = True
    r = OfficialLibrary(fetch=lib.net, public_keys=lib.public_keys).check_catalog(URL)
    assert r.from_cache and r.error == MSG_OFFLINE_CACHED
    assert [e.id for e in r.entries] == ["akumu-ring"]


def test_tampered_cache_is_ignored(lib, key):
    publish_v(lib, key, 1)
    lib.check_catalog(URL)
    cache = paths.cache_dir() / "official_catalog.json"
    cache.write_bytes(cache.read_bytes().replace(b"Akumu", b"Evilx"))
    lib.net.offline = True
    r = lib.check_catalog(URL)
    assert r.entries == [] and r.error == MSG_OFFLINE


def test_oversized_catalog(lib, key):
    publish(lib.net, key, [entry_for(official_file(1), 1, description="x" * 400)] * 2000)
    assert lib.check_catalog(URL).error == MSG_BAD_CATALOG


def test_older_catalog_doesnt_replace_newer_cache(lib, key):
    publish_v(lib, key, 2)
    lib.check_catalog(URL)
    publish_v(lib, key, 1)  # replayed old catalog (older "generated")
    r = lib.check_catalog(URL)
    assert r.entries[0].version == 2


# ----------------------------------------------------------------- install

def test_install_and_update(lib, key):
    publish_v(lib, key, 1)
    entry = lib.check_catalog(URL).entries[0]
    b = lib.install(entry)
    assert b.setup.id == "akumu-ring" and b.setup.source.kind == "official"
    assert b.setup.source.official_version == 1
    installed = lib.list_installed()
    assert [x.setup.source.official_version for x in installed] == [1]
    assert (paths.official_dir() / "akumu-ring" / "setup.json").is_file()
    publish_v(lib, key, 2, lead_ms=1800)
    r = lib.check_catalog(URL)
    assert r.updates == ["akumu-ring"]
    lib.install(r.entries[0])
    (only,) = lib.list_installed()
    assert only.setup.source.official_version == 2 and only.setup.timing.lead_ms == 1800
    assert lib.check_catalog(URL).updates == []
    assert not [p for p in paths.official_dir().iterdir() if p.name.startswith(".")]


def test_sha_mismatch(lib, key):
    e = publish_v(lib, key, 1)
    good = lib.net.files[e["url"]]
    i = len(good) // 2
    lib.net.files[e["url"]] = good[:i] + bytes([good[i] ^ 1]) + good[i + 1:]  # same size
    entry = lib.check_catalog(URL).entries[0]
    with pytest.raises(SetupError, match="safety check"):
        lib.install(entry)
    lib.net.files[e["url"]] = good + b"\x00"  # bigger than the catalog says
    with pytest.raises(SetupError, match="safety check"):
        lib.install(entry)
    lib.net.files[e["url"]] = official_file(1, lead_ms=1)  # a different, valid setup
    with pytest.raises(SetupError, match="safety check"):
        lib.install(entry)
    assert lib.list_installed() == []


def test_install_requires_verified_entry(lib, key):
    publish_v(lib, key, 1)
    entry = lib.check_catalog(URL).entries[0]
    forged = replace(entry, url="https://evil.invalid/x.ftsetup")
    with pytest.raises(SetupError, match="isn't in the official list"):
        lib.install(forged)
    with pytest.raises(SetupError, match="isn't in the official list"):
        lib.install({**entry.__dict__, "sha256": "0" * 64})
    with pytest.raises(SetupError, match="isn't in the official list"):
        lib.install("akumu-ring")
    fresh = OfficialLibrary(fetch=lib.net, public_keys=lib.public_keys)
    assert fresh.install(entry).setup.id == entry.id  # known from the verified cache
    assert fresh.install(dict(entry.__dict__)).setup.id == entry.id  # plain dict works too
    with pytest.raises(SetupError):
        OfficialLibrary(fetch=lib.net, public_keys=[]).install(entry)


def test_install_download_problems(lib, key):
    e = publish_v(lib, key, 1)
    entry = lib.check_catalog(URL).entries[0]
    lib.net.offline = True
    with pytest.raises(SetupError, match="internet"):
        lib.install(entry)
    lib.net.offline = False
    lib.net.files[e["url"]] = b"PK\x03\x04" + b"x" * (e["size"] - 4)  # wrong bytes
    with pytest.raises(SetupError, match="safety check"):
        lib.install(entry)


def test_newer_app_needed(lib, key):
    data = official_file(1)
    e = entry_for(data, 1, min_app_version="99.0")
    publish(lib.net, key, [e], files={e["url"]: data})
    entry = lib.check_catalog(URL).entries[0]
    assert not entry.compatible
    with pytest.raises(SetupError, match="newer version"):
        lib.install(entry)


def test_update_never_touches_personal_copy(lib, key):
    publish_v(lib, key, 1)
    lib.install(lib.check_catalog(URL).entries[0])
    store = SetupStore()
    mine = lib.copy_to_personal("akumu-ring", store)
    assert mine.id != "akumu-ring" and mine.source.kind == "official"
    assert mine.source.official_id == "akumu-ring" and mine.source.official_version == 1
    folder = store.root / mine.id
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    publish_v(lib, key, 2, lead_ms=1800)
    lib.install(lib.check_catalog(URL).entries[0])
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    assert store.load(mine.id).setup.timing.lead_ms == 2060
    assert store.load(mine.id).setup.source.official_version == 1
    second = lib.copy_to_personal("akumu-ring", store)
    assert store.load(second.id).setup.timing.lead_ms == 1800
    with pytest.raises(SetupError, match="isn't installed"):
        lib.copy_to_personal("nope", store)


def test_bundled(home, tmp_path, key):  # noqa: F811
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    export_ftsetup(ring_bundle("Shipped ring", id="gowther-ring"), bundled / "gowther.ftsetup")
    (bundled / "broken.ftsetup").write_bytes(b"junk")
    lib = OfficialLibrary(bundled_dir=bundled, fetch=FakeNet(), public_keys=[])
    (b,) = lib.list_bundled()
    assert b.setup.id == "gowther-ring" and b.setup.source.kind == "official"
    assert b.setup.source.official_version == 1
    mine = lib.copy_to_personal("gowther-ring", SetupStore())
    assert mine.source.official_id == "gowther-ring"
    assert OfficialLibrary(bundled_dir=tmp_path / "none", public_keys=[]).list_bundled() == []
    # a newer version in the catalog counts as an update for a bundled setup
    net = FakeNet()
    data = official_file(2)
    e = entry_for(data, 2, oid="gowther-ring")
    publish(net, key, [e], files={e["url"]: data})
    online = OfficialLibrary(bundled_dir=bundled, fetch=net, public_keys=[pub(key)])
    r = online.check_catalog(URL)
    assert r.updates == ["gowther-ring"]
    online.install(r.entries[0])
    assert online.find("gowther-ring").setup.source.official_version == 2
    assert online.check_catalog(URL).updates == []
    OfficialLibrary(public_keys=[]).list_bundled()  # the real (maybe empty) folder works


# ----------------------------------------------------------------- developer tool

def test_sign_tool(tmp_path, capsys, home):  # noqa: F811
    from tools import sign_catalog

    keyfile = tmp_path / "secret" / "official.pem"
    assert sign_catalog.main(["keygen", str(keyfile)]) == 0
    pub_hex = capsys.readouterr().out.strip().splitlines()[-1]
    assert len(bytes.fromhex(pub_hex)) == 32
    with pytest.raises(SystemExit):
        sign_catalog.main(["keygen", str(keyfile)])  # never overwrites
    with pytest.raises(SystemExit):
        sign_catalog.main(["keygen", str(sign_catalog.REPO / "oops.pem")])  # not in the repo
    assert not (sign_catalog.REPO / "oops.pem").exists()

    setup_file = tmp_path / "akumu.ftsetup"
    export_ftsetup(ring_bundle("Akumu ring"), setup_file)
    url = "https://example.invalid/akumu.ftsetup"
    assert sign_catalog.main(["entry", str(setup_file), url, "3", "--id", "akumu-ring"]) == 0
    entry = json.loads(capsys.readouterr().out)
    assert entry["sha256"] == sha256_hex(setup_file.read_bytes())
    assert entry["size"] == setup_file.stat().st_size and entry["version"] == 3

    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"format": 1, "generated": "2026-12-01T00:00:00+00:00",
                                   "setups": [entry]}))
    assert sign_catalog.main(["sign", str(catalog), str(keyfile)]) == 0
    sig = (tmp_path / "catalog.json.sig").read_bytes()
    assert verify_signature(catalog.read_bytes(), sig, [bytes.fromhex(pub_hex)])

    net = FakeNet()
    net.files = {URL: catalog.read_bytes(), URL + ".sig": sig, url: setup_file.read_bytes()}
    lib = OfficialLibrary(fetch=net, public_keys=[bytes.fromhex(pub_hex)])
    r = lib.check_catalog(URL)
    assert r.error is None
    assert lib.install(r.entries[0]).setup.source.official_version == 3


def test_entry_dataclass_fields():
    assert [f for f in CatalogEntry.__dataclass_fields__] == [
        "id", "name", "description", "category", "version", "sha256", "url", "size",
        "min_app_version"]
