import hashlib
import json
import logging
from uuid import uuid4

from prometheus_client import CollectorRegistry, Counter
from pydantic import BaseModel, ValidationError
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from app.schemas import BookSearch


GENERATION_KEY = "catalog:generation"
BOOK_TTL = 300
SEARCH_TTL = 60
_generation_script = """
local namespace = redis.call('HGET', KEYS[1], 'namespace')
if not namespace then
    namespace = ARGV[1]
    redis.call('HSET', KEYS[1], 'namespace', namespace, 'counter', '0')
end
if ARGV[2] == '1' then
    redis.call('HINCRBY', KEYS[1], 'counter', 1)
end
return namespace .. '.' .. redis.call('HGET', KEYS[1], 'counter')
"""


def book_key(book_id: int) -> str:
    return f"catalog:book:{book_id}:{{generation}}"


def search_key(query: BookSearch) -> str:
    normalized = json.dumps(query.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    return f"catalog:search:{{generation}}:{digest}"


class CatalogCache:
    def __init__(self, url: str | None, registry: CollectorRegistry):
        self.client = Redis.from_url(
            url, socket_connect_timeout=0.25, socket_timeout=0.25, retry=Retry(NoBackoff(), 0),
        ) if url else None
        self._generation = self.client.register_script(_generation_script) if self.client is not None else None
        self._reads = Counter(
            "catalog_cache_reads_total", "Cache reads", ("result",), registry=registry,
        )
        self._invalidations = Counter(
            "catalog_cache_invalidations_total", "Cache invalidations", ("result",), registry=registry,
        )
        self._logger = logging.getLogger(__name__)

    def lookup[T: BaseModel](self, pattern: str, model: type[T]) -> tuple[str | None, T | None]:
        if self.client is None:
            return None, None
        try:
            generation = self._generation(keys=[GENERATION_KEY], args=[uuid4().hex, "0"]).decode()
            key = pattern.format(generation=generation)
            data = self.client.get(key)
        except RedisError:
            self._reads.labels("unavailable").inc()
            return None, None

        if data is None:
            self._reads.labels("miss").inc()
            return key, None
        try:
            result = model.model_validate_json(data)
        except ValidationError:
            self._reads.labels("invalid").inc()
            return key, None
        self._reads.labels("hit").inc()
        return key, result

    def store(self, key: str, value: BaseModel, ttl: int) -> None:
        try:
            self.client.set(key, value.model_dump_json(), ex=ttl)
        except RedisError:
            self._reads.labels("store_error").inc()

    def invalidate(self) -> bool:
        if self.client is None:
            return True
        try:
            self._generation(keys=[GENERATION_KEY], args=[uuid4().hex, "1"])
        except RedisError:
            self._invalidations.labels("unavailable").inc()
            self._logger.warning("Cache generation could not be changed; existing entries expire by TTL")
            return False
        self._invalidations.labels("ok").inc()
        return True

    def reachable(self) -> bool:
        if self.client is None:
            return False
        try:
            return bool(self.client.ping())
        except RedisError:
            return False

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
