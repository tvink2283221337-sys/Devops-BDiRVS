"""Create the catalog schema."""

from alembic import op
import sqlalchemy as sa

revision = "0001_catalog"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "books",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("isbn", sa.String(13)),
        sa.Column("publication_year", sa.SmallInteger, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("publisher", sa.String(255)),
        sa.Column("language", sa.String(64), nullable=False),
        sa.Column("cover_url", sa.Text),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "publication_year > 0 AND publication_year <= EXTRACT(YEAR FROM CURRENT_DATE)",
            name="ck_books_publication_year",
        ),
    )
    op.create_table(
        "authors",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("full_name", sa.String(255), nullable=False),
    )
    op.create_table(
        "genres",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
    )
    op.create_table(
        "book_authors",
        sa.Column("book_id", sa.BigInteger, sa.ForeignKey("books.id"), primary_key=True),
        sa.Column("author_id", sa.BigInteger, sa.ForeignKey("authors.id"), primary_key=True),
    )
    op.create_table(
        "book_genres",
        sa.Column("book_id", sa.BigInteger, sa.ForeignKey("books.id"), primary_key=True),
        sa.Column("genre_id", sa.BigInteger, sa.ForeignKey("genres.id"), primary_key=True),
    )
    op.create_table(
        "availability",
        sa.Column("book_id", sa.BigInteger, sa.ForeignKey("books.id"), primary_key=True),
        sa.Column("total", sa.Integer, nullable=False),
        sa.Column("available", sa.Integer, nullable=False),
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("total >= available AND available >= 0", name="ck_availability_counts"),
        sa.CheckConstraint("version >= 0", name="ck_availability_version"),
    )
    op.create_table(
        "processed_events",
        sa.Column("event_id", sa.Uuid, primary_key=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
    )

    for column in ("isbn", "publication_year", "language", "archived_at"):
        op.create_index(f"ix_books_{column}", "books", [column])
    op.create_index(
        "ix_books_title_search", "books",
        [sa.text("to_tsvector('simple', title)")], postgresql_using="gin",
    )
    op.create_index(
        "ix_books_title_trgm", "books", [sa.func.lower(sa.column("title")).label("title_lower")],
        postgresql_using="gin", postgresql_ops={"title_lower": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_books_public_order", "books", ["title", "id"], postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index("ix_authors_full_name_lower", "authors", [sa.text("lower(full_name)")])
    op.create_index(
        "ix_authors_full_name_trgm", "authors",
        [sa.func.lower(sa.column("full_name")).label("name_lower")],
        postgresql_using="gin", postgresql_ops={"name_lower": "gin_trgm_ops"},
    )
    op.create_index("uq_genres_name_lower", "genres", [sa.text("lower(name)")], unique=True)
    op.create_index("ix_book_authors_author_id", "book_authors", ["author_id"])
    op.create_index("ix_book_genres_genre_id", "book_genres", ["genre_id"])
    op.create_index("ix_availability_available", "availability", ["available"])


def downgrade() -> None:
    for table in ("processed_events", "availability", "book_genres", "book_authors", "genres", "authors", "books"):
        op.drop_table(table)
