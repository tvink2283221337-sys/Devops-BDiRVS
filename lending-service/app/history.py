from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from app.auth import ReaderActor, StaffActor
from app.inventory import active_reservations, clock
from app.loans import open_loan_counts
from app.models import ReaderViolation, Reservation
from app.schemas import Page, PageParams, ReaderSummary, RecordId, StaffViolationFilters, ViolationView
from app.transactions import Database, db_session, page_rows


router = APIRouter(prefix="/lending", tags=["reader history"])


def _list(engine: Engine, filters: PageParams, *criteria) -> Page[ViolationView]:
    query = select(ReaderViolation).where(*criteria).order_by(
        ReaderViolation.created_at.desc(), ReaderViolation.id.desc(),
    )
    with db_session(engine, read_only=True) as session:
        rows, total = page_rows(session, query, filters)
        return Page[ViolationView](
            items=[ViolationView.model_validate(violation) for (violation,) in rows],
            total=total, page=filters.page, page_size=filters.page_size,
        )


@router.get("/violations/my", response_model=Page[ViolationView])
def list_my(actor: ReaderActor, filters: Annotated[PageParams, Query()], engine: Database):
    return _list(engine, filters, ReaderViolation.reader_id == actor.user_id)


@router.get("/violations", response_model=Page[ViolationView])
def list_staff(actor: StaffActor, filters: Annotated[StaffViolationFilters, Query()], engine: Database):
    criteria = []
    if filters.reader_id is not None:
        criteria.append(ReaderViolation.reader_id == filters.reader_id)
    if filters.kind is not None:
        criteria.append(ReaderViolation.kind == filters.kind)
    return _list(engine, filters, *criteria)


@router.get("/readers/{id}/summary", response_model=ReaderSummary)
def summary(id: RecordId, actor: StaffActor, engine: Database):
    with db_session(engine, read_only=True) as session:
        now = clock(session)
        active, overdue = open_loan_counts(session, id, now)
        reserved = session.scalar(select(func.count()).select_from(Reservation).where(
            Reservation.reader_id == id, active_reservations(now),
        ))
        violations = dict(session.execute(select(ReaderViolation.kind, func.count()).where(
            ReaderViolation.reader_id == id,
        ).group_by(ReaderViolation.kind)).all())
        return ReaderSummary(
            active_loans=active, active_reservations=reserved, overdue_loans=overdue,
            overdue_count=violations.get("overdue", 0), damage_count=violations.get("damage", 0),
        )
