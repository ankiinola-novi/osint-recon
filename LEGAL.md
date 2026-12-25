# Legal, privacy, and stability notice

## Intended use

This is a local-first reconnaissance tool for authorized investigations: verifying identifiers
you are permitted to investigate, incident response, fraud triage, and defensive research.
It is **not** a people-search or doxxing product. Do not use it to harass, de-anonymize,
or profile individuals without a lawful basis and appropriate authorization.

## No fabricated values

Every field in the phone and email report schemas exists even when empty. Empty fields render
as "not found" (or `null` in JSON). No owner name, carrier, organization, or account is
invented to fill a gap. Every emitted field carries `source`, `timestamp`, `artifact_sha256`
when an HTTP/CLI artifact was archived, and a full log-odds contribution ledger available at
`GET /api/jobs/{id}/explain`.

## Third-party terms and scraping fragility

- **Static / protocol sources** use bundled Apache-2.0 libphonenumber metadata, local DNS
  (RFC 1034/5321/7505/9080), and unauthenticated public endpoints (Microsoft Entra ID
  `getuserrealm.srf`, Google identifier endpoint, crt.sh, OpenPGP key servers, Gravatar JSON).
  These are not contractual APIs and may change or rate-limit without notice.
- **Tier 2 scrape providers** (`truecaller_web`, `syncme`, `callapp`, `olx_pk`,
  `facebook_pages`, `whatsapp_deep`) and **Tier 3 dork providers** (`dork_google`, `dork_bing`,
  `dork_duckduckgo`, `dork_brave`, `dork_mojeek`, `paste_search`) render or parse public HTML.
  Search engine and social site Terms of Service frequently prohibit automated access. Use
  only at low volume where permitted, and respect `Retry-After`, robots policies, and local
  law. Each scrape provider documents its fragility in its module docstring and keeps its
  selectors isolated in `src/app/providers/selectors/*.yaml`.
- **Tier 4 paid providers** (`dehashed_phone`, `snusbase_phone`, `leakcheck_phone`,
  `breachdirectory_phone`, `pta_status`) are off by default and require explicit opt-in
  (`tiers.tier4.enabled: true` or `enabled_providers`) plus API keys. Breach data is
  sensitive: handle it according to your jurisdiction's data-protection rules and the
  provider's terms. Never export it into unsecured reports.

## Secrets handling

Plaintext passwords and credential-like values are never written to logs or report exports
by default. `BreachApiProvider` hashes secret values (`[redacted sha256:...]`),
`grep_app`/`sourcegraph` mask obvious credentials in code snippets, and `JobManager`
recursively redacts `sensitive` fields and scrubs `api_key`, `access_key`, `token`, and
`Bearer` patterns from provider error messages. `--reveal-secrets` (CLI) / the UI
"Reveal secrets" toggle opts in to displaying those values; do so only in a controlled
environment. Raw artifacts under `data/raw/` contain the unmodified upstream response and
should be treated as sensitive and pruned on schedule (`make prune`, default 90 days).

## Stability and verification

- All 44 providers are individually disableable and individually fatal-isolated; a provider
  timeout or exception never aborts the rest of a job. No provider exceeds its configured
  timeout (`asyncio.wait_for` around the provider task).
- Parser correctness is verified against recorded fixtures with zero live network calls.
  Live HTTP behavior, API credentials, Playwright browser binaries, Telethon sessions, and
  `signal-cli` are **unverified** in this build environment (see `CHECKPOINT.md` for the
  per-provider status matrix: passing / flaky / unverified).
- Scraped fields can change without notice. Treat them as leads to corroborate, never as
  authoritative findings. Confidence scores are log-odds combinations of declared source
  priors with time decay, not legal proof of identity.
