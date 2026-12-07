import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app import db
from app.config import lending_database_url


@pytest.fixture
def migrated_postgres(monkeypatch):
    if not os.getenv("LENDING_DATABASE_URL"):
        pytest.skip("Set LENDING_DATABASE_URL for PostgreSQL integration tests")
    schema = f"test_lending_{uuid4().hex}"
    url = lending_database_url()
    admin = db.create_lending_engine(url)
    engine = create_engine(
        url, pool_timeout=2, isolation_level="READ COMMITTED",
        connect_args={"options": f"-c search_path={schema} -c timezone=UTC"},
    )
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        with monkeypatch.context() as migration:
            migration.setattr(db, "create_lending_engine", lambda url: engine)
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            command.upgrade(config, "head")
        yield engine, schema
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
