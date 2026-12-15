from __future__ import annotations

import logging
import threading
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from quorum_api.config import settings
from quorum_api.logging import correlation_id_var, request_id_var
from quorum_api.observability.metrics import (
    ACTIVE_IN_FLIGHT_REQUESTS,
    increment_backpressure_rejection,
    record_http_metric,
)

logger = logging.getLogger("quorum.api.http")

_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT_COUNT = 0
_DRAIN_EXEMPT_PATHS = frozenset({"/health/live", "/health/ready", "/health", "/metrics"})


def get_active_in_flight_requests() -> int:
    with _IN_FLIGHT_LOCK:
        return _IN_FLIGHT_COUNT


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Propagates X-Correlation-ID, enforces payload/concurrency backpressure, and records HTTP metrics."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        global _IN_FLIGHT_COUNT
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

        path = request.url.path
        if getattr(request.app.state, "shutting_down", False) and path not in _DRAIN_EXEMPT_PATHS:
            correlation_id_var.reset(corr_token)
            request_id_var.reset(req_token)
            return JSONResponse(
                status_code=503,
                headers={
                    "X-Correlation-ID": correlation_id,
                    "X-Request-ID": request_id,
                    "Retry-After": "5",
                },
                content={
                    "error": {
                        "code": "SERVER_SHUTTING_DOWN",
                        "message": "Server is gracefully draining in-flight work.",
                        "details": None,
                        "request_id": request_id,
                        "correlation_id": correlation_id,
                    }
                },
            )

        acquired = False
        if path not in _DRAIN_EXEMPT_PATHS:
            with _IN_FLIGHT_LOCK:
                if _IN_FLIGHT_COUNT >= max(1, int(settings.quorum_max_concurrent_requests)):
                    increment_backpressure_rejection("http")
                    correlation_id_var.reset(corr_token)
                    request_id_var.reset(req_token)
                    return JSONResponse(
                        status_code=503,
                        headers={
                            "X-Correlation-ID": correlation_id,
                            "X-Request-ID": request_id,
                            "Retry-After": "2",
                        },
                        content={
                            "error": {
                                "code": "BACKPRESSURE_SATURATED",
                                "message": "API concurrency capacity reached; retry after backoff.",
                                "details": {"limit": settings.quorum_max_concurrent_requests},
                                "request_id": request_id,
                                "correlation_id": correlation_id,
                            }
                        },
                    )
                _IN_FLIGHT_COUNT += 1
                ACTIVE_IN_FLIGHT_REQUESTS.set(_IN_FLIGHT_COUNT)
                acquired = True

        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            elapsed_s = time.perf_counter() - started
            latency_ms = round(elapsed_s * 1000, 2)
            record_http_metric(request.method, path, status_code, elapsed_s)
            if acquired:
                with _IN_FLIGHT_LOCK:
                    _IN_FLIGHT_COUNT = max(0, _IN_FLIGHT_COUNT - 1)
                    ACTIVE_IN_FLIGHT_REQUESTS.set(_IN_FLIGHT_COUNT)
            correlation_id_var.reset(corr_token)
            request_id_var.reset(req_token)

        response.headers["X-Correlation-ID"] = correlation_id
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "http_request",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": path,
                    "status_code": response.status_code,
                    "latency_ms": latency_ms,
                    "correlation_id": correlation_id,
                    "request_id": request_id,
                }
            },
        )
        return response
