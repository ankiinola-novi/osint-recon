# OSINT Recon

**OSINT Recon** is a local‑first deep OSINT (open‑source intelligence) reconnaissance platform. It aggregates data from many providers (phone number lookup, email verification, breach search, social‑media dorking, etc.) and presents results with per‑field provenance, confidence scores, and caching.

## Features

- **Modular provider system** – dozens of data sources (phone, email, breach, social‑media dorking, SMTP probing, etc.).
- **Offline‑first design** – many providers run purely offline using bundled `phonenumber` metadata; network calls are only made when needed.
- **Per‑field provenance** – every result carries `confidence`, `source`, `timestamp`, and other provenance metadata.
- **Configurable caching** – SQLite cache with TTL per cost class; cache key is provider + hash of normalized input.
- **Scalable orchestration** – concurrency budgets, rate‑limiting per provider, cost‑based budgeting.
- **FastAPI web API** – JSON endpoints, Markdown+JSON report download, Swagger UI at `/api/docs`.
- **Structured JSON logging** – logs to `./data/app.log` with rotation, never leaking raw queried identifiers.
- **API‑key protected routes** – optional `X‑API‑Key` middleware.
- **Extensive documentation** – provider data sources, licensing, rate limits, and confidence rationale documented in `SOURCES.md`.

## Quick Start

### Prerequisites

- Python **>= 3.12**
- [UV](https://github.com/astral-sh/uv) for venv and dependency management

### Installation

```bash
# Clone the repo (or cd into the existing directory)
git clone https://github.com/ankiinola-novi/osint-recon.git
cd osint-recon

# Create a venv and install dependencies
uv venv --python 3.12
source .venv/bin/activate
uv sync   # installs pinned dependencies from pyproject.toml / uv.lock
```

### Configuration

The app is configured via `config.yaml` and optional `.env` file. All environment variables use the `OSINT_` prefix.

```bash
# Copy the example env and adjust as needed
cp .env.example .env
```

Typical `.env` overrides:

```
OSINT_CONFIDENCE_THRESHOLD=80
OSINT_HTTP_TIMEOUT=8.0
OSINT_SQLITE_PATH="./data/cache.db"
```

### Running

```bash
# Start the FastAPI server (default http://127.0.0.1:8000)
make run
# or directly:
uv run src/app/main.py
```

The API will be available at `http://127.0.0.1:8000`. Swagger UI: `http://127.0.0.1:8000/api/docs`.

### Development

```bash
# Lint / type check
make lint

# Run tests
make test
```

See the `Makefile` for available targets.

## Architecture Overview

- **`src/app/`** – Python package containing the FastAPI app, configuration, providers, caching, routing, and scoring logic.
- **`src/app/providers/`** – Individual data‑source providers. Each declares `network: bool` (offline vs network) and a set of `declared_fields`.
- **`src/app/config.yaml`** – Runtime policy: thresholds, timeouts, concurrency budgets, reliability scores, TTL defaults, rate limits, etc.
- **`src/app/cache.py`** – SQLite cache (WAL mode) keyed by `(provider, sha256(normalized_input))`.
- **`src/app/scoring.py`** – Log‑odds scoring engine that aggregates field results from multiple providers, respects confidence thresholds, and picks highest‑confidence candidates.
- **`frontend/`** – React/TypeScript front‑end (UI shell; many endpoints return 501 until corresponding providers are implemented).

## Project Milestones

- **Milestone 1** – Core orchestration, offline phone lookup, basic caching, API skeleton, email tab (returns 501).
- **Milestone 2‑3** – Additional providers, network‑based lookups, full report export, UI enhancements.

See `DECISIONS.md` for detailed design decisions.

## License

Project is open source under the terms found in `LEGAL.md`.

## References

- `DECISIONS.md` – design decisions and trade‑offs.
- `SOURCES.md` – per‑provider data source, licensing, rate limits, confidence rationale.
- `config.yaml` – runtime configuration.
- `pyproject.toml` – build system (Hatchling) and dependency groups.