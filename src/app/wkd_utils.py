"""z-base32 encoding for Web Key Directory (RFC 9080) local-part hashes."""

from __future__ import annotations

import hashlib

ZBASE32_ALPHABET = "ybndrfg8ejkmcpqxot1uwisza345h769"


def zbase32_encode(data: bytes) -> str:
    """Encode bytes with the z-base-32 alphabet used by WKD."""
    bits = 0
    value = 0
    out: list[str] = []
    for byte in data:
        value = (value << 8) | byte
        bits += 8
        while bits >= 5:
            bits -= 5
            out.append(ZBASE32_ALPHABET[(value >> bits) & 31])
    if bits:
        out.append(ZBASE32_ALPHABET[(value << (5 - bits)) & 31])
    return "".join(out)


def wkd_hash(local_part: str) -> str:
    """Return the 32-char WKD hash of a lowercased ASCII local-part."""
    normalized = "".join(c.lower() if "A" <= c <= "Z" else c for c in local_part)
    return zbase32_encode(hashlib.sha1(normalized.encode("utf-8")).digest())
