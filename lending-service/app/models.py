from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class TitleStock(Base):
    __tablename__ = "title_stock"
    __table_args__ = (
        CheckConstraint("available >= 0 AND total >= available", name="ck_title_stock_counts"),
        CheckConstraint("version >= 0", name="ck_title_stock_version"),
    )

    book_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    total: Mapped[int] = mapped_column(Integer)
    available: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Copy(Base):
    __tablename__ = "copies"
    __table_args__ = (
        UniqueConstraint("inventory_code", name="uq_copies_inventory_code"),
        UniqueConstraint("book_id", "id", name="uq_copies_book_id_id"),
        CheckConstraint(
            "status IN ('available', 'reserved', 'loaned', 'damaged', 'written_off')",
            name="ck_copies_status",
        ),
        CheckConstraint("condition IN ('new', 'good', 'fair', 'damaged')", name="ck_copies_condition"),
        Index("ix_copies_book_status", "book_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("title_stock.book_id"))
    inventory_code: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    condition: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Reservation(Base):
    __tablename__ = "reservations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["book_id", "copy_id"], ["copies.book_id", "copies.id"], name="fk_reservations_book_copy"
        ),
        CheckConstraint(
            "status IN ('waiting', 'ready', 'fulfilled', 'cancelled', 'expired')",
            name="ck_reservations_status",
        ),
        CheckConstraint("status <> 'waiting' OR copy_id IS NULL", name="ck_reservations_waiting_copy"),
        CheckConstraint(
            "status <> 'ready' OR (copy_id IS NOT NULL AND ready_at IS NOT NULL AND expires_at IS NOT NULL)",
            name="ck_reservations_ready_fields",
        ),
        CheckConstraint("ready_at >= created_at", name="ck_reservations_ready_at"),
        CheckConstraint("expires_at > ready_at", name="ck_reservations_expires_at"),
        CheckConstraint("closed_at >= created_at", name="ck_reservations_closed_at"),
        Index("uq_ready_reservation_copy", "copy_id", unique=True, postgresql_where=text("status = 'ready'")),
        Index(
            "uq_active_reader_title", "reader_id", "book_id",
            unique=True, postgresql_where=text("status IN ('waiting','ready')"),
        ),
        Index("ix_reservation_queue", "book_id", "created_at", "id", postgresql_where=text("status = 'waiting'")),
        Index("ix_ready_expiry", "expires_at", postgresql_where=text("status = 'ready'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reader_id: Mapped[int] = mapped_column(BigInteger)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("title_stock.book_id"))
    copy_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Loan(Base):
    __tablename__ = "loans"
    __table_args__ = (
        UniqueConstraint("reservation_id", name="uq_loans_reservation_id"),
        CheckConstraint("extension_count BETWEEN 0 AND 1", name="ck_loans_extension_count"),
        CheckConstraint("due_at > issued_at", name="ck_loans_due_at"),
        CheckConstraint("returned_at >= issued_at", name="ck_loans_returned_at"),
        CheckConstraint(
            "condition_at_issue IN ('new', 'good', 'fair', 'damaged')", name="ck_loans_condition_at_issue"
        ),
        CheckConstraint(
            "condition_at_return IN ('new', 'good', 'fair', 'damaged')", name="ck_loans_condition_at_return"
        ),
        Index("uq_active_loan_copy", "copy_id", unique=True, postgresql_where=text("returned_at IS NULL")),
        Index("ix_active_reader_loans", "reader_id", postgresql_where=text("returned_at IS NULL")),
        Index("ix_active_due", "due_at", postgresql_where=text("returned_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reader_id: Mapped[int] = mapped_column(BigInteger)
    copy_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("copies.id"))
    reservation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("reservations.id"))
    issued_by: Mapped[int] = mapped_column(BigInteger)
    returned_by: Mapped[int | None] = mapped_column(BigInteger)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    extension_count: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    condition_at_issue: Mapped[str] = mapped_column(String(16))
    condition_at_return: Mapped[str | None] = mapped_column(String(16))
    return_note: Mapped[str | None] = mapped_column(Text)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("version >= 0", name="ck_outbox_events_version"),
        CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts"),
        Index("ix_outbox_pending", "next_attempt_at", "created_at", postgresql_where=text("published_at IS NULL")),
    )

    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64))
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("title_stock.book_id"))
    version: Mapped[int] = mapped_column(BigInteger)
    payload: Mapped[dict] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    actor_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    operation: Mapped[str] = mapped_column(String(255), primary_key=True)
    key: Mapped[UUID] = mapped_column(primary_key=True)
    request_hash: Mapped[str] = mapped_column(Text)
    response_status: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReaderViolation(Base):
    __tablename__ = "reader_violations"
    __table_args__ = (
        UniqueConstraint("loan_id", "kind", name="uq_reader_violations_loan_kind"),
        CheckConstraint("kind IN ('overdue', 'damage')", name="ck_reader_violations_kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reader_id: Mapped[int] = mapped_column(BigInteger)
    loan_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("loans.id"))
    kind: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    recorded_by: Mapped[int | None] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(Text)
