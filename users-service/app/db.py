from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from .config import database_url


@lru_cache
def engine():
    return create_engine(database_url(), pool_pre_ping=True, pool_timeout=5,
                         connect_args={"connect_timeout": 3, "options": "-c timezone=UTC"},
                         hide_parameters=True)


def get_db():
    with Session(engine(), expire_on_commit=False) as db:
        yield db
