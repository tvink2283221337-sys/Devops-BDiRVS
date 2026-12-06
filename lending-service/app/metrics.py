from fastapi import FastAPI, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    ProcessCollector,
    generate_latest,
)


class HttpMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        self.requests = Counter(
            "lending_http_requests_total",
            "HTTP requests handled by Lending",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "lending_http_request_duration_seconds",
            "Time to prepare an HTTP response in Lending",
            ["method", "route"],
            registry=self.registry,
        )

    def observe(self, method: str, route: str, status: int, duration_seconds: float) -> None:
        self.requests.labels(method, route, str(status)).inc()
        self.duration.labels(method, route).observe(duration_seconds)

    def response(self) -> Response:
        return Response(generate_latest(self.registry), media_type=CONTENT_TYPE_LATEST)


def register_metrics(app: FastAPI) -> None:
    metrics = HttpMetrics()
    app.state.http_metrics = metrics
    app.add_api_route("/metrics", metrics.response, methods=["GET"], include_in_schema=False)
