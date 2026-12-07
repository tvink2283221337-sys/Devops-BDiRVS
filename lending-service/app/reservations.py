from functools import partial
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Query, Request
from sqlalchemy import case, func, select, tuple_
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, aliased

from app.auth import ReaderActor, StaffActor
from app.errors import Conflict
from app.internal import GatewayDependency
from app.inventory import active_reservations, assign_waiting, clock, close_reservation, expire_ready, lock_title, update_stock
from app.models import Reservation
from app.schemas import Page, RecordId, ReservationCreate, ReservationFilters, ReservationView, StaffReservationFilters
from app.transactions import Database, Mutation, RequestKey, db_session, lock_reader, page_rows


router = APIRouter(prefix="/lending/reservations", tags=["reservations"])
_RESERVATION_LIMIT = 5


def _queue_position():
    previous = aliased(Reservation)
    count = select(func.count() + 1).where(
        previous.book_id == Reservation.book_id,
        previous.status == "waiting",
        tuple_(previous.created_at, previous.id) < tuple_(Reservation.created_at, Reservation.id),
    ).correlate(Reservation).scalar_subquery()
    return case((Reservation.status == "waiting", count))


def _reserve(session: Session, reader_id: int, book_id: int) -> ReservationView:
    lock_reader(session, reader_id)
    stock = lock_title(session, book_id, create=True)
    now = clock(session)
    events = expire_ready(session, book_id, now)
    active_for_reader = (
        Reservation.reader_id == reader_id, active_reservations(now),
    )
    if session.scalar(select(Reservation.id).where(*active_for_reader, Reservation.book_id == book_id).limit(1)):
        raise Conflict("DUPLICATE_RESERVATION", "У читателя уже есть активная бронь этого издания")
    count = session.scalar(select(func.count()).select_from(Reservation).where(*active_for_reader))
    if count >= _RESERVATION_LIMIT:
        raise Conflict("RESERVATION_LIMIT", "Достигнут лимит активных броней")
    reservation = Reservation(reader_id=reader_id, book_id=book_id, status="waiting", created_at=now)
    session.add(reservation)
    events.extend(assign_waiting(session, book_id, now))
    if reservation.status == "waiting":
        events.append("reservation.created")
        queue_position = session.scalar(select(_queue_position()).where(Reservation.id == reservation.id))
    else:
        queue_position = None
    update_stock(session, stock, now, events)
    return ReservationView.model_validate(reservation).model_copy(update={"queue_position": queue_position})


def _cancel(session: Session, reader_id: int, reservation_id: int) -> ReservationView:
    book_id = session.scalar(select(Reservation.book_id).where(
        Reservation.id == reservation_id, Reservation.reader_id == reader_id,
    ))
    if book_id is None:
        raise HTTPException(status_code=404)
    lock_reader(session, reader_id)
    stock = lock_title(session, book_id)
    now = clock(session)
    reservation = session.get(Reservation, reservation_id)
    if reservation.status not in {"waiting", "ready"} or (
        reservation.status == "ready" and reservation.expires_at <= now
    ):
        raise HTTPException(status_code=409)
    close_reservation(session, reservation, "cancelled", now)
    events = ["reservation.cancelled", *assign_waiting(session, book_id, now)]
    update_stock(session, stock, now, events)
    return ReservationView.model_validate(reservation)


@router.post("", response_model=ReservationView, status_code=201)
async def reserve(
    body: ReservationCreate, request: Request, actor: ReaderActor, gateway: GatewayDependency,
    engine: Database, key: RequestKey,
):
    mutation = Mutation.from_request(request, actor.user_id, key, body.model_dump(mode="json"))
    return await mutation.run(
        engine, partial(_reserve, reader_id=actor.user_id, book_id=body.book_id), response_status=201,
        precheck=partial(gateway.require_active_book, body.book_id),
    )


@router.post("/{id}/cancel", response_model=ReservationView)
async def cancel(
    id: RecordId, request: Request, actor: ReaderActor, engine: Database, key: RequestKey,
    body: Annotated[None, Body()] = None,
):
    mutation = Mutation.from_request(request, actor.user_id, key, path_id=id)
    return await mutation.run(engine, partial(_cancel, reader_id=actor.user_id, reservation_id=id))


def _list(engine: Engine, filters: ReservationFilters, *criteria) -> Page[ReservationView]:
    query = (
        select(Reservation, _queue_position())
        .where(*criteria)
        .order_by(Reservation.created_at.desc(), Reservation.id.desc())
    )
    if filters.status is not None:
        query = query.where(Reservation.status == filters.status)
    with db_session(engine, read_only=True) as session:
        rows, total = page_rows(session, query, filters)
        return Page[ReservationView](
            items=[
                ReservationView.model_validate(reservation).model_copy(update={"queue_position": position})
                for reservation, position in rows
            ],
            total=total, page=filters.page, page_size=filters.page_size,
        )


@router.get("/my", response_model=Page[ReservationView])
def list_my(actor: ReaderActor, filters: Annotated[ReservationFilters, Query()], engine: Database):
    return _list(engine, filters, Reservation.reader_id == actor.user_id)


@router.get("", response_model=Page[ReservationView])
def list_staff(actor: StaffActor, filters: Annotated[StaffReservationFilters, Query()], engine: Database):
    criteria = []
    if filters.reader_id is not None:
        criteria.append(Reservation.reader_id == filters.reader_id)
    if filters.book_id is not None:
        criteria.append(Reservation.book_id == filters.book_id)
    return _list(engine, filters, *criteria)
