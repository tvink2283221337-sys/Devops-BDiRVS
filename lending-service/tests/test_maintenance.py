from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import maintenance
from app.auth import Actor, Role
from app.copies import _create
from app.inventory import clock
from app.loans import _issue, _return
from app.models import Copy, Loan, OutboxEvent, ReaderViolation, Reservation, TitleStock
from app.reservations import _reserve
from app.schemas import CopyCreate, LoanCreate, LoanReturn


pytestmark = pytest.mark.postgres


def mark_expired(session, *ids):
    now = clock(session)
    start = now - timedelta(days=3)
    session.execute(update(Reservation).where(Reservation.id.in_(ids)).values(
        created_at=start, ready_at=start, expires_at=start + timedelta(hours=48),
    ))


def mark_overdue(session, *ids):
    now = clock(session)
    session.execute(update(Loan).where(Loan.id.in_(ids)).values(
        issued_at=now - timedelta(days=15), due_at=now - timedelta(days=1),
    ))


def book_copies(session, book_id, quantity):
    return _create(session, CopyCreate(book_id=book_id, quantity=quantity, condition="good")).items


def issue(session, copy_id, reader_id):
    return _issue(session, 5, LoanCreate(reader_id=reader_id, copy_id=copy_id))


def test_expiry_reassigns_copies_fifo_and_persists_one_snapshot(migrated_postgres):
    engine, _ = migrated_postgres
    with Session(engine) as session, session.begin():
        copies = book_copies(session, 42, 3)
        first, second, current, waiting_a, waiting_b, waiting_c = [
            _reserve(session, reader_id, 42) for reader_id in range(10, 16)
        ]
        session.execute(update(Reservation).where(
            Reservation.id.in_([waiting_a.id, waiting_b.id]),
        ).values(created_at=waiting_a.created_at))
        book_copies(session, 43, 1)
        without_queue = _reserve(session, 20, 43)
        mark_expired(session, first.id, second.id, without_queue.id)
        before = session.get(TitleStock, 42).version

    assert maintenance.process_batch(engine) == maintenance.MaintenanceBatch(3, 2, 0)
    assert maintenance.process_batch(engine) == maintenance.MaintenanceBatch()

    with Session(engine) as session:
        for previous, copy in zip((first, second), copies[:2], strict=True):
            expired = session.get(Reservation, previous.id)
            assert expired.status == "expired"
            assert expired.copy_id == copy.id
            assert expired.closed_at >= expired.expires_at
        for waiting, copy in zip((waiting_a, waiting_b), copies[:2], strict=True):
            ready = session.get(Reservation, waiting.id)
            assert (ready.status, ready.copy_id) == ("ready", copy.id)
            assert ready.expires_at - ready.ready_at == timedelta(hours=48)
        assert session.get(Reservation, waiting_c.id).status == "waiting"
        assert session.get(Reservation, current.id).expires_at == current.expires_at
        assert session.get(Reservation, without_queue.id).status == "expired"
        assert session.get(Copy, without_queue.copy_id).status == "available"
        assert session.get(TitleStock, 43).available == 1
        stock = session.get(TitleStock, 42)
        assert (stock.total, stock.available, stock.version) == (3, 0, before + 1)
        events = session.scalars(select(OutboxEvent).where(
            OutboxEvent.book_id == 42, OutboxEvent.version == stock.version,
        )).all()
        assert sorted(event.event_type for event in events) == [
            "reservation.expired", "reservation.expired", "reservation.ready", "reservation.ready",
        ]
        assert all(event.payload["stock"] == {"total": 3, "available": 0} for event in events)
        assert all(event.published_at is None for event in events)


def test_overdue_is_recorded_once_even_if_staff_returns_loan(migrated_postgres):
    engine, _ = migrated_postgres
    employee = Actor(5, uuid4(), Role.LIBRARIAN)
    with Session(engine) as session, session.begin():
        copies = book_copies(session, 42, 4)
        late, already_recorded, closed, future = [
            issue(session, copy.id, reader_id=index + 10) for index, copy in enumerate(copies)
        ]
        _return(session, closed.id, employee, LoanReturn(condition="good"))
        mark_overdue(session, late.id, already_recorded.id, closed.id)
        session.add(ReaderViolation(reader_id=already_recorded.reader_id, loan_id=already_recorded.id, kind="overdue"))
        before = session.get(TitleStock, 42).version

    assert maintenance.process_batch(engine) == maintenance.MaintenanceBatch(0, 0, 1)
    with Session(engine) as session, session.begin():
        violation = session.scalars(select(ReaderViolation).where(ReaderViolation.loan_id == late.id)).one()
        violation_id = violation.id
        assert (violation.kind, violation.recorded_by, violation.reader_id) == ("overdue", None, late.reader_id)
        assert session.get(TitleStock, 42).version == before
        assert session.get(Loan, late.id).returned_at is None
        assert session.get(Copy, late.copy_id).status == "loaned"
        assert set(session.scalars(select(ReaderViolation.loan_id))) == {late.id, already_recorded.id}
        assert session.get(Loan, future.id).due_at == future.due_at
        returned = _return(session, late.id, employee, LoanReturn(condition="good"))
        assert returned.status == "returned"
    assert maintenance.process_batch(engine) == maintenance.MaintenanceBatch()
    with Session(engine) as session:
        saved = session.scalars(select(ReaderViolation).where(ReaderViolation.loan_id == late.id)).one()
        assert saved.id == violation_id
        assert saved.recorded_by is None


def test_two_workers_skip_titles_locked_by_other_worker(migrated_postgres, monkeypatch):
    engine, _ = migrated_postgres
    with Session(engine) as session, session.begin():
        for book_id in (42, 43):
            reservation_copy, loan_copy = book_copies(session, book_id, 2)
            ready = _reserve(session, 100 + book_id, book_id)
            loan = issue(session, loan_copy.id, reader_id=200 + book_id)
            assert ready.copy_id == reservation_copy.id
            mark_expired(session, ready.id)
            mark_overdue(session, loan.id)

    locked, resume = Event(), Event()
    expire = maintenance.expire_ready

    def hold_first(session, book_id, now, *, limit):
        if book_id == 42:
            locked.set()
            assert resume.wait(timeout=10)
        return expire(session, book_id, now, limit=limit)

    monkeypatch.setattr(maintenance, "TITLES_PER_BATCH", 1)
    monkeypatch.setattr(maintenance, "expire_ready", hold_first)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(maintenance.process_batch, engine)
        try:
            assert locked.wait(timeout=5)
            second = pool.submit(maintenance.process_batch, engine)
            assert second.result(timeout=3) == maintenance.MaintenanceBatch(1, 0, 1)
            with Session(engine) as session:
                states = dict(session.execute(select(Reservation.book_id, Reservation.status)).all())
                assert states == {42: "ready", 43: "expired"}
        finally:
            resume.set()
        assert first.result(timeout=5) == maintenance.MaintenanceBatch(1, 0, 1)

    assert maintenance.process_batch(engine) == maintenance.MaintenanceBatch()
    with Session(engine) as session:
        assert len(session.scalars(select(ReaderViolation.id)).all()) == 2
        assert len(session.scalars(select(OutboxEvent.event_id).where(
            OutboxEvent.event_type == "reservation.expired",
        )).all()) == 2


def test_expiry_is_rolled_back_if_outbox_insert_fails(migrated_postgres):
    engine, _ = migrated_postgres
    with Session(engine) as session, session.begin():
        book_copies(session, 42, 1)
        ready = _reserve(session, 10, 42)
        waiting = _reserve(session, 11, 42)
        mark_expired(session, ready.id)
        before = session.get(TitleStock, 42).version
        session.execute(text("""
            CREATE FUNCTION reject_maintenance_events() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'test outbox failure'; END $$
        """))
        session.execute(text("""
            CREATE TRIGGER reject_expiry_event BEFORE INSERT ON outbox_events
            FOR EACH ROW WHEN (NEW.event_type = 'reservation.expired')
            EXECUTE FUNCTION reject_maintenance_events()
        """))

    with pytest.raises(DBAPIError, match="test outbox failure"):
        maintenance.process_batch(engine)
    with Session(engine) as session, session.begin():
        assert session.get(Reservation, ready.id).status == "ready"
        assert session.get(Reservation, waiting.id).status == "waiting"
        assert session.get(Copy, ready.copy_id).status == "reserved"
        assert session.get(TitleStock, 42).version == before
        assert not session.scalars(select(OutboxEvent.event_id).where(
            OutboxEvent.event_type.in_(["reservation.expired", "reservation.ready"]),
            OutboxEvent.version > before,
        )).all()
        session.execute(text("DROP TRIGGER reject_expiry_event ON outbox_events"))
    assert maintenance.process_batch(engine) == maintenance.MaintenanceBatch(1, 1, 0)
