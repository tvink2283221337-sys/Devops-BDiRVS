import os
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, inspect, select, text, update
from sqlalchemy.exc import IntegrityError

from app.config import lending_database_url
from app.db import create_lending_engine
from app.main import app
from app.models import Copy, IdempotencyKey, Loan, OutboxEvent, ReaderViolation, Reservation, TitleStock

pytestmark = pytest.mark.postgres


@pytest.fixture
def db():
    if not os.getenv("LENDING_DATABASE_URL"):
        pytest.skip("Set LENDING_DATABASE_URL for PostgreSQL integration tests")

    engine = create_lending_engine(lending_database_url())
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


@pytest.fixture
def stock(db):
    book_id = uuid4().int % (2**53 - 2)
    now = db.scalar(select(func.now()))
    db.execute(insert(TitleStock), {"book_id": book_id, "total": 1, "available": 1, "updated_at": now})
    copy_id = db.scalar(
        insert(Copy).values(
            book_id=book_id, inventory_code=f"TEST-{uuid4()}", status="available", condition="good", updated_at=now
        ).returning(Copy.id)
    )
    return book_id, copy_id, now


def test_schema_and_readiness_on_postgres_16(db):
    assert db.dialect.server_version_info[0] == 16
    assert db.scalar(text("SHOW timezone")) == "UTC"

    schema = inspect(db)
    assert {
        "title_stock", "copies", "reservations", "loans", "outbox_events", "idempotency_keys", "reader_violations"
    } <= set(schema.get_table_names())
    expected_indexes = {
        "copies": {"ix_copies_book_status"},
        "reservations": {"uq_ready_reservation_copy", "uq_active_reader_title", "ix_reservation_queue", "ix_ready_expiry"},
        "loans": {"uq_active_loan_copy", "ix_active_reader_loans", "ix_active_due"},
        "outbox_events": {"ix_outbox_pending"},
    }
    for table, names in expected_indexes.items():
        assert names <= {index["name"] for index in schema.get_indexes(table)}

    with TestClient(app) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_stock_count_constraint(db, stock):
    book_id, _, _ = stock
    with pytest.raises(IntegrityError) as error, db.begin_nested():
        db.execute(update(TitleStock).where(TitleStock.book_id == book_id).values(available=2))
    assert error.value.orig.diag.constraint_name == "ck_title_stock_counts"


def test_one_active_reservation_per_reader_and_title(db, stock):
    book_id, _, _ = stock
    reservation = {"book_id": book_id, "reader_id": 1, "status": "waiting"}
    first_id = db.scalar(insert(Reservation).values(reservation).returning(Reservation.id))
    with pytest.raises(IntegrityError) as error, db.begin_nested():
        db.execute(insert(Reservation).values(reservation))
    assert error.value.orig.diag.constraint_name == "uq_active_reader_title"

    db.execute(update(Reservation).where(Reservation.id == first_id).values(status="cancelled"))
    second_id = db.scalar(insert(Reservation).values(reservation).returning(Reservation.id))
    assert second_id != first_id


def test_one_ready_reservation_per_copy(db, stock):
    book_id, copy_id, now = stock
    reservation = dict(book_id=book_id, copy_id=copy_id, status="ready", ready_at=now, expires_at=now + timedelta(days=2))
    db.execute(insert(Reservation).values(**reservation, reader_id=1))
    with pytest.raises(IntegrityError) as error, db.begin_nested():
        db.execute(insert(Reservation).values(**reservation, reader_id=2))
    assert error.value.orig.diag.constraint_name == "uq_ready_reservation_copy"


def test_reservation_cannot_use_copy_from_another_book(db, stock):
    book_id, copy_id, now = stock
    other_book = book_id + 1
    db.execute(insert(TitleStock).values(book_id=other_book, total=0, available=0, updated_at=now))

    with pytest.raises(IntegrityError) as error, db.begin_nested():
        db.execute(insert(Reservation).values(
            book_id=other_book, copy_id=copy_id, reader_id=1, status="ready",
            ready_at=now, expires_at=now + timedelta(days=2),
        ))
    assert error.value.orig.diag.constraint_name == "fk_reservations_book_copy"


def test_one_active_loan_per_copy_and_one_violation_per_kind(db, stock):
    _, copy_id, now = stock
    loan = dict(copy_id=copy_id, issued_by=1, issued_at=now, due_at=now + timedelta(days=14), condition_at_issue="good")
    loan_id = db.scalar(insert(Loan).values(**loan, reader_id=2).returning(Loan.id))
    with pytest.raises(IntegrityError) as double_loan, db.begin_nested():
        db.execute(insert(Loan).values(**loan, reader_id=3))
    assert double_loan.value.orig.diag.constraint_name == "uq_active_loan_copy"

    violation = dict(reader_id=2, loan_id=loan_id, kind="overdue")
    db.execute(insert(ReaderViolation).values(violation))
    with pytest.raises(IntegrityError) as double_violation, db.begin_nested():
        db.execute(insert(ReaderViolation).values(violation))
    assert double_violation.value.orig.diag.constraint_name == "uq_reader_violations_loan_kind"

    db.execute(update(Loan).where(Loan.id == loan_id).values(returned_at=now))
    new_loan_id = db.scalar(insert(Loan).values(**loan, reader_id=3).returning(Loan.id))
    assert new_loan_id != loan_id


def test_rollback_includes_outbox_and_idempotency_tables(db, stock):
    book_id, _, now = stock
    event_id, request_key = uuid4(), uuid4()
    savepoint = db.begin_nested()
    db.execute(insert(OutboxEvent).values(
        event_id=event_id, event_type="copy.created", book_id=book_id,
        version=1, next_attempt_at=now, payload={"event_id": str(event_id)},
    ))
    db.execute(insert(IdempotencyKey).values(
        actor_id=1, operation="POST /lending/copies", key=request_key,
        request_hash="fixture", response_status=201, response_body={"items": []},
    ))
    savepoint.rollback()

    assert db.scalar(select(OutboxEvent.event_id).where(OutboxEvent.event_id == event_id)) is None
    assert db.scalar(select(IdempotencyKey.key).where(IdempotencyKey.key == request_key)) is None
