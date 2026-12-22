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
