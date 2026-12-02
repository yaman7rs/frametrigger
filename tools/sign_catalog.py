#!/usr/bin/env python3
"""Developer-only tool for publishing official FrameTrigger setups. NOT shipped with the app.

    keygen <private_key_path>                 make a signing key (stored OUTSIDE the repo)
                                              and print the public key for official/keys.py
    sign <catalog.json> <private_key_path>    write <catalog.json>.sig next to the catalog
    entry <file.ftsetup> <url> <version> [--id ID]
                                              print a catalog entry (sha256/size filled in)

catalog.json: {"format": 1, "generated": "2026-12-01T12:00:00+00:00", "setups": [<entries>]}

Workflow: export the setup as .ftsetup, upload it, run `entry` and paste the output into
catalog.json's "setups" list, bump "generated", run `sign`, upload catalog.json and
catalog.json.sig. Never commit or share the private key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from frametrigger import VERSION  # noqa: E402
from frametrigger.official.catalog import OFFICIAL_ID_RE, is_https, parse_catalog  # noqa: E402
from frametrigger.official.verify import sha256_hex, verify_signature  # noqa: E402
from frametrigger.profiles.archive import read_ftsetup  # noqa: E402
from frametrigger.profiles.errors import SetupError  # noqa: E402


def _inside_repo(path: Path) -> bool:
    path = path.resolve()
    return path == REPO or REPO in path.parents


def _public_bytes(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw,
                                         serialization.PublicFormat.Raw)


def _load_private(path: Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("error: that file is not an Ed25519 private key")
    return key


def cmd_keygen(args) -> int:
    path = Path(args.private_key_path)
    if _inside_repo(path):
        raise SystemExit("error: keep the private key OUTSIDE the repository")
    if path.exists():
        raise SystemExit("error: that file already exists; not overwriting a key")
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    print(f"Private key written to {path} - back it up and never share it.")
    print("Public key (add to frametrigger/official/keys.py PUBLIC_KEYS):")
    print(_public_bytes(key).hex())
    return 0


def cmd_sign(args) -> int:
    catalog = Path(args.catalog)
    data = catalog.read_bytes()
    try:
        _generated, entries = parse_catalog(data)  # refuse to sign a broken catalog
    except SetupError as e:
        raise SystemExit(f"error: catalog is not valid: {e} ({e.detail})")
    key = _load_private(Path(args.private_key_path))
    sig = key.sign(data)
    assert verify_signature(data, sig, [_public_bytes(key)])
    out = catalog.with_name(catalog.name + ".sig")
    out.write_text(sig.hex() + "\n", encoding="ascii")
    print(f"Signed {len(entries)} setup(s): {out}")
    print(f"Public key: {_public_bytes(key).hex()}")
    return 0


def cmd_sign_file(args) -> int:
    """Sign any file as-is (used for the app's update.json)."""
    path = Path(args.file)
    data = path.read_bytes()
    key = _load_private(Path(args.private_key_path))
    sig = key.sign(data)
    assert verify_signature(data, sig, [_public_bytes(key)])
    out = path.with_name(path.name + ".sig")
    out.write_text(sig.hex() + "\n", encoding="ascii")
    print(f"Signed {path.name}: {out}")
    return 0


def cmd_entry(args) -> int:
    path = Path(args.ftsetup)
    data = path.read_bytes()
    try:
        bundle = read_ftsetup(data)
    except SetupError as e:
        raise SystemExit(f"error: {path} is not a valid setup: {e} ({e.detail})")
    if not is_https(args.url):
        raise SystemExit("error: the url must start with https://")
    s = bundle.setup
    official_id = args.id or s.source.official_id or s.id
    if not OFFICIAL_ID_RE.match(official_id):
        raise SystemExit("error: id must be lowercase letters, digits, '-' or '_' (max 64)")
    entry = {
        "id": official_id, "name": s.name, "description": s.description,
        "category": s.category, "version": args.version, "sha256": sha256_hex(data),
        "url": args.url, "size": len(data), "min_app_version": args.min_app_version,
    }
    print(json.dumps(entry, indent=1, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen", help="create a signing key")
    k.add_argument("private_key_path")
    k.set_defaults(func=cmd_keygen)
    s = sub.add_parser("sign", help="sign catalog.json")
    s.add_argument("catalog")
    s.add_argument("private_key_path")
    s.set_defaults(func=cmd_sign)
    f = sub.add_parser("sign-file", help="sign any file as-is (e.g. update.json)")
    f.add_argument("file")
    f.add_argument("private_key_path")
    f.set_defaults(func=cmd_sign_file)
    e = sub.add_parser("entry", help="print a catalog entry for a .ftsetup file")
    e.add_argument("ftsetup")
    e.add_argument("url")
    e.add_argument("version", type=int)
    e.add_argument("--id", default="")
    e.add_argument("--min-app-version", default=VERSION)
    e.set_defaults(func=cmd_entry)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
