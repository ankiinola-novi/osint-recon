"""Scoring engine tests: log-odds cap, contradictions, decay, cache factor, ledger."""

from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.models import FieldResult
from app.scoring import ODDS_CAP, confidence_from_odds, score_field


def _result(
    value: object, source: str, reliability: float, *, days_old: float = 0, from_cache: bool = False
) -> FieldResult:
    return FieldResult(
        key="carrier",
        value=value,
        confidence=80,
        source=source,
        reliability=reliability,
        timestamp=datetime.now(UTC) - timedelta(days=days_old),
        from_cache=from_cache,
    )


def test_contradiction_flag_and_competing_values() -> None:
    settings = Settings()
    entry = score_field(
        "carrier",
        [_result("Jazz", "hlr_apilayer", 0.90), _result("Zong", "numverify", 0.60)],
        settings,
    )
    assert entry.contradiction is True
    assert "Zong" in entry.contradicting_values
    assert entry.value == "Jazz"
    assert len(entry.evidence) == 2
    assert any(e.contribution < 0 for e in entry.evidence)


def test_no_contradiction_below_reliability_threshold() -> None:
    settings = Settings()
    entry = score_field(
        "carrier",
        [_result("Jazz", "phone_static", 0.90), _result("Zong", "dork_google", 0.35)],
        settings,
    )
    assert entry.contradiction is False
    assert len(entry.candidates) == 2


def test_odds_cap_and_confidence_bounds() -> None:
    results = [_result("Jazz", f"src_{i}", 0.95) for i in range(30)]
    entry = score_field("carrier", results, Settings())
    assert entry.score == ODDS_CAP
    assert entry.confidence == 100
    assert confidence_from_odds(-100.0) == 0


def test_time_decay_and_cache_factor() -> None:
    settings = Settings()
    fresh = score_field("carrier", [_result("Jazz", "phone_static", 0.90)], settings)
    old = score_field("carrier", [_result("Jazz", "phone_static", 0.90, days_old=180)], settings)
    cached = score_field(
        "carrier", [_result("Jazz", "phone_static", 0.90, from_cache=True)], settings
    )
    assert old.evidence[0].decay_factor < 0.5
    assert old.score < fresh.score
    assert cached.evidence[0].cache_factor == 0.9
    assert cached.score < fresh.score
