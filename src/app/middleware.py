"""Optional single API-key gate, enabled via OSINT_API_KEY_ENABLED."""

from __future__ import annotations

import logging
import secrets

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from .auth import current_token_hash, token_matches
from .config import Settings

logger = logging.getLogger(__name__)

_OPEN_PATHS = frozenset({"/api/health", "/api/docs", "/api/redoc", "/api/openapi.json"})
_BOOTSTRAP_PATH = "/api/token/rotate"


class APIKeyGateMiddleware(BaseHTTPMiddleware):
    """Fail-closed API-key check for /api routes when enabled in config."""

    def __init__(self, app: object, settings: Settings) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.settings = settings

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if not path.startswith("/api"):
            return await call_next(request)
        if path in _OPEN_PATHS:
            return await call_next(request)

        if self.settings.auth_enabled:
            bootstrap = (
                path == _BOOTSTRAP_PATH
                and request.method == "POST"
                and current_token_hash(self.settings) is None
            )
            if bootstrap:
                return await call_next(request)
            authorization = request.headers.get("authorization", "")
            scheme, _, token = authorization.partition(" ")
            if scheme.lower() != "bearer" or not token_matches(self.settings, token):
                logger.warning(
                    "auth_rejected",
                    extra={"context": {"path": path, "scheme": scheme.lower()}},
                )
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Missing or invalid bearer token"},
                )
            return await call_next(request)

        if not self.settings.api_key_enabled:
            return await call_next(request)

        expected = self.settings.api_key
        provided = request.headers.get("x-api-key", "")
        if not expected or not provided or not secrets.compare_digest(provided, expected):
            logger.warning(
                "api_key_rejected",
                extra={"context": {"path": request.url.path}},
            )
            return JSONResponse(status_code=401, content={"detail": "Invalid or missing API key"})
        return await call_next(request)
