from fastapi import FastAPI

app = FastAPI(
    title="Lending Service",
    docs_url="/lending/docs",
    openapi_url="/lending/openapi.json",
    redoc_url=None,
)


@app.get("/health/live", include_in_schema=False)
async def liveness() -> dict[str, str]:
    return {"status": "ok"}
