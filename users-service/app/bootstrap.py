"""Run once after Alembic, before exposing registration on the Gateway."""
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import engine
from .models import User
from .schemas import Register
from .security import admin_lock, hasher


def bootstrap(db):
    admin_lock(db)
    if db.scalar(select(User.id).where(User.role == "admin", User.is_active.is_(True)).limit(1)):
        return
    try:
        data = Register(username=os.environ["ADMIN_USERNAME"], email=os.environ["ADMIN_EMAIL"],
                        password=os.environ["ADMIN_PASSWORD"], first_name="Администратор", last_name="Библиотеки")
    except (KeyError, ValueError):
        raise RuntimeError("Check ADMIN_USERNAME, ADMIN_EMAIL and ADMIN_PASSWORD") from None
    db.add(User(**data.model_dump(exclude={"password"}), password_hash=hasher.hash(data.password), role="admin"))
    db.flush()


if __name__ == "__main__":
    with Session(engine()) as session, session.begin():
        bootstrap(session)
