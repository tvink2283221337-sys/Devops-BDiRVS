import json
import logging
import os
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from app.errors import internal_error_response


logger = logging.getLogger("lending")
logger.propagate = False

_HTTP_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE"}
_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class JsonLogFormatter(logging.Formatter):
    def __init__(self, service_name: str) -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        event = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service_name,
            "event": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        event.update(getattr(record, "event_fields", {}))
        return json.dumps(event, ensure_ascii=False)


@contextmanager
def service_logging(default_service_name: str = "lending-service") -> Iterator[None]:
    service_name = os.getenv("SERVICE_NAME", default_service_name)
    level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    if level not in _LOG_LEVELS:
        raise RuntimeError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter(service_name))
    previous_level = logger.level
    logger.setLevel(level)
    logger.addHandler(handler)

    logger.info("service_started")
    try:
        yield
    finally:
        logger.info("service_stopped")
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        handler.close()


@asynccontextmanager
async def logging_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    with service_logging():
        yield


async def log_http_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    request_id = str(uuid4())
    started_at = perf_counter()
    error_type = None
    try:
        response = await call_next(request)
    except Exception as exc:
        response = internal_error_response()
        error_type = type(exc).__name__

    response.headers["X-Request-ID"] = request_id
    method = request.method if request.method in _HTTP_METHODS else "OTHER"
    route = getattr(request.scope.get("route"), "path", "unmatched")
    duration_seconds = perf_counter() - started_at

    metrics = getattr(request.app.state, "http_metrics", None)
    if metrics is not None and route != "/metrics":
        metrics.observe(method, route, response.status_code, duration_seconds)

    http_fields = {
        "method": method,
        "route": route,
        "status": response.status_code,
        "duration_ms": round(duration_seconds * 1000, 2),
    }
    if error_type is not None:
        http_fields["error_type"] = error_type

    level = logging.ERROR if response.status_code >= 500 else logging.INFO
    logger.log(level, "http_request", extra={"request_id": request_id, "event_fields": http_fields})
    return response
