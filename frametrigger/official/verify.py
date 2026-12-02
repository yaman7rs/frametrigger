"""Signature and hash checks for official setups (Ed25519 + SHA-256)."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

log = logging.getLogger(__name__)

SIGNATURE_BYTES = 64
PUBLIC_KEY_BYTES = 32


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def decode_signature(raw: bytes) -> bytes | None:
    """A detached signature: 64 raw bytes, or 128 hex characters (as written by
    tools/sign_catalog.py). Returns None if it is neither."""
    if not isinstance(raw, (bytes, bytearray)):
        return None
    raw = bytes(raw)
    if len(raw) == SIGNATURE_BYTES:
        return raw
    text = raw.strip()
    if len(text) == 2 * SIGNATURE_BYTES:
        try:
            return bytes.fromhex(text.decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            return None
    return None


def verify_signature(data: bytes, signature: bytes, public_keys: Iterable[bytes]) -> bool:
    """True if `signature` (raw or hex) is a valid Ed25519 signature of `data` by any key."""
    sig = decode_signature(signature)
    if sig is None or not isinstance(data, (bytes, bytearray)):
        return False
    for key in public_keys or ():
        if not isinstance(key, (bytes, bytearray)) or len(key) != PUBLIC_KEY_BYTES:
            log.warning("Ignoring a public key that isn't 32 bytes")
            continue
        try:
            Ed25519PublicKey.from_public_bytes(bytes(key)).verify(sig, bytes(data))
            return True
        except (InvalidSignature, ValueError):
            continue
    return False
