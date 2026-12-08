from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Text, cast, func, literal_column, select, union
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, joinedload, selectinload

from app.errors import CatalogError
from app.models import Author, Availability, Book, BookAuthor, BookGenre, Genre
from app.schemas import BookRead, BookSearch, GenreRead, Page, Pagination, StaffSearch, Stock


_book_details = (selectinload(Book.authors), selectinload(Book.genres), joinedload(Book.stock))


def read_catalog[T](engine: Engine, query: Callable[[Session], T]) -> T:
    with Session(engine) as session:
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        return query(session)


def book_response(book: Book) -> BookRead:
    return BookRead(
        id=book.id, title=book.title, isbn=book.isbn, publication_year=book.publication_year,
        description=book.description, publisher=book.publisher, language=book.language,
        cover_url=book.cover_url, archived_at=book.archived_at, created_at=book.created_at,
        updated_at=book.updated_at, authors=[author.full_name for author in book.authors],
        genres=[genre.name for genre in book.genres], stock=Stock.model_validate(book.stock),
    )


def not_found() -> CatalogError:
    return CatalogError(404, "BOOK_NOT_FOUND", "Книга не найдена")


def public_book(session: Session, book_id: int) -> BookRead:
    query = select(Book).where(Book.id == book_id, Book.archived_at.is_(None)).options(*_book_details)
    book = session.scalar(query)
    if book is None:
        raise not_found()
    return book_response(book)


def _contains(column, value: str):
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return func.lower(column).like(func.lower(f"%{escaped}%"), escape="\\")


def _book_filters(query: BookSearch | StaffSearch):
    if not isinstance(query, StaffSearch) or not query.archived:
        yield Book.archived_at.is_(None)
    if query.q:
        simple = literal_column("'simple'::regconfig")
        title_matches = (
            func.to_tsvector(simple, Book.title).bool_op("@@")(func.plainto_tsquery(simple, query.q))
            | _contains(Book.title, query.q)
        )
        author_matches = select(BookAuthor.book_id).join(Author).where(_contains(Author.full_name, query.q))
        yield Book.id.in_(union(select(Book.id).where(title_matches), author_matches))
    if not isinstance(query, BookSearch):
        return
    if query.author:
        yield Book.id.in_(select(BookAuthor.book_id).join(Author).where(_contains(Author.full_name, query.author)))
    if query.isbn:
        yield Book.isbn == query.isbn
    if query.genre:
        yield Book.id.in_(
            select(BookGenre.book_id).join(Genre).where(func.lower(Genre.name) == func.lower(query.genre)),
        )
    if query.year is not None:
        yield Book.publication_year == query.year
    if query.language:
        yield func.lower(Book.language) == func.lower(query.language)
    if query.available is not None:
        stock = Availability.available > 0 if query.available else Availability.available == 0
        yield Book.stock.has(stock)


def books_page(session: Session, query: BookSearch | StaffSearch) -> Page[BookRead]:
    filters = tuple(_book_filters(query))
    total = session.scalar(select(func.count()).select_from(Book).where(*filters))
    offset = (query.page - 1) * query.page_size
    items = []
    if offset < total:
        order = [Book.title, Book.id]
        if isinstance(query, BookSearch):
            if query.sort == "year_desc":
                order.insert(0, Book.publication_year.desc().nulls_last())
            elif query.sort == "year_asc":
                order.insert(0, Book.publication_year.asc().nulls_last())
        statement = (
            select(Book).where(*filters).order_by(*order)
            .offset(offset).limit(query.page_size).options(*_book_details)
        )
        items = [book_response(book) for book in session.scalars(statement)]
    return Page[BookRead](items=items, total=total, page=query.page, page_size=query.page_size)


def genres_page(session: Session, query: Pagination) -> Page[GenreRead]:
    total = session.scalar(select(func.count()).select_from(Genre))
    offset = (query.page - 1) * query.page_size
    items = []
    if offset < total:
        statement = select(Genre).order_by(Genre.name, Genre.id).offset(offset).limit(query.page_size)
        items = [GenreRead.model_validate(genre) for genre in session.scalars(statement)]
    return Page[GenreRead](items=items, total=total, page=query.page, page_size=query.page_size)


def _resolve_names(session: Session, model, column, names: list[str]) -> list:
    if not names:
        return []

    lowered = session.scalars(select(func.lower(func.unnest(cast(names, ARRAY(Text)))))).all()
    requested = {}
    for key, value in zip(lowered, names, strict=True):
        requested.setdefault(key, value)

    existing = {}
    statement = select(model, func.lower(column)).where(func.lower(column).in_(requested)).order_by(model.id)
    for row, key in session.execute(statement):
        existing.setdefault(key, row)

    records = []
    for key, value in requested.items():
        record = existing.get(key)
        if record is None:
            record = model(**{column.key: value})
            session.add(record)
        records.append(record)
    return records


def _write_metadata(session: Session, book: Book, fields: dict) -> None:
    # Author names do not have a unique constraint. Serialize dictionary changes within catalog_db.
    if "authors" in fields or "genres" in fields:
        session.execute(select(func.pg_advisory_xact_lock(772430, 1)))
    for name, value in fields.items():
        if name == "authors":
            book.authors = _resolve_names(session, Author, Author.full_name, value)
        elif name == "genres":
            book.genres = _resolve_names(session, Genre, Genre.name, value)
        else:
            setattr(book, name, value)


def create_book(engine: Engine, fields: dict) -> BookRead:
    with Session(engine) as session, session.begin():
        now = datetime.now(UTC)
        book = Book(updated_at=now, stock=Availability(total=0, available=0, version=0, as_of=now))
        _write_metadata(session, book, fields)
        session.add(book)
        session.flush()
        return book_response(book)


def change_book(engine: Engine, book_id: int, fields: dict, *, archive: bool = False) -> BookRead:
    with Session(engine) as session, session.begin():
        statement = select(Book).where(Book.id == book_id).options(*_book_details).with_for_update(of=Book)
        book = session.scalar(statement)
        if book is None:
            raise not_found()
        if archive and book.archived_at is None:
            book.archived_at = datetime.now(UTC)
            book.updated_at = book.archived_at
        elif fields:
            _write_metadata(session, book, fields)
            book.updated_at = datetime.now(UTC)
        session.flush()
        return book_response(book)
