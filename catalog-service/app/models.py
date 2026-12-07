from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer,
    SmallInteger, String, Text, column, func, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class BookAuthor(Base):
    __tablename__ = "book_authors"

    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("books.id"), primary_key=True)
    author_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("authors.id"), primary_key=True, index=True)


class BookGenre(Base):
    __tablename__ = "book_genres"

    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("books.id"), primary_key=True)
    genre_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("genres.id"), primary_key=True, index=True)


class Book(Base):
    __tablename__ = "books"
    __table_args__ = (
        CheckConstraint(
            "publication_year > 0 AND publication_year <= EXTRACT(YEAR FROM CURRENT_DATE)",
            name="ck_books_publication_year",
        ),
        Index("ix_books_title_search", text("to_tsvector('simple', title)"), postgresql_using="gin"),
        Index(
            "ix_books_title_trgm", func.lower(column("title")).label("title_lower"),
            postgresql_using="gin", postgresql_ops={"title_lower": "gin_trgm_ops"},
        ),
        Index("ix_books_public_order", "title", "id", postgresql_where=text("archived_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    title: Mapped[str] = mapped_column(String(500))
    isbn: Mapped[str | None] = mapped_column(String(13), index=True)
    publication_year: Mapped[int] = mapped_column(SmallInteger, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    publisher: Mapped[str | None] = mapped_column(String(255))
    language: Mapped[str] = mapped_column(String(64), index=True)
    cover_url: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    authors: Mapped[list["Author"]] = relationship(
        secondary="book_authors", order_by="Author.id", lazy="raise",
    )
    genres: Mapped[list["Genre"]] = relationship(
        secondary="book_genres", order_by="Genre.id", lazy="raise",
    )
    stock: Mapped["Availability"] = relationship(lazy="raise")


class Author(Base):
    __tablename__ = "authors"
    __table_args__ = (
        Index("ix_authors_full_name_lower", text("lower(full_name)")),
        Index(
            "ix_authors_full_name_trgm", func.lower(column("full_name")).label("name_lower"),
            postgresql_using="gin", postgresql_ops={"name_lower": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(255))


class Genre(Base):
    __tablename__ = "genres"
    __table_args__ = (Index("uq_genres_name_lower", text("lower(name)"), unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))


class Availability(Base):
    __tablename__ = "availability"
    __table_args__ = (
        CheckConstraint("total >= available AND available >= 0", name="ck_availability_counts"),
        CheckConstraint("version >= 0", name="ck_availability_version"),
        Index("ix_availability_available", "available"),
    )

    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("books.id"), primary_key=True)
    total: Mapped[int] = mapped_column(Integer)
    available: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(BigInteger)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
