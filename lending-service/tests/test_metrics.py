from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import CONTENT_TYPE_LATEST
from prometheus_client.parser import text_string_to_metric_families

from app.logs import log_http_request
from app.main import app
from app.metrics import register_metrics


def metric_value(text: str, name: str, **labels: str) -> float:
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name == name and sample.labels == labels:
                return sample.value
    return 0.0


def test_metrics_count_requests_and_duration():
    with TestClient(app) as client:
        before = client.get("/metrics")
        assert client.get("/health/live").status_code == 200
        assert client.get("/lending/private-path").status_code == 404
        after = client.get("/metrics")

    assert after.status_code == 200
    assert after.headers["content-type"] == CONTENT_TYPE_LATEST

    counter = "lending_http_requests_total"
    for route, status in [("/health/live", "200"), ("unmatched", "404")]:
        labels = {"method": "GET", "route": route, "status": status}
        assert metric_value(after.text, counter, **labels) - metric_value(before.text, counter, **labels) == 1

    histogram = "lending_http_request_duration_seconds_count"
    labels = {"method": "GET", "route": "/health/live"}
    assert metric_value(after.text, histogram, **labels) - metric_value(before.text, histogram, **labels) == 1
    assert "private-path" not in after.text


def test_metrics_group_path_ids_and_exclude_scrapes():
    test_app = FastAPI()
    register_metrics(test_app)
    test_app.middleware("http")(log_http_request)

    @test_app.get("/items/{item_id}")
    async def read_item(item_id: int) -> dict[str, int]:
        return {"id": item_id}

    with TestClient(test_app) as client:
        assert client.get("/items/123?filter=private-filter").status_code == 200
        assert client.get("/items/456").status_code == 200
        assert client.get("/metrics").status_code == 200
        metrics = client.get("/metrics").text

    assert metric_value(metrics, "lending_http_requests_total", method="GET", route="/items/{item_id}", status="200") == 2
    assert 'route="/metrics"' not in metrics
    assert "/items/123" not in metrics
    assert "/items/456" not in metrics
    assert "private-filter" not in metrics
