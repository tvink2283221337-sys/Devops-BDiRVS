import asyncio
import json
import os
from datetime import timedelta
from uuid import uuid4

import aio_pika
import pytest
from prometheus_client import generate_latest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from app.copies import _create
from app.models import OutboxEvent
from app.publisher import BATCH_SIZE, EXCHANGE_NAME, PublisherMetrics, RabbitPublisher, observe_backlog, publish_batch
from app.schemas import CopyCreate


pytestmark = [pytest.mark.anyio, pytest.mark.postgres, pytest.mark.rabbitmq]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def database(migrated_postgres):
    sync, schema = migrated_postgres
    async_engine = create_async_engine(
        sync.url, connect_args={"options": f"-c search_path={schema} -c timezone=UTC"},
    )
    try:
        yield sync, async_engine
    finally:
        await async_engine.dispose()


@pytest.fixture
async def rabbit():
    url = os.getenv("TEST_RABBITMQ_URL")
    if not url:
        pytest.skip("Set TEST_RABBITMQ_URL for isolated RabbitMQ integration tests")
    async with await aio_pika.connect(url, timeout=5) as connection:
        channel = await connection.channel()
        exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
        queue = await channel.declare_queue(f"test.catalog.{uuid4().hex}", durable=True)
        publisher = RabbitPublisher(url)
        try:
            yield exchange, queue, publisher
        finally:
            await publisher.close()
            await queue.delete(if_unused=False, if_empty=False)


def seed(engine, count=1):
    with Session(engine) as session, session.begin():
        for book_id in range(1, count + 1):
            _create(session, CopyCreate(book_id=book_id, quantity=1, condition="good"))


def outbox(engine):
    with Session(engine) as session:
        return session.scalars(select(OutboxEvent).order_by(OutboxEvent.book_id)).all()


async def read_delivery(queue):
    message = await queue.get(timeout=3)
    async with message.process():
        return message, json.loads(message.body)


async def test_unroutable_is_retried_and_gets_broker_confirmation(database, rabbit):
    sync, engine = database
    exchange, queue, broker = rabbit
    metrics, stop = PublisherMetrics(), asyncio.Event()
    seed(sync)
    initial, = outbox(sync)

    failed, = await publish_batch(engine, broker, metrics, stop)
    assert failed.result == "unroutable"
    pending, = outbox(sync)
    assert pending.published_at is None
    assert pending.attempts == 1
    assert pending.next_attempt_at >= initial.next_attempt_at + timedelta(seconds=1)
    assert await queue.get(fail=False) is None

    await queue.bind(exchange, routing_key="#")
    await asyncio.sleep(1.05)
    sent, = await publish_batch(engine, broker, metrics, stop)
    assert sent.result == "confirmed"
    saved, = outbox(sync)
    assert saved.published_at is not None
    assert saved.attempts == 2
    message, payload = await read_delivery(queue)
    assert (message.routing_key, message.type) == ("copy.created", "copy.created")
    assert message.message_id == str(saved.event_id)
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
    assert message.content_type == "application/json"
    assert payload == initial.payload
    assert payload["stock"] == {"available": 1, "total": 1}
    assert not await publish_batch(engine, broker, metrics, stop)
    assert await queue.get(fail=False) is None
    metric_text = generate_latest(metrics.registry).decode()
    assert 'lending_outbox_publish_attempts_total{result="confirmed"} 1.0' in metric_text
    assert 'lending_outbox_publish_attempts_total{result="unroutable"} 1.0' in metric_text


async def test_connection_failure_preserves_event_and_retry_schedule(database):
    sync, engine = database
    metrics, stop = PublisherMetrics(), asyncio.Event()
    seed(sync)

    unavailable = RabbitPublisher("amqp://lending:test-only@127.0.0.1:1/")
    try:
        first, = await publish_batch(engine, unavailable, metrics, stop)
        assert first.result == "broker_error"
        first_retry, = outbox(sync)
        await asyncio.sleep(1.05)
        second, = await publish_batch(engine, unavailable, metrics, stop)
        assert second.result == "broker_error"
    finally:
        await unavailable.close()
    pending, = outbox(sync)
    assert pending.published_at is None
    assert pending.attempts == 2
    assert pending.next_attempt_at >= first_retry.next_attempt_at + timedelta(seconds=2)
    assert metrics.registry.get_sample_value(
        "lending_outbox_publish_attempts_total", {"result": "broker_error"},
    ) == 2


async def test_negative_confirmation_keeps_event_pending(database, rabbit):
    sync, engine = database
    exchange, _, broker = rabbit
    metrics, stop = PublisherMetrics(), asyncio.Event()
    queue = await exchange.channel.declare_queue(
        f"test.catalog.limited.{uuid4().hex}", durable=True,
        arguments={"x-max-length": 1, "x-overflow": "reject-publish"},
    )
    try:
        await queue.bind(exchange, routing_key="#")
        seed(sync, 2)
        first, second = await publish_batch(engine, broker, metrics, stop)
        assert (first.result, second.result) == ("confirmed", "nack")
        delivered, pending = outbox(sync)
        assert delivered.published_at is not None
        assert pending.published_at is None and pending.attempts == 1
        message, _ = await read_delivery(queue)
        assert message.message_id == str(delivered.event_id)
        await asyncio.sleep(1.05)
        sent, = await publish_batch(engine, broker, metrics, stop)
        assert sent.result == "confirmed"
        repeated, _ = await read_delivery(queue)
        assert repeated.message_id == str(pending.event_id)
    finally:
        await queue.delete(if_unused=False, if_empty=False)


async def test_database_rollback_after_ack_resends_same_uuid(database, rabbit):
    sync, engine = database
    exchange, queue, broker = rabbit
    metrics, stop = PublisherMetrics(), asyncio.Event()
    await queue.bind(exchange, routing_key="#")
    seed(sync)
    with sync.begin() as connection:
        connection.execute(text("""
            CREATE FUNCTION fail_published_update() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'test failure after RabbitMQ confirmation'; END $$
        """))
        connection.execute(text("""
            CREATE TRIGGER fail_published BEFORE UPDATE ON outbox_events
            FOR EACH ROW WHEN (NEW.published_at IS NOT NULL) EXECUTE FUNCTION fail_published_update()
        """))
    with pytest.raises(DBAPIError, match="test failure after RabbitMQ confirmation"):
        await publish_batch(engine, broker, metrics, stop)
    first, payload = await read_delivery(queue)
    persisted, = outbox(sync)
    assert persisted.published_at is None
    assert persisted.attempts == 0

    with sync.begin() as connection:
        connection.execute(text("DROP TRIGGER fail_published ON outbox_events"))
    sent, = await publish_batch(engine, broker, metrics, stop)
    assert sent.result == "confirmed"
    repeated, repeated_payload = await read_delivery(queue)
    assert repeated.message_id == first.message_id
    assert repeated_payload == payload


async def test_two_publishers_skip_locked_rows(database, rabbit, monkeypatch):
    sync, engine = database
    exchange, queue, first_broker = rabbit
    await queue.bind(exchange, routing_key="#")
    seed(sync, BATCH_SIZE + 1)
    locked, resume = asyncio.Event(), asyncio.Event()
    metrics, stop = PublisherMetrics(), asyncio.Event()
    publish_to_rabbit = first_broker.publish

    async def hold_first_batch(event):
        locked.set()
        await resume.wait()
        await publish_to_rabbit(event)

    monkeypatch.setattr(first_broker, "publish", hold_first_batch)
    first = asyncio.create_task(publish_batch(engine, first_broker, metrics, stop))
    second_broker = RabbitPublisher(os.environ["TEST_RABBITMQ_URL"])
    try:
        async with asyncio.timeout(5):
            await locked.wait()
            second, = await publish_batch(engine, second_broker, metrics, stop)
        assert second.result == "confirmed"
    finally:
        resume.set()
        first_batch = await first
        await second_broker.close()
    assert len(first_batch) == BATCH_SIZE
    assert second.event_id not in {record.event_id for record in first_batch}
    deliveries = [await read_delivery(queue) for _ in range(BATCH_SIZE + 1)]
    assert len({message.message_id for message, _ in deliveries}) == BATCH_SIZE + 1
    assert all(event.published_at is not None and event.attempts == 1 for event in outbox(sync))


async def test_worker_reads_pending_count_and_age(database):
    sync, engine = database
    seed(sync, 2)
    with sync.begin() as connection:
        connection.execute(text("UPDATE outbox_events SET created_at = now() - interval '30 seconds'"))
    metrics, stop = PublisherMetrics(), asyncio.Event()
    task = asyncio.create_task(observe_backlog(engine, metrics, stop))
    try:
        async with asyncio.timeout(5):
            while metrics.registry.get_sample_value("lending_outbox_db_snapshot_ok") != 1:
                await asyncio.sleep(0.02)
        assert metrics.registry.get_sample_value("lending_outbox_pending") == 2
        assert metrics.registry.get_sample_value("lending_outbox_oldest_pending_seconds") >= 30
    finally:
        stop.set()
        await task
