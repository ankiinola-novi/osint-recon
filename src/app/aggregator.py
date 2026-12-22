"""Field merging, evidence scoring integration, and deep report assembly."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from .config import Settings
from .models import (
    EmailReport,
    FieldCandidate,
    FieldEntry,
    FieldResult,
    PhoneReport,
    ProviderError,
)
from .scoring import score_field


def merge_fields(results: Iterable[tuple[FieldResult, int]]) -> dict[str, FieldEntry]:
    """Merge results by field key, keeping all candidates (v1 compatibility)."""
    grouped: dict[str, list[FieldCandidate]] = defaultdict(list)
    for result, weight in results:
        grouped[result.key].append(
            FieldCandidate(
                **result.model_dump(exclude={"weight"}),
                weight_score=float(result.weight) * weight,
            )
        )
    entries: dict[str, FieldEntry] = {}
    for key, candidates in grouped.items():
        ranked = sorted(candidates, key=lambda c: (-c.confidence, -c.weight_score, c.timestamp))
        best = ranked[0]
        entries[key] = FieldEntry(
            key=key,
            value=best.value,
            confidence=best.confidence,
            source=best.source,
            timestamp=best.timestamp,
            from_cache=best.from_cache,
            candidates=ranked,
        )
    return dict(sorted(entries.items()))


def aggregate_scored(
    results: Iterable[FieldResult],
    settings: Settings,
    *,
    half_life_bucket: str = "identity",
) -> dict[str, FieldEntry]:
    """Aggregate all field results with the log-odds evidence engine."""
    grouped: dict[str, list[FieldResult]] = defaultdict(list)
    for result in results:
        grouped[result.key].append(result)
    return {
        key: score_field(key, items, settings, half_life_bucket=half_life_bucket)
        for key, items in sorted(grouped.items())
    }


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes"}:
            return True
        if low in {"false", "0", "no"}:
            return False
    return None


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(value)]


def _apply_field(report: Any, key: str, value: Any) -> None:
    """Set a canonical report attribute or merge into a prefixed dict attribute."""
    if hasattr(report, key) and key not in {
        "sources",
        "errors",
        "fields",
        "evidence",
        "changes",
        "generated_at",
    }:
        setattr(report, key, value)
        return
    for prefix in (
        "whatsapp",
        "telegram",
        "signal",
        "viber",
        "imo",
        "tenant",
        "google_workspace",
        "smtp",
        "gravatar",
        "pgp",
        "wkd",
        "github",
        "verifier",
        "hlr",
    ):
        if key.startswith(prefix + "_"):
            subkey = key[len(prefix) + 1 :]
            target = getattr(report, prefix)
            if isinstance(target, dict):
                target[subkey] = value
            return


def build_deep_report(
    subject_type: str,
    results: Iterable[FieldResult],
    sources: list[str],
    errors: list[ProviderError],
    settings: Settings,
) -> dict[str, Any]:
    """Produce a fully attributed deep report dict for a phone or email subject."""
    entries = aggregate_scored(results, settings)
    report = PhoneReport(e164="") if subject_type == "phone" else EmailReport(email="")
    for entry in entries.values():
        _apply_field(report, entry.key, entry.value)

    if isinstance(report, PhoneReport):
        report.valid = _as_bool(entries["valid"].value) if "valid" in entries else report.valid
        report.possible = (
            _as_bool(entries["possible"].value) if "possible" in entries else report.possible
        )
        report.carrier_confidence = (
            entries["carrier_offline"].confidence
            if "carrier_offline" in entries
            else report.carrier_confidence
        )
        report.carrier = (
            entries["carrier_offline"].value
            if "carrier_offline" in entries
            else entries["carrier"].value
            if "carrier" in entries
            else None
        )
        report.region = (
            entries["region_name"].value
            if "region_name" in entries
            else entries["region"].value
            if "region" in entries
            else None
        )
        report.timezones = (
            _as_str_list(entries["timezones"].value) if "timezones" in entries else []
        )
        report.whatsapp_registered = (
            _as_bool(entries["whatsapp_registered"].value)
            if "whatsapp_registered" in entries
            else None
        )
        report.name_candidates = (
            _as_str_list(entries["name_candidates"].value) if "name_candidates" in entries else []
        )
        report.e164 = (
            entries["e164"].value if "e164" in entries and entries["e164"].value else report.e164
        )
    else:
        report.syntax_valid = (
            _as_bool(entries["syntax_valid"].value) if "syntax_valid" in entries else None
        )
        report.catch_all = _as_bool(entries["catch_all"].value) if "catch_all" in entries else None

    report.sources = list(dict.fromkeys(sources))
    report.errors = errors
    report.fields = list(entries.values())
    report.evidence = [ev for entry in entries.values() for ev in entry.evidence]
    return report.model_dump(mode="json")


def build_phone_report(
    e164: str,
    results: Iterable[FieldResult | FieldEntry],
    sources: list[str],
    errors: list[ProviderError],
    settings: Settings,
) -> PhoneReport:
    """v1 compatibility wrapper returning a typed PhoneReport."""
    items = list(results)
    if items and isinstance(items[0], FieldEntry):
        flat: list[FieldResult] = [
            FieldResult.model_validate(c.model_dump(exclude={"weight_score"}))
            for entry in items  # type: ignore[union-attr]
            for c in entry.candidates  # type: ignore[union-attr]
        ]
    else:
        flat = [item for item in items if isinstance(item, FieldResult)]
    if flat and not any(r.key == "e164" for r in flat):
        flat.append(FieldResult(key="e164", value=e164, confidence=95, source="subject"))
    return PhoneReport.model_validate(build_deep_report("phone", flat, sources, errors, settings))
