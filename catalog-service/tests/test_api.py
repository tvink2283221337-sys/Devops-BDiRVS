from concurrent.futures import ThreadPoolExecutor
from time import time

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Author, Genre


def test_book_lifecycle_and_search(catalog, token_headers, book_data):
    client, config, users = catalog
    librarian = token_headers()
    created = client.post("/catalog/books", json=book_data, headers=librarian)
    assert created.status_code == 201, created.text
    book = created.json()
    book_id = book["id"]
    assert set(book) == {
        "id", "title", "authors", "genres", "publication_year", "language", "isbn", "cover_url",
        "description", "publisher", "archived_at", "created_at", "updated_at", "stock",
    }
    assert set(book["authors"]) == set(book_data["authors"])
    assert set(book["genres"]) == set(book_data["genres"])
    assert book["isbn"] is book["cover_url"] is None
    assert book["stock"] == {"total": 0, "available": 0, "version": 0, "as_of": book["updated_at"]}
    assert book["updated_at"].endswith("Z")
    assert users["requests"][0]["user_id"] == 42
    assert users["requests"][0]["role"] == "librarian"

    public = client.get(f"/catalog/books/{book_id}")
    assert public.json() == book
    search = {
        "q": book_data["authors"][1].split()[-1], "author": "соавто",
        "genre": book_data["genres"][0].upper(), "language": "РУССКИЙ",
        "year": 2025, "available": "false", "page_size": 1,
    }
    assert client.get("/catalog/books", params=search).json() == {
        "items": [book], "total": 1, "page": 1, "page_size": 1,
    }
    assert client.get("/catalog/books", params={**search, "available": "true"}).json()["total"] == 0
    assert client.get("/catalog/books", params={**search, "page": 2}).json()["items"] == []
    assert client.get("/catalog/books", params={"q": "%"}).json()["items"] == []

    changed = client.patch(
        f"/catalog/books/{book_id}",
        json={"isbn": "0-306-40615-2", "cover_url": "https://example.org/cover.jpg", "publisher": "Издатель"},
        headers=token_headers("admin"),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["authors"] == book["authors"]
    assert changed.json()["isbn"] == "0306406152"
    assert changed.json()["cover_url"] == "https://example.org/cover.jpg"
    assert client.get("/catalog/books", params={**search, "isbn": "0-306-40615-2"}).json()["total"] == 1

    cleared = client.patch(f"/catalog/books/{book_id}", json={"cover_url": None}, headers=librarian)
    assert cleared.json()["cover_url"] is None
    assert client.get("/catalog/genres", params={"page_size": 100}).status_code == 200

    archived = client.post(f"/catalog/books/{book_id}/archive", headers=librarian)
    assert archived.status_code == 200
    assert archived.json()["archived_at"]
    assert client.post(f"/catalog/books/{book_id}/archive", headers=librarian).json() == archived.json()
    assert client.get(f"/catalog/books/{book_id}").status_code == 404
    assert client.get("/catalog/books", params=search).json()["total"] == 0

    staff_query = {"q": book_data["title"]}
    assert client.get("/catalog/staff/books", params=staff_query, headers=librarian).json()["total"] == 0
    staff_query["archived"] = "true"
    assert client.get("/catalog/staff/books", params=staff_query, headers=librarian).json()["total"] == 1

    assert client.get(f"/catalog/internal/books/{book_id}").status_code == 403
    internal = client.get(f"/catalog/internal/books/{book_id}", headers={"X-Internal-Key": config.internal_api_key})
    assert internal.json() == {"id": book_id, "title": book["title"], "archived_at": archived.json()["archived_at"]}


@pytest.mark.parametrize("field,value", [
    ("title", "  "), ("authors", []), ("genres", None), ("isbn", "9780306406158"),
    ("publication_year", 0), ("cover_url", "javascript:alert(1)"), ("cover_url", "https:example.org"),
])
def test_invalid_fields_are_422(catalog, token_headers, book_data, field, value):
    client, _, _ = catalog
    result = client.post("/catalog/books", json={**book_data, field: value}, headers=token_headers())
    assert result.status_code == 422, result.text
    assert result.json()["error"]["details"]["fields"][0]["field"][-1] == field


def test_patch_rejects_null_on_required_fields(catalog, token_headers):
    client, _, _ = catalog
    response = client.patch("/catalog/books/1", json={"authors": None}, headers=token_headers())
    assert response.status_code == 422
    assert client.get("/catalog/books", params={"page_size": 101}).status_code == 422


def test_session_validation_fails_closed(catalog, token_headers, book_data):
    client, _, users = catalog
    assert client.post("/catalog/books", json=book_data).status_code == 401
    assert client.post("/catalog/books", json=book_data, headers=token_headers("reader")).status_code == 403
    assert client.post("/catalog/books", json=book_data, headers=token_headers(exp=int(time()) - 1)).status_code == 401
    assert client.post("/catalog/books", json=book_data, headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert users["requests"] == []
    for status in (401, 403, 503):
        users["status"] = status
        assert client.post("/catalog/books", json=book_data, headers=token_headers()).status_code == status


def test_concurrent_books_reuse_normalized_author_and_genre(catalog, token_headers, book_data):
    client, _, _ = catalog
    headers = token_headers()
    author, genre = book_data["authors"][0], book_data["genres"][0]
    payloads = [
        {**book_data, "authors": [author, author.upper()], "genres": [genre]},
        {**book_data, "authors": [f"  {author.lower()}  "], "genres": [genre.upper()]},
    ]
    with ThreadPoolExecutor(2) as executor:
        results = list(executor.map(lambda payload: client.post("/catalog/books", json=payload, headers=headers), payloads))
    assert [result.status_code for result in results] == [201, 201], [result.text for result in results]
    assert [result.json()["authors"] for result in results] == [[results[0].json()["authors"][0]]] * 2
    with Session(client.app.state.primary) as session:
        assert session.scalar(select(func.count()).select_from(Author).where(func.lower(Author.full_name) == func.lower(author))) == 1
        assert session.scalar(select(func.count()).select_from(Genre).where(func.lower(Genre.name) == func.lower(genre))) == 1
