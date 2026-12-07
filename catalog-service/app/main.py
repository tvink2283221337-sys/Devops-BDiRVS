import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from prometheus_client import CollectorRegistry
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.auth import create_users_client
from app.cache import CatalogCache
from app.config import Settings
from app.database import make_engine
from app.errors import CatalogError, register_error_handlers
from app.observability import configure_logging, register_metrics
from app.routes import router


def _database_ready(engine: Engine | None) -> bool:
    if engine is None:
        return False
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM books LIMIT 1"))
        return True
    except SQLAlchemyError:
        return False


async def _monitor_primary(app: FastAPI) -> None:
    while True:
        app.state.primary_healthy = await asyncio.to_thread(_database_ready, app.state.primary)
        await asyncio.sleep(1)


def create_app(settings: Settings | None = None) -> FastAPI:
    registry = CollectorRegistry()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = settings or Settings.from_env()
        configure_logging(config.service_name, config.log_level)
        app.state.settings = config
        app.state.primary = make_engine(config.database_url)
        app.state.standby = make_engine(config.read_database_url) if config.read_database_url else None
        app.state.cache = CatalogCache(config.redis_url, registry)
        app.state.primary_healthy = None
        monitor = asyncio.create_task(_monitor_primary(app)) if config.redis_url else None
        try:
            async with create_users_client(config) as client:
                app.state.users_client = client
                yield
        finally:
            if monitor is not None:
                monitor.cancel()
                with suppress(asyncio.CancelledError):
                    await monitor
            app.state.cache.close()
            if app.state.standby is not None:
                app.state.standby.dispose()
            app.state.primary.dispose()

    app = FastAPI(
        title="Catalog Service",
        version="1.0.0",
        docs_url="/catalog/docs",
        openapi_url="/catalog/openapi.json",
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        lifespan=lifespan,
    )
    register_error_handlers(app)
    register_metrics(app, registry)
    app.include_router(router)

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready(request: Request):
        state = request.app.state
        state.primary_healthy = _database_ready(state.primary)
        if state.primary_healthy:
            return {"status": "ok"}
        if _database_ready(state.standby) or state.cache.reachable():
            return {"status": "degraded"}
        raise CatalogError(503, "DATABASE_UNAVAILABLE", "База каталога недоступна")

    return app


app = create_app()
