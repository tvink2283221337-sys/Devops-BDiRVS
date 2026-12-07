import os
from urllib.parse import urlsplit

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def access_token_secret() -> bytes | None:
    if os.getenv("JWT_ALGORITHM", "HS256") != "HS256":
        raise RuntimeError("JWT_ALGORITHM must be HS256")
    secret = os.getenv("JWT_SECRET")
    if secret is None:
        return None
    key = secret.encode("utf-8")
    if len(key) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 bytes")
    return key


def lending_database_url() -> URL:
    raw_url = os.getenv("LENDING_DATABASE_URL")
    if not raw_url:
        raise RuntimeError("LENDING_DATABASE_URL is required")
    try:
        url = make_url(raw_url)
    except (ArgumentError, ValueError):
        raise RuntimeError("Invalid LENDING_DATABASE_URL") from None

    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    if (
        url.drivername != "postgresql+psycopg"
        or url.database != "lending_db"
        or url.query.get("dbname", "lending_db") != "lending_db"
    ):
        raise RuntimeError("LENDING_DATABASE_URL must point to PostgreSQL lending_db")
    return url


def rabbitmq_url() -> str:
    url = os.getenv("RABBITMQ_URL")
    if not url:
        raise RuntimeError("RABBITMQ_URL is required")
    try:
        broker = urlsplit(url)
        if (
            broker.scheme in {"amqp", "amqps"}
            and broker.hostname
            and broker.username
            and broker.password
            and broker.port != 0
            and not broker.fragment
        ):
            return url
    except ValueError:
        pass
    raise RuntimeError("RABBITMQ_URL must be an AMQP URL with explicit credentials")
