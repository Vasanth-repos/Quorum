from __future__ import annotations

import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from quorum_api.config import settings
from quorum_api.logging import correlation_id_var, request_id_var

logger = logging.getLogger("quorum.api.http")


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Propagates X-Correlation-ID, generates X-Request-ID, and enforces max request payload size."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        correlation_id = request.headers.get("X-Correlation-ID") or str(uuid.uuid4())
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())

        corr_token = correlation_id_var.set(correlation_id)
        req_token = request_id_var.set(request_id)
        request.state.correlation_id = correlation_id
        request.state.request_id = request_id

        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > settings.quorum_max_request_bytes:
            correlation_id_var.reset(corr_token)
            request_id_var.reset(req_token)
            return JSONResponse(
                status_code=413,
                headers={"X-Correlation-ID": correlation_id, "X-Request-ID": request_id},
                content={
                    "error": {
                        "code": "PAYLOAD_TOO_LARGE",
                        "message": f"Request exceeds maximum size of {settings.quorum_max_request_bytes} bytes.",
                        "details": None,
                        "request_id": request_id,
                        "correlation_id": correlation_id,
                    }
                },
            )

        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            correlation_id_var.reset(corr_token)
            request_id_var.reset(req_token)

        response.headers["X-Correlation-ID"] = correlation_id
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "http_request",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "latency_ms": latency_ms,
                    "correlation_id": correlation_id,
                    "request_id": request_id,
                }
            },
        )
        return response
