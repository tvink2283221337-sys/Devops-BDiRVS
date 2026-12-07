from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Copy, OutboxEvent, Reservation, TitleStock


def lock_title(session: Session, book_id: int, *, create: bool = False) -> TitleStock:
    if create:
        session.execute(
            insert(TitleStock)
            .values(book_id=book_id, total=0, available=0, updated_at=func.clock_timestamp())
            .on_conflict_do_nothing(index_elements=[TitleStock.book_id])
        )
    return session.scalars(
        select(TitleStock).where(TitleStock.book_id == book_id).with_for_update()
    ).one()


def clock(session: Session) -> datetime:
    return session.scalar(select(func.clock_timestamp()))


def get_copy(session: Session, copy_id: int) -> Copy:
    copy = session.get(Copy, copy_id)
    if copy is None:
        raise HTTPException(status_code=404)
    return copy


def copy_book_id(session: Session, copy_id: int) -> int:
    book_id = session.scalar(select(Copy.book_id).where(Copy.id == copy_id))
    if book_id is None:
        raise HTTPException(status_code=404)
    return book_id


def active_reservations(now: datetime):
    return or_(
        Reservation.status == "waiting",
        and_(Reservation.status == "ready", Reservation.expires_at > now),
    )


def assign_waiting(session: Session, book_id: int, now: datetime) -> list[str]:
    available = (Copy.book_id == book_id, Copy.status == "available")
    available_count = select(func.count()).select_from(Copy).where(*available).scalar_subquery()
    waiting = session.scalars(
        select(Reservation)
        .where(Reservation.book_id == book_id, Reservation.status == "waiting")
        .order_by(Reservation.created_at, Reservation.id)
        .limit(available_count)
    ).all()
    if not waiting:
        return []
    copies = session.scalars(select(Copy).where(*available).order_by(Copy.id).limit(len(waiting))).all()
    for reservation, copy in zip(waiting, copies, strict=True):
        reservation.copy_id = copy.id
        reservation.status = "ready"
        reservation.ready_at = now
        reservation.expires_at = now + timedelta(hours=48)
        copy.status = "reserved"
        copy.updated_at = now
    return ["reservation.ready"] * len(waiting)


def close_reservation(session: Session, reservation: Reservation, status: str, now: datetime) -> None:
    if reservation.copy_id is not None:
        copy = get_copy(session, reservation.copy_id)
        copy.status = "available"
        copy.updated_at = now
    reservation.status = status
    reservation.closed_at = now


def ready_past_deadline(now: datetime):
    return and_(Reservation.status == "ready", Reservation.expires_at <= now)


def expire_ready(session: Session, book_id: int, now: datetime, *, limit: int | None = None) -> list[str]:
    expired = session.scalars(
        select(Reservation)
        .where(Reservation.book_id == book_id, ready_past_deadline(now))
        .order_by(Reservation.expires_at, Reservation.id)
        .limit(limit)
    ).all()
    for reservation in expired:
        close_reservation(session, reservation, "expired", now)
    return ["reservation.expired"] * len(expired)


def update_stock(session: Session, stock: TitleStock, now: datetime, events: list[str]) -> None:
    if not events:
        return
    stock.total, stock.available = session.execute(
        select(
            func.count().filter(Copy.status != "written_off"),
            func.count().filter(Copy.status == "available"),
        ).where(Copy.book_id == stock.book_id)
    ).one()
    stock.updated_at = now
    stock.version += 1
    snapshot = {"total": stock.total, "available": stock.available}
    for event_type in events:
        event_id = uuid4()
        session.add(OutboxEvent(
            event_id=event_id,
            event_type=event_type,
            book_id=stock.book_id,
            version=stock.version,
            created_at=now,
            next_attempt_at=now,
            payload={
                "schema_version": 1,
                "event_id": str(event_id),
                "event_type": event_type,
                "occurred_at": now.isoformat(),
                "book_id": stock.book_id,
                "version": stock.version,
                "stock": snapshot,
            },
        ))
