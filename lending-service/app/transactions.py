import json
from asyncio import Semaphore
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from struct import unpack
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import BigInteger, Select, cast, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app.errors import Conflict
from app.models import IdempotencyKey
from app.schemas import PageParams


def get_engine(request: Request) -> Engine:
    engine = request.app.state.engine
    if engine is None:
        raise HTTPException(status_code=503)
    return engine


Database = Annotated[Engine, Depends(get_engine)]
RequestKey = Annotated[UUID, Header(alias="Idempotency-Key")]


@contextmanager
def db_session(engine: Engine, *, read_only: bool = False) -> Iterator[Session]:
    try:
        with Session(engine) as session, session.begin():
            if read_only:
                session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            yield session
    except (OperationalError, InterfaceError, PoolTimeout):
        raise HTTPException(status_code=503) from None
    except DBAPIError as exc:
        if exc.connection_invalidated or getattr(exc.orig, "sqlstate", None) == "25006":
            raise HTTPException(status_code=503) from None
        raise


def page_rows(session: Session, query: Select, page: PageParams) -> tuple[list, int]:
    total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    offset = (page.page - 1) * page.page_size
    rows = [] if offset >= total else list(session.execute(query.offset(offset).limit(page.page_size)))
    return rows, total


def lock_reader(session: Session, reader_id: int) -> None:
    session.execute(select(func.pg_advisory_xact_lock(cast(reader_id, BigInteger))))


def _json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True)
class Mutation:
    actor_id: int
    operation: str
    key: UUID
    request_hash: str
    write_slots: Semaphore = field(repr=False, compare=False)

    @classmethod
    def from_request(
        cls, request: Request, actor_id: int, key: UUID, body: dict | None = None, *, path_id: int | None = None,
    ) -> "Mutation":
        operation = f"{request.method} {request.scope['route'].path}"
        request_hash = sha256(_json([operation, path_id, body])).hexdigest()
        return cls(actor_id, operation, key, request_hash, request.app.state.write_slots)

    def replay(self, session: Session) -> JSONResponse | None:
        record = session.get(IdempotencyKey, (self.actor_id, self.operation, self.key))
        if record is None:
            return None
        if record.request_hash != self.request_hash:
            raise Conflict("IDEMPOTENCY_CONFLICT", "Ключ уже использован для другого запроса")
        return JSONResponse(record.response_body, status_code=record.response_status)

    def _read_replay(self, engine: Engine) -> JSONResponse | None:
        with db_session(engine, read_only=True) as session:
            return self.replay(session)

    def _execute(
        self,
        engine: Engine,
        work: Callable[[Session], BaseModel],
        response_status: int,
    ) -> JSONResponse:
        identity = _json([self.actor_id, self.operation, str(self.key)])
        lock_parts = unpack(">ii", sha256(identity).digest()[:8])
        with db_session(engine) as session:
            session.execute(select(func.pg_advisory_xact_lock(*lock_parts)))
            replay = self.replay(session)
            if replay is not None:
                return replay
            response_body = work(session).model_dump(mode="json")
            session.flush()
            session.add(IdempotencyKey(
                actor_id=self.actor_id,
                operation=self.operation,
                key=self.key,
                request_hash=self.request_hash,
                response_status=response_status,
                response_body=response_body,
            ))
        return JSONResponse(response_body, status_code=response_status)

    async def run(
        self,
        engine: Engine,
        work: Callable[[Session], BaseModel],
        *,
        response_status: int = 200,
        precheck: Callable[[], Awaitable[object]] | None = None,
    ) -> JSONResponse:
        if precheck is not None:
            try:
                await precheck()
            except HTTPException:
                replay = await run_in_threadpool(self._read_replay, engine)
                if replay is None:
                    raise
                return replay
        # Queue on the event loop, before taking a connection or blocking a worker.
        async with self.write_slots:
            return await run_in_threadpool(self._execute, engine, work, response_status)
