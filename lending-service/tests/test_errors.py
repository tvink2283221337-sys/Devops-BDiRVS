import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.errors import register_error_handlers
from app.main import app


@pytest.fixture
def error_test_app() -> FastAPI:
    test_app = FastAPI()
    register_error_handlers(test_app)

    @test_app.get("/number")
    async def read_number(value: int) -> dict[str, int]:
        return {"value": value}

    @test_app.get("/failure")
    async def fail() -> None:
        raise RuntimeError("private exception text")

    return test_app


def test_unknown_path_returns_json_error():
    with TestClient(app) as client:
        response = client.get("/lending/unknown")

    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "NOT_FOUND", "message": "Ресурс не найден", "details": {}}
    }


def test_wrong_method_preserves_allow_header():
    with TestClient(app) as client:
        response = client.post("/health/live")

    assert response.status_code == 405
    assert "GET" in response.headers["allow"].split(", ")
    assert response.json() == {
        "error": {"code": "METHOD_NOT_ALLOWED", "message": "Метод не поддерживается", "details": {}}
    }


def test_validation_error_omits_input_value(error_test_app):
    with TestClient(error_test_app) as client:
        response = client.get("/number", params={"value": "private input value"})

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "VALIDATION_ERROR", "message": "Проверьте данные запроса", "details": {}}
    }


def test_unexpected_exception_returns_safe_json_error(error_test_app):
    with TestClient(error_test_app, raise_server_exceptions=False) as client:
        response = client.get("/failure")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "INTERNAL_ERROR", "message": "Внутренняя ошибка сервиса", "details": {}}
    }
