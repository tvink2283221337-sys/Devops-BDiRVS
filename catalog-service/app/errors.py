import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.database import DATABASE_ERRORS


class CatalogError(HTTPException):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        super().__init__(status, message, headers)
        self.code = code


def error_response(status: int, code: str, message: str, details=None, headers=None):
    return JSONResponse(
        {"error": {"code": code, "message": message, "details": details or {}}},
        status_code=status,
        headers=headers,
    )


def register_error_handlers(app: FastAPI) -> None:
    async def database_error(_request: Request, error: Exception):
        logging.getLogger(__name__).warning("Catalog database unavailable: %s", type(error).__name__)
        return error_response(503, "DATABASE_UNAVAILABLE", "База каталога недоступна")

    for exception_type in DATABASE_ERRORS:
        app.add_exception_handler(exception_type, database_error)

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException):
        return error_response(
            error.status_code,
            getattr(error, "code", f"HTTP_{error.status_code}"),
            str(error.detail),
            headers=error.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, error: RequestValidationError):
        fields = [{"field": list(item["loc"]), "code": item["type"]} for item in error.errors()]
        return error_response(422, "VALIDATION_ERROR", "Проверьте поля запроса", {"fields": fields})

    @app.exception_handler(Exception)
    async def unexpected_error(_request: Request, error: Exception):
        logging.getLogger(__name__).error("Unhandled error: %s", type(error).__name__)
        return error_response(500, "INTERNAL_ERROR", "Внутренняя ошибка сервиса")
