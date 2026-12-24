"""CLI: replay parsers from archived raw artifacts, prune retention, and dry-run plans."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from phonenumbers import parse as parse_phone
from sqlmodel import Session, col, select

from .cache import CacheStore
from .config import Settings, get_settings
from .jobs import JobManager, normalize_subject, redact_field_value, scrub_secrets
from .models import Job, JobCreateRequest, ProviderCall
from .phone_utils import format_variants, normalize_phone
from .providers.base_provider import ProviderContext
from .raw_store import RawStore
from .registry import discover_providers


def replay_job(
    job_id: str,
    settings: Settings | None = None,
    provider_filter: str | None = None,
    *,
    reveal_secrets: bool = False,
) -> list[dict[str, Any]]:
    """Re-run parsers against archived raw bytes with zero network calls."""
    settings = settings or get_settings()
    cache = CacheStore(settings)
    raw = RawStore(settings)
    providers = {s.provider.name: s.provider for s in discover_providers(settings)}
    out: list[dict[str, Any]] = []
    with Session(cache.engine) as session:
        job = session.get(Job, job_id)
        calls = session.exec(
            select(ProviderCall).where(
                ProviderCall.job_id == job_id,
                col(ProviderCall.raw_sha256).is_not(None),
            )
        ).all()
    if job is None:
        return []
    subject = job.subject_value
    e164: str | None = None
    parsed = None
    normalized_email: str | None = None
    local_part: str | None = None
    domain: str | None = None
    formats: dict[str, str] = {}
    if job.subject_type == "phone":
        e164, parsed = normalize_phone(subject)
        formats = format_variants(e164, parsed)
    else:
        normalized_email = subject
        local_part, domain = subject.rsplit("@", 1)
    for call in calls:
        if provider_filter and call.provider != provider_filter:
            continue
        provider = providers.get(call.provider)
        if provider is None or call.raw_sha256 is None:
            continue
        ctx = ProviderContext(
            normalized_input=subject,
            config=settings,
            raw_store=raw,
            job_id=job_id,
            artifact_sha256=call.raw_sha256,
            e164=e164,
            parsed_phone=parse_phone(e164, None) if e164 else None,
            normalized_email=normalized_email,
            local_part=local_part,
            domain=domain,
            formats=formats,
            reveal_secrets=reveal_secrets,
        )
        try:
            fields = asyncio.run(provider.parse_artifact(ctx, call.raw_sha256))
        except NotImplementedError:
            continue
        except Exception as exc:  # noqa: BLE001 - isolated replay failures
            out.append(
                {
                    "provider": call.provider,
                    "sha256": call.raw_sha256,
                    "error": scrub_secrets(str(exc)),
                }
            )
            continue
        if not reveal_secrets:
            for field in fields:
                if field.sensitive:
                    field.value = redact_field_value(field.value)
        out.append(
            {
                "provider": call.provider,
                "sha256": call.raw_sha256,
                "fields": [f.model_dump(mode="json") for f in fields],
            }
        )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OSINT replay, retention, and planning CLI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--replay", metavar="JOB_ID", help="Re-parse archived raw artifacts for a job"
    )
    group.add_argument("--prune", action="store_true", help="Prune raw artifacts past retention")
    group.add_argument(
        "--dry-run", action="store_true", help="Print provider plan and estimated cost"
    )
    parser.add_argument("--provider", help="Restrict --replay to one provider")
    parser.add_argument("--days", type=int, help="Override raw retention days for --prune")
    parser.add_argument("--subject-type", choices=["phone", "email"], default="phone")
    parser.add_argument("--subject-value", default="")
    parser.add_argument("--tier", action="append", help="Limit tiers for --dry-run (repeatable)")
    parser.add_argument(
        "--reveal-secrets", action="store_true", help="Do not redact secret values on --replay"
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.replay:
        out = replay_job(args.replay, settings, args.provider, reveal_secrets=args.reveal_secrets)
        print(json.dumps(out, indent=2, default=str))
    elif args.prune:
        removed = RawStore(settings).prune(args.days)
        print(json.dumps({"pruned": removed}))
    elif args.dry_run:
        if not args.subject_value:
            parser.error("--subject-value is required with --dry-run")
        try:
            normalize_subject(args.subject_type, args.subject_value)
        except ValueError as exc:
            parser.error(str(exc))
        manager = JobManager(settings, CacheStore(settings), RawStore(settings))
        plan = manager.plan(
            JobCreateRequest(
                subject_type=args.subject_type,
                subject_value=args.subject_value,
                tiers=args.tier or [],
            )
        )
        print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
