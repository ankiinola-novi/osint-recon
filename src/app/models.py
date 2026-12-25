"""Data models: provenance, archive/job tables, graph, and deep report schemas."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic import Field as PydanticField
from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    """Return an aware UTC timestamp."""
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class FieldResult(BaseModel):
    """A single field value with full provenance."""

    model_config = ConfigDict(extra="forbid")

    key: str
    value: Any = None
    confidence: int = PydanticField(default=0, ge=0, le=100)
    source: str
    timestamp: datetime = PydanticField(default_factory=utcnow)
    from_cache: bool = False
    half_life_days: float | None = None
    reliability: float | None = None
    weight: float = 1.0
    artifact_sha256: str | None = None
    sensitive: bool = False


class FieldCandidate(FieldResult):
    """A FieldResult enriched with its provider weight for tie-breaking."""

    weight_score: float = 0.0


class EvidenceContribution(BaseModel):
    """One provider's contribution to a field's combined log-odds score."""

    provider: str
    value: Any
    reliability: float
    weight: float
    half_life_days: float
    age_days: float
    decay_factor: float
    cache_factor: float
    log_odds: float
    contribution: float
    timestamp: datetime
    from_cache: bool = False
    artifact_sha256: str | None = None


class FieldEntry(BaseModel):
    """Resolved field (evidence-combined score) plus every competing candidate."""

    key: str
    value: Any = None
    confidence: int = 0
    score: float = 0.0
    source: str | None = None
    timestamp: datetime | None = None
    from_cache: bool = False
    contradiction: bool = False
    contradicting_values: list[Any] = PydanticField(default_factory=list)
    candidates: list[FieldCandidate] = PydanticField(default_factory=list)
    evidence: list[EvidenceContribution] = PydanticField(default_factory=list)


class ProviderError(BaseModel):
    """A provider failure that did not abort the rest of the report."""

    provider: str
    message: str
    timestamp: datetime = PydanticField(default_factory=utcnow)
    status: str = "failed"


class CacheEntry(SQLModel, table=True):
    """Cached provider output keyed by provider name + hash of normalized input."""

    __tablename__ = "cache_entries"
    __table_args__ = (UniqueConstraint("provider", "input_hash", name="uq_provider_input"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    provider: str = Field(index=True)
    input_hash: str = Field(index=True)
    payload_json: str = ""
    created_at: float = Field(default_factory=time.time)
    expires_at: float = Field(default=0.0)


class Job(SQLModel, table=True):
    """An asynchronous deep-recon job."""

    __tablename__ = "job"

    id: str = Field(default_factory=new_id, primary_key=True)
    subject_type: str = Field(index=True)
    subject_value: str = Field(index=True)
    status: str = Field(default="queued", index=True)
    created_at: float = Field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None
    depth: int = 0
    parent_job_id: str | None = None
    total_providers: int = 0
    done_providers: int = 0
    current_provider: str | None = None
    reveal_secrets: bool = False
    no_cache: bool = False


class ProviderCall(SQLModel, table=True):
    """One provider's execution inside a job, including its raw artifact pointer."""

    __tablename__ = "provider_call"
    __table_args__ = (UniqueConstraint("job_id", "provider", name="uq_job_provider"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    job_id: str = Field(index=True)
    provider: str
    started: float = Field(default_factory=time.time)
    finished: float | None = None
    status: str = "pending"
    http_status: int | None = None
    raw_path: str | None = None
    raw_sha256: str | None = None
    bytes: int = 0
    cost_units: float = 0.0
    fields_json: str = ""
    error: str | None = None


class Subject(SQLModel, table=True):
    """Canonical investigated subject with lifetime run counters."""

    __tablename__ = "subject"
    __table_args__ = (UniqueConstraint("type", "canonical_value", name="uq_subject_type_value"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    canonical_value: str = Field(index=True)
    type: str
    first_seen: float = Field(default_factory=time.time)
    last_seen: float = Field(default_factory=time.time)
    run_count: int = 0
    watchlist: bool = False
    pinned: bool = False


class Run(SQLModel, table=True):
    """Immutable snapshot of one completed job for diffing."""

    __tablename__ = "run"

    id: str = Field(default_factory=new_id, primary_key=True)
    subject_id: str = Field(index=True)
    job_id: str = Field(index=True)
    snapshot_hash: str
    created_at: float = Field(default_factory=time.time)
    fields_json: str = ""


class GraphNode(SQLModel, table=True):
    """Node in the entity expansion graph."""

    __tablename__ = "graph_node"
    __table_args__ = (UniqueConstraint("type", "value", name="uq_graph_node_type_value"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    type: str
    value: str
    confidence: int = 0
    source: str | None = None
    first_seen: float = Field(default_factory=time.time)
    job_id: str | None = None


class GraphEdge(SQLModel, table=True):
    """Directed relation between two graph nodes."""

    __tablename__ = "graph_edge"
    __table_args__ = (UniqueConstraint("source_id", "target_id", "relation", name="uq_graph_edge"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    source_id: str = Field(index=True)
    target_id: str = Field(index=True)
    relation: str
    source: str | None = None
    confidence: int = 0
    first_seen: float = Field(default_factory=time.time)


class Case(SQLModel, table=True):
    """Investigation case grouping subjects, notes, and tags."""

    __tablename__ = "case"

    id: str = Field(default_factory=new_id, primary_key=True)
    name: str = Field(index=True)
    description: str = ""
    created_at: float = Field(default_factory=time.time)
    closed_at: float | None = None


class CaseSubject(SQLModel, table=True):
    """Subject membership in a case with an investigative role."""

    __tablename__ = "case_subject"
    __table_args__ = (UniqueConstraint("case_id", "subject_id", name="uq_case_subject"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    case_id: str = Field(index=True)
    subject_id: str = Field(index=True)
    role: str = "subject"
    added_at: float = Field(default_factory=time.time)


class Note(SQLModel, table=True):
    """Markdown note attached to a case and optionally a subject."""

    __tablename__ = "note"

    id: str = Field(default_factory=new_id, primary_key=True)
    case_id: str = Field(index=True)
    subject_id: str | None = None
    body: str = ""
    created_at: float = Field(default_factory=time.time)


class Tag(SQLModel, table=True):
    """Reusable label for case subjects."""

    __tablename__ = "tag"
    __table_args__ = (UniqueConstraint("name", name="uq_tag_name"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    name: str = Field(index=True)
    color: str = "#38bdf8"


class SubjectTag(SQLModel, table=True):
    __tablename__ = "subject_tag"
    __table_args__ = (UniqueConstraint("subject_id", "tag_id", name="uq_subject_tag"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    subject_id: str = Field(index=True)
    tag_id: str = Field(index=True)


class Schedule(SQLModel, table=True):
    """Per-subject recurring low-priority watchlist run."""

    __tablename__ = "schedule"
    __table_args__ = (UniqueConstraint("subject_id", "notifier", name="uq_schedule_subject_notifier"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    subject_id: str = Field(index=True)
    interval_seconds: int = 86400
    notifier: str = "ntfy"
    target: str = ""
    enabled: bool = True
    last_run_at: float | None = None
    next_run_at: float = Field(default_factory=time.time)
    created_at: float = Field(default_factory=time.time)


class LookupRequestBase(BaseModel):
    """Shared per-run provider toggles."""

    disabled_providers: list[str] = PydanticField(default_factory=list)
    enabled_providers: list[str] = PydanticField(default_factory=list)


class PhoneLookupRequest(LookupRequestBase):
    number: str


class EmailLookupRequest(LookupRequestBase):
    address: str


class JobCreateRequest(LookupRequestBase):
    subject_type: Literal["phone", "email"]
    subject_value: str
    depth: int = PydanticField(default=0, ge=0, le=2)
    parent_job_id: str | None = None
    tiers: list[str] = PydanticField(default_factory=list)
    no_cache: bool = False
    reveal_secrets: bool = False
    dry_run: bool = False


class JobCreated(BaseModel):
    job_id: str
    status: str = "queued"


class JobProgress(BaseModel):
    job_id: str
    status: str
    done: int
    total: int
    current_provider: str | None = None
    cost_units: float = 0.0


class PlanEntry(BaseModel):
    provider: str
    tier: str
    cost_units: float
    enabled: bool
    reason: str | None = None


class DryRunPlan(BaseModel):
    subject_type: str
    subject_value: str
    budget: float
    estimated_cost_units: float
    providers: list[PlanEntry]


class Change(BaseModel):
    field: str
    before: Any = None
    after: Any = None
    direction: Literal["added", "removed", "changed"]


class ProviderInfo(BaseModel):
    """Metadata returned to the UI for the provider toggle checklist."""

    name: str
    kind: Literal["phone", "email", "both"]
    tier: str
    cost_class: Literal["free", "free_tier", "paid"]
    reliability: float
    cost_units: float
    requires_key: bool
    experimental: bool
    scrape: bool
    weight: int = PydanticField(ge=0, le=100)
    declared_fields: list[str]
    enabled: bool
    reason: str | None = None


class ProvidersResponse(BaseModel):
    providers: list[ProviderInfo]
    tiers: dict[str, bool] = PydanticField(default_factory=dict)
    budget: float = 20.0


class CacheClearResponse(BaseModel):
    cleared: int


# ---------------------------------------------------------------------------
# Deep report schemas — every declared field exists even when empty
# ---------------------------------------------------------------------------


class PhoneReport(BaseModel):
    """Canonical deep phone report with full provenance and evidence ledger."""

    e164: str
    all_format_variants: dict[str, str] = PydanticField(default_factory=dict)
    valid: bool | None = None
    possible: bool | None = None
    country_code: str | None = None
    region_code: str | None = None
    region_name: str | None = None
    region: str | None = None
    carrier_offline: str | None = None
    carrier_prefix_history: list[dict[str, Any]] = PydanticField(default_factory=list)
    ported_likely: bool | None = None
    carrier: str | None = None
    carrier_confidence: int | None = None
    line_type: str | None = None
    technology: str | None = None
    mcc_mnc: str | None = None
    msisdn_length: int | None = None
    timezones: list[str] = PydanticField(default_factory=list)
    best_call_window: str | None = None
    area: str | None = None
    neighbor_range: list[str] = PydanticField(default_factory=list)
    hlr: dict[str, Any] = PydanticField(default_factory=dict)
    whatsapp: dict[str, Any] = PydanticField(default_factory=dict)
    whatsapp_registered: bool | None = None
    whatsapp_photo_hash: str | None = None
    telegram: dict[str, Any] = PydanticField(default_factory=dict)
    signal: dict[str, Any] = PydanticField(default_factory=dict)
    viber: dict[str, Any] = PydanticField(default_factory=dict)
    imo: dict[str, Any] = PydanticField(default_factory=dict)
    name_candidates: list[str] = PydanticField(default_factory=list)
    tags: list[str] = PydanticField(default_factory=list)
    spam_score: float | None = None
    address_fragments: list[str] = PydanticField(default_factory=list)
    olx_listings: list[dict[str, Any]] = PydanticField(default_factory=list)
    listings: list[dict[str, Any]] = PydanticField(default_factory=list)
    dork_hits: list[dict[str, Any]] = PydanticField(default_factory=list)
    breach_hits: list[dict[str, Any]] = PydanticField(default_factory=list)
    pta_status: str | None = None
    pastes: list[dict[str, Any]] = PydanticField(default_factory=list)
    sources: list[str] = PydanticField(default_factory=list)
    errors: list[ProviderError] = PydanticField(default_factory=list)
    fields: list[FieldEntry] = PydanticField(default_factory=list)
    evidence: list[EvidenceContribution] = PydanticField(default_factory=list)
    changes: list[Change] = PydanticField(default_factory=list)
    generated_at: datetime = PydanticField(default_factory=utcnow)


class EmailReport(BaseModel):
    """Canonical deep email report with full provenance and evidence ledger."""

    email: str
    normalized: str | None = None
    local_part: str | None = None
    domain: str | None = None
    plus_tag: str | None = None
    dot_trick: bool | None = None
    googlemail_equiv: str | None = None
    role_account: bool | None = None
    disposable: bool | None = None
    free_provider: bool | None = None
    mx: list[dict[str, Any]] = PydanticField(default_factory=list)
    mx_provider: str | None = None
    spf: dict[str, Any] = PydanticField(default_factory=dict)
    dmarc: dict[str, Any] = PydanticField(default_factory=dict)
    dkim_selectors_probed: list[str] = PydanticField(default_factory=list)
    bimi: dict[str, Any] = PydanticField(default_factory=dict)
    autodiscover_present: bool | None = None
    tenant: dict[str, Any] = PydanticField(default_factory=dict)
    google_workspace: dict[str, Any] = PydanticField(default_factory=dict)
    catch_all: bool | None = None
    syntax_valid: bool | None = None
    smtp: dict[str, Any] = PydanticField(default_factory=dict)
    smtp_status: dict[str, Any] | None = None
    gravatar: dict[str, Any] = PydanticField(default_factory=dict)
    pgp: dict[str, Any] = PydanticField(default_factory=dict)
    wkd: dict[str, Any] = PydanticField(default_factory=dict)
    github: dict[str, Any] = PydanticField(default_factory=dict)
    code_hits: list[dict[str, Any]] = PydanticField(default_factory=list)
    ct_logs: list[dict[str, Any]] = PydanticField(default_factory=list)
    verifier: dict[str, Any] = PydanticField(default_factory=dict)
    breaches: list[dict[str, Any]] = PydanticField(default_factory=list)
    account_hits: dict[str, Any] = PydanticField(default_factory=dict)
    sources: list[str] = PydanticField(default_factory=list)
    errors: list[ProviderError] = PydanticField(default_factory=list)
    fields: list[FieldEntry] = PydanticField(default_factory=list)
    evidence: list[EvidenceContribution] = PydanticField(default_factory=list)
    changes: list[Change] = PydanticField(default_factory=list)
    generated_at: datetime = PydanticField(default_factory=utcnow)
