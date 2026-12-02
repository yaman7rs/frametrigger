"""Public keys the official setup list (catalog.json) must be signed with.

Only PUBLIC keys belong here (raw 32-byte Ed25519 keys, written as hex). The private
key is kept by the developer, outside this repository, and must never be committed.

To enable official setups, the developer adds the key printed by
`tools/sign_catalog.py keygen`, for example:

    PUBLIC_KEYS: list[bytes] = [
        bytes.fromhex("<64 hex characters printed by keygen>"),
    ]

More than one key may be listed (e.g. while switching to a new key); a catalog is
accepted when any of them verifies it. With an empty list, official downloads are
turned off.
"""

PUBLIC_KEYS: list[bytes] = []
