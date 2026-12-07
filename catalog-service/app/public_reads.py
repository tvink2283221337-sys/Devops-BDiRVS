from collections.abc import Callable

from fastapi import Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.books import read_catalog
from app.database import DATABASE_ERRORS

DEGRADED_HEADER = "X-Catalog-Degraded"


def public_read[T: BaseModel](
    request: Request,
    response: Response,
    model: type[T],
    query: Callable[[Session], T],
    *,
    pattern: str | None = None,
    ttl: int = 0,
) -> T:
    state = request.app.state
    key = None
    if pattern is not None:
        key, cached = state.cache.lookup(pattern, model)
        if cached is not None:
            if not state.primary_healthy:
                response.headers[DEGRADED_HEADER] = "cache"
            return cached

    try:
        result = read_catalog(state.primary, query)
    except DATABASE_ERRORS as primary_error:
        state.primary_healthy = False
        if state.standby is None:
            raise
        try:
            result = read_catalog(state.standby, query)
        except DATABASE_ERRORS:
            raise primary_error
        response.headers[DEGRADED_HEADER] = "standby"
        return result

    state.primary_healthy = True
    if key is not None:
        state.cache.store(key, result, ttl)
    return result
