from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Query, Response
from sqlalchemy import func, or_, select

from . import security as auth
from .errors import Problem, unauthorized
from .models import User
from .schemas import (AccountPatch, Login, PasswordChange, ProfilePatch, Register,
                      Role, Token, UserID, UserOut, UserPage, Validation)

router = APIRouter(prefix="/users")
DB = auth.DB
Current = Annotated[User, Depends(auth.current_user)]
Writable = Annotated[User, Depends(auth.writable_user)]
RefreshCookie = Annotated[str | None, Cookie(alias="refresh_token")]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


@router.post("/register", status_code=201, response_model=UserOut)
def register(data: Register, db: DB):
    user = User(**data.model_dump(exclude={"password"}), password_hash=auth.hasher.hash(data.password))
    db.add(user)
    db.commit()
    return user


@router.post("/login", response_model=Token)
def login(data: Login, response: Response, db: DB):
    user = db.scalar(select(User).where(func.lower(User.username) == data.username).with_for_update())
    verified = auth.verify_password(user.password_hash if user else auth.dummy_hash, data.password)
    if not verified or not user or not user.is_active or user.archived_at:
        raise Problem(401, "INVALID_CREDENTIALS", "Вход не выполнен")
    return auth.issue(db, response, user)


@router.post("/refresh", response_model=Token)
def refresh(response: Response, db: DB, refresh_token: RefreshCookie = None):
    user, session = auth.cookie_session(db, refresh_token)
    return auth.issue(db, response, user, session)


@router.post("/logout", status_code=204)
def logout(db: DB, bearer: auth.Bearer, refresh_token: RefreshCookie = None):
    if bearer:
        try:
            _, session = auth.check_session(db, *auth.read_claims(bearer), lock=True)
        except Problem:
            if not refresh_token:
                raise
            _, session = auth.cookie_session(db, refresh_token)
    else:
        _, session = auth.cookie_session(db, refresh_token)
    session.revoked_at = datetime.now(UTC)
    db.commit()
    response = Response(status_code=204)
    response.delete_cookie(**auth.COOKIE)
    return response


@router.get("/me", response_model=UserOut)
def me(user: Current):
    return user


@router.patch("/me", response_model=UserOut)
def edit_profile(data: ProfilePatch, db: DB, user: Writable):
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(user, field, value)
    db.commit()
    return user


@router.post("/me/password")
def password(data: PasswordChange, response: Response, db: DB, user: Writable):
    if not auth.verify_password(user.password_hash, data.old_password):
        raise Problem(400, "WRONG_PASSWORD", "Текущий пароль неверен")
    user.password_hash = auth.hasher.hash(data.new_password)
    auth.revoke_all(db, user)
    db.commit()
    response.delete_cookie(**auth.COOKIE)
    return {"ok": True}


def list_users(db, q, page, page_size, role=None, active=None):
    filters = []
    if role is not None:
        filters.append(User.role == role)
    if active is not None:
        filters.append(User.is_active == active)
    if q and q.strip():
        fields = (User.username, User.email, User.first_name, User.last_name, User.middle_name)
        filters.append(or_(*(func.lower(col).contains(q.strip().lower(), autoescape=True) for col in fields)))
    total = db.scalar(select(func.count()).select_from(User).where(*filters))
    offset = (page - 1) * page_size
    rows = []
    if offset < total:
        rows = db.scalars(select(User).where(*filters).order_by(User.id)
                          .limit(page_size).offset(offset)).all()
    return {"items": rows, "total": total, "page": page, "page_size": page_size}


@router.get("/readers", response_model=UserPage, dependencies=[Depends(auth.staff)])
def readers(db: DB, q: str | None = None, page: Page = 1, page_size: PageSize = 20):
    return list_users(db, q, page, page_size, role="reader")


def find_reader(db, uid):
    user = db.scalar(select(User).where(User.id == uid, User.role == "reader"))
    if not user:
        raise Problem(404, "READER_NOT_FOUND", "Читатель не найден")
    return user


@router.get("/readers/{id}", response_model=UserOut, dependencies=[Depends(auth.staff)])
def reader(id: UserID, db: DB):
    return find_reader(db, id)


@router.get("", response_model=UserPage, dependencies=[Depends(auth.admin)])
def users(db: DB, q: str | None = None, role: Role | None = None,
          is_active: bool | None = None, page: Page = 1, page_size: PageSize = 20):
    return list_users(db, q, page, page_size, role, is_active)


def change_account(db, uid, fields, archive=False):
    user = auth.get_user(db, uid, lock=True)
    if not user:
        raise Problem(404, "USER_NOT_FOUND", "Пользователь не найден")
    if user.archived_at and fields.get("is_active") is True:
        raise Problem(409, "ACCOUNT_ARCHIVED", "Учётная запись в архиве")
    role = fields.get("role", user.role)
    active = fields.get("is_active", user.is_active)
    if user.role == "admin" and user.is_active and (role != "admin" or not active):
        another = db.scalar(select(User.id).where(User.id != uid, User.role == "admin",
                                                  User.is_active.is_(True), User.archived_at.is_(None)).limit(1))
        if another is None:
            raise Problem(409, "LAST_ADMIN", "Нужен хотя бы один действующий администратор")
    if role != user.role or active != user.is_active or (archive and not user.archived_at):
        auth.revoke_all(db, user)
        user.role, user.is_active = role, active
        if archive and not user.archived_at:
            user.archived_at = datetime.now(UTC)
    db.commit()
    return user


@router.patch("/{id}", response_model=UserOut, dependencies=[Depends(auth.admin_writer)])
def manage(id: UserID, data: AccountPatch, db: DB):
    return change_account(db, id, data.model_dump(exclude_unset=True))


@router.post("/{id}/archive", response_model=UserOut, dependencies=[Depends(auth.admin_writer)])
def archive(id: UserID, db: DB):
    return change_account(db, id, {"is_active": False}, archive=True)


@router.post("/internal/auth/validate", dependencies=[Depends(auth.internal_key)])
def validate(data: Validation, db: DB):
    auth.check_session(db, data.user_id, data.session_id, data.role)
    return {"valid": True}


@router.get("/internal/readers/{id}", dependencies=[Depends(auth.internal_key)])
def internal_reader(id: UserID, db: DB):
    user = find_reader(db, id)
    return {"id": user.id, "role": user.role, "is_active": user.is_active}
