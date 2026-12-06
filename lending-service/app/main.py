from fastapi import FastAPI

from app.errors import register_error_handlers
from app.logs import log_http_request, logging_lifespan
from app.metrics import register_metrics


app = FastAPI(
    title="Lending Service",
    docs_url="/lending/docs",
    openapi_url="/lending/openapi.json",
    redoc_url=None,
    lifespan=logging_lifespan,
)
register_error_handlers(app)
register_metrics(app)
app.middleware("http")(log_http_request)


@app.get("/health/live", include_in_schema=False)
async def liveness() -> dict[str, str]:
    return {"status": "ok"}
