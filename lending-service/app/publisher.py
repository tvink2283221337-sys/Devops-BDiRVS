import asyncio
import json
import logging
import signal
import ssl
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import aio_pika
from aio_pika.abc import AbstractConnection, AbstractExchange
from aio_pika.exceptions import CONNECTION_EXCEPTIONS, DeliveryError, PublishError
from pamqp.commands import Basic
from prometheus_client import CollectorRegistry, Counter, Gauge, ProcessCollector, start_http_server
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.config import lending_database_url, rabbitmq_url
from app.logs import logger, service_logging
from app.models import OutboxEvent


EXCHANGE_NAME = "library.events"
BATCH_SIZE = 5
NETWORK_TIMEOUT = 5


class PublishFailure(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RabbitPublisher:
    def __init__(self, url: str) -> None:
        self._url = url
        self._tls = ssl.create_default_context() if url.partition(":")[0].lower() == "amqps" else None
        self._connection: AbstractConnection | None = None
        self._exchange: AbstractExchange | None = None

    async def _get_exchange(self) -> AbstractExchange:
        if self._exchange is not None and not self._exchange.channel.is_closed:
            return self._exchange
        await self.close()
        self._connection = await aio_pika.connect(self._url, ssl_context=self._tls, timeout=NETWORK_TIMEOUT)
        channel = await self._connection.channel(publisher_confirms=True, on_return_raises=True)
        self._exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
        return self._exchange

    async def publish(self, event: OutboxEvent) -> None:
        message = aio_pika.Message(
            body=json.dumps(event.payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=str(event.event_id),
            type=event.event_type,
        )
        try:
            async with asyncio.timeout(NETWORK_TIMEOUT):
                exchange = await self._get_exchange()
                confirmation = await exchange.publish(message, routing_key=event.event_type, mandatory=True)
        except PublishError:
            raise PublishFailure("unroutable") from None
        except DeliveryError:
            raise PublishFailure("nack") from None
        except CONNECTION_EXCEPTIONS:
            await self.close()
            raise PublishFailure("broker_error") from None
        if not isinstance(confirmation, Basic.Ack):
            raise PublishFailure("nack")

    async def close(self) -> None:
        connection = self._connection
        self._connection = None
        self._exchange = None
        if connection is not None and not connection.is_closed:
            try:
                async with asyncio.timeout(1):
                    await connection.close()
            except CONNECTION_EXCEPTIONS:
                logger.warning("outbox_broker_close_failed")


class PublisherMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        self.attempts = Counter(
            "lending_outbox_publish_attempts_total", "Outbox attempts recorded in PostgreSQL",
            ["result"], registry=self.registry,
        )
        self.db_errors = Counter(
            "lending_outbox_db_errors_total", "Outbox PostgreSQL errors",
            ["operation"], registry=self.registry,
        )
        self.pending = Gauge(
            "lending_outbox_pending", "Unpublished Outbox events", registry=self.registry,
        )
        self.oldest_age = Gauge(
            "lending_outbox_oldest_pending_seconds", "Age of the oldest unpublished event",
            registry=self.registry,
        )
        self.snapshot_ok = Gauge(
            "lending_outbox_db_snapshot_ok", "Whether the last Outbox metrics query succeeded",
            registry=self.registry,
        )


@dataclass(frozen=True)
class Attempt:
    event_id: UUID
    event_type: str
    number: int
    result: str


def retry_delay(attempts: int) -> int:
    return min(60, 2 ** min(attempts - 1, 6))


async def publish_batch(
    engine: AsyncEngine, broker: RabbitPublisher, metrics: PublisherMetrics, stop: asyncio.Event,
) -> list[Attempt]:
    attempts = []
    async with async_sessionmaker(engine).begin() as session:
        events = (await session.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.published_at.is_(None), OutboxEvent.next_attempt_at <= func.now())
            .order_by(OutboxEvent.next_attempt_at, OutboxEvent.created_at, OutboxEvent.event_id)
            .limit(BATCH_SIZE)
            .with_for_update(skip_locked=True)
        )).all()
        for event in events:
            if stop.is_set():
                break
            try:
                async with session.begin_nested():
                    await broker.publish(event)
                    event.attempts += 1
                    event.published_at = await session.scalar(select(func.clock_timestamp()))
                result = "confirmed"
            except PublishFailure as exc:
                # Roll back the delivery attempt, then persist its retry schedule under the row lock.
                event.attempts += 1
                event.next_attempt_at = func.clock_timestamp() + timedelta(seconds=retry_delay(event.attempts))
                result = exc.reason
            attempts.append(Attempt(event.event_id, event.event_type, event.attempts, result))
            if result != "confirmed":
                break
    for attempt in attempts:
        metrics.attempts.labels(result=attempt.result).inc()
        fields = {
            "event_id": str(attempt.event_id), "event_type": attempt.event_type,
            "attempt": attempt.number, "result": attempt.result,
        }
        if attempt.result == "confirmed":
            logger.info("outbox_event_published", extra={"event_fields": fields})
        else:
            fields["retry_in_seconds"] = retry_delay(attempt.number)
            logger.warning("outbox_event_retry", extra={"event_fields": fields})
    return attempts


async def _pause(stop: asyncio.Event, seconds: float) -> None:
    try:
        async with asyncio.timeout(seconds):
            await stop.wait()
    except TimeoutError:
        pass


async def publish_pending(
    engine: AsyncEngine, broker: RabbitPublisher, metrics: PublisherMetrics, stop: asyncio.Event,
) -> None:
    failures = 0
    while not stop.is_set():
        try:
            async with asyncio.timeout((BATCH_SIZE + 1) * NETWORK_TIMEOUT):
                attempts = await publish_batch(engine, broker, metrics, stop)
            failed = bool(attempts and attempts[-1].result != "confirmed")
        except (SQLAlchemyError, TimeoutError) as exc:
            metrics.db_errors.labels(operation="publish").inc()
            logger.warning("outbox_db_error", extra={"event_fields": {"error_type": type(exc).__name__}})
            failed = True
        if failed:
            failures += 1
            await _pause(stop, retry_delay(failures))
        else:
            failures = 0
            if not attempts:
                await _pause(stop, 0.5)


async def observe_backlog(engine: AsyncEngine, metrics: PublisherMetrics, stop: asyncio.Event) -> None:
    query = select(
        func.count(), func.extract("epoch", func.clock_timestamp() - func.min(OutboxEvent.created_at)),
    ).where(OutboxEvent.published_at.is_(None))
    while not stop.is_set():
        try:
            async with asyncio.timeout(NETWORK_TIMEOUT), engine.connect() as connection:
                pending, age = (await connection.execute(query)).one()
            metrics.pending.set(pending)
            metrics.oldest_age.set(max(0, age or 0))
            metrics.snapshot_ok.set(1)
        except (SQLAlchemyError, TimeoutError) as exc:
            metrics.snapshot_ok.set(0)
            metrics.db_errors.labels(operation="backlog").inc()
            logger.warning("outbox_metrics_error", extra={"event_fields": {"error_type": type(exc).__name__}})
        await _pause(stop, 5)


async def run(db_url: URL, broker_url: str) -> None:
    engine = create_async_engine(
        db_url, pool_size=2, max_overflow=0, pool_pre_ping=True, pool_timeout=2, hide_parameters=True,
        connect_args={"connect_timeout": 2, "options": "-c timezone=UTC -c statement_timeout=5000"},
    )
    broker = RabbitPublisher(broker_url)
    metrics = PublisherMetrics()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_handler = signal.signal(signal.SIGTERM, lambda *_: loop.call_soon_threadsafe(stop.set))
    try:
        server, _ = start_http_server(8000, addr="0.0.0.0", registry=metrics.registry)
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(publish_pending(engine, broker, metrics, stop))
                tasks.create_task(observe_backlog(engine, metrics, stop))
        finally:
            await asyncio.to_thread(server.shutdown)
            server.server_close()
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        await broker.close()
        await engine.dispose()


def main() -> int:
    with service_logging("outbox-publisher"):
        try:
            db_url = lending_database_url()
            broker_url = rabbitmq_url()
        except RuntimeError as exc:
            logger.error("outbox_configuration_error", extra={"event_fields": {"reason": str(exc)}})
            return 1
        for name in ("aio_pika", "aiormq"):
            library_logger = logging.getLogger(name)
            library_logger.addHandler(logging.NullHandler())
            library_logger.propagate = False
        try:
            asyncio.run(run(db_url, broker_url))
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
