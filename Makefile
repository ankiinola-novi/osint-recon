SHELL := /bin/bash
.PHONY: install dev backend frontend test lint typecheck replay dry-run prune clean

install:  ## Create Python 3.12 venv, sync deps, install frontend deps
	uv venv --python 3.12
	uv sync
	cd frontend && npm install

backend:  ## Run backend only on 127.0.0.1:8000
	./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

frontend:  ## Run Vite only on 127.0.0.1:5173
	cd frontend && npm run dev -- --host 127.0.0.1

dev: install  ## Start backend and frontend together (Ctrl-C stops both)
	@trap 'kill 0' EXIT; \
	./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload & \
	(cd frontend && npm run dev -- --host 127.0.0.1) & \
	wait

test:  ## Run network-free pytest suite
	./.venv/bin/pytest -q

lint:  ## Run ruff lint and format check
	./.venv/bin/ruff check src tests
	./.venv/bin/ruff format --check src tests

typecheck:  ## Run mypy
	./.venv/bin/mypy src

replay:  ## Re-parse archived raw artifacts: make replay JOB=<id>
	./.venv/bin/python -m app.replay --replay $(JOB)

dry-run:  ## Print provider plan and cost: make dry-run SUBJECT=+923001234567
	./.venv/bin/python -m app.replay --dry-run --subject-type phone --subject-value "$(SUBJECT)"

prune:  ## Prune raw artifacts past retention
	./.venv/bin/python -m app.replay --prune

browser:  ## Install optional Playwright + Telethon group
	uv sync --group browser
	./.venv/bin/python -m playwright install chromium

clean:
	rm -rf .venv frontend/node_modules frontend/dist data
