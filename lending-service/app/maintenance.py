import signal
from dataclasses import asdict, dataclass
from datetime import datetime
from time import sleep

from prometheus_client import CollectorRegistry, Counter, ProcessCollector, start_http_server
from sqlalchemy import and_, literal, select, text, union
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import lending_database_url
from app.db import create_lending_engine
from app.inventory import assign_waiting, clock, expire_ready, ready_past_deadline, update_stock
from app.logs import logger, service_logging
from app.models import Copy, Loan, ReaderViolation, Reservation, TitleStock


TITLES_PER_BATCH = 8
RECORDS_PER_TITLE = 50
POLL_SECONDS = 2


@dataclass(frozen=True)
class MaintenanceBatch:
    expired_reservations: int = 0
    assigned_reservations: int = 0
    overdue_violations: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.expired_reservations or self.overdue_violations)


def _overdue_without_violation(now: datetime):
    recorded = select(ReaderViolation.id).where(
        ReaderViolation.loan_id == Loan.id, ReaderViolation.kind == "overdue",
    ).exists()
    return and_(Loan.returned_at.is_(None), Loan.due_at < now, ~recorded)


def _lock_pending_titles(session: Session, cutoff: datetime) -> list[TitleStock]:
    pending = union(
        select(Reservation.book_id).where(ready_past_deadline(cutoff)),
        select(Copy.book_id).join(Loan, Loan.copy_id == Copy.id).where(_overdue_without_violation(cutoff)),
    )
    return list(session.scalars(
        select(TitleStock)
        .where(TitleStock.book_id.in_(pending))
        .order_by(TitleStock.book_id)
        .limit(TITLES_PER_BATCH)
        .with_for_update(skip_locked=True)
    ))


def _record_overdue(session: Session, book_id: int, now: datetime) -> int:
    overdue = (
        select(Loan.reader_id, Loan.id, literal("overdue"), literal(now))
        .join(Copy, Copy.id == Loan.copy_id)
        .where(Copy.book_id == book_id, _overdue_without_violation(now))
        .order_by(Loan.due_at, Loan.id)
        .limit(RECORDS_PER_TITLE)
    )
    recorded = session.scalars(
        insert(ReaderViolation)
        .from_select(["reader_id", "loan_id", "kind", "created_at"], overdue)
        .on_conflict_do_nothing(index_elements=[ReaderViolation.loan_id, ReaderViolation.kind])
        .returning(ReaderViolation.id)
    ).all()
    return len(recorded)


def process_batch(engine: Engine) -> MaintenanceBatch:
    expired_count = assigned_count = overdue_count = 0
    with Session(engine) as session, session.begin():
        session.execute(text("SET LOCAL statement_timeout = '5s'"))
        for stock in _lock_pending_titles(session, clock(session)):
            now = clock(session)
            expired = expire_ready(session, stock.book_id, now, limit=RECORDS_PER_TITLE)
            if expired:
                assigned = assign_waiting(session, stock.book_id, now)
                update_stock(session, stock, now, expired + assigned)
                expired_count += len(expired)
                assigned_count += len(assigned)
            overdue_count += _record_overdue(session, stock.book_id, now)
    return MaintenanceBatch(expired_count, assigned_count, overdue_count)


class MaintenanceMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        self.changes = Counter(
            "lending_maintenance_changes_total", "Committed maintenance changes",
            ["operation"], registry=self.registry,
        )
        self.db_errors = Counter(
            "lending_maintenance_db_errors_total", "Failed maintenance batches", registry=self.registry,
        )
        for operation in asdict(MaintenanceBatch()):
            self.changes.labels(operation=operation)

    def observe(self, batch: MaintenanceBatch) -> None:
        for operation, count in asdict(batch).items():
            self.changes.labels(operation=operation).inc(count)


def main() -> int:
    with service_logging("lending-maintenance"):
        try:
            engine = create_lending_engine(lending_database_url())
        except RuntimeError as exc:
            logger.error("maintenance_configuration_error", extra={"event_fields": {"reason": str(exc)}})
            return 1
        metrics = MaintenanceMetrics()
        stop_requested = False

        def request_stop(_signum, _frame) -> None:
            nonlocal stop_requested
            stop_requested = True

        previous_handlers = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
        try:
            server, _ = start_http_server(8000, addr="0.0.0.0", registry=metrics.registry)
            try:
                while not stop_requested:
                    try:
                        batch = process_batch(engine)
                    except SQLAlchemyError as exc:
                        metrics.db_errors.inc()
                        logger.warning(
                            "maintenance_db_error", extra={"event_fields": {"error_type": type(exc).__name__}},
                        )
                        sleep(POLL_SECONDS)
                        continue
                    if batch.changed:
                        metrics.observe(batch)
                        logger.info("maintenance_batch_committed", extra={"event_fields": asdict(batch)})
                    else:
                        sleep(POLL_SECONDS)
            finally:
                server.shutdown()
                server.server_close()
        finally:
            engine.dispose()
            for sig, previous in previous_handlers.items():
                signal.signal(sig, previous)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
