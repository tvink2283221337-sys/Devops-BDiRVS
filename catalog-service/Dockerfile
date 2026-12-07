FROM python:3.12-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /service
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt \
    && useradd --system --uid 10001 --no-create-home catalog
COPY app/ app/
COPY alembic.ini .
COPY migrations/ migrations/

FROM base AS test
COPY requirements-test.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements-test.txt
COPY tests/ tests/
USER catalog
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]

FROM base AS runtime
USER catalog
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
