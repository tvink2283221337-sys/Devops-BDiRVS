import os
from asyncio import Semaphore
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import access_token_secret, lending_database_url
from app.copies import router as copies_router
from app.db import CONNECTION_POOL_SIZE, create_lending_engine
from app.errors import register_error_handlers
from app.history import router as history_router
from app.internal import create_internal_client
from app.loans import router as loans_router
from app.logs import log_http_request, logging_lifespan
from app.metrics import register_metrics
from app.reservations import router as reservations_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with logging_lifespan(app):
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        app.state.schema_heads = set(ScriptDirectory.from_config(config).get_heads())
        app.state.access_token_secret = access_token_secret()
        engine = create_lending_engine(lending_database_url()) if os.getenv("LENDING_DATABASE_URL") else None
        app.state.engine = engine
        app.state.write_slots = Semaphore(CONNECTION_POOL_SIZE)
        try:
            internal_client = create_internal_client()
            app.state.internal_client = internal_client
            try:
                yield
            finally:
                if internal_client is not None:
                    await internal_client.aclose()
        finally:
            if engine is not None:
                engine.dispose()


app = FastAPI(
    title="Lending Service",
    docs_url="/lending/docs",
    openapi_url="/lending/openapi.json",
    redoc_url=None,
    lifespan=lifespan,
)
register_error_handlers(app)
register_metrics(app)
app.middleware("http")(log_http_request)
app.include_router(copies_router)
app.include_router(reservations_router)
app.include_router(loans_router)
app.include_router(history_router)


@app.get("/health/live", include_in_schema=False)
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", include_in_schema=False)
def readiness(request: Request) -> dict[str, str]:
    engine = request.app.state.engine
    if engine is None:
        raise HTTPException(status_code=503)
    try:
        with engine.connect() as connection:
            connection.execute(text("SET LOCAL statement_timeout = '2s'"))
            read_only = connection.scalar(text("SHOW transaction_read_only"))
            heads = set(MigrationContext.configure(connection).get_current_heads())
    except SQLAlchemyError:
        raise HTTPException(status_code=503) from None

    if read_only == "on" or heads != request.app.state.schema_heads:
        raise HTTPException(status_code=503)
    return {"status": "ok"}
