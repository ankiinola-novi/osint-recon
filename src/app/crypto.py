"""At-rest encryption helpers for the raw artifact archive.

The key is a 32-byte NaCL secretbox key stored outside the archive (default
data/encryption.key, mode 0600). Raw artifacts and their metadata sidecars are
encrypted with XChaCha20-Poly1305; the ciphertext is content-addressed by the
SHA-256 of the plaintext so replay and dedupe keep working.
"""

from __future__ import annotations

import base64
from pathlib import Path

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox
from nacl.utils import random

KEY_BYTES = 32
SIDECAR_MAGIC = b"OSINT1\n"


class RawEncryptionError(Exception):
    """Raised when a raw artifact cannot be decrypted with the active key."""


def load_or_create_key(path: Path) -> bytes:
    """Load a raw-store key, generating a 0600 key file on first use."""
    if path.exists():
        data = path.read_bytes().strip()
        if len(data) == KEY_BYTES:
            return data
        try:
            key = base64.b64decode(data, validate=True)
        except ValueError as exc:
            raise RawEncryptionError(f"Invalid encryption key file: {path}") from exc
        if len(key) != KEY_BYTES:
            raise RawEncryptionError(f"Invalid encryption key length in {path}")
        return key

    path.parent.mkdir(parents=True, exist_ok=True)
    key = random(KEY_BYTES)
    path.write_bytes(base64.b64encode(key) + b"\n")
    path.chmod(0o600)
    return key


def encrypt(key: bytes, plaintext: bytes) -> bytes:
    """Encrypt plaintext with SecretBox, returning nonce || ciphertext."""
    return SecretBox(key).encrypt(plaintext)


def decrypt(key: bytes, ciphertext: bytes) -> bytes:
    """Decrypt SecretBox output, raising RawEncryptionError on failure."""
    try:
        return SecretBox(key).decrypt(ciphertext)
    except CryptoError as exc:
        raise RawEncryptionError("Raw artifact could not be decrypted") from exc
