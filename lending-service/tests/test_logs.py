import json
from datetime import UTC, datetime
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.logs import log_http_request, logging_lifespan
from app.main import app


def test_logs_lifecycle_and_requests_without_request_data(capsys, monkeypatch):
    monkeypatch.setenv("SERVICE_NAME", "lending-test")
    monkeypatch.setenv("LOG_LEVEL", "INFO")

    with TestClient(app) as client:
        live = client.get(
            "/health/live",
            params={"query": "private-query"},
            headers={"Authorization": "Bearer private-token", "Cookie": "session=private-cookie"},
        )
        missing = client.get("/lending/private-path")

    output = capsys.readouterr().out
    started, live_log, missing_log, stopped = [json.loads(line) for line in output.splitlines()]

    assert started["event"] == "service_started"
    assert stopped["event"] == "service_stopped"
    for event in (started, live_log, missing_log, stopped):
        assert event["service"] == "lending-test"
        assert event["level"] == "INFO"
        assert datetime.fromisoformat(event["timestamp"]).tzinfo == UTC

    assert live_log["event"] == missing_log["event"] == "http_request"
    assert live_log["method"] == "GET"
    assert live_log["route"] == "/health/live"
    assert live_log["status"] == 200
    assert live_log["duration_ms"] >= 0
    assert live_log["request_id"] == live.headers["X-Request-ID"]
    assert UUID(live_log["request_id"]).version == 4
    assert missing_log["route"] == "unmatched"
    assert missing_log["status"] == 404
    assert missing_log["request_id"] == missing.headers["X-Request-ID"]
    assert live_log["request_id"] != missing_log["request_id"]
    assert "private-" not in output


def test_warning_level_logs_internal_error_without_exception_text(capsys, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    test_app = FastAPI(lifespan=logging_lifespan)
    test_app.middleware("http")(log_http_request)

    @test_app.post("/failure/{item}")
    async def fail(item: str, data: dict[str, str]) -> None:
        raise RuntimeError(data["secret"])

    with TestClient(test_app) as client:
        response = client.post("/failure/private-item", json={"secret": "private-body"})

    output = capsys.readouterr().out
    event = json.loads(output)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert event["level"] == "ERROR"
    assert event["route"] == "/failure/{item}"
    assert event["status"] == 500
    assert event["error_type"] == "RuntimeError"
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert "private-" not in output
