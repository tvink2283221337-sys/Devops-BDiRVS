from datetime import datetime, timedelta
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import case, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.auth import Actor, AuthenticatedActor, ReaderActor, Role, StaffActor
from app.errors import Conflict
from app.internal import GatewayDependency
from app.inventory import assign_waiting, clock, copy_book_id, get_copy, lock_title, update_stock
from app.models import Copy, Loan, ReaderViolation, Reservation, TitleStock
from app.schemas import LoanCreate, LoanFilters, LoanReturn, LoanStatus, LoanView, Page, RecordId, StaffLoanFilters
from app.transactions import Database, Mutation, RequestKey, db_session, lock_reader, page_rows


router = APIRouter(prefix="/lending/loans", tags=["loans"])
_LOAN_PERIOD = timedelta(days=14)
_LOAN_LIMIT = 5


def _view(loan: Loan, book_id: int, status: LoanStatus = "active") -> LoanView:
    return LoanView(
        id=loan.id, reader_id=loan.reader_id, copy_id=loan.copy_id, book_id=book_id,
        reservation_id=loan.reservation_id, issued_by=loan.issued_by, returned_by=loan.returned_by,
        issued_at=loan.issued_at, due_at=loan.due_at, returned_at=loan.returned_at,
        extension_count=loan.extension_count, condition_at_issue=loan.condition_at_issue,
        condition_at_return=loan.condition_at_return, return_note=loan.return_note, status=status,
    )


def open_loan_counts(session: Session, reader_id: int, now: datetime) -> tuple[int, int]:
    active, overdue = session.execute(select(
        func.count(), func.count().filter(Loan.due_at < now),
    ).where(Loan.reader_id == reader_id, Loan.returned_at.is_(None))).one()
    return active, overdue


def _requested_reservation(
    session: Session, copy: Copy, body: LoanCreate, now: datetime,
) -> Reservation | None:
    if body.reservation_id is not None:
        reservation = session.get(Reservation, body.reservation_id)
        if (
            reservation is None
            or reservation.reader_id != body.reader_id
            or reservation.book_id != copy.book_id
            or reservation.copy_id != copy.id
            or reservation.status != "ready"
            or reservation.expires_at <= now
            or copy.status != "reserved"
        ):
            raise Conflict("COPY_NOT_AVAILABLE", "Нет действующей готовой брони на этот экземпляр")
        return reservation

    if copy.status != "available":
        raise Conflict("COPY_NOT_AVAILABLE", "Экземпляр недоступен для выдачи")
    waiting_or_own_ready = or_(
        Reservation.status == "waiting",
        (
            (Reservation.reader_id == body.reader_id)
            & (Reservation.status == "ready")
            & (Reservation.expires_at > now)
        ),
    )
    if session.scalar(select(Reservation.id).where(
        Reservation.book_id == copy.book_id, waiting_or_own_ready,
    ).limit(1)) is not None:
        raise Conflict("QUEUE_EXISTS", "Для издания действует бронь читателя или очередь")
    return None


def _issue(session: Session, employee_id: int, body: LoanCreate) -> LoanView:
    book_id = copy_book_id(session, body.copy_id)
    lock_reader(session, body.reader_id)
    stock = lock_title(session, book_id)
    now = clock(session)
    active, overdue = open_loan_counts(session, body.reader_id, now)
    if overdue:
        raise Conflict("OVERDUE_LOAN", "У читателя есть просроченная выдача")
    if active >= _LOAN_LIMIT:
        raise Conflict("LOAN_LIMIT", "Достигнут лимит открытых выдач")
    copy = get_copy(session, body.copy_id)
    reservation = _requested_reservation(session, copy, body, now)
    if reservation is not None:
        reservation.status = "fulfilled"
        reservation.closed_at = now
    loan = Loan(
        reader_id=body.reader_id, copy_id=body.copy_id, reservation_id=body.reservation_id,
        issued_by=employee_id, issued_at=now, due_at=now + _LOAN_PERIOD,
        condition_at_issue=copy.condition, extension_count=0,
    )
    session.add(loan)
    copy.status = "loaned"
    copy.updated_at = now
    update_stock(session, stock, now, ["loan.created"])
    return _view(loan, book_id)


def _locked_loan(session: Session, loan_id: int, actor: Actor) -> tuple[Loan, TitleStock]:
    target = session.execute(
        select(Loan.reader_id, Copy.book_id).join(Copy, Copy.id == Loan.copy_id).where(Loan.id == loan_id)
    ).one_or_none()
    if target is None or (actor.role == Role.READER and target.reader_id != actor.user_id):
        raise HTTPException(status_code=404)
    lock_reader(session, target.reader_id)
    stock = lock_title(session, target.book_id)
    return session.get(Loan, loan_id), stock


def _record_violation(
    session: Session, loan: Loan, kind: str, now: datetime, actor: Actor, *, note: str | None = None,
) -> None:
    session.execute(insert(ReaderViolation).values(
        reader_id=loan.reader_id, loan_id=loan.id, kind=kind, created_at=now, recorded_by=actor.user_id, note=note,
    ).on_conflict_do_nothing(index_elements=[ReaderViolation.loan_id, ReaderViolation.kind]))


def _return(session: Session, loan_id: int, actor: Actor, body: LoanReturn) -> LoanView:
    loan, stock = _locked_loan(session, loan_id, actor)
    if loan.returned_at is not None:
        raise HTTPException(status_code=409)
    now = clock(session)
    loan.returned_at = now
    loan.returned_by = actor.user_id
    loan.condition_at_return = body.condition
    loan.return_note = body.note
    copy = get_copy(session, loan.copy_id)
    copy.condition = body.condition
    copy.status = "damaged" if body.condition == "damaged" else "available"
    copy.updated_at = now
    if now > loan.due_at:
        _record_violation(session, loan, "overdue", now, actor)
    if body.condition == "damaged" and loan.condition_at_issue != "damaged":
        _record_violation(session, loan, "damage", now, actor, note=body.note)
    events = ["loan.returned", *assign_waiting(session, stock.book_id, now)]
    update_stock(session, stock, now, events)
    return _view(loan, stock.book_id, "returned")


def _extend(session: Session, loan_id: int, actor: Actor) -> LoanView:
    loan, stock = _locked_loan(session, loan_id, actor)
    now = clock(session)
    _, overdue = open_loan_counts(session, loan.reader_id, now)
    waiting = session.scalar(select(Reservation.id).where(
        Reservation.book_id == stock.book_id, Reservation.status == "waiting",
    ).limit(1))
    if loan.returned_at is not None or loan.extension_count or overdue or waiting is not None:
        raise Conflict("EXTENSION_NOT_ALLOWED", "Продление недоступно для этой выдачи")
    loan.due_at += _LOAN_PERIOD
    loan.extension_count += 1
    return _view(loan, stock.book_id)


def _read_book_id(engine: Engine, copy_id: int) -> int:
    with db_session(engine, read_only=True) as session:
        return copy_book_id(session, copy_id)


@router.post("", response_model=LoanView, status_code=201)
async def issue(
    body: LoanCreate, request: Request, actor: StaffActor, gateway: GatewayDependency,
    engine: Database, key: RequestKey,
):
    async def check_dependencies() -> None:
        await gateway.require_active_reader(body.reader_id)
        if body.reservation_id is None:
            book_id = await run_in_threadpool(_read_book_id, engine, body.copy_id)
            await gateway.require_active_book(book_id)

    mutation = Mutation.from_request(request, actor.user_id, key, body.model_dump(mode="json"))
    return await mutation.run(
        engine, partial(_issue, employee_id=actor.user_id, body=body),
        response_status=201, precheck=check_dependencies,
    )


@router.post("/{id}/return", response_model=LoanView)
async def return_loan(
    id: RecordId, body: LoanReturn, request: Request, actor: StaffActor, engine: Database, key: RequestKey,
):
    mutation = Mutation.from_request(request, actor.user_id, key, body.model_dump(mode="json"), path_id=id)
    return await mutation.run(engine, partial(_return, loan_id=id, actor=actor, body=body))


@router.post("/{id}/extend", response_model=LoanView)
async def extend(
    id: RecordId, request: Request, actor: AuthenticatedActor, engine: Database, key: RequestKey,
    body: Annotated[None, Body()] = None,
):
    mutation = Mutation.from_request(request, actor.user_id, key, path_id=id)
    return await mutation.run(engine, partial(_extend, loan_id=id, actor=actor))


def _list(engine: Engine, filters: LoanFilters, reader_id: int | None) -> Page[LoanView]:
    status = case(
        (Loan.returned_at.is_not(None), "returned"),
        (Loan.due_at < func.now(), "overdue"),
        else_="active",
    )
    query = select(Loan, Copy.book_id, status).join(Copy, Copy.id == Loan.copy_id)
    if reader_id is not None:
        query = query.where(Loan.reader_id == reader_id)
    if filters.status is not None:
        query = query.where(status == filters.status)
    query = query.order_by(Loan.issued_at.desc(), Loan.id.desc())
    with db_session(engine, read_only=True) as session:
        rows, total = page_rows(session, query, filters)
        return Page[LoanView](
            items=[_view(loan, book_id, loan_status) for loan, book_id, loan_status in rows],
            total=total, page=filters.page, page_size=filters.page_size,
        )


@router.get("/my", response_model=Page[LoanView])
def list_my(actor: ReaderActor, filters: Annotated[LoanFilters, Query()], engine: Database):
    return _list(engine, filters, actor.user_id)


@router.get("", response_model=Page[LoanView])
def list_staff(actor: StaffActor, filters: Annotated[StaffLoanFilters, Query()], engine: Database):
    return _list(engine, filters, filters.reader_id)
