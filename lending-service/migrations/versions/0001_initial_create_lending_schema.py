"""Create Lending schema"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001_initial'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'idempotency_keys',
        sa.Column('actor_id', sa.BigInteger(), nullable=False),
        sa.Column('operation', sa.String(length=255), nullable=False),
        sa.Column('key', sa.Uuid(), nullable=False),
        sa.Column('request_hash', sa.Text(), nullable=False),
        sa.Column('response_status', sa.Integer(), nullable=False),
        sa.Column('response_body', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('actor_id', 'operation', 'key'),
    )
    op.create_table(
        'title_stock',
        sa.Column('book_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('total', sa.Integer(), nullable=False),
        sa.Column('available', sa.Integer(), nullable=False),
        sa.Column('version', sa.BigInteger(), server_default=sa.text('0'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('available >= 0 AND total >= available', name='ck_title_stock_counts'),
        sa.CheckConstraint('version >= 0', name='ck_title_stock_version'),
        sa.PrimaryKeyConstraint('book_id'),
    )
    op.create_table(
        'copies',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('book_id', sa.BigInteger(), nullable=False),
        sa.Column('inventory_code', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('condition', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("condition IN ('new', 'good', 'fair', 'damaged')", name='ck_copies_condition'),
        sa.CheckConstraint(
            "status IN ('available', 'reserved', 'loaned', 'damaged', 'written_off')", name='ck_copies_status',
        ),
        sa.ForeignKeyConstraint(['book_id'], ['title_stock.book_id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('book_id', 'id', name='uq_copies_book_id_id'),
        sa.UniqueConstraint('inventory_code', name='uq_copies_inventory_code'),
    )
    op.create_index('ix_copies_book_status', 'copies', ['book_id', 'status'], unique=False)
    op.create_table(
        'outbox_events',
        sa.Column('event_id', sa.Uuid(), nullable=False),
        sa.Column('event_type', sa.String(length=64), nullable=False),
        sa.Column('book_id', sa.BigInteger(), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.Column('payload', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.CheckConstraint('attempts >= 0', name='ck_outbox_events_attempts'),
        sa.CheckConstraint('version >= 0', name='ck_outbox_events_version'),
        sa.ForeignKeyConstraint(['book_id'], ['title_stock.book_id']),
        sa.PrimaryKeyConstraint('event_id'),
    )
    op.create_index(
        'ix_outbox_pending', 'outbox_events', ['next_attempt_at', 'created_at'], unique=False,
        postgresql_where=sa.text('published_at IS NULL'),
    )
    op.create_table(
        'reservations',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('reader_id', sa.BigInteger(), nullable=False),
        sa.Column('book_id', sa.BigInteger(), nullable=False),
        sa.Column('copy_id', sa.BigInteger(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('ready_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status <> 'ready' OR (copy_id IS NOT NULL AND ready_at IS NOT NULL AND expires_at IS NOT NULL)",
            name='ck_reservations_ready_fields',
        ),
        sa.CheckConstraint("status <> 'waiting' OR copy_id IS NULL", name='ck_reservations_waiting_copy'),
        sa.CheckConstraint(
            "status IN ('waiting', 'ready', 'fulfilled', 'cancelled', 'expired')", name='ck_reservations_status',
        ),
        sa.CheckConstraint('closed_at >= created_at', name='ck_reservations_closed_at'),
        sa.CheckConstraint('expires_at > ready_at', name='ck_reservations_expires_at'),
        sa.CheckConstraint('ready_at >= created_at', name='ck_reservations_ready_at'),
        sa.ForeignKeyConstraint(['book_id', 'copy_id'], ['copies.book_id', 'copies.id'], name='fk_reservations_book_copy'),
        sa.ForeignKeyConstraint(['book_id'], ['title_stock.book_id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_ready_expiry', 'reservations', ['expires_at'], unique=False,
        postgresql_where=sa.text("status = 'ready'"),
    )
    op.create_index(
        'ix_reservation_queue', 'reservations', ['book_id', 'created_at', 'id'], unique=False,
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.create_index(
        'uq_active_reader_title', 'reservations', ['reader_id', 'book_id'], unique=True,
        postgresql_where=sa.text("status IN ('waiting','ready')"),
    )
    op.create_index(
        'uq_ready_reservation_copy', 'reservations', ['copy_id'], unique=True,
        postgresql_where=sa.text("status = 'ready'"),
    )
    op.create_table(
        'loans',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('reader_id', sa.BigInteger(), nullable=False),
        sa.Column('copy_id', sa.BigInteger(), nullable=False),
        sa.Column('reservation_id', sa.BigInteger(), nullable=True),
        sa.Column('issued_by', sa.BigInteger(), nullable=False),
        sa.Column('returned_by', sa.BigInteger(), nullable=True),
        sa.Column('issued_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('due_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('returned_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('extension_count', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
        sa.Column('condition_at_issue', sa.String(length=16), nullable=False),
        sa.Column('condition_at_return', sa.String(length=16), nullable=True),
        sa.Column('return_note', sa.Text(), nullable=True),
        sa.CheckConstraint(
            "condition_at_issue IN ('new', 'good', 'fair', 'damaged')", name='ck_loans_condition_at_issue',
        ),
        sa.CheckConstraint(
            "condition_at_return IN ('new', 'good', 'fair', 'damaged')", name='ck_loans_condition_at_return',
        ),
        sa.CheckConstraint('due_at > issued_at', name='ck_loans_due_at'),
        sa.CheckConstraint('extension_count BETWEEN 0 AND 1', name='ck_loans_extension_count'),
        sa.CheckConstraint('returned_at >= issued_at', name='ck_loans_returned_at'),
        sa.ForeignKeyConstraint(['copy_id'], ['copies.id']),
        sa.ForeignKeyConstraint(['reservation_id'], ['reservations.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('reservation_id', name='uq_loans_reservation_id'),
    )
    op.create_index(
        'ix_active_due', 'loans', ['due_at'], unique=False,
        postgresql_where=sa.text('returned_at IS NULL'),
    )
    op.create_index(
        'ix_active_reader_loans', 'loans', ['reader_id'], unique=False,
        postgresql_where=sa.text('returned_at IS NULL'),
    )
    op.create_index(
        'uq_active_loan_copy', 'loans', ['copy_id'], unique=True,
        postgresql_where=sa.text('returned_at IS NULL'),
    )
    op.create_table(
        'reader_violations',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('reader_id', sa.BigInteger(), nullable=False),
        sa.Column('loan_id', sa.BigInteger(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('recorded_by', sa.BigInteger(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.CheckConstraint("kind IN ('overdue', 'damage')", name='ck_reader_violations_kind'),
        sa.ForeignKeyConstraint(['loan_id'], ['loans.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('loan_id', 'kind', name='uq_reader_violations_loan_kind'),
    )


def downgrade() -> None:
    op.drop_table('reader_violations')
    op.drop_table('loans')
    op.drop_table('reservations')
    op.drop_table('outbox_events')
    op.drop_table('copies')
    op.drop_table('title_stock')
    op.drop_table('idempotency_keys')
