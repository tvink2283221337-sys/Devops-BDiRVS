from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from prometheus_client import CollectorRegistry
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.auth import create_users_client
from app.config import Settings
from app.database import make_engine
from app.errors import CatalogError, register_error_handlers
from app.observability import configure_logging, register_metrics
from app.routes import router


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = settings or Settings.from_env()
        configure_logging(config.service_name, config.log_level)
        app.state.settings = config
        app.state.primary = make_engine(config.database_url)
        try:
            async with create_users_client(config) as client:
                app.state.users_client = client
                yield
        finally:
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
    register_metrics(app, CollectorRegistry())
    app.include_router(router)

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready(request: Request):
        try:
            with request.app.state.primary.connect() as connection:
                connection.execute(text("SELECT 1 FROM books LIMIT 1"))
        except SQLAlchemyError as error:
            raise CatalogError(503, "DATABASE_UNAVAILABLE", "База каталога недоступна") from error
        return {"status": "ok"}

    return app


app = create_app()
