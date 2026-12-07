from functools import partial
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import Text, cast, func, insert, literal, select
from sqlalchemy.orm import Session

from app.auth import StaffActor
from app.errors import Conflict
from app.internal import GatewayDependency
from app.inventory import assign_waiting, clock, copy_book_id, get_copy, lock_title, update_stock
from app.models import Copy
from app.schemas import CopiesCreated, CopyCreate, CopyFilters, CopyPatch, CopyView, Page, RecordId
from app.transactions import Database, Mutation, RequestKey, db_session, page_rows


router = APIRouter(prefix="/lending/copies", tags=["copies"])


def _create(session: Session, body: CopyCreate) -> CopiesCreated:
    stock = lock_title(session, body.book_id, create=True)
    now = clock(session)
    status = "damaged" if body.condition == "damaged" else "available"
    copy_ids = select(
        func.nextval(func.pg_get_serial_sequence("copies", "id")).label("id")
    ).select_from(func.generate_series(1, body.quantity)).cte("copy_ids")
    copies = session.scalars(
        insert(Copy).from_select(
            ["id", "book_id", "inventory_code", "status", "condition", "created_at", "updated_at"],
            select(
                copy_ids.c.id, literal(body.book_id), literal("LIB-") + cast(copy_ids.c.id, Text),
                literal(status), literal(body.condition), literal(now), literal(now),
            ),
        ).returning(Copy)
    ).all()
    events = ["copy.created", *assign_waiting(session, stock.book_id, now)]
    update_stock(session, stock, now, events)
    ordered = sorted(copies, key=lambda copy: copy.id)
    return CopiesCreated(items=[CopyView.model_validate(copy) for copy in ordered])


def _patch(session: Session, copy_id: int, body: CopyPatch) -> CopyView:
    stock = lock_title(session, copy_book_id(session, copy_id))
    copy = get_copy(session, copy_id)
    if copy.status in {"reserved", "loaned", "written_off"}:
        raise Conflict("COPY_NOT_AVAILABLE", "Состояние экземпляра нельзя изменить")
    condition = body.condition or copy.condition
    status = body.status or copy.status
    if condition == "damaged" and status == "available":
        if body.status == "available":
            raise HTTPException(status_code=400)
        status = "damaged"
    if (status, condition) != (copy.status, copy.condition):
        now = clock(session)
        copy.condition = condition
        copy.status = status
        copy.updated_at = now
        events = ["copy.status_changed", *assign_waiting(session, stock.book_id, now)]
        update_stock(session, stock, now, events)
    return CopyView.model_validate(copy)


@router.post("", response_model=CopiesCreated, status_code=201)
async def create_copies(
    body: CopyCreate, request: Request, actor: StaffActor, gateway: GatewayDependency,
    engine: Database, key: RequestKey,
):
    mutation = Mutation.from_request(request, actor.user_id, key, body.model_dump(mode="json"))
    return await mutation.run(
        engine, partial(_create, body=body), response_status=201,
        precheck=partial(gateway.require_active_book, body.book_id),
    )


@router.patch("/{id}", response_model=CopyView)
async def patch_copy(id: RecordId, body: CopyPatch, request: Request, actor: StaffActor, engine: Database, key: RequestKey):
    mutation = Mutation.from_request(
        request, actor.user_id, key, body.model_dump(mode="json", exclude_unset=True), path_id=id,
    )
    return await mutation.run(engine, partial(_patch, copy_id=id, body=body))


@router.get("", response_model=Page[CopyView])
def list_copies(actor: StaffActor, filters: Annotated[CopyFilters, Query()], engine: Database):
    query = select(Copy).order_by(Copy.id)
    if filters.book_id is not None:
        query = query.where(Copy.book_id == filters.book_id)
    if filters.status is not None:
        query = query.where(Copy.status == filters.status)
    with db_session(engine, read_only=True) as session:
        rows, total = page_rows(session, query, filters)
        return Page[CopyView](
            items=[CopyView.model_validate(copy) for (copy,) in rows],
            total=total, page=filters.page, page_size=filters.page_size,
        )
