from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


_HTTP_ERRORS = {
    404: ("NOT_FOUND", "Ресурс не найден"),
    405: ("METHOD_NOT_ALLOWED", "Метод не поддерживается"),
    422: ("VALIDATION_ERROR", "Проверьте данные запроса"),
    500: ("INTERNAL_ERROR", "Внутренняя ошибка сервиса"),
    503: ("DATABASE_UNAVAILABLE", "База данных не готова к работе"),
}


def _error_response(
    status_code: int, *, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    code, message = _HTTP_ERRORS.get(status_code, ("HTTP_ERROR", "Ошибка HTTP"))
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": {}}},
        headers=headers,
    )


def internal_error_response() -> JSONResponse:
    return _error_response(500)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def handle_http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        return _error_response(exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        return _error_response(422)

    @app.exception_handler(Exception)
    async def handle_internal_error(_request: Request, _exc: Exception) -> JSONResponse:
        return internal_error_response()
