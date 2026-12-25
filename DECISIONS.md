# Decisions

Decisions made where the brief left room for interpretation. Append as milestones progress; never edit a registry to add a provider.

## Milestone 1

- **Project root**: current working directory (`/home/ebyy/Downloads/osint`); backend package under `src/app`, frontend under `frontend`.
- **Dependency pins**: `pydantic>=2.8,<2.11` and `pydantic-settings[yaml]>=2.4,<2.9` with `sqlmodel>=0.0.22` (resolves to 0.0.33). Newer pydantic (2.11+) moves unknown `Field` kwargs into `json_schema_extra`, which breaks SQLModel's `primary_key`/`index` handling. Cache payload is stored as serialized JSON text in a `String` column to avoid SQLModel/SQLAlchemy JSON-column type incompatibilities.
- **Python**: `>=3.12`, `uv venv --python 3.12` in Makefile; tool config via `pyproject.toml` (`hatchling`, `[dependency-groups] dev`).
- **Config loading**: `pydantic-settings` with `YamlConfigSettingsSource` for `config.yaml` plus `.env` via `python-dotenv`/dotenv source. All env vars use `OSINT_` prefix.
- **`country_code` shape**: digits only (`"92"`), while `e164` carries the leading `+` (`"+923001234567"`). Aligns with the supplied test expectation.
- **Invalid vs unparseable phone input**: syntactically unparseable input returns HTTP 422; parseable-but-invalid numbers return a report with `valid: false` (a valid result, not an error).
- **Pakistan local form**: `03XXXXXXXXX` (10 digits starting with `03`) normalizes to `+923XXXXXXXXX`; `0092...` normalizes to `+92...`; other national forms use `PK` as default region unless an explicit `+` is present.
- **Region vs area**: `region` is the human-readable geocoder description (e.g. `Pakistan`, confidence 70), `area` is the same geographic description, and `region_code` (`PK`, confidence 95) is added as an extra provenance field.
- **Carrier provenance**: requires `phonenumbers>=9.0.40`, whose offline carrier metadata returns e.g. `Jazz` with confidence 85. If carrier data is unavailable for a number, the field is omitted rather than guessed.
- **Absence of data**: nullable report fields default to `null`, and `name_candidates`/`errors` default to empty lists, displayed as "No data" in the UI. No owner names are fabricated.
- **Field provenance**: `FieldResult` carries `key`, `value`, `confidence`, `source`, `timestamp` (UTC ISO-8601), `from_cache`. Aggregation keeps *all* candidates per key and picks highest confidence, ties broken by source weight.
- **Cache**: SQLite at `./data/cache.db`, WAL mode, `busy_timeout=5000`. Cache key is `(provider, sha256(normalized_input))` — hashing avoids storing the raw queried identifier in the cache table. TTL by `cost_class` from `config.yaml` (offline 7d, free_tier 1d, paid 7d, experimental 30d).
- **Offline-first**: providers declare `network: bool`; orchestrator creates an `httpx.AsyncClient` only when a selected provider needs network, so offline-only runs never open sockets.
- **Provider selection**: a provider runs only if at least one of its `declared_fields` is missing or below `confidence_threshold` (80).
- **API-key gate**: `APIKeyGateMiddleware` is installed but inactive unless `OSINT_API_KEY_ENABLED=true`; when enabled, `/api/health` and docs stay open and all other `/api` routes require `X-API-Key`.
- **Email in Milestone 1**: the Email tab exists with full UI shell; `POST /api/email` returns HTTP 501 (providers arrive in Milestone 3) rather than fabricated findings.
- **Download report**: exports one Markdown file with a fenced JSON appendix (Markdown + JSON in a single download).
- **Structured logging**: JSON lines to `./data/app.log` with rotation (1 MB x 3 backups). Only provider names, field keys, timings, and error classes are logged — never the queried number or email address.

## Batch B (privacy/operations)

- **`quick` is offline-only**: the preset is `tiers: [static]`. Tier 1 includes
  network providers, so including it would violate the zero-egress promise.
  `smtp_deep` is disabled in `provider_defaults` because SMTP leaks the caller IP
  and residential IPs are frequently greylisted.
- **Raw-store encryption** uses PyNaCl SecretBox (XChaCha20-Poly1305) with a 32-byte
  key in `data/encryption.key` (0600). Plaintext SHA-256 remains the content
  address, so replay/dedupe work. Sidecars are encrypted too (with an
  `OSINT1\n` magic prefix) because headers can contain credentials. Legacy
  plaintext artifacts/sidecars are migrated on startup. Disabling encryption is
  explicit and leaves old ciphertext unreadable.
- **Backups** are age-encrypted with `pyrage` (X25519 identity in
  `data/age.key`, 0600) and contain the SQLite DB, raw store, job summaries,
  audit log, and the raw-store key. Restore stops workers, swaps files, reopens
  the engine, restarts workers, and keeps the previous store under
  `data/pre-restore-<timestamp>`; failures roll back. The age identity must be
  backed up separately or backups are unrecoverable.
- **Auth** supports bearer tokens when `auth_enabled` (hashed in
  `data/auth_token`, 0600, or `auth_token_hash`); the first rotate bootstraps
  when no hash exists, and rotation invalidates the old token. The legacy
  `X-API-Key` gate still works when bearer auth is off. Only `/api/health`,
  docs, and openapi are public.
- **Dependencies**: `pyrage` for age, `python-multipart` for restore uploads.
  Raw encryption uses the already-present `pynacl`.

## Milestones 2 & 3 (deep recon upgrade, sections 0–12)

- **Package layout**: kept `src/app` with `app` import name; no `app/` directory created, no provider interface rewritten. `BaseProvider` was extended only (`reliability`, `field_weights`, `half_life_days`, `artifact_sha256`, `proxy_url`, `parse_artifact`, `capture`, `make_field`).
- **Provider discovery**: auto-discovery in `src/app/registry.py` unchanged; no static provider registry file. 44 providers discovered across static/tier1/tier2/tier3/tier4 (60 YAML account-enum rules, 5 YAML scrape selector files).
- **Concurrency**: `JobManager.run_job` fans out all pending `provider_call` rows concurrently through `asyncio.gather`, bounded by `_global_sem` (`concurrency.max_providers`, default 8) and per-provider semaphores (`concurrency.per_provider`). Each provider gets a fresh `ProviderContext` (`dataclasses.replace`) so `artifact_sha256` and `proxy_url` never race. All DB writes are serialized by a per-job `db_lock` to avoid SQLITE_BUSY.
- **Cache hits**: a cached provider result is not re-executed; its `FieldResult` entries keep `from_cache=True`, cost 0 units, and are scored with `cache_factor=0.9`. `no_cache` is persisted on `job` (`CacheStore._migrate_columns` adds the column to existing databases).
- **SSE replay**: exact in-process `StreamEvent` IDs are replayed on reconnect when available; after a process restart, `events_from_db()` reconstructs `job.progress` / `job.field` / `job.error` / `job.done` / `job.summary` from `provider_call` rows. `stream_job` subscribes before snapshotting history to avoid gaps.
- **`hlr_apilayer` tier/cost**: brief lists it under "TIER 1 protocol (free)" but the upstream HLR API Layer service is commercial; implemented as `tier1`, `cost_class: paid`, `cost_units: 1.0`, `requires_key: true` (off by default without `OSINT_HLR_KEY`). Logged here to avoid silently misrepresenting cost.
- **Provider status semantics**: `passing` = verified end-to-end offline with deterministic recorded fixtures; `flaky` = depends on unofficial HTML/search/SMTP behavior that changes without notice; `unverified` = live HTTP/CLI endpoint not exercised against the network in this build environment (parser fixtures pass). See `CHECKPOINT.md`.
- **Raw artifact path**: `RawStore.save()` returns `data/raw/<sha2>/<sha>.bin` (relative to project root). Sidecar `<sha>.json` stores status, headers, timing, URL, method, SHA-256, and saved_at. Parsers always read from disk (`read_artifact`) before producing fields.
- **Secrets**: `BreachApiProvider` hashes credential-like values by default (`[redacted sha256:...]`); code-search snippets mask obvious secrets; `JobManager` recursively redacts `sensitive=True` fields unless `reveal_secrets` is set on the job/CLI, and scrubs API keys from error strings.
- **Soft-404 baselines**: cached 24h per `(site, url template)` in memory with a raw baseline sidecar; missing baseline yields `"unknown"` rather than a guess.
- **Diff snapshots**: `Run.fields_json` stores a flat `{field_key: value}` map (not `FieldEntry` list) so `compute_diff` and `changed_since` work across runs; `checkpoint` report includes `changed_since` timestamp.
- **Venv relocation**: `.venv/bin/*` shebangs and `_editable_impl_osint_recon.pth` were patched from `/home/ebyy/Downloads/osint` to `/home/ebyy/Documents/osint` so the existing installed environment works in the current workspace.
