import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import make_engine
from app.models import Book


def test_migration_matches_the_catalog_database_contract():
    engine = make_engine(Settings.from_env().database_url)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == "catalog_db"
            assert connection.scalar(text("SELECT NOT rolsuper FROM pg_roles WHERE rolname = current_user"))
            assert connection.scalar(text("SHOW TimeZone")) == "UTC"
            inspector = inspect(connection)
            assert set(inspector.get_table_names()) == {
                "books", "authors", "book_authors", "genres", "book_genres", "availability",
                "processed_events", "alembic_version",
            }
            assert inspector.get_pk_constraint("book_authors")["constrained_columns"] == ["book_id", "author_id"]
            assert {index["name"] for index in inspector.get_indexes("books")} >= {
                "ix_books_isbn", "ix_books_title_search", "ix_books_title_trgm",
            }
        with Session(engine) as session:
            session.execute(select(Book).limit(1)).all()
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(text("INSERT INTO genres (name) VALUES ('Fantasy'), ('fantasy')"))
    finally:
        engine.dispose()
