"""
Provider: telegram_probe

Data source: Telethon (MTProto) ResolvePhone using a locally stored Telegram session
(OSINT_TELEGRAM_SESSION). Public username/first/last/bio as exposed by Telegram's API.

Terms / licensing: Telethon LGPL-3.0; Telegram API terms apply; use a dedicated session
and respect flood-wait limits.

Rate limits: 1 concurrent probe; 8s timeout.

Confidence rationale: First-party Telegram account data (0.85, 7d half-life). Distinguishes
"user not found" from FLOODWAIT_PREMIUM/FLOODWAIT so rate limits are never misread as absence.
"""

from __future__ import annotations

from typing import Any

from app.models import FieldResult

from ._engines import read_artifact, safe_json
from .base_provider import BaseProvider, ProviderContext


class TelegramProbeProvider(BaseProvider):
    """Telegram ResolvePhone probe via Telethon."""

    name = "telegram_probe"
    kind = "phone"
    tier = "tier1"
    weight = 85
    reliability = 0.85
    cost_class = "free"
    cost_units = 0.0
    network = True
    requires_key = True
    key_env = "TELEGRAM_SESSION"
    half_life_days = 7.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    declared_fields = frozenset(
        {
            "telegram",
            "telegram_registered",
            "telegram_username",
            "telegram_first_name",
            "telegram_last_name",
            "telegram_bio",
            "name_candidates",
        }
    )

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        session = self.settings.key_for_env(self.key_env)
        if not session:
            raise RuntimeError("Missing OSINT_TELEGRAM_SESSION")
        try:
            from telethon import TelegramClient
            from telethon.errors import FloodWaitError
        except ImportError as exc:
            raise RuntimeError("telethon not installed (uv sync --group browser)") from exc
        api_id = self.settings.telegram_api_id
        api_hash = self.settings.telegram_api_hash
        if not api_id or not api_hash:
            raise RuntimeError("Telegram api_id/api_hash not configured")
        client = TelegramClient(session, api_id, api_hash)
        try:
            await client.connect()
            entity = await client.get_entity(ctx.e164 or ctx.normalized_input)
        except FloodWaitError as exc:  # noqa: F841 - report flood-wait distinctly
            return [
                self.make_field(
                    "telegram",
                    {"registered": None, "error": "flood_wait", "seconds": int(exc.seconds)},
                    0,
                )
            ]
        except Exception as exc:
            msg = str(exc).lower()
            if any(
                t in msg
                for t in ("not found", "no user", "username not occupied", "phone number not found")
            ):
                return [self.make_field("telegram", {"registered": False}, 85)]
            raise
        finally:
            await client.disconnect()

        data: dict[str, Any] = {
            "registered": True,
            "username": getattr(entity, "username", None),
            "first_name": getattr(entity, "first_name", None),
            "last_name": getattr(entity, "last_name", None),
            "bio": getattr(entity, "about", None),
        }
        return self.fields_from_entity(data)

    def fields_from_entity(self, data: dict[str, Any]) -> list[FieldResult]:
        """Convert a Telethon entity dict (or archived snapshot) into attributed fields."""
        names = [n for n in (data.get("first_name"), data.get("last_name")) if n]
        fields = [self.make_field("telegram", data, 85)]
        for key in ("username", "first_name", "last_name", "bio"):
            if data.get(key):
                fields.append(self.make_field(f"telegram_{key}", data[key], 85))
        if names:
            fields.append(self.make_field("name_candidates", [" ".join(names)], 80))
        return fields

    async def parse_artifact(self, ctx: ProviderContext, sha: str) -> list[FieldResult]:
        data = safe_json(read_artifact(ctx, sha))
        if not isinstance(data, dict) or not data:
            return []
        if data.get("registered") is False:
            return [self.make_field("telegram", {"registered": False}, 85)]
        if data.get("error") == "flood_wait":
            return [
                self.make_field(
                    "telegram",
                    {"registered": None, "error": "flood_wait", "seconds": data.get("seconds")},
                    0,
                )
            ]
        return self.fields_from_entity(data)
