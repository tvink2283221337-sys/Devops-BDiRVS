import os
from functools import lru_cache

from sqlalchemy.engine import make_url


def database_url():
    url = make_url(os.environ["USERS_DATABASE_URL"])
    if url.get_backend_name() != "postgresql" or url.database != "users_db":
        raise RuntimeError("USERS_DATABASE_URL must point to PostgreSQL users_db")
    return url.set(drivername="postgresql+psycopg")


@lru_cache
def secrets():
    jwt_key = os.environ["JWT_SECRET"]
    internal_key = os.environ["INTERNAL_API_KEY"]
    if (os.getenv("JWT_ALGORITHM", "HS256") != "HS256"
            or len(jwt_key.encode()) < 32 or not internal_key.strip()
            or internal_key == "CHANGE_ME" or internal_key == jwt_key):
        raise RuntimeError("Invalid Users authentication configuration")
    return jwt_key, internal_key
