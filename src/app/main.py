"""FastAPI application assembly."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .logging_setup import configure_logging
from .middleware import APIKeyGateMiddleware
from .routes import init_cache, init_jobs, init_raw, router
from .routes_ext import router as workflow_router
from .scheduler import Scheduler


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Set up logging, cache, raw archive, and the async job worker pool."""
    settings = get_settings()
    configure_logging(settings)
    cache = init_cache(settings)
    raw = init_raw(settings)
    jobs = init_jobs(settings, cache, raw)
    scheduler = Scheduler(settings, jobs)
    scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()
        await jobs.stop()


settings = get_settings()
app = FastAPI(
    title="OSINT Recon",
    description="Local-first deep OSINT reconnaissance with per-field provenance",
    version="0.2.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    lifespan=lifespan,
)

app.add_middleware(APIKeyGateMiddleware, settings=settings)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-API-Key", "Last-Event-ID"],
)
app.include_router(router)
app.include_router(workflow_router)

if __name__ == "__main__":
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=True)
