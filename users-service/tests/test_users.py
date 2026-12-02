import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import UUID

import jwt
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import db, main
from app.models import RefreshToken, User
from app.security import digest
from conftest import ADMIN, PASSWORD


def test_registration_and_profile(client, register, signin):
    user = register("Reader_Test")
    assert set(user) == {"id", "username", "email", "first_name", "last_name", "middle_name", "phone",
                         "role", "is_active", "archived_at", "created_at"}
    assert (user["username"], user["email"], user["role"]) == ("reader_test", "reader_test@example.org", "reader")
    with Session(db.engine()) as conn:
        assert conn.get(User, user["id"]).password_hash.startswith("$argon2id$")
    credentials = {"username": "READER_TEST", "password": PASSWORD, "first_name": "A", "last_name": "B",
                   "email": "another@example.org"}
    assert client.post("/users/register", json=credentials).status_code == 409
    credentials.update(username="different", email="READER_TEST@example.org")
    assert client.post("/users/register", json=credentials).status_code == 409
    assert client.post("/users/register", json={**credentials, "role": "admin"}).status_code == 422
    auth = signin("READER_TEST")
    assert client.get("/users/me", headers=auth).json()["id"] == user["id"]
    assert client.patch("/users/me", headers=auth, json={"middle_name": "Иванович"}).json()["middle_name"] == "Иванович"
    assert client.patch("/users/me", headers=auth, json={"middle_name": None}).json()["middle_name"] is None
    for data in ({"role": "admin"}, {"email": None}, {}):
        assert client.patch("/users/me", headers=auth, json=data).status_code == 422
    bad = client.post("/users/login", json={"username": "x", "password": "secret"})
    assert bad.status_code == 422 and "secret" not in bad.text
    assert set(bad.json()["error"]) == {"code", "message", "details"}


def test_tokens_rotation_and_logout(client, register):
    user = register()
    login = client.post("/users/login", json={"username": user["username"], "password": PASSWORD})
    assert login.status_code == 200
    cookie = login.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("secure", "httponly", "samesite=strict", "path=/users", "max-age=604800"))
    raw = login.cookies["refresh_token"]
    data = login.json()
    key = os.environ["JWT_SECRET"]
    decoded = jwt.decode(data["access_token"], key, algorithms=["HS256"], audience="library-api", issuer="library-system")
    assert data["token_type"] == "bearer" and data["expires_in"] == decoded["exp"] - decoded["iat"] == 1800
    assert UUID(decoded["jti"]) and decoded["sub"] == str(user["id"]) and decoded["role"] == "reader"
    with Session(db.engine()) as conn:
        token = conn.get(RefreshToken, UUID(decoded["sid"]))
        deadline = token.expires_at
        assert token.token_hash == digest(raw) and token.token_hash != raw
    refresh = client.post("/users/refresh")
    assert refresh.status_code == 200 and refresh.cookies["refresh_token"] != raw
    with Session(db.engine()) as conn:
        assert conn.get(RefreshToken, UUID(decoded["sid"])).expires_at == deadline
    assert client.post("/users/refresh", headers={"Cookie": "refresh_token=" + raw}).status_code == 401
    for claims, signing_key in (({**decoded, "iat": 1, "exp": 2}, key), (decoded, "different-test-key"),
                                ({**decoded, "aud": "other"}, key)):
        invalid = jwt.encode(claims, signing_key, algorithm="HS256")
        assert client.get("/users/me", headers={"Authorization": "Bearer " + invalid}).status_code == 401
    assert client.post("/users/logout").status_code == 204
    assert client.post("/users/refresh").status_code == 401
    assert client.get("/users/me", headers={"Authorization": "Bearer " + data["access_token"]}).status_code == 401


def test_parallel_refresh_and_absolute_expiry(client, register, signin):
    register()
    signin()
    cookie = client.cookies["refresh_token"]
    gate = Barrier(2)
    def rotate(_):
        with TestClient(main.app, base_url="https://testserver") as c:
            gate.wait(timeout=10)
            return c.post("/users/refresh", headers={"Cookie": "refresh_token=" + cookie}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(rotate, range(2))) == [200, 401]
    auth = signin()
    with Session(db.engine()) as conn, conn.begin():
        token = conn.scalar(select(RefreshToken).where(RefreshToken.token_hash == digest(client.cookies["refresh_token"])))
        token.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert client.post("/users/refresh").status_code == 401
    assert client.get("/users/me", headers=auth).status_code == 401


def test_roles_revocation_archive_and_last_admin(client, register, signin):
    reader = register()
    other = register("other_reader")
    r = signin()
    a = signin(ADMIN["username"])
    aid = client.get("/users/me", headers=a).json()["id"]
    for path in ("/users", "/users/readers", f"/users/readers/{other['id']}"):
        assert client.get(path, headers=r).status_code == 403
    for body in ({"role": "librarian"}, {"is_active": False}):
        assert client.patch(f"/users/{aid}", json=body, headers=a).status_code == 409
    assert client.post(f"/users/{aid}/archive", headers=a).status_code == 409
    target = f"/users/{reader['id']}"
    assert client.patch(target, json={"role": "librarian"}, headers=a).status_code == 200
    assert client.get("/users/me", headers=r).status_code == 401
    lib = signin()
    assert client.get("/users", headers=lib).status_code == 403
    assert client.get(f"/users/readers/{aid}", headers=lib).status_code == 404
    assert client.get(f"/users/readers/{other['id']}", headers=lib).status_code == 200
    page = client.get("/users/readers?q=OTHER&page_size=1", headers=lib).json()
    assert page["total"] == 1 and page["items"][0]["id"] == other["id"]
    assert client.get("/users?role=admin&is_active=true", headers=a).json()["total"] == 1
    assert client.get(f"/users?page={2**64}", headers=a).json()["items"] == []
    assert client.patch(target, json={"is_active": False}, headers=a).status_code == 200
    assert client.patch(target, json={"is_active": True}, headers=a).status_code == 200
    assert client.get("/users/me", headers=lib).status_code == 401
    assert client.post(target + "/archive", headers=a).json()["archived_at"]
    assert client.patch(target, json={"is_active": True}, headers=a).status_code == 409
    assert client.post("/users/login", json={"username": reader["username"], "password": PASSWORD}).status_code == 401


def test_password_and_internal_api(client, register, signin):
    user = register()
    first = signin()
    second = signin()
    cookie = client.cookies["refresh_token"]
    claims = jwt.decode(second["Authorization"].split()[1], os.environ["JWT_SECRET"],
                        algorithms=["HS256"], audience="library-api")
    payload = {"user_id": user["id"], "session_id": claims["sid"], "role": "reader"}
    key = {"X-Internal-Key": os.environ["INTERNAL_API_KEY"]}
    path = "/users/internal/auth/validate"
    assert client.post(path, json=payload).status_code == 403
    assert client.post(path, json=payload, headers=key).json() == {"valid": True}
    assert client.post(path, json={**payload, "role": "admin"}, headers=key).status_code == 403
    assert client.get(f"/users/internal/readers/{user['id']}").status_code == 403
    assert client.get(f"/users/internal/readers/{user['id']}", headers=key).json() == {
        "id": user["id"], "role": "reader", "is_active": True}
    url = "/users/me/password"
    assert client.post(url, headers=first, json={"old_password": "incorrect", "new_password": "new-test-password"}).status_code == 400
    assert client.post(url, headers=first, json={"old_password": PASSWORD, "new_password": "new-test-password"}).json() == {"ok": True}
    for headers in (first, second):
        assert client.get("/users/me", headers=headers).status_code == 401
    assert client.post("/users/refresh", headers={"Cookie": "refresh_token=" + cookie}).status_code == 401
    assert client.post(path, json=payload, headers=key).status_code == 401
    auth = signin(password="new-test-password")
    client.cookies.clear()
    assert client.post("/users/logout", headers=auth).status_code == 204


def test_competing_admin_demotions(client, register, signin):
    first = signin(ADMIN["username"])
    a = client.get("/users/me", headers=first).json()["id"]
    b = register("second_admin")["id"]
    assert client.patch(f"/users/{b}", headers=first, json={"role": "admin"}).status_code == 200
    second = signin("second_admin")
    gate = Barrier(2)
    def demote(pair):
        headers, uid = pair
        with TestClient(main.app, base_url="https://testserver") as c:
            gate.wait(timeout=10)
            return c.patch(f"/users/{uid}", headers=headers, json={"role": "reader"}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(demote, [(first, a), (second, b)])) == [200, 409]


def test_health_errors_and_metrics(client, monkeypatch):
    assert client.get("/health/ready").status_code == 200
    def offline():
        raise OperationalError(None, None, RuntimeError())
    monkeypatch.setattr(main, "engine", offline)
    monkeypatch.setattr(db, "engine", offline)
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 503
    key = {"X-Internal-Key": os.environ["INTERNAL_API_KEY"]}
    assert client.get("/users/internal/readers/1", headers=key).status_code == 503
    assert "users_http_requests_total" in client.get("/metrics").text
    assert client.get("/users/docs").status_code == 200
    assert "/users/register" in client.get("/users/openapi.json").json()["paths"]
