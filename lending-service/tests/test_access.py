import json
from time import time
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app import internal, main
from app.auth import Actor, Role, require_roles
from app.errors import register_error_handlers
from app.internal import GatewayDependency


_SECRET = "test-token-key-with-at-least-32-bytes"
_INTERNAL_KEY = "test-internal-key"
_ORIGIN = "https://gateway.test:8443"
_AUTH_PATH = "/users/internal/auth/validate"
_BOOK_PATH = "/catalog/internal/books/42"
_READER_PATH = "/users/internal/readers/7"
_SESSION_ID = UUID("4d7a82d0-83af-4158-ba2d-63dba759dd22")


def bearer(
    role="reader", *, changed=None, missing=None, algorithm="HS256", key=_SECRET, expires_after=1800
):
    now = int(time())
    claims = {
        "sub": "7", "role": role, "sid": str(_SESSION_ID), "jti": str(uuid4()),
        "iat": now, "exp": now + expires_after, "iss": "library-system", "aud": "library-api",
    }
    claims.update(changed or {})
    if missing:
        del claims[missing]
    token = jwt.encode(claims, key, algorithm=algorithm)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def gateway_test(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", _SECRET)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    requests = []
    replies = {
        _AUTH_PATH: httpx.Response(200, json={"valid": True}),
        _BOOK_PATH: httpx.Response(200, json={"id": 42, "title": "Книга", "archived_at": None}),
        _READER_PATH: httpx.Response(200, json={"id": 7, "role": "reader", "is_active": True}),
    }

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        reply = replies[request.url.path]
        if isinstance(reply, type) and issubclass(reply, httpx.RequestError):
            raise reply("private upstream message", request=request)
        return reply

    upstream = httpx.AsyncClient(
        base_url=_ORIGIN, headers={"X-Internal-Key": _INTERNAL_KEY}, transport=httpx.MockTransport(respond)
    )
    monkeypatch.setattr(main, "create_internal_client", lambda: upstream)
    test_app = FastAPI(lifespan=main.lifespan)
    register_error_handlers(test_app)
    reader = Depends(require_roles(Role.READER))
    staff = Depends(require_roles(Role.LIBRARIAN, Role.ADMIN))

    @test_app.get("/reader")
    async def reader_only(actor: Actor = reader):
        return {"id": actor.user_id, "role": actor.role}

    @test_app.get("/staff")
    async def staff_only(actor: Actor = staff):
        return {"id": actor.user_id, "role": actor.role}

    @test_app.get("/book/new-operation")
    async def check_book(gateway: GatewayDependency, actor: Actor = reader):
        return await gateway.require_active_book(42)

    @test_app.get("/book/history")
    async def history(gateway: GatewayDependency, actor: Actor = reader):
        return await gateway.get_book(42)

    @test_app.get("/issue")
    async def check_reader(gateway: GatewayDependency, actor: Actor = staff):
        await gateway.require_active_reader(7)
        return {"ok": True}

    with TestClient(test_app) as client:
        yield client, requests, replies
    assert upstream.is_closed


@pytest.mark.parametrize(("role", "path"), [
    ("reader", "/reader"),
    ("librarian", "/staff"),
    ("admin", "/staff"),
])
def test_allowed_role_validates_session_in_users(gateway_test, role, path):
    client, requests, _ = gateway_test
    response = client.get(path, headers=bearer(role))
    assert response.status_code == 200
    assert response.json() == {"id": 7, "role": role}
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert str(request.url) == f"{_ORIGIN}{_AUTH_PATH}"
    assert json.loads(request.content) == {"user_id": 7, "session_id": str(_SESSION_ID), "role": role}
    assert request.headers["X-Internal-Key"] == _INTERNAL_KEY
    assert "Authorization" not in request.headers


def test_wrong_role_is_rejected_before_users(gateway_test):
    client, requests, _ = gateway_test
    response = client.get("/staff", headers=bearer("reader"))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert requests == []


@pytest.mark.parametrize("variant", [
    {"missing": claim} for claim in ("sub", "role", "sid", "jti", "iat", "exp", "iss", "aud")
] + [
    {"changed": {"iss": "other-service"}},
    {"changed": {"aud": "other-audience"}},
    {"changed": {"role": "operator"}},
    {"changed": {"sub": 7}},
    {"changed": {"sub": "0"}},
    {"changed": {"sub": str(2**63)}},
    {"changed": {"sid": "invalid"}},
    {"changed": {"jti": "invalid"}},
    {"changed": {"iat": int(time()) + 3600}},
    {"changed": {"iat": []}},
    {"changed": {"iat": 1, "exp": 1801}},
    {"expires_after": 1810},
    {"algorithm": "HS384", "key": "different-key-for-hs384-at-least-forty-eight-bytes"},
    {"key": "other-test-key-with-at-least-32-bytes"},
])
def test_invalid_signed_tokens_never_reach_users(gateway_test, variant):
    client, requests, _ = gateway_test
    response = client.get("/reader", headers=bearer(**variant))
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"
    assert requests == []


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Basic fake"}, {"Authorization": "Bearer malformed"}])
def test_missing_or_malformed_bearer_is_rejected(gateway_test, headers):
    client, requests, _ = gateway_test
    assert client.get("/reader", headers=headers).status_code == 401
    assert requests == []


def test_session_is_checked_again_for_each_request(gateway_test):
    client, requests, replies = gateway_test
    headers = bearer()
    assert client.get("/reader", headers=headers).status_code == 200
    replies[_AUTH_PATH] = httpx.Response(401)
    response = client.get("/reader", headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert [request.url.path for request in requests] == [_AUTH_PATH, _AUTH_PATH]


@pytest.mark.parametrize(("upstream_status", "expected"), [(403, 403), (404, 503), (503, 503), (307, 503)])
def test_session_failure_stops_before_catalog(gateway_test, upstream_status, expected):
    client, requests, replies = gateway_test
    replies[_AUTH_PATH] = httpx.Response(upstream_status, headers={"Location": "https://elsewhere.test"})
    response = client.get("/book/new-operation", headers=bearer())
    assert response.status_code == expected
    assert [request.url.path for request in requests] == [_AUTH_PATH]


@pytest.mark.parametrize("reply", [
    httpx.ConnectError,
    httpx.ReadTimeout,
    httpx.Response(200, json={"valid": "true"}),
    httpx.Response(200, json={"valid": 1}),
    httpx.Response(200, json={"valid": False}),
    httpx.Response(200, content=b"bad JSON"),
])
def test_session_check_fails_closed(gateway_test, reply):
    client, _, replies = gateway_test
    replies[_AUTH_PATH] = reply
    response = client.get("/reader", headers=bearer())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"
    assert "private upstream message" not in response.text


def test_catalog_checks_book_and_preserves_archived_history(gateway_test):
    client, requests, replies = gateway_test
    headers = bearer()
    response = client.get("/book/new-operation", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"id": 42, "title": "Книга", "archived_at": None}
    assert [request.url.path for request in requests] == [_AUTH_PATH, _BOOK_PATH]
    assert requests[-1].method == "GET"
    assert requests[-1].headers["X-Internal-Key"] == _INTERNAL_KEY
    replies[_BOOK_PATH] = httpx.Response(
        200, json={"id": 42, "title": "Книга", "archived_at": "2026-12-07T07:00:00Z"}
    )
    assert client.get("/book/new-operation", headers=headers).status_code == 404
    assert client.get("/book/history", headers=headers).status_code == 200


@pytest.mark.parametrize(("reply", "expected"), [
    (httpx.Response(404), 404),
    (httpx.Response(403), 503),
    (httpx.Response(503), 503),
    (httpx.Response(200, json={"id": 43, "title": "Книга", "archived_at": None}), 503),
    (httpx.Response(200, json={"id": 42, "title": "Книга"}), 503),
])
def test_catalog_rejects_missing_or_unverified_books(gateway_test, reply, expected):
    client, _, replies = gateway_test
    replies[_BOOK_PATH] = reply
    assert client.get("/book/new-operation", headers=bearer()).status_code == expected


@pytest.mark.parametrize(("reply", "expected"), [
    (httpx.Response(200, json={"id": 7, "role": "reader", "is_active": True}), 200),
    (httpx.Response(200, json={"id": 7, "role": "reader", "is_active": False}), 403),
    (httpx.Response(200, json={"id": 7, "role": "reader", "is_active": "true"}), 503),
    (httpx.Response(404), 404),
    (httpx.ConnectError, 503),
])
def test_issue_requires_active_reader(gateway_test, reply, expected):
    client, requests, replies = gateway_test
    replies[_READER_PATH] = reply
    response = client.get("/issue", headers=bearer("librarian"))
    assert response.status_code == expected
    assert [request.url.path for request in requests] == [_AUTH_PATH, _READER_PATH]
    assert requests[-1].method == "GET"


def test_catalog_uses_remaining_network_budget(gateway_test, monkeypatch):
    client, requests, _ = gateway_test
    moments = iter([0, 1, 6])
    monkeypatch.setattr(internal, "monotonic", lambda: next(moments))
    response = client.get("/book/new-operation", headers=bearer())
    assert response.status_code == 503
    assert [request.url.path for request in requests] == [_AUTH_PATH]


@pytest.mark.parametrize("url", [
    "http://gateway.test:8443",
    "https://user:secret@gateway.test:8443",
    "https://gateway.test:8443/unexpected",
    "https://gateway.test:8443?unsafe=1",
])
def test_gateway_requires_https_origin(monkeypatch, url):
    monkeypatch.setenv("INTERNAL_GATEWAY_URL", url)
    with pytest.raises(RuntimeError, match="HTTPS origin") as exc:
        internal.create_internal_client()
    assert url not in str(exc.value)


def test_gateway_requires_trusted_ca_file(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERNAL_GATEWAY_URL", _ORIGIN)
    monkeypatch.setenv("INTERNAL_API_KEY", _INTERNAL_KEY)
    monkeypatch.setenv("TLS_CA_FILE", str(tmp_path / "missing.pem"))
    with pytest.raises(RuntimeError, match="Cannot load TLS_CA_FILE"):
        internal.create_internal_client()


@pytest.mark.parametrize("configured_secret", [None, _SECRET])
def test_protected_action_requires_configuration(monkeypatch, configured_secret):
    monkeypatch.delenv("INTERNAL_GATEWAY_URL", raising=False)
    if configured_secret is None:
        monkeypatch.delenv("JWT_SECRET", raising=False)
    else:
        monkeypatch.setenv("JWT_SECRET", configured_secret)
    test_app = FastAPI(lifespan=main.lifespan)
    register_error_handlers(test_app)

    @test_app.get("/protected")
    async def protected(actor: Actor = Depends(require_roles(Role.READER))):
        return {"id": actor.user_id}

    with TestClient(test_app) as client:
        assert client.get("/protected").status_code == 401
        response = client.get("/protected", headers=bearer())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"


@pytest.mark.parametrize(("name", "value"), [("JWT_ALGORITHM", "HS512"), ("JWT_SECRET", "short")])
def test_invalid_auth_configuration_is_rejected(monkeypatch, name, value):
    monkeypatch.setenv("JWT_SECRET", _SECRET)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        main.access_token_secret()
