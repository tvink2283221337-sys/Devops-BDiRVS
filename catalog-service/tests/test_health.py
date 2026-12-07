from dataclasses import replace

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_health_docs_and_metrics():
    with TestClient(create_app()) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert client.get("/health/ready").json() == {"status": "ok"}
        assert client.get("/catalog/docs").status_code == 200
        assert client.get("/catalog/openapi.json").json()["info"]["title"] == "Catalog Service"
        assert 'route="/health/ready"' in client.get("/metrics").text


def test_liveness_survives_database_outage():
    config = replace(
        Settings.from_env(),
        database_url="postgresql://catalog@127.0.0.1:1/catalog_db",
        read_database_url=None,
        redis_url=None,
    )
    with TestClient(create_app(config)) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
