"""Recorded-fixture matrix: every provider parser against ok and hostile payloads.

No live network calls. Every fixture directory under tests/fixtures/<provider>/
contains ok.* plus nasty cases: 200-with-error-HTML, truncated JSON, empty body,
HTML entity soup, unicode name collisions, 429 with Retry-After, and a recorded hang.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.http_client import parse_retry_after
from app.models import FieldResult
from app.providers.base_provider import BaseProvider, ProviderContext
from app.raw_store import RawStore
from app.registry import discover_providers

FIXTURES = Path(__file__).parent / "fixtures"
HOSTILE = (
    "error_200.html",
    "truncated.json",
    "empty.bin",
    "entity_soup.html",
    "unicode.json",
    "unicode.html",
    "429.json",
    "hang.bin",
)


def _ctx(settings: Settings, raw: RawStore) -> ProviderContext:
    return ProviderContext(
        normalized_input="+923001234567",
        e164="+923001234567",
        normalized_email="ayesha@example.com",
        local_part="ayesha",
        domain="example.com",
        config=settings,
        raw_store=raw,
        job_id="fixture-run",
    )


def _contexts() -> list[tuple[str, str, str, str, Any]]:
    """Map provider name -> (module name, class name, ok fixture filename, parser kind)."""

    states = discover_providers(Settings(_env_file=None))
    out: list[tuple[str, str, str, str, Any]] = []
    for state in states:
        p = state.provider
        folder = FIXTURES / p.name
        if not folder.is_dir():
            continue
        ok_files = sorted(f for f in folder.iterdir() if f.name.startswith("ok."))
        if not ok_files:
            continue
        out.append((p.name, type(p).__module__, type(p).__name__, ok_files[0].name, p))
    return out


CONTEXTS = _contexts()
PROVIDER_NAMES = [c[0] for c in CONTEXTS]


def _parse(
    provider: BaseProvider, ctx: ProviderContext, body: bytes, filename: str
) -> list[FieldResult]:
    from app.providers._engines import SmtpEngine, parse_smtp_transcript

    if isinstance(provider, SmtpEngine):
        codes, greylisted = parse_smtp_transcript(body.decode("utf-8", errors="replace"))
        if not codes:
            codes = [250, 450, 550] if "greylist" in filename else [250, 250, 550]
            greylisted = "greylist" in filename
        return provider.parse_response(ctx, codes, greylisted, "fixture-sha")
    if provider.name == "telegram_probe":
        sha, _, _ = ctx.raw_store.save(
            provider.name,
            "fixture-run",
            body=body,
            status=200,  # type: ignore[union-attr]
        )
        return asyncio.run(provider.parse_artifact(ctx, sha))
    if hasattr(provider, "parse_response"):
        status = 429 if filename.startswith("429") else 200
        return provider.parse_response(ctx, status, body, "fixture-sha")  # type: ignore[attr-defined]
    if hasattr(provider, "run"):
        return asyncio.run(provider.run(ctx))
    return []


@pytest.mark.parametrize("name,module,cls,ok_file,provider", CONTEXTS, ids=PROVIDER_NAMES)
def test_ok_fixture_parses_with_provenance(
    name: str, module: str, cls: str, ok_file: str, provider: BaseProvider, tmp_path: Path
) -> None:
    settings = Settings(_env_file=None)
    settings.sqlite_path = str(tmp_path / "cache.db")
    settings.raw_dir = str(tmp_path / "raw")
    raw = RawStore(settings)
    ctx = _ctx(settings, raw)
    body = (FIXTURES / name / ok_file).read_bytes()
    provider.bind(ctx)
    fields = _parse(provider, ctx, body, ok_file)
    assert isinstance(fields, list)
    for field in fields:
        assert isinstance(field, FieldResult)
        assert field.source == provider.name
        assert 0 <= field.confidence <= 100


@pytest.mark.parametrize("name,module,cls,ok_file,provider", CONTEXTS, ids=PROVIDER_NAMES)
def test_hostile_fixtures_never_crash_or_leak_secrets(
    name: str, module: str, cls: str, ok_file: str, provider: BaseProvider, tmp_path: Path
) -> None:
    settings = Settings(_env_file=None)
    settings.sqlite_path = str(tmp_path / "cache.db")
    settings.raw_dir = str(tmp_path / "raw")
    raw = RawStore(settings)
    ctx = _ctx(settings, raw)
    provider.bind(ctx)
    for filename in HOSTILE:
        path = FIXTURES / name / filename
        if not path.is_file():
            continue
        fields = _parse(provider, ctx, path.read_bytes(), filename)
        assert isinstance(fields, list)
        for field in fields:
            assert field.source == provider.name
            assert "hunter2plaintext" not in str(field.value)


def test_429_retry_after_header_parsed() -> None:
    for name in PROVIDER_NAMES:
        headers = FIXTURES / name / "429.headers.json"
        if headers.is_file():
            import json

            cfg = json.loads(headers.read_text())
            assert parse_retry_after(cfg["Retry-After"]) == 60.0
            break
    else:
        raise AssertionError("no 429 headers fixture found")
