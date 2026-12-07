"""Search benchmark for the isolated Catalog Compose project."""

import argparse
import asyncio
import math
import os
from collections import Counter
from time import perf_counter

import httpx
from prometheus_client import CollectorRegistry
from sqlalchemy import text

from app.cache import CatalogCache
from app.config import Settings
from app.database import make_engine

BOOK_COUNT = 50_000
SERIES_COUNT = 2_500
HOT_COUNT = 50
TITLE_PREFIX = "Проверка Catalog — серия "


def seed_books() -> None:
    if os.environ.get("CATALOG_LOCAL_TEST") != "1":
        raise SystemExit("Run the benchmark in the isolated Catalog tests container.")
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("SET LOCAL statement_timeout = '60s'")
            existing = connection.scalar(
                text("SELECT count(*) FROM books WHERE title LIKE :prefix"),
                {"prefix": TITLE_PREFIX + "%"},
            )
            if existing == 0:
                author_id = connection.scalar(text(
                    "INSERT INTO authors (full_name) VALUES ('Автор тестового каталога') RETURNING id",
                ))
                connection.execute(text("""
                    WITH editions AS (
                        INSERT INTO books (title, publication_year, language, updated_at)
                        SELECT :prefix || lpad((((number - 1) / 20) + 1)::text, 5, '0')
                            || ' — издание E' || lpad(number::text, 5, '0'), 2024, 'русский', now()
                        FROM generate_series(1, :count) AS input(number)
                        RETURNING id, created_at
                    ), stock AS (
                        INSERT INTO availability (book_id, total, available, version, as_of)
                        SELECT id, 0, 0, 0, created_at FROM editions
                        RETURNING book_id
                    )
                    INSERT INTO book_authors (book_id, author_id)
                    SELECT book_id, :author_id FROM stock
                """), {"prefix": TITLE_PREFIX, "count": BOOK_COUNT, "author_id": author_id})
            elif existing != BOOK_COUNT:
                raise RuntimeError(f"Unexpected benchmark corpus size: {existing}")
            connection.execute(text("ANALYZE books, availability"))
    finally:
        engine.dispose()

    cache = CatalogCache(settings.redis_url, CollectorRegistry())
    try:
        if not cache.invalidate():
            raise RuntimeError("Redis was unavailable during benchmark setup")
    finally:
        cache.close()


def percentile(samples: list[float], fraction: float) -> float:
    return sorted(samples)[math.ceil(fraction * len(samples)) - 1] if samples else float("inf")


async def run_benchmark(rate: int, seconds: int) -> bool:
    target = "http://catalog:8000"
    async with httpx.AsyncClient(
        base_url=target, timeout=7, trust_env=False,
        limits=httpx.Limits(max_connections=100, max_keepalive_connections=30),
    ) as client:
        async def search(series: int):
            start = perf_counter()
            try:
                response = await client.get("/catalog/books", params={"q": f"серия {series:05d}", "page_size": 20})
                result = str(response.status_code)
                if response.is_success and response.json().get("total") != 20:
                    result = "unexpected_total"
            except (httpx.HTTPError, ValueError) as error:
                result = type(error).__name__
            return perf_counter() - start, result

        for page in range(1, HOT_COUNT + 1):
            _, status = await search(page)
            if status != "200":
                raise RuntimeError(f"Cache warmup failed with {status}")

        loop = asyncio.get_running_loop()
        started = loop.time()
        tasks = []
        async with asyncio.TaskGroup() as group:
            for index in range(rate * seconds):
                await asyncio.sleep(max(0.0, started + index / rate - loop.time()))
                if index % 2:
                    series = (index // 2) % HOT_COUNT + 1
                else:
                    series = (index // 2) % (SERIES_COUNT - HOT_COUNT) + HOT_COUNT + 1
                tasks.append(group.create_task(search(series)))
        elapsed = loop.time() - started

    results = [task.result() for task in tasks]
    all_requests = [latency for latency, _ in results]
    cold = [latency for latency, _ in results[::2]]
    warm = [latency for latency, _ in results[1::2]]
    errors = Counter(status for _, status in results if status != "200")
    p95 = percentile(all_requests, 0.95)
    print(f"books={BOOK_COUNT} requests={len(results)} target_rps={rate} actual_rps={len(results) / elapsed:.2f}")
    print(f"p95_ms={p95 * 1000:.2f} cold_p95_ms={percentile(cold, 0.95) * 1000:.2f} "
          f"warm_p95_ms={percentile(warm, 0.95) * 1000:.2f}")
    print(f"errors={sum(errors.values())} error_rate={sum(errors.values()) / len(results):.2%} details={dict(errors)}")
    return p95 <= 2 and not errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--rate", type=int, default=56)
    args = parser.parse_args()
    requests = args.seconds * args.rate
    if args.seconds < 1 or args.rate < 1 or requests > 2 * (SERIES_COUNT - HOT_COUNT):
        parser.error("Choose a positive rate and duration with at most 4,900 requests")
    seed_books()
    raise SystemExit(0 if asyncio.run(run_benchmark(args.rate, args.seconds)) else 1)
