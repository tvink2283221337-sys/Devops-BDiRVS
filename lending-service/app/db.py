from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import DeclarativeBase


CONNECTION_POOL_SIZE = 5


class Base(DeclarativeBase):
    pass


def create_lending_engine(url: URL) -> Engine:
    return create_engine(
        url,
        isolation_level="READ COMMITTED",
        pool_size=CONNECTION_POOL_SIZE,
        pool_pre_ping=True,
        pool_timeout=2,
        hide_parameters=True,
        connect_args={"connect_timeout": 2, "options": "-c timezone=UTC"},
    )
