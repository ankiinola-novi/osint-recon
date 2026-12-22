FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_CACHE_DIR=/tmp/uv-cache

COPY pyproject.toml config.yaml .env.example ./
COPY src ./src
RUN uv sync --no-dev --no-cache

EXPOSE 8000
CMD [".venv/bin/uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"]
