from fastapi import FastAPI

from app.errors import register_error_handlers


app = FastAPI(
    title="Lending Service",
    docs_url="/lending/docs",
    openapi_url="/lending/openapi.json",
    redoc_url=None,
)
register_error_handlers(app)


@app.get("/health/live", include_in_schema=False)
async def liveness() -> dict[str, str]:
    return {"status": "ok"}
