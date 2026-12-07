from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.auth import require_internal_key, require_staff
from app.books import books_page, change_book, create_book, genres_page, not_found, public_book, read_catalog
from app.cache import BOOK_TTL, SEARCH_TTL, book_key, search_key
from app.models import Book
from app.public_reads import public_read
from app.schemas import (
    BookId, BookPatch, BookRead, BookSearch, BookSummary, BookWrite,
    GenreRead, Page, Pagination, StaffSearch,
)

router = APIRouter(prefix="/catalog", tags=["Catalog"])
_staff = [Depends(require_staff)]


@router.get("/books")
def search(request: Request, response: Response, query: Annotated[BookSearch, Query()]) -> Page[BookRead]:
    return public_read(
        request, response, Page[BookRead], lambda session: books_page(session, query),
        pattern=search_key(query), ttl=SEARCH_TTL,
    )


@router.get("/books/{id}")
def detail(request: Request, response: Response, id: BookId) -> BookRead:
    return public_read(
        request, response, BookRead, lambda session: public_book(session, id),
        pattern=book_key(id), ttl=BOOK_TTL,
    )


@router.post("/books", status_code=201, dependencies=_staff)
def create(request: Request, data: BookWrite) -> BookRead:
    result = create_book(request.app.state.primary, data.model_dump())
    request.app.state.cache.invalidate()
    return result


@router.patch("/books/{id}", dependencies=_staff)
def update(request: Request, id: BookId, data: BookPatch) -> BookRead:
    result = change_book(request.app.state.primary, id, data)
    if data:
        request.app.state.cache.invalidate()
    return result


@router.post("/books/{id}/archive", dependencies=_staff)
def archive(request: Request, id: BookId) -> BookRead:
    result = change_book(request.app.state.primary, id, {}, archive=True)
    request.app.state.cache.invalidate()
    return result


@router.get("/staff/books", dependencies=_staff)
def staff_books(request: Request, query: Annotated[StaffSearch, Query()]) -> Page[BookRead]:
    return read_catalog(request.app.state.primary, lambda session: books_page(session, query))


@router.get("/genres")
def genres(request: Request, response: Response, query: Annotated[Pagination, Query()]) -> Page[GenreRead]:
    return public_read(request, response, Page[GenreRead], lambda session: genres_page(session, query))


@router.get("/internal/books/{id}", dependencies=[Depends(require_internal_key)])
def internal_book(request: Request, id: BookId) -> BookSummary:
    with Session(request.app.state.primary) as session:
        book = session.get(Book, id)
        if book is None:
            raise not_found()
        return BookSummary.model_validate(book)
