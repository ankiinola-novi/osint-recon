# Runbook

## 1. Setup

```bash
make install          # Python 3.12 venv + uv sync + frontend npm install
cp .env.example .env  # fill in only the API keys you intend to use
make backend          # FastAPI on 127.0.0.1:8000 (docs at /api/docs)
make frontend         # Vite on 127.0.0.1:5173
```

Optional browser/IM dependencies: `make browser` (Playwright Chromium + Telethon),
plus `signal-cli` on PATH with `OSINT_SIGNAL_ACCOUNT`, and `holehe` on PATH for
`holehe_local`. Missing keys/browsers auto-disable only the affected provider with a log
line; no crash.

SQLite cache and raw archive live under `./data/` (`cache.db`, `raw/`, `jobs/`, `app.log`).
The cache store migrates missing `job` columns on startup, so existing v1/v2 databases
upgrade in place.

## 2. Configuration (`config.yaml`, `OSINT_*` env overrides)

| Key | Purpose |
| --- | --- |
| `tiers.{static,tier1,tier2,tier3,tier4}.enabled` | Tier switches; tier4 (paid) off by default |
| `provider_defaults.<name>.enabled` | Per-provider toggle; `disabled_providers` / `enabled_providers` per job overrides |
| `concurrency.max_providers` | Global provider fan-out cap (default 8) |
| `concurrency.per_provider.<name>` | Per-provider semaphore cap |
| `concurrency.account_enum_global` / `_per_host` | Account enumeration caps (5 / 2) |
| `timeouts.{default,smtp_step,smtp_greylist_retry_seconds,playwright,dork}` | Hard per-provider `asyncio.wait_for` timeout by provider `timeout_kind` |
| `half_lives.{identity,presence,breach,social}` | Evidence decay half-lives in days (180/7/365/30) |
| `reliability.<provider>` | Log-odds prior per provider (clamped 0.05–0.95) |
| `budget.{max_cost_units_per_run,hard_stop}` | Cost ceiling; stops admitting providers once exceeded |
| `expansion.{min_confidence,max_depth,max_children}` | Graph expansion limits (80 / 2 / 10) |
| `proxy.{enabled,url,providers}` | Optional Tor SOCKS proxy behind `proxy_ok` providers |
| `raw_retention_days` | Raw archive retention (90 days); `reveal_secrets` default false |

## 3. Running a job

```bash
curl -s -X POST http://127.0.0.1:8000/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{"subject_type":"phone","subject_value":"+923001234567"}'   # 202 {"job_id": "..."}
```

SSE stream (reconnects automatically with `Last-Event-ID`, replaying from `provider_call`
rows or the in-process event buffer):

```bash
curl -N -H 'Last-Event-ID: 0' http://127.0.0.1:8000/api/jobs/<id>/stream
```

Events: `job.progress` (`done`/`total`, `current_provider`), `job.field` (incremental
`FieldEntry` with source chip + raw SHA), `job.error`, `job.done`, `job.summary`.

Other endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/jobs/dry-run` | Provider plan + estimated cost, no execution |
| `GET` | `/api/jobs/{id}` | Job status |
| `GET` | `/api/jobs/{id}/report` | Full report including `fields`, `evidence`, `changes` |
| `GET` | `/api/jobs/{id}/explain` | Full evidence ledger (field → candidate → provider → log-odds contribution) |
| `DELETE` | `/api/jobs/{id}` | Cancel in-flight provider tasks cleanly |
| `POST` | `/api/jobs/{id}/resume` | Re-queue a `stale` job interrupted by restart |
| `POST` | `/api/jobs/{id}/expand` | Enqueue depth+1 jobs from high-confidence graph nodes |
| `GET` | `/api/graph`, `/api/graph/graphml`, `/api/graph/mermaid` | Graph JSON / GraphML / Mermaid |
| `GET` | `/api/raw/{sha}`, `/api/raw/{sha}/sidecar` | Archived raw artifact + metadata |
| `POST` | `/api/raw/prune` | Prune artifacts older than retention |
| `POST` | `/api/cache/clear` | Clear provider cache |
| `GET` | `/api/providers` | Provider inventory with tier, reliability, cost, enabled status |

## 4. CLI (`python -m app.replay`)

```bash
make dry-run SUBJECT=+923001234567                 # provider plan + estimated cost
./.venv/bin/python -m app.replay --dry-run --subject-type email --subject-value a@example.com
./.venv/bin/python -m app.replay --replay <job_id> # re-parse archived artifacts, zero network
./.venv/bin/python -m app.replay --replay <job_id> --provider tenant_recon
./.venv/bin/python -m app.replay --replay <job_id> --reveal-secrets
make prune                                         # delete raw artifacts past 90 days
./.venv/bin/python -m app.replay --prune --days 30
```

Replay reconstructs the subject context (E.164 / format variants or email local/domain)
from the `job` row, so hash-based parsers such as `gravatar_deep` and `wkd` re-parse
correctly. Only `parse_artifact()` methods run; no HTTP client is created.

## 5. Interpretation rules

- **Evidence combination**: `L = Σ log(p/(1-p)) × field_weight × exp(-age/half_life) × cache_factor`,
  capped at ±6, converted to a 0–100 score via sigmoid. Cache hits use `cache_factor = 0.9`
  and set `from_cache: true`.
- **Contradictions**: when two providers with reliability ≥ 0.6 disagree, `contradiction: true`
  is emitted along with `contradicting_values`; the loser is never silently dropped.
- **Catch-all SMTP**: returns `inconclusive`, never `deliverable`. Greylist codes
  (421/450/451) trigger one 90s retry.
- **Soft-404**: per-site random-address baseline SHA cached 24h; a body-hash collision
  yields `false` (absent) rather than a false positive; missing baseline yields `"unknown"`.
- **Diff**: `changes` compares the current run with the previous `run` for the same subject;
  the first run emits no diff. `changed_since` gives the previous run timestamp.

## 6. Troubleshooting

| Symptom | Check |
| --- | --- |
| All fields "not found" | Provider disabled due to missing key or tier; check `GET /api/providers` `reason` |
| Job stuck `stale` after restart | `POST /api/jobs/{id}/resume`; interrupted calls were marked `stale` |
| Job cancelled immediately after submit | Budget hard stop; raise `budget.max_cost_units_per_run` or disable tier4 |
| SSE gap after disconnect | Client should send `Last-Event-ID`; server replays persisted `provider_call` rows |
| Scrape provider returns `scrape_status: blocked` | Expected fragility: CAPTCHA/login wall/error-200 HTML; inspect raw artifact via source chip |
| Secret appears in report | Only possible with `reveal_secrets: true`; remove and rotate the credential |
| Slow jobs | `max_providers` and per-provider semaphores cap fan-out; timeouts are hard caps |

## 8. Remote access, encryption at rest, and backups

### `quick` is offline
The `quick` preset resolves to the `static` tier only (offline validity, carrier,
region, line type, and prefix metadata). It makes zero network requests.
`full` and `deep` include network tiers.

### SMTP probing stays off by default
`smtp_deep` is disabled in `provider_defaults`; it leaks your IP to the target's
mail infrastructure and residential IPs are often greylisted. Enable it only for
a specific investigation, and expect repeated probes to be visible to that org.

### Encryption at rest
With `encrypt_raw: true` (default), every raw artifact and its metadata sidecar
are encrypted with XChaCha20-Poly1305 (PyNaCl SecretBox) using
`data/encryption.key` (0600). The SHA-256 remains the plaintext hash, so replay
and artifact lookups are unchanged. Legacy plaintext artifacts are migrated on
first start. Set `OSINT_ENCRYPT_RAW=false` only for a deliberate migration to
plaintext; do not use it for an archive that accumulates breach records.
Encryption protects the disk, not root access or the key file.

### Age-encrypted backups
```bash
nishan backup --out osint-backup.age     # GET /api/backup under the hood
nishan restore osint-backup.age --force  # POST /api/restore?force=true
```
A backup contains the SQLite database, raw store, job summaries, audit log, and
the raw-store key, wrapped in a tar and encrypted with `age` to the X25519
identity in `data/age.key` (0600). Restore stops/starts job workers, replaces
the store, and keeps the previous files under `data/pre-restore-<timestamp>`.
Back up `data/age.key` separately (offline/secret manager). Without it, backups
cannot be decrypted. The archive is safe to copy off-box because it is age
encrypted; the raw-store key inside it is protected by that same encryption.

### Tailscale: tailnet-only, no public exposure
Keep the app bound to `127.0.0.1` and expose it only over Tailscale:
```bash
tailscale serve --bg 8000
tailscale serve status
```
Tailscale terminates TLS and proxies to `127.0.0.1:8000`; reachable only from
your tailnet. Do not set `OSINT_HOST=0.0.0.0` for this setup. Verify with
`tailscale serve status` and your tailnet firewall.

### Public hosting: bearer token + Caddy TLS
This makes the app a hosted service, so the local-first claim only partially
applies. Set `OSINT_AUTH_ENABLED=true`, then:
```bash
nishan token rotate   # prints the token once; stores only its SHA-256
```
Send `Authorization: Bearer <token>` on `/api/*` routes (`/api/health`, docs,
and OpenAPI stay open). Rotate with `nishan token rotate`; old tokens stop
working immediately. Terminate public TLS with Caddy using `deploy/Caddyfile`,
which reverse-proxies to `127.0.0.1:8000` and passes the Authorization header
through. Keep the app bound to localhost and let Caddy be the public listener.

## 7. Verification

```bash
make test        # network-free pytest suite (fixture matrix, scoring, SSE replay, pipeline)
make lint        # ruff check + format --check
make typecheck   # mypy strict
cd frontend && npm run typecheck && npm run build
```
