from fastapi.testclient import TestClient
import pytest

from app.main import app


def test_health_live_returns_ok():
    with TestClient(app) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("url", [None, "postgresql://lending:test-secret@127.0.0.1:1/lending_db"])
def test_live_but_not_ready_without_database(monkeypatch, url):
    if url is None:
        monkeypatch.delenv("LENDING_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("LENDING_DATABASE_URL", url)
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "test-secret" not in response.text
