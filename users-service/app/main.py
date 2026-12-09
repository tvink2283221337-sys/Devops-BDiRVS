import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import select

from .config import secrets
from .db import engine
from .errors import install_handlers
from .models import RefreshToken, User
from .monitoring import router as monitoring_router
from .routes import router

requests = Counter("users_http_requests_total", "Requests by matched route", ["route", "method", "status"])
latency = Histogram("users_http_request_duration_seconds", "Request latency", ["route", "method"])


@asynccontextmanager
async def lifespan(app):
    secrets()
    yield


app = FastAPI(title="Users Service", docs_url="/users/docs", redoc_url=None,
              swagger_ui_oauth2_redirect_url=None, openapi_url="/users/openapi.json", lifespan=lifespan)
install_handlers(app)
app.include_router(router)
app.include_router(monitoring_router)


@app.middleware("http")
async def instrument(request: Request, call_next):
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        matched = request.scope.get("route")
        route = matched.path if matched else "unmatched"
        method = request.method if request.method in {"GET", "POST", "PATCH", "HEAD", "OPTIONS", "DELETE", "PUT"} else "OTHER"
        requests.labels(route, method, status).inc()
        latency.labels(route, method).observe(time.perf_counter() - start)


@app.get("/health/live", include_in_schema=False)
def live():
    return {"status": "ok"}


@app.get("/health/ready", include_in_schema=False)
def ready():
    with engine().connect() as connection:
        for table in (User, RefreshToken):
            connection.execute(select(table.id).limit(0))
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
