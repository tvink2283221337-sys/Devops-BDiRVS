import asyncio
import logging
import signal
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue
from aio_pika.exceptions import AMQPException, AMQPConnectionError
from prometheus_client import CollectorRegistry, Counter, Gauge, ProcessCollector, start_http_server
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.cache import CatalogCache
from app.config import Settings
from app.database import DATABASE_ERRORS, make_engine
from app.models import Availability, ProcessedEvent
from app.observability import configure_logging

EXCHANGE = "library.events"
QUEUE = "catalog.availability"
DLQ = "catalog.availability.dlq"

_logger = logging.getLogger("app.consumer")
Count = Annotated[int, Field(ge=0, le=2147483647)]


class IncomingStock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: Count
    available: Count

    @model_validator(mode="after")
    def check_counts(self):
        if self.available > self.total:
            raise ValueError("available exceeds total")
        return self


class AvailabilityEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    event_id: UUID
    event_type: Literal[
        "copy.created", "copy.status_changed", "reservation.created", "reservation.ready",
        "reservation.cancelled", "reservation.expired", "loan.created", "loan.returned",
    ]
    occurred_at: AwareDatetime
    book_id: Annotated[int, Field(ge=1, le=9223372036854775807)]
    version: Annotated[int, Field(ge=0, le=9223372036854775807)]
    stock: IncomingStock

    @field_validator("schema_version", mode="before")
    @classmethod
    def schema_version_is_integer(cls, value):
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value


class PoisonEvent(Exception):
    pass


def apply_event(engine: Engine, event: AvailabilityEvent) -> str:
    with Session(engine) as session, session.begin():
        claim = (
            insert(ProcessedEvent)
            .values(event_id=event.event_id, processed_at=datetime.now(UTC))
            .on_conflict_do_nothing(index_elements=[ProcessedEvent.event_id])
            .returning(ProcessedEvent.event_id)
        )
        if session.scalar(claim) is None:
            return "duplicate"

        newer = (
            update(Availability)
            .where(Availability.book_id == event.book_id, Availability.version < event.version)
            .values(
                total=event.stock.total, available=event.stock.available,
                version=event.version, as_of=event.occurred_at.astimezone(UTC),
            )
            .returning(Availability.book_id)
        )
        if session.scalar(newer) is not None:
            return "updated"
        if session.scalar(select(Availability.book_id).where(Availability.book_id == event.book_id)) is None:
            raise PoisonEvent("unknown_book")
        return "stale"


async def declare_queue(channel: AbstractChannel) -> AbstractQueue:
    exchange = await channel.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
    await channel.declare_queue(DLQ, durable=True)
    queue = await channel.declare_queue(QUEUE, durable=True)
    await queue.bind(exchange, routing_key="#")
    return queue


async def _dead_letter(channel: AbstractChannel, message: AbstractIncomingMessage, reason: str) -> None:
    await channel.default_exchange.publish(
        aio_pika.Message(
            body=message.body,
            content_type=message.content_type,
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message.message_id,
            headers={"catalog-reason": reason, "original-routing-key": message.routing_key or ""},
        ),
        routing_key=DLQ,
        mandatory=True,
        timeout=5,
    )
    await message.ack()
    _logger.warning("Message retained in the dead-letter queue: %s", reason)


async def _handle_message(
    channel: AbstractChannel, message: AbstractIncomingMessage, engine: Engine,
    cache: CatalogCache, outcomes: Counter,
) -> None:
    try:
        event = AvailabilityEvent.model_validate_json(message.body, strict=True)
        if event.event_type != message.routing_key:
            raise PoisonEvent("routing_key_mismatch")

        delay = 1
        while not channel.is_closed:
            try:
                result = await asyncio.to_thread(apply_event, engine, event)
                break
            except DATABASE_ERRORS as error:
                outcomes.labels("database_retry").inc()
                _logger.warning("Database failure during event processing: %s", type(error).__name__)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        else:
            raise AMQPConnectionError("Channel closed during database retry")
    except ValidationError:
        await _dead_letter(channel, message, "invalid_contract")
        outcomes.labels("dead_letter").inc()
        return
    except PoisonEvent as error:
        await _dead_letter(channel, message, str(error))
        outcomes.labels("dead_letter").inc()
        return

    if result in ("updated", "duplicate") and not await asyncio.to_thread(cache.invalidate):
        # The committed snapshot remains authoritative. Existing cache keys expire by TTL.
        outcomes.labels("cache_ttl_fallback").inc()
    await message.ack()
    outcomes.labels(result).inc()


async def consume(
    url: str, engine: Engine, cache: CatalogCache, outcomes: Counter, connected: Gauge,
) -> None:
    delay = 1
    while True:
        try:
            connection = await aio_pika.connect(url, timeout=5)
            async with connection:
                channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                await channel.set_qos(prefetch_count=1)
                queue = await declare_queue(channel)
                _logger.info("Listening on %s", QUEUE)
                async with queue.iterator() as messages:
                    connected.set(1)
                    async for message in messages:
                        await _handle_message(channel, message, engine, cache, outcomes)
                        delay = 1
        except (AMQPException, OSError, TimeoutError) as error:
            outcomes.labels("broker_retry").inc()
            _logger.warning("RabbitMQ connection will be retried: %s", type(error).__name__)
        finally:
            connected.set(0)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30)


async def main() -> None:
    config = Settings.from_env()
    if not config.rabbitmq_url:
        raise ValueError("RABBITMQ_URL is required for Catalog consumer")
    configure_logging(config.service_name, config.log_level)
    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    outcomes = Counter("catalog_events_total", "Catalog events and retries", ("result",), registry=registry)
    connected = Gauge("catalog_consumer_connected", "Catalog consumer is subscribed", registry=registry)
    cache = CatalogCache(config.redis_url, registry)
    engine = make_engine(config.database_url)
    start_http_server(8000, addr="0.0.0.0", registry=registry)

    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await consume(config.rabbitmq_url, engine, cache, outcomes, connected)
    except asyncio.CancelledError:
        _logger.info("Catalog consumer stopped")
    finally:
        cache.close()
        engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
