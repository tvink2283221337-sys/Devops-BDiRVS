from dataclasses import replace
from time import monotonic, sleep

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.cache import GENERATION_KEY, book_key, search_key
from app.database import make_engine
from app.main import create_app
from app.schemas import BookSearch


def test_redis_cache_keys_ttl_and_invalidation(catalog, token_headers, book_data):
    client, _, _ = catalog
    cache = client.app.state.cache
    created = client.post("/catalog/books", json=book_data, headers=token_headers())
    assert created.status_code == 201
    book_id = created.json()["id"]
    path = f"/catalog/books/{book_id}"
    assert client.get(path).json()["title"] == book_data["title"]
    assert client.get(path).status_code == 200
    assert client.get("/catalog/books", params={"q": book_data["title"]}).json()["total"] == 1

    generation = cache.client.hgetall(GENERATION_KEY)
    namespace = generation[b"namespace"].decode()
    full_generation = f"{namespace}.{generation[b'counter'].decode()}"
    old_key = book_key(book_id).format(generation=full_generation)
    search = search_key(BookSearch(q=book_data["title"])).format(generation=full_generation)
    assert 0 < cache.client.ttl(old_key) <= 300
    assert 0 < cache.client.ttl(search) <= 60
    assert 'catalog_cache_reads_total{result="hit"}' in client.get("/metrics").text

    headers = token_headers()
    assert client.patch(path, json={"title": book_data["title"] + " исправлено"}, headers=headers).status_code == 200
    assert cache.client.hget(GENERATION_KEY, "namespace").decode() == namespace
    assert cache.client.hget(GENERATION_KEY, "counter") != generation[b"counter"]
    assert client.get(path).json()["title"].endswith("исправлено")
    assert client.post(f"{path}/archive", headers=headers).status_code == 200
    assert client.get(path).status_code == 404

    cache.client.delete(GENERATION_KEY)
    assert client.get(path).status_code == 404
    assert cache.client.hget(GENERATION_KEY, "namespace").decode() != namespace
    assert cache.client.exists(old_key)


def test_redis_outage_reads_database(catalog, token_headers, book_data):
    service, config, _ = catalog
    created = service.post("/catalog/books", json=book_data, headers=token_headers()).json()
    config = replace(config, redis_url="redis://127.0.0.1:1", read_database_url=None)
    with TestClient(create_app(config)) as client:
        assert client.get(f"/catalog/books/{created['id']}").json() == created
        assert client.get("/catalog/books", params={"q": book_data["title"]}).json()["items"] == [created]


def test_public_standby_and_cached_snapshot_with_primary_unreachable(catalog, token_headers, book_data):
    service, config, _ = catalog
    created = service.post("/catalog/books", json=book_data, headers=token_headers()).json()
    book_id = created["id"]
    path = f"/catalog/books/{book_id}"
    assert service.get(path).status_code == 200

    broken_primary = "postgresql://catalog@127.0.0.1:1/catalog_db"
    with TestClient(create_app(replace(config, database_url=broken_primary, read_database_url=None))) as client:
        snapshot = client.get(path)
        assert snapshot.json() == created
        assert snapshot.headers["X-Catalog-Degraded"] == "cache"
        assert client.get("/catalog/books", params={"q": book_data["title"]}).status_code == 503

    standby = make_engine(config.read_database_url)
    try:
        with standby.connect() as connection:
            assert connection.scalar(text("SELECT pg_is_in_recovery()")) is True
        deadline = monotonic() + 10
        while monotonic() < deadline:
            with standby.connect() as connection:
                if connection.scalar(text("SELECT id FROM books WHERE id = :id"), {"id": book_id}):
                    break
            sleep(0.1)
        else:
            raise AssertionError("The new book did not replicate to standby")
    finally:
        standby.dispose()

    config = replace(config, database_url=broken_primary, redis_url=None)
    with TestClient(create_app(config)) as client:
        result = client.get(path)
        assert result.json() == created
        assert result.headers["X-Catalog-Degraded"] == "standby"
        listing = client.get("/catalog/books", params={"q": book_data["title"]})
        assert listing.headers["X-Catalog-Degraded"] == "standby"
        assert listing.json()["items"] == [created]
        response = client.get(f"/catalog/internal/books/{book_id}", headers={"X-Internal-Key": config.internal_api_key})
        assert response.status_code == 503
        assert client.patch(path, json={"description": "Недоступная запись"}, headers=token_headers()).status_code == 503
