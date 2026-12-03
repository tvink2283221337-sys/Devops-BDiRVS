import json
import logging
from datetime import UTC, datetime
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, ProcessCollector


def configure_logging(service_name: str, log_level: str) -> None:
    class JsonFormatter(logging.Formatter):
        def format(self, record: logging.LogRecord) -> str:
            return json.dumps({
                "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "service": service_name,
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }, ensure_ascii=False)

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("app")
    logger.handlers[:] = [handler]
    logger.setLevel(log_level.upper())
    logger.propagate = False


def register_metrics(app: FastAPI, registry: CollectorRegistry) -> None:
    from prometheus_client import generate_latest

    ProcessCollector(registry=registry)
    requests = Counter(
        "catalog_http_requests_total", "HTTP requests", ("method", "route", "status"), registry=registry,
    )
    duration = Histogram(
        "catalog_http_request_duration_seconds", "HTTP request duration", ("method", "route"),
        registry=registry,
    )

    @app.middleware("http")
    async def measure(request: Request, call_next):
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            method = request.method if request.method in {"GET", "POST", "PATCH", "HEAD", "OPTIONS"} else "OTHER"
            requests.labels(method, route, str(status)).inc()
            duration.labels(method, route).observe(perf_counter() - start)

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
