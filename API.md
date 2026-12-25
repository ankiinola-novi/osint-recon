# API reference

Interactive OpenAPI schema: `/openapi.json` · Swagger UI: `/api/docs` · ReDoc: `/api/redoc`.

## Jobs

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/jobs` | Submit a deep-recon job. Body: `subject_type` (`phone`/`email`), `subject_value`, `tiers`, `disabled_providers`, `enabled_providers`, `reveal_secrets`, `no_cache`, `depth`, `parent_job_id`. Returns `202 {"job_id"}`. |
| `POST` | `/api/jobs/dry-run` | Provider plan and `estimated_cost_units` without execution. |
| `GET` | `/api/jobs/{id}` | Job state (`queued`, `running`, `done`, `failed`, `cancelled`, `stale`). |
| `GET` | `/api/jobs/{id}/stream` | SSE with `Last-Event-ID` replay. Events: `job.progress`, `job.field`, `job.error`, `job.done`, `job.summary`. |
| `GET` | `/api/jobs/{id}/report` | Full report with `fields`, `evidence`, `changes`, `changed_since`. |
| `GET` | `/api/jobs/{id}/explain` | Full evidence ledger (field → candidate → provider → contribution). |
| `DELETE` | `/api/jobs/{id}` | Cancel in-flight provider tasks. |
| `POST` | `/api/jobs/{id}/resume` | Re-queue a stale job after restart. |
| `POST` | `/api/jobs/{id}/expand` | Enqueue depth+1 jobs from high-confidence graph nodes. |
| `GET` | `/api/jobs/{id}/export?format=` | `json`, `md`, `csv`, `graphml`, `obsidian` (all carry manifest header). |

## Providers, graph, raw archive

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/providers` | Provider inventory (tier, cost, reliability, enabled, reason). |
| `GET` | `/api/config/presets` / `POST` | Read/save provider presets (`quick`, `full`, `deep`, custom). |
| `GET` | `/api/graph`, `/api/graph/graphml`, `/api/graph/mermaid` | Entity graph exports. |
| `GET` | `/api/raw/{sha}`, `/api/raw/{sha}/sidecar` | Archived raw artifact bytes + metadata. |
| `POST` | `/api/replay/artifact/{sha}` | Re-parse one archived artifact with zero network calls. |
| `POST` | `/api/raw/prune`, `/api/cache/clear` | Retention prune and cache clear. |

## Cases, watchlists, schedules

| Method | Path | Description |
| --- | --- | --- |
| `GET`/`POST` | `/api/cases` | List cases (optional `?tag=`) / create case. |
| `GET`/`PATCH`/`DELETE` | `/api/cases/{id}` | Case detail, update, delete. |
| `POST`/`DELETE` | `/api/cases/{id}/subjects` | Add/remove subject membership. |
| `GET`/`POST`/`DELETE` | `/api/cases/{id}/notes` | Markdown notes. |
| `GET` | `/api/cases/{id}/bundle` | Self-contained ZIP (reports, raw artifacts, notes.md, graph.graphml, manifest.json). |
| `GET`/`POST` | `/api/tags`, `/api/subjects/{id}/tags` | Tags and subject tagging. |
| `PATCH` | `/api/subjects/{id}` | Set `watchlist` / `pinned`. |
| `GET`/`POST`/`DELETE` | `/api/schedules` | Recurring watchlist jobs (`every: 24h`) with ntfy/Discord/Telegram notifiers. |
| `POST` | `/api/notifications/test` | Fire a test notification without a lookup. |

## Health and operations (Batch B)

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health/providers` | Circuit breaker state, success rate, p50/p95 latency, quarantine. |
| `GET` | `/health/providers` | Color-coded HTML provider health page. |
| `POST` | `/api/selftest` | Provider `self_test` results (`--provider`, `--live`). |
| `POST` | `/api/fixtures/refresh/{provider}` | Fetch live fixture, diff against stored, optionally accept. |
| `POST` | `/api/token/rotate` | Rotate single bearer token (`AUTH_ENABLED` only). |
| `GET`/`POST` | `/api/backup`, `/api/restore` | Age-encrypted backup/restore. `GET /api/backup` returns an age tar (DB, raw store, job summaries, audit log, raw-store key). `POST /api/restore` takes multipart `file` and requires `force=true`; it restarts workers and keeps the previous store under `data/pre-restore-<timestamp>`. Keep `data/age.key` offline-safe; without it a backup cannot be decrypted. |
| `POST` | `/api/prune` | Retention prune (`--dry-run` default, `commit=true` to delete). |

## Authentication

`AUTH_ENABLED=false` by default (localhost). When enabled, send
`Authorization: Bearer <token>` on every `/api/*` route. Only the SHA-256 hash
of the token is persisted; `nishan token rotate` prints a new token once,
writes it to `data/token` (chmod 600) for the CLI, and stores its hash in
`data/auth_token` (chmod 600) or `auth_token_hash` in config.yaml. Rotating
invalidates the previous token. The first rotate bootstraps when no token hash
exists. `/api/health`, docs, and `/api/openapi.json` stay open. The legacy
`X-API-Key` gate remains available via `OSINT_API_KEY_ENABLED` when bearer auth
is disabled.

`quick` is the `static` tier only and makes zero network requests.
`smtp_deep` is disabled by default; enable it deliberately for a specific
investigation.
