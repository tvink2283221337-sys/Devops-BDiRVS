import json
import secrets
from dataclasses import replace
from time import time
from uuid import uuid4

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def catalog(monkeypatch):
    settings = replace(
        Settings.from_env(),
        jwt_secret=secrets.token_hex(32),
        internal_api_key=secrets.token_hex(24),
        internal_gateway_url="https://gateway.test:8443",
    )
    users = {"status": 200, "requests": []}

    def validate_session(request):
        assert str(request.url) == "https://gateway.test:8443/users/internal/auth/validate"
        assert request.headers["X-Internal-Key"] == settings.internal_api_key
        users["requests"].append(json.loads(request.content))
        if users["status"] == 200:
            return httpx.Response(200, json={"valid": True})
        return httpx.Response(users["status"])

    monkeypatch.setattr(
        "app.main.create_users_client",
        lambda _config: httpx.AsyncClient(transport=httpx.MockTransport(validate_session)),
    )
    application = create_app(settings)
    with TestClient(application) as client:
        yield client, settings, users


@pytest.fixture
def token_headers(catalog):
    _, settings, _ = catalog

    def make(role: str = "librarian", **claims):
        issued = int(time())
        token = jwt.encode({
            "sub": "42", "role": role, "sid": str(uuid4()), "jti": str(uuid4()),
            "iat": issued, "exp": issued + 1800, "iss": "library-system", "aud": "library-api",
            **claims,
        }, settings.jwt_secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    return make


@pytest.fixture
def book_data():
    label = uuid4().hex[:12]
    return {
        "title": f"Распределённый каталог {label}",
        "authors": [f"Автор {label}", f"Соавтор {label}"],
        "genres": [f"Роман {label}", f"Наука {label}"],
        "publication_year": 2025,
        "language": "русский",
        "isbn": None,
        "cover_url": None,
    }
