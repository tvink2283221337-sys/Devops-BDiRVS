from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.auth import require_internal_key, require_staff
from app.books import books_page, change_book, create_book, genres_page, not_found, public_book, read_catalog
from app.models import Book
from app.schemas import (
    BookId, BookPatch, BookRead, BookSearch, BookSummary, BookWrite,
    GenreRead, Page, Pagination, StaffSearch,
)

router = APIRouter(prefix="/catalog", tags=["Catalog"])
_staff = [Depends(require_staff)]


@router.get("/books")
def search(request: Request, query: Annotated[BookSearch, Query()]) -> Page[BookRead]:
    return read_catalog(request.app.state.primary, lambda session: books_page(session, query))


@router.get("/books/{id}")
def detail(request: Request, id: BookId) -> BookRead:
    return read_catalog(request.app.state.primary, lambda session: public_book(session, id))


@router.post("/books", status_code=201, dependencies=_staff)
def create(request: Request, data: BookWrite) -> BookRead:
    return create_book(request.app.state.primary, data.model_dump())


@router.patch("/books/{id}", dependencies=_staff)
def update(request: Request, id: BookId, data: BookPatch) -> BookRead:
    return change_book(request.app.state.primary, id, data)


@router.post("/books/{id}/archive", dependencies=_staff)
def archive(request: Request, id: BookId) -> BookRead:
    return change_book(request.app.state.primary, id, {}, archive=True)


@router.get("/staff/books", dependencies=_staff)
def staff_books(request: Request, query: Annotated[StaffSearch, Query()]) -> Page[BookRead]:
    return read_catalog(request.app.state.primary, lambda session: books_page(session, query))


@router.get("/genres")
def genres(request: Request, query: Annotated[Pagination, Query()]) -> Page[GenreRead]:
    return read_catalog(request.app.state.primary, lambda session: genres_page(session, query))


@router.get("/internal/books/{id}", dependencies=[Depends(require_internal_key)])
def internal_book(request: Request, id: BookId) -> BookSummary:
    with Session(request.app.state.primary) as session:
        book = session.get(Book, id)
        if book is None:
            raise not_found()
        return BookSummary.model_validate(book)
