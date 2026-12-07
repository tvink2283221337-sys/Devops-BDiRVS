import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import aio_pika
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cache import GENERATION_KEY
from app.consumer import DLQ, EXCHANGE
from app.models import ProcessedEvent


async def wait_for(probe):
    async with asyncio.timeout(15):
        while True:
            value = await probe()
            if value:
                return value
            await asyncio.sleep(0.1)


def test_consumer_applies_newer_snapshot_retries_invalidation_and_retains_poison(catalog, token_headers, book_data):
    client, _, _ = catalog
    book = client.post("/catalog/books", json=book_data, headers=token_headers()).json()
    path = f"/catalog/books/{book['id']}"
    cache = client.app.state.cache.client
    poison_id = str(uuid4())

    newer = {
        "schema_version": 1, "event_id": str(uuid4()), "event_type": "copy.created",
        "occurred_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "book_id": book["id"], "version": 7, "stock": {"total": 3, "available": 2},
    }
    stale = {
        **newer, "event_id": str(uuid4()), "version": 6, "stock": {"total": 1, "available": 1},
        "occurred_at": (datetime.now(UTC) + timedelta(seconds=1)).isoformat(),
    }
    same_version = {**stale, "event_id": str(uuid4()), "version": 7}
    assert client.get(path).json()["stock"]["version"] == 0

    async def exercise_broker():
        connection = await aio_pika.connect(os.environ["RABBITMQ_URL"])
        async with connection:
            channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
            exchange = await channel.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)

            async def publish(payload):
                await exchange.publish(
                    aio_pika.Message(
                        json.dumps(payload).encode(), content_type="application/json",
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    ),
                    routing_key=payload["event_type"],
                    mandatory=True,
                )

            async def snapshot_updated():
                response = await asyncio.to_thread(client.get, path)
                return response.json() if response.json()["stock"]["version"] == 7 else None

            async def dead_count():
                queue = await channel.declare_queue(DLQ, passive=True)
                return queue.declaration_result.message_count

            await publish(newer)
            updated = await wait_for(snapshot_updated)
            assert updated["stock"] == {**newer["stock"], "version": 7, "as_of": newer["occurred_at"]}
            assert client.get("/catalog/books", params={"q": book_data["title"], "available": "true"}).json()["total"] == 1
            before_duplicate = cache.hget(GENERATION_KEY, "counter")
            await publish(newer)

            async def invalidated_again():
                return cache.hget(GENERATION_KEY, "counter") != before_duplicate

            await wait_for(invalidated_again)
            await publish(stale)
            await publish(same_version)

            baseline = await dead_count()
            await publish({**newer, "schema_version": 2, "event_id": poison_id})

            async def retained():
                return await dead_count() == baseline + 1

            await wait_for(retained)

    asyncio.run(exercise_broker())
    assert client.get(path).json()["stock"] == {**newer["stock"], "version": 7, "as_of": newer["occurred_at"]}
    ids = [UUID(event["event_id"]) for event in (newer, stale, same_version)]
    with Session(client.app.state.primary) as session:
        assert session.scalar(select(func.count()).where(ProcessedEvent.event_id.in_(ids))) == 3
        assert session.get(ProcessedEvent, UUID(poison_id)) is None
