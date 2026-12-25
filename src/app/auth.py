"""Bearer-token authentication for public deployments.

Only a SHA-256 hash of the bearer token is persisted. The hash lives in
data/auth_token (0600) or in auth_token_hash in config.yaml.
"""

from __future__ import annotations

import hashlib
import secrets

from .config import Settings


def current_token_hash(settings: Settings) -> str | None:
    """Return the active bearer-token hash, if any."""
    path = settings.resolve_path(settings.auth_token_file)
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    return settings.auth_token_hash


def token_matches(settings: Settings, token: str) -> bool:
    expected = current_token_hash(settings)
    if not expected:
        return False
    actual = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return secrets.compare_digest(actual, expected)
