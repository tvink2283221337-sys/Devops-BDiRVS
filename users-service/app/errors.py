from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException


class Problem(HTTPException):
    def __init__(self, status, code, message):
        super().__init__(status, detail=message)
        self.code = code


def unauthorized():
    return Problem(401, "INVALID_SESSION", "Требуется действительная сессия")


def forbidden():
    return Problem(403, "FORBIDDEN", "Недостаточно прав")


def error(status, code, message, details=None):
    return JSONResponse({"error": {"code": code, "message": message, "details": details or {}}},
                        status_code=status)


def install_handlers(app):
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc):
        return error(exc.status_code, getattr(exc, "code", "HTTP_ERROR"), exc.detail)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc):
        fields = [".".join(map(str, item["loc"])) for item in exc.errors()]
        return error(422, "INVALID_FIELDS", "Проверьте поля запроса", {"fields": fields})

    @app.exception_handler(SQLAlchemyError)
    async def db_error(request: Request, exc):
        if isinstance(exc, IntegrityError) and getattr(exc.orig, "sqlstate", None) == "23505":
            return error(409, "ACCOUNT_CONFLICT", "Логин или адрес почты уже используется")
        return error(503, "DATABASE_UNAVAILABLE", "База пользователей недоступна")
