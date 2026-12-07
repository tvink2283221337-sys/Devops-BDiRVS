import hashlib
import hmac
import secrets as random
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, Header, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from .config import secrets
from .db import get_db
from .errors import forbidden, unauthorized
from .models import RefreshToken, User
from .schemas import Token, UserOut

DB = Annotated[Session, Depends(get_db)]
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]
hasher = PasswordHasher(type=Type.ID, time_cost=3, memory_cost=19456, parallelism=1)
dummy_hash = hasher.hash(random.token_urlsafe(24))
COOKIE = {"key": "refresh_token", "path": "/users", "secure": True,
          "httponly": True, "samesite": "strict"}


def verify_password(encoded, password):
    try:
        return hasher.verify(encoded, password)
    except VerifyMismatchError:
        return False


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def read_claims(bearer):
    if bearer is None:
        raise unauthorized()
    try:
        claims = jwt.decode(bearer.credentials, secrets()[0], algorithms=["HS256"],
                            audience="library-api", issuer="library-system",
                            options={"require": ["sub", "role", "sid", "jti", "iat", "exp", "iss", "aud"]})
        uid = int(claims["sub"])
        if not 0 < uid < 2**63 or str(uid) != claims["sub"]:
            raise ValueError()
        if claims["role"] not in ("reader", "librarian", "admin"):
            raise forbidden()
        UUID(claims["jti"])
        return uid, UUID(claims["sid"]), claims["role"]
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError, OverflowError):
        raise unauthorized() from None


def get_user(db, uid, lock=False):
    query = select(User).where(User.id == uid)
    if lock:
        query = query.with_for_update()
    return db.scalar(query)


def check_session(db, uid, sid, role, *, lock=False):
    user = get_user(db, uid, lock)
    session = db.get(RefreshToken, sid)
    if (not user or not user.is_active or user.archived_at or not session or session.user_id != uid
            or session.revoked_at or session.expires_at <= datetime.now(UTC)):
        raise unauthorized()
    if user.role != role:
        raise forbidden()
    return user, session


def current_user(db: DB, bearer: Bearer):
    return check_session(db, *read_claims(bearer))[0]


def writable_user(db: DB, bearer: Bearer):
    return check_session(db, *read_claims(bearer), lock=True)[0]


def staff(user: Annotated[User, Depends(current_user)]):
    if user.role not in ("librarian", "admin"):
        raise forbidden()
    return user


def admin(user: Annotated[User, Depends(current_user)]):
    if user.role != "admin":
        raise forbidden()
    return user


def admin_lock(db):
    # Serialize changes to the set of active admins, including on other API replicas.
    db.execute(text("SELECT pg_advisory_xact_lock(29001, 1)"))


def admin_writer(db: DB, bearer: Bearer):
    claims = read_claims(bearer)
    if claims[2] != "admin":
        raise forbidden()
    admin_lock(db)
    user, _ = check_session(db, *claims, lock=True)
    return user


def internal_key(x_internal_key: Annotated[str | None, Header()] = None):
    if not x_internal_key or not hmac.compare_digest(x_internal_key.encode(), secrets()[1].encode()):
        raise forbidden()


def revoke_all(db, user):
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id,
                                          RefreshToken.revoked_at.is_(None))
               .values(revoked_at=datetime.now(UTC)))


def cookie_session(db, raw):
    if not raw:
        raise unauthorized()
    hashed = digest(raw)
    uid = db.scalar(select(RefreshToken.user_id).where(RefreshToken.token_hash == hashed))
    if uid is None:
        raise unauthorized()
    # Same lock order as login, role/password changes and logout. Recheck hash after waiting.
    user = get_user(db, uid, lock=True)
    session = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hashed).with_for_update())
    if (not user.is_active or user.archived_at or not session or session.revoked_at
            or session.expires_at <= datetime.now(UTC)):
        raise unauthorized()
    return user, session


def issue(db, response: Response, user, session=None):
    now = datetime.now(UTC)
    raw = random.token_urlsafe(48)
    if session is None:
        session = RefreshToken(id=uuid4(), user_id=user.id, expires_at=now + timedelta(days=7))
        db.add(session)
    session.token_hash = digest(raw)
    access = jwt.encode({"sub": str(user.id), "role": user.role, "sid": str(session.id),
                         "jti": str(uuid4()), "iat": now, "exp": now + timedelta(minutes=30),
                         "iss": "library-system", "aud": "library-api"}, secrets()[0], algorithm="HS256")
    db.commit()
    response.set_cookie(value=raw, max_age=int((session.expires_at - now).total_seconds()), **COOKIE)
    response.headers["Cache-Control"] = "no-store"
    return Token(access_token=access, user=UserOut.model_validate(user))
