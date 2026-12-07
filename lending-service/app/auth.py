from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, StrictInt, StringConstraints

from app.errors import DependencyUnavailable, invalid_session
from app.internal import GatewayDependency


_bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")
_max_user_id = 2**63 - 1
_access_token_seconds = 30 * 60


class Role(StrEnum):
    READER = "reader"
    LIBRARIAN = "librarian"
    ADMIN = "admin"


@dataclass(frozen=True)
class Actor:
    user_id: int
    session_id: UUID
    role: Role


class _AccessClaims(BaseModel):
    sub: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
    sid: UUID
    jti: UUID
    role: Role
    iat: StrictInt
    exp: StrictInt


def _decode_actor(token: str, secret: bytes) -> Actor:
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer="library-system",
            audience="library-api",
            options={
                "require": ["sub", "sid", "jti", "role", "iat", "exp", "iss", "aud"],
                "strict_aud": True,
            },
        )
        claims = _AccessClaims.model_validate(payload)
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        raise invalid_session() from None

    user_id = int(claims.sub)
    if user_id > _max_user_id or not 0 < claims.exp - claims.iat <= _access_token_seconds:
        raise invalid_session()
    return Actor(user_id=user_id, session_id=claims.sid, role=claims.role)


def require_roles(*allowed_roles: Role):
    async def authorize(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        gateway: GatewayDependency,
    ) -> Actor:
        if credentials is None:
            raise invalid_session()
        secret = request.app.state.access_token_secret
        if secret is None:
            raise DependencyUnavailable()
        actor = _decode_actor(credentials.credentials, secret)
        if actor.role not in allowed_roles:
            raise HTTPException(status_code=403)
        await gateway.validate_session(actor.user_id, actor.session_id, actor.role)
        return actor

    return authorize


StaffActor = Annotated[Actor, Depends(require_roles(Role.LIBRARIAN, Role.ADMIN))]
ReaderActor = Annotated[Actor, Depends(require_roles(Role.READER))]
AuthenticatedActor = Annotated[Actor, Depends(require_roles(*Role))]
