import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import db, main
from app.bootstrap import bootstrap
from app.config import database_url, secrets

PASSWORD = "test-password-only"
ADMIN = {"username": "test_admin", "password": PASSWORD}


@pytest.fixture
def client(monkeypatch):
    # Use a disposable PostgreSQL instance with a DB-owner test role.
    # Each test owns its schema and uses its own connections (including concurrent tests).
    url = os.environ.get("USERS_TEST_DATABASE_URL")
    if not url:
        pytest.fail("Set USERS_TEST_DATABASE_URL to a disposable PostgreSQL users_db")
    monkeypatch.setenv("USERS_DATABASE_URL", url)
    monkeypatch.setenv("JWT_SECRET", uuid4().hex + uuid4().hex)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("INTERNAL_API_KEY", uuid4().hex)
    monkeypatch.setenv("ADMIN_USERNAME", ADMIN["username"])
    monkeypatch.setenv("ADMIN_EMAIL", "admin@example.org")
    monkeypatch.setenv("ADMIN_PASSWORD", PASSWORD)
    secrets.cache_clear()
    schema = "users_test_" + uuid4().hex
    control = create_engine(database_url())
    isolated = create_engine(database_url(), connect_args={"options": f"-c search_path={schema} -c timezone=UTC"})
    try:
        with control.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
        monkeypatch.setattr(db, "engine", lambda: isolated)
        monkeypatch.setattr(main, "engine", lambda: isolated)
        command.upgrade(Config("alembic.ini"), "head")
        with Session(isolated) as session, session.begin():
            bootstrap(session)
            bootstrap(session)
        with TestClient(main.app, base_url="https://testserver") as c:
            yield c
    finally:
        isolated.dispose()
        with control.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        control.dispose()
        secrets.cache_clear()


@pytest.fixture
def register(client):
    def create(username="reader_test"):
        data = {"username": username, "email": username + "@example.org", "password": PASSWORD,
                "first_name": "Имя", "last_name": "Фамилия"}
        response = client.post("/users/register", json=data)
        assert response.status_code == 201, response.text
        return response.json()
    return create


@pytest.fixture
def signin(client):
    def login(username="reader_test", password=PASSWORD):
        response = client.post("/users/login", json={"username": username, "password": password})
        assert response.status_code == 200, response.text
        data = response.json()
        return {"Authorization": "Bearer " + data["access_token"]}
    return login
