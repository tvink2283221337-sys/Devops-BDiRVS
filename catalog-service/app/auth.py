import asyncio
import hmac
import re
import ssl
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import jwt
from fastapi import Header, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings
from app.errors import CatalogError


def create_users_client(config: Settings) -> httpx.AsyncClient:
    if config.internal_gateway_url and urlsplit(config.internal_gateway_url).scheme != "https":
        raise ValueError("INTERNAL_GATEWAY_URL must use HTTPS")
    tls = ssl.create_default_context(cafile=config.tls_ca_file)
    return httpx.AsyncClient(verify=tls, timeout=httpx.Timeout(5, connect=2), trust_env=False)


def require_internal_key(request: Request, key: Annotated[str | None, Header(alias="X-Internal-Key")] = None):
    configured = request.app.state.settings.internal_api_key
    if not configured:
        raise CatalogError(503, "INTERNAL_AUTH_UNAVAILABLE", "Внутренняя проверка недоступна")
    if key is None or not hmac.compare_digest(key.encode(), configured.encode()):
        raise CatalogError(403, "FORBIDDEN", "Недостаточно прав")


def _unauthorized() -> CatalogError:
    return CatalogError(401, "UNAUTHORIZED", "Требуется действительная сессия", {"WWW-Authenticate": "Bearer"})


async def require_staff(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Security(HTTPBearer(auto_error=False))],
) -> None:
    if credentials is None:
        raise _unauthorized()

    config: Settings = request.app.state.settings
    if len(config.jwt_secret.encode()) < 32 or config.jwt_algorithm != "HS256":
        raise CatalogError(503, "SESSION_VALIDATION_UNAVAILABLE", "Проверка сессии недоступна")
    try:
        claims = jwt.decode(
            credentials.credentials,
            config.jwt_secret,
            algorithms=["HS256"],
            issuer="library-system",
            audience="library-api",
            options={"require": ["sub", "role", "sid", "jti", "iat", "exp", "iss", "aud"]},
        )
        subject = claims["sub"]
        if not isinstance(subject, str) or not re.fullmatch(r"[0-9]{1,19}", subject):
            raise ValueError
        user_id = int(subject)
        session_id = str(UUID(claims["sid"]))
        UUID(claims["jti"])
        role = claims["role"]
        iat, exp = claims["iat"], claims["exp"]
        if not (1 <= user_id <= 9223372036854775807 and type(iat) is int and type(exp) is int and 0 < exp - iat <= 1800):
            raise ValueError
        if role not in ("reader", "librarian", "admin"):
            raise ValueError
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError) as error:
        raise _unauthorized() from error

    if role == "reader":
        raise CatalogError(403, "FORBIDDEN", "Недостаточно прав")

    unavailable = CatalogError(503, "SESSION_VALIDATION_UNAVAILABLE", "Проверка сессии недоступна")
    if not config.internal_gateway_url or not config.internal_api_key:
        raise unavailable
    try:
        async with asyncio.timeout(5):
            response = await request.app.state.users_client.post(
                f"{config.internal_gateway_url.rstrip('/')}/users/internal/auth/validate",
                json={"user_id": user_id, "session_id": session_id, "role": role},
                headers={"X-Internal-Key": config.internal_api_key},
            )
        if response.status_code == 401:
            raise _unauthorized()
        if response.status_code == 403:
            raise CatalogError(403, "FORBIDDEN", "Недостаточно прав")
        if response.status_code == 200:
            payload = response.json()
            if isinstance(payload, dict) and payload.get("valid") is True:
                return
    except (httpx.HTTPError, TimeoutError, ValueError) as error:
        raise unavailable from error
    raise unavailable
