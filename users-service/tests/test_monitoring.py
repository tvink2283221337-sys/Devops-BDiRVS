from datetime import datetime, timedelta

import httpx

from app import monitoring
from conftest import ADMIN


def upstream(monkeypatch, handler):
    client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(monitoring.httpx, "AsyncClient", lambda **options: client(transport=transport, **options))


def data(kind, result):
    return httpx.Response(200, json={"status": "success", "data": {"resultType": kind, "result": result}})


def test_monitoring_requires_active_admin(client, register, signin, monkeypatch):
    reader = register()
    reader_auth = signin()
    admin_auth = signin(ADMIN["username"])
    monkeypatch.setenv("MONITORING_PROMETHEUS_URL", "http://metrics:9090")
    monkeypatch.setenv("MONITORING_LOKI_URL", "http://logs:3100")

    def unexpected_query(request):
        raise AssertionError(f"Unauthorized upstream call to {request.url.path}")

    upstream(monkeypatch, unexpected_query)
    for route in ("summary", "logs"):
        path = f"/users/monitoring/{route}"
        assert client.get(path).status_code == 401
        assert client.get(path, headers=reader_auth).status_code == 403
    assert client.patch(f"/users/{reader['id']}", headers=admin_auth, json={"role": "librarian"}).status_code == 200
    librarian_auth = signin()
    for route in ("summary", "logs"):
        assert client.get(f"/users/monitoring/{route}", headers=librarian_auth).status_code == 403
    assert client.post("/users/logout", headers=admin_auth).status_code == 204
    for route in ("summary", "logs"):
        assert client.get(f"/users/monitoring/{route}", headers=admin_auth).status_code == 401


def test_summary_reads_fixed_query_and_keeps_service_token_private(client, signin, monkeypatch):
    monkeypatch.setenv("MONITORING_PROMETHEUS_URL", "http://grafana:3000/api/datasources/proxy/uid/prometheus")
    monkeypatch.setenv("MONITORING_PROMETHEUS_TOKEN", "metrics-token")
    monkeypatch.setenv("MONITORING_COMPOSE_PROJECT", "library-test")
    monkeypatch.setenv("GRAFANA_PUBLIC_URL", "https://grafana.example.org/")

    def respond(request):
        assert request.url.path == "/api/datasources/proxy/uid/prometheus/api/v1/query"
        assert request.headers["Authorization"] == "Bearer metrics-token"
        assert request.url.params["query"] == monitoring.summary_query("library-test")
        samples = [
            ({"measure": "readiness", "service": "users", "node": "vm2", "instance": "vm2-probe"}, "0"),
            ({"measure": "readiness", "service": "users", "node": "vm1", "instance": "vm1-probe"}, "1"),
            ({"measure": "readiness", "service": "catalog", "node": "vm1", "instance": "catalog-probe"}, "2"),
            ({"measure": "requests_per_second", "service": "users"}, "10"),
            ({"measure": "p95_ms", "service": "users"}, "NaN"),
            ({"measure": "memory_bytes", monitoring.CONTAINER_SERVICE: "users"}, "1000"),
        ]
        return data("vector", [{"metric": labels, "value": [0, value]} for labels, value in samples])

    upstream(monkeypatch, respond)
    response = client.get("/users/monitoring/summary", headers=signin(ADMIN["username"]))
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert "metrics-token" not in response.text and "grafana:3000" not in response.text
    result = response.json()
    assert result["status"] == "ok" and result["grafana_url"] == "https://grafana.example.org/"
    users, catalog, lending = result["services"]
    assert [(r["node"], r["ready"]) for r in users["replicas"]] == [("vm1", True), ("vm2", False)]
    assert users["requests_per_second"] == 10 and users["p95_ms"] is None and users["memory_bytes"] == 1000
    assert catalog["replicas"][0]["ready"] is None and lending["replicas"] == []


def test_logs_filters_order_and_limits(client, signin, monkeypatch):
    monkeypatch.setenv("MONITORING_LOKI_URL", "http://loki:3100")
    monkeypatch.setenv("MONITORING_COMPOSE_PROJECT", "library-test")
    calls = []

    def respond(request):
        calls.append(request)
        assert request.url.path == "/loki/api/v1/query_range"
        params = request.url.params
        assert params["query"] == '{service="catalog",compose_project="library-test"}'
        assert params["limit"] == "50" and params["direction"] == "backward"
        assert datetime.fromisoformat(params["end"]) - datetime.fromisoformat(params["start"]) == timedelta(hours=6)
        lines = [[str(i), "<em>literal</em>" + "a" * 4100] for i in range(55)]
        return data("streams", [{"stream": {"container": "catalog-1", "node": "vm1"}, "values": lines}])

    upstream(monkeypatch, respond)
    headers = signin(ADMIN["username"])
    path = "/users/monitoring/logs"
    for params in ({"query": "up"}, {"interval": "1d"}, {"service": "nginx"}, {"limit": "500"}):
        assert client.get(path, params=params, headers=headers).status_code == 422
    assert calls == []
    response = client.get(path, params={"service": "catalog", "interval": "6h"}, headers=headers)
    result = response.json()
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert result["status"] == "ok" and len(result["entries"]) == result["limit"] == 50
    assert result["entries"][0]["timestamp_ns"] == "54" and result["entries"][-1]["timestamp_ns"] == "5"
    assert result["entries"][0]["line"].startswith("<em>literal</em>") and len(result["entries"][0]["line"]) == 4000


def test_monitoring_disabled_and_redirect_unavailable(client, signin, monkeypatch):
    headers = signin(ADMIN["username"])
    for key in ("MONITORING_PROMETHEUS_URL", "MONITORING_LOKI_URL", "MONITORING_COMPOSE_PROJECT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GRAFANA_PUBLIC_URL", "javascript:alert(1)")
    summary = client.get("/users/monitoring/summary", headers=headers).json()
    assert summary["status"] == "disabled" and summary["grafana_url"] is None
    assert client.get("/users/monitoring/logs", headers=headers).json()["status"] == "disabled"

    monkeypatch.setenv("MONITORING_LOKI_URL", "http://loki:3100")

    def redirect(request):
        assert request.url.host == "loki"
        return httpx.Response(307, headers={"Location": "http://unexpected:3100/"})

    upstream(monkeypatch, redirect)
    assert client.get("/users/monitoring/logs", headers=headers).json()["status"] == "unavailable"
