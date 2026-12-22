"""Evidence combination using capped log-odds, time decay, and contradiction detection."""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .config import Settings
from .models import EvidenceContribution, FieldCandidate, FieldEntry, FieldResult

ODDS_CAP = 6.0
CONTRADICTION_RELIABILITY = 0.6


def clamp_prior(prior: float) -> float:
    return max(0.05, min(0.95, float(prior)))


def log_odds(prior: float) -> float:
    p = clamp_prior(prior)
    return math.log(p / (1.0 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def confidence_from_odds(total_log_odds: float) -> int:
    return int(round(100.0 * sigmoid(max(-ODDS_CAP, min(ODDS_CAP, total_log_odds)))))


def _value_key(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "|".join(sorted(str(v) for v in value))
    if isinstance(value, dict):
        return str(sorted(value.items()))
    return str(value)


def _candidate_prior(candidate: FieldResult, settings: Settings) -> float:
    if candidate.reliability is not None:
        return clamp_prior(candidate.reliability)
    return settings.prior_for(candidate.source)


def score_field(
    key: str,
    results: Iterable[FieldResult],
    settings: Settings,
    *,
    half_life_bucket: str = "identity",
    now: datetime | None = None,
) -> FieldEntry:
    """Combine all candidates for one field into a scored FieldEntry + evidence ledger."""
    now = now or datetime.now(UTC)
    half_life_default = float(settings.half_lives.get(half_life_bucket, 180.0))

    candidates: list[FieldCandidate] = []
    evidence: list[EvidenceContribution] = []
    groups: dict[str, dict[str, Any]] = {}

    for result in results:
        prior = _candidate_prior(result, settings)
        weight = float(result.weight or 1.0)
        half_life = float(result.half_life_days or half_life_default)
        created = result.timestamp
        age_days = max(0.0, (now - created).total_seconds() / 86400.0)
        decay = math.exp(-age_days / half_life) if half_life > 0 else 1.0
        cache_factor = 0.9 if result.from_cache else 1.0
        raw_odds = log_odds(prior) * weight * decay * cache_factor
        vk = _value_key(result.value)

        candidates.append(
            FieldCandidate(
                **result.model_dump(exclude={"weight", "weight_score"}), weight_score=raw_odds
            )
        )
        evidence.append(
            EvidenceContribution(
                provider=result.source,
                value=result.value,
                reliability=round(prior, 4),
                weight=weight,
                half_life_days=half_life,
                age_days=round(age_days, 3),
                decay_factor=round(decay, 4),
                cache_factor=cache_factor,
                log_odds=round(raw_odds, 4),
                contribution=round(raw_odds, 4),
                timestamp=created,
                from_cache=result.from_cache,
                artifact_sha256=result.artifact_sha256,
            )
        )
        group = groups.setdefault(vk, {"value": result.value, "odds": 0.0, "max_prior": 0.0})
        group["odds"] += raw_odds
        group["max_prior"] = max(group["max_prior"], prior)

    if not groups:
        return FieldEntry(key=key)

    ranked = sorted(groups.values(), key=lambda g: g["odds"], reverse=True)
    winner = ranked[0]
    total_odds = max(-ODDS_CAP, min(ODDS_CAP, float(winner["odds"])))

    # Mark evidence against the winning value as negative contributions in the ledger.
    for item in evidence:
        if _value_key(item.value) != _value_key(winner["value"]):
            item.contribution = -abs(item.contribution)

    strong_disagreement = [
        g["value"] for g in ranked[1:] if float(g["max_prior"]) >= CONTRADICTION_RELIABILITY
    ]
    contradiction = (
        bool(strong_disagreement) and float(winner["max_prior"]) >= CONTRADICTION_RELIABILITY
    )
    winning_candidates = [
        c for c in candidates if _value_key(c.value) == _value_key(winner["value"])
    ]
    best = max(winning_candidates, key=lambda c: (c.confidence, c.weight_score))

    return FieldEntry(
        key=key,
        value=winner["value"],
        confidence=confidence_from_odds(total_odds),
        score=round(total_odds, 4),
        source=best.source,
        timestamp=best.timestamp,
        from_cache=all(c.from_cache for c in winning_candidates),
        contradiction=contradiction,
        contradicting_values=strong_disagreement if contradiction else [],
        candidates=candidates,
        evidence=evidence,
    )
