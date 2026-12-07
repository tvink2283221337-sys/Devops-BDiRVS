import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from time import time
from uuid import uuid4

import httpx
import jwt
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app import db, main
from app.config import lending_database_url
from app.models import Copy, IdempotencyKey, Loan, OutboxEvent, ReaderViolation, Reservation, TitleStock


pytestmark = pytest.mark.postgres
_SECRET = "test-lending-api-key-with-at-least-32-bytes"


def token_headers(*, actor=5, role="librarian", key=None):
    now = int(time())
    claims = {
        "sub": str(actor), "role": role, "sid": str(uuid4()), "jti": str(uuid4()),
        "iat": now, "exp": now + 1800, "iss": "library-system", "aud": "library-api",
    }
    return {
        "Authorization": f"Bearer {jwt.encode(claims, _SECRET, algorithm='HS256')}",
        "Idempotency-Key": str(key or uuid4()),
    }


@pytest.fixture
def lending_api(monkeypatch):
    if not os.getenv("LENDING_DATABASE_URL"):
        pytest.skip("Set LENDING_DATABASE_URL for PostgreSQL integration tests")
    schema = f"test_lending_{uuid4().hex}"
    url = lending_database_url()
    admin = db.create_lending_engine(url)
    engine = create_engine(
        url, pool_timeout=2, isolation_level="READ COMMITTED",
        connect_args={"options": f"-c search_path={schema} -c timezone=UTC"},
    )
    calls = []
    archived_books = set()
    inactive_readers = set()

    def reply(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        path = request.url.path
        if path == "/users/internal/auth/validate":
            return httpx.Response(200, json={"valid": True})
        identity = int(path.rsplit("/", 1)[-1])
        if path.startswith("/catalog/internal/books/"):
            if identity == 404:
                return httpx.Response(404)
            if identity == 503:
                return httpx.Response(503)
            archived_at = "2026-01-01T00:00:00Z" if identity in archived_books else None
            return httpx.Response(200, json={"id": identity, "title": "Book", "archived_at": archived_at})
        assert path.startswith("/users/internal/readers/")
        return httpx.Response(
            200, json={"id": identity, "role": "reader", "is_active": identity not in inactive_readers},
        )

    monkeypatch.setenv("JWT_SECRET", _SECRET)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(main, "create_internal_client", lambda: httpx.AsyncClient(
        base_url="https://gateway.test:8443", transport=httpx.MockTransport(reply),
    ))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        monkeypatch.setattr(db, "create_lending_engine", lambda url: engine)
        monkeypatch.setattr(main, "create_lending_engine", lambda url: engine)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        command.upgrade(config, "head")
        with TestClient(main.app, raise_server_exceptions=False) as client:
            yield client, engine, calls, archived_books, inactive_readers
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def add_copies(client, book_id, quantity=1, condition="good", *, headers=None):
    return client.post(
        "/lending/copies", headers=headers or token_headers(),
        json={"book_id": book_id, "quantity": quantity, "condition": condition},
    )


def test_copy_creation_and_list_contract(lending_api):
    client, engine, calls, _, _ = lending_api
    response = add_copies(client, 42, 3)
    assert response.status_code == 201, response.text
    copies = response.json()["items"]
    assert len(copies) == 3
    assert calls == [
        ("POST", "/users/internal/auth/validate"), ("GET", "/catalog/internal/books/42"),
    ]
    for copy in copies:
        assert set(copy) == {"id", "book_id", "inventory_code", "status", "condition", "created_at"}
        assert copy["inventory_code"] == f"LIB-{copy['id']}"
        assert copy["book_id"] == 42
        assert copy["status"] == "available"
    assert add_copies(client, 42, condition="damaged").status_code == 201
    assert add_copies(client, 51).status_code == 201
    page = client.get(
        "/lending/copies?book_id=42&status=available&page=2&page_size=2", headers=token_headers(role="admin"),
    )
    assert page.json() == {"items": copies[2:], "total": 3, "page": 2, "page_size": 2}
    assert calls[-1] == ("POST", "/users/internal/auth/validate")
    default = client.get("/lending/copies", headers=token_headers())
    assert default.json()["total"] == 5
    assert default.json()["page_size"] == 20
    assert client.get("/lending/copies?page_size=101", headers=token_headers()).status_code == 422
    with Session(engine) as session:
        stock = session.get(TitleStock, 42)
        assert (stock.total, stock.available, stock.version) == (4, 3, 2)
        events = session.scalars(select(OutboxEvent).where(OutboxEvent.book_id == 42).order_by(OutboxEvent.version)).all()
        assert [event.event_type for event in events] == ["copy.created", "copy.created"]
        assert events[0].payload == {
            "schema_version": 1, "event_id": str(events[0].event_id), "event_type": "copy.created",
            "occurred_at": events[0].created_at.isoformat(), "book_id": 42, "version": 1,
            "stock": {"total": 3, "available": 3},
        }
        assert events[0].published_at is None


def test_copy_create_concurrent_retry_and_key_conflict(lending_api):
    client, engine, _, archived_books, _ = lending_api
    headers = token_headers()
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE FUNCTION slow_copy_write() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN PERFORM pg_sleep(0.2); RETURN NEW; END $$
        """))
        connection.execute(text("""
            CREATE TRIGGER slow_idempotency BEFORE INSERT ON idempotency_keys
            FOR EACH ROW EXECUTE FUNCTION slow_copy_write()
        """))
    start = Barrier(2)

    def send():
        start.wait(timeout=5)
        return add_copies(client, 42, 2, headers=headers)

    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(send) for _ in range(2)]
        first, second = [pending.result(timeout=15) for pending in requests]
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json() == second.json()
    archived_books.add(42)
    assert add_copies(client, 42, 2, headers=headers).json() == first.json()
    conflict = add_copies(client, 42, 3, headers=headers)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Copy)) == 2
        assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 1
        assert session.scalar(select(func.count()).select_from(IdempotencyKey)) == 1
        assert session.get(TitleStock, 42).version == 1


def test_copy_create_rolls_back_when_postgres_rejects_idempotency_result(lending_api):
    client, engine, _, _, _ = lending_api
    assert add_copies(client, 42).status_code == 201
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE FUNCTION fail_idempotency_write() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'forced rollback in test'; END $$
        """))
        connection.execute(text("""
            CREATE TRIGGER fail_idempotency BEFORE INSERT ON idempotency_keys
            FOR EACH ROW EXECUTE FUNCTION fail_idempotency_write()
        """))
    headers = token_headers()
    failure = add_copies(client, 42, 3, headers=headers)
    assert failure.status_code == 500
    assert "forced rollback" not in failure.text
    with Session(engine) as session:
        stock = session.get(TitleStock, 42)
        assert (stock.total, stock.available, stock.version) == (1, 1, 1)
        for table in (Copy, OutboxEvent, IdempotencyKey):
            assert session.scalar(select(func.count()).select_from(table)) == 1
    with engine.begin() as connection:
        connection.execute(text("DROP TRIGGER fail_idempotency ON idempotency_keys"))
    assert add_copies(client, 42, 3, headers=headers).status_code == 201


def test_lending_copy_access_validation_and_catalog_failure(lending_api):
    client, engine, calls, archived_books, _ = lending_api
    assert client.get("/lending/copies").status_code == 401
    assert client.get("/lending/copies", headers=token_headers(role="reader")).status_code == 403
    assert calls == []
    incomplete = {"Authorization": token_headers()["Authorization"]}
    response = client.post(
        "/lending/copies", headers=incomplete, json={"book_id": 42, "quantity": 1, "condition": "good"},
    )
    assert response.status_code == 422
    assert add_copies(client, 42, 1001).status_code == 422
    assert add_copies(client, 404).status_code == 404
    assert add_copies(client, 503).status_code == 503
    archived_books.add(42)
    assert add_copies(client, 42).status_code == 404
    with Session(engine) as session:
        for table in (Copy, TitleStock, OutboxEvent, IdempotencyKey):
            assert session.scalar(select(func.count()).select_from(table)) == 0


def reserve(client, book_id, reader_id, *, headers=None):
    return client.post(
        "/lending/reservations", headers=headers or token_headers(actor=reader_id, role="reader"),
        json={"book_id": book_id},
    )


def test_copy_creation_assigns_fifo_and_cancellation_releases_next(lending_api):
    client, engine, _, _, _ = lending_api
    first = reserve(client, 42, 11)
    assert first.status_code == 201, first.text
    second = reserve(client, 42, 12)
    assert second.status_code == 201
    first = first.json()
    second = second.json()
    assert (first["status"], first["queue_position"], second["queue_position"]) == ("waiting", 1, 2)
    assert reserve(client, 42, 12).json()["error"]["code"] == "DUPLICATE_RESERVATION"
    own_list = client.get("/lending/reservations/my?reader_id=11", headers=token_headers(actor=12, role="reader"))
    assert own_list.json()["items"] == [second]

    copy = add_copies(client, 42).json()["items"][0]
    assert copy["status"] == "reserved"
    first_for_staff = client.get("/lending/reservations?reader_id=11&status=ready", headers=token_headers())
    assert first_for_staff.json()["items"][0]["id"] == first["id"]
    with Session(engine) as session:
        events = session.scalars(select(OutboxEvent).where(OutboxEvent.version == 3)).all()
        assert {event.event_type for event in events} == {"copy.created", "reservation.ready"}
        assert all(event.payload["stock"] == {"total": 1, "available": 0} for event in events)
    path = f"/lending/reservations/{first['id']}/cancel"
    assert client.post(path, headers=token_headers(actor=12, role="reader")).status_code == 404
    headers = token_headers(actor=11, role="reader")
    cancelled = client.post(path, headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["copy_id"] == copy["id"]
    assert client.post(path, headers=headers).json() == cancelled.json()
    next_reservation = client.get("/lending/reservations/my", headers=token_headers(actor=12, role="reader")).json()
    assert next_reservation["items"][0]["copy_id"] == copy["id"]
    assert next_reservation["items"][0]["status"] == "ready"
    assert next_reservation["items"][0]["queue_position"] is None


def test_copy_repair_assigns_waiting_and_active_copy_cannot_be_changed(lending_api):
    client, engine, _, _, _ = lending_api
    copy = add_copies(client, 42, condition="damaged").json()["items"][0]
    assert reserve(client, 42, 11).json()["status"] == "waiting"
    path = f"/lending/copies/{copy['id']}"
    headers = token_headers()
    repair = client.patch(path, json={"status": "available", "condition": "fair"}, headers=headers)
    assert repair.status_code == 200, repair.text
    assert (repair.json()["condition"], repair.json()["status"]) == ("fair", "reserved")
    assert client.patch(path, json={"condition": "fair", "status": "available"}, headers=headers).json() == repair.json()
    assert client.patch(path, json={"status": "written_off"}, headers=token_headers()).status_code == 409
    unused = add_copies(client, 42).json()["items"][0]
    conflict = client.patch(
        f"/lending/copies/{unused['id']}", json={"status": "available", "condition": "fair"}, headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    discarded = client.patch(f"/lending/copies/{unused['id']}", json={"status": "written_off"}, headers=token_headers())
    assert discarded.json()["status"] == "written_off"
    with Session(engine) as session:
        stock = session.get(TitleStock, 42)
        assert (stock.total, stock.available, stock.version) == (1, 0, 5)


def parallel_requests(count, work):
    start = Barrier(count)

    def send(index):
        start.wait(timeout=15)
        return work(index)

    with ThreadPoolExecutor(max_workers=count) as executor:
        pending = [executor.submit(send, index) for index in range(count)]
        return [request.result(timeout=45) for request in pending]


def test_postgres_100_parallel_reservations_for_one_copy(lending_api):
    client, engine, _, _, _ = lending_api
    assert add_copies(client, 42).status_code == 201
    responses = parallel_requests(100, lambda index: reserve(client, 42, index + 1000))
    assert all(response.status_code == 201 for response in responses), [
        (response.status_code, response.text) for response in responses if response.status_code != 201
    ]
    with Session(engine) as session:
        by_status = dict(session.execute(
            select(Reservation.status, func.count()).group_by(Reservation.status)
        ).all())
        assert by_status == {"ready": 1, "waiting": 99}
        stock = session.get(TitleStock, 42)
        assert (stock.total, stock.available, stock.version) == (1, 0, 101)


def test_postgres_reader_reservation_limit_across_titles(lending_api):
    client, _, _, _, _ = lending_api
    responses = parallel_requests(6, lambda index: reserve(client, 1000 + index, 11))
    assert sorted(response.status_code for response in responses) == [201] * 5 + [409]
    error = next(response.json()["error"] for response in responses if response.status_code == 409)
    assert error["code"] == "RESERVATION_LIMIT"


def issue(client, reader_id, copy_id, reservation_id=None, *, headers=None):
    return client.post(
        "/lending/loans", headers=headers or token_headers(),
        json={"reader_id": reader_id, "copy_id": copy_id, "reservation_id": reservation_id},
    )


def test_postgres_expired_ready_cannot_be_used_for_issue(lending_api):
    client, engine, _, _, _ = lending_api
    copy = add_copies(client, 42).json()["items"][0]
    ready = reserve(client, 42, 11).json()
    waiting = reserve(client, 42, 12).json()
    assert ready["status"] == "ready"
    assert waiting["status"] == "waiting"
    with engine.begin() as connection:
        connection.execute(text("""
            UPDATE reservations
            SET created_at = now() - interval '3 days', ready_at = now() - interval '3 days',
                expires_at = now() - interval '1 day'
            WHERE id = :id
        """), {"id": ready["id"]})
    denied = issue(client, 11, copy["id"], ready["id"])
    assert denied.status_code == 409, denied.text
    assert denied.json()["error"]["code"] == "COPY_NOT_AVAILABLE"
    with Session(engine) as session:
        assert session.get(Reservation, ready["id"]).status == "ready"
        assert session.scalar(select(func.count()).select_from(Loan)) == 0
    assert reserve(client, 42, 13).json()["queue_position"] == 1
    with Session(engine) as session:
        assert session.get(Reservation, ready["id"]).status == "expired"
        assert session.get(Reservation, waiting["id"]).status == "ready"
        assert session.get(Reservation, waiting["id"]).copy_id == copy["id"]
        events = session.scalars(select(OutboxEvent).where(OutboxEvent.version == 4)).all()
        assert {event.event_type for event in events} == {"reservation.expired", "reservation.ready", "reservation.created"}


def test_issue_ready_archived_book_and_return_reassigns_fifo(lending_api):
    client, engine, calls, archived_books, inactive_readers = lending_api
    copies = add_copies(client, 42, 2).json()["items"]
    reservation = reserve(client, 42, 11).json()
    assert reservation["copy_id"] == copies[0]["id"]
    next_reservation = reserve(client, 42, 12).json()
    waiting = reserve(client, 42, 13).json()
    assert next_reservation["status"] == "ready"
    assert waiting["status"] == "waiting"
    assert issue(client, 11, reservation["copy_id"]).status_code == 409
    assert issue(client, 12, reservation["copy_id"], reservation["id"]).status_code == 409

    archived_books.add(42)
    calls.clear()
    issued = issue(client, 11, reservation["copy_id"], reservation["id"])
    assert issued.status_code == 201, issued.text
    loan = issued.json()
    assert calls == [
        ("POST", "/users/internal/auth/validate"), ("GET", "/users/internal/readers/11"),
    ]
    assert loan["status"] == "active"
    assert datetime.fromisoformat(loan["due_at"]) - datetime.fromisoformat(loan["issued_at"]) == timedelta(days=14)
    with Session(engine) as session:
        assert session.get(Reservation, reservation["id"]).status == "fulfilled"

    inactive_readers.add(11)
    calls.clear()
    returned = client.post(
        f"/lending/loans/{loan['id']}/return", json={"condition": "fair"}, headers=token_headers(),
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["status"] == "returned"
    assert calls == [("POST", "/users/internal/auth/validate")]
    with Session(engine) as session:
        assert session.get(Reservation, waiting["id"]).copy_id == loan["copy_id"]
        assert session.get(Reservation, waiting["id"]).status == "ready"
        assert session.get(Copy, loan["copy_id"]).status == "reserved"


def test_issue_without_reservation_checks_reader_and_catalog(lending_api):
    client, engine, calls, archived_books, inactive_readers = lending_api
    copy = add_copies(client, 42).json()["items"][0]
    inactive_readers.add(11)
    assert issue(client, 11, copy["id"]).status_code == 403
    inactive_readers.remove(11)
    archived_books.add(42)
    assert issue(client, 11, copy["id"]).status_code == 404
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Loan)) == 0
        assert session.get(TitleStock, 42).version == 1
    archived_books.remove(42)
    calls.clear()
    first, second = parallel_requests(2, lambda index: issue(client, 11 + index, copy["id"]))
    assert sorted([first.status_code, second.status_code]) == [201, 409]
    assert calls.count(("GET", "/catalog/internal/books/42")) == 2
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Loan)) == 1
        assert session.get(TitleStock, 42).version == 2


def test_postgres_reader_loan_limit_across_titles(lending_api):
    client, _, _, _, _ = lending_api
    ids = [add_copies(client, 1000 + index).json()["items"][0]["id"] for index in range(6)]
    responses = parallel_requests(6, lambda index: issue(client, 11, ids[index]))
    assert sorted(response.status_code for response in responses) == [201] * 5 + [409]
    error = next(response.json()["error"] for response in responses if response.status_code == 409)
    assert error["code"] == "LOAN_LIMIT"


def test_extend_rejects_waiting_and_checks_owner_once(lending_api):
    client, engine, _, _, _ = lending_api
    copy = add_copies(client, 42).json()["items"][0]
    loan = issue(client, 11, copy["id"]).json()
    waiting = reserve(client, 42, 12).json()
    assert waiting["status"] == "waiting"
    path = f"/lending/loans/{loan['id']}/extend"
    assert client.post(path, headers=token_headers(actor=12, role="reader")).status_code == 404
    assert client.post(path, headers=token_headers(role="admin")).json()["error"]["code"] == "EXTENSION_NOT_ALLOWED"
    assert client.post(
        f"/lending/reservations/{waiting['id']}/cancel", headers=token_headers(actor=12, role="reader"),
    ).json()["status"] == "cancelled"
    headers = token_headers(actor=11, role="reader")
    renewed = client.post(path, headers=headers)
    assert renewed.status_code == 200, renewed.text
    result = renewed.json()
    assert result["extension_count"] == 1
    assert datetime.fromisoformat(result["due_at"]) - datetime.fromisoformat(loan["due_at"]) == timedelta(days=14)
    assert client.post(path, headers=headers).json() == result
    assert client.post(path, headers=token_headers()).json()["error"]["code"] == "EXTENSION_NOT_ALLOWED"
    with Session(engine) as session:
        assert session.get(TitleStock, 42).version == 4
        assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 4


def test_overdue_damage_and_personal_history(lending_api):
    client, engine, _, _, _ = lending_api
    copy = add_copies(client, 42).json()["items"][0]
    other = add_copies(client, 43).json()["items"][0]
    loan = issue(client, 11, copy["id"]).json()
    waiting = reserve(client, 42, 12).json()
    with engine.begin() as connection:
        connection.execute(text("""
            UPDATE loans
            SET issued_at = now() - interval '15 days', due_at = now() - interval '1 day'
            WHERE id = :id
        """), {"id": loan["id"]})
        connection.execute(text("""
            INSERT INTO reader_violations(reader_id, loan_id, kind) VALUES (11, :loan_id, 'overdue')
        """), {"loan_id": loan["id"]})
    own = token_headers(actor=11, role="reader")
    assert client.get("/lending/loans/my?status=overdue", headers=own).json()["items"][0]["status"] == "overdue"
    assert issue(client, 11, other["id"]).json()["error"]["code"] == "OVERDUE_LOAN"
    assert client.post(f"/lending/loans/{loan['id']}/extend", headers=own).json()["error"]["code"] == "EXTENSION_NOT_ALLOWED"
    headers = token_headers()
    path = f"/lending/loans/{loan['id']}/return"
    body = {"condition": "damaged", "note": "Torn page"}
    returned = client.post(path, json=body, headers=headers)
    assert returned.status_code == 200, returned.text
    assert client.post(path, json=body, headers=headers).json() == returned.json()
    assert client.post(path, json=body, headers=token_headers()).status_code == 409
    history = client.get("/lending/loans?status=returned&reader_id=11", headers=token_headers())
    assert history.json()["items"] == [returned.json()]
    stranger = token_headers(actor=12, role="reader")
    assert client.get("/lending/loans/my?reader_id=11", headers=stranger).json()["items"] == []
    assert client.get("/lending/violations/my?reader_id=11", headers=stranger).json()["items"] == []
    own_violations = client.get("/lending/violations/my", headers=own).json()["items"]
    assert {violation["kind"] for violation in own_violations} == {"overdue", "damage"}
    filtered = client.get("/lending/violations?reader_id=11&kind=damage", headers=token_headers())
    assert filtered.json()["items"][0]["note"] == body["note"]
    summary = client.get("/lending/readers/11/summary", headers=token_headers())
    assert summary.json() == {
        "active_loans": 0, "active_reservations": 0, "overdue_loans": 0, "overdue_count": 1, "damage_count": 1,
    }
    with Session(engine) as session:
        assert session.get(Copy, copy["id"]).status == "damaged"
        assert session.get(Reservation, waiting["id"]).status == "waiting"
        assert session.scalar(select(func.count()).select_from(ReaderViolation)) == 2
