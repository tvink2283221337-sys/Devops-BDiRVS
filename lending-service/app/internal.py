import asyncio
import os
import ssl
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import Depends, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, StrictBool, StrictInt, ValidationError

from app.errors import DependencyUnavailable, invalid_session


_NETWORK_BUDGET = 5.0


class SessionCheck(BaseModel):
    valid: StrictBool


class Reader(BaseModel):
    id: StrictInt
    role: Literal["reader"]
    is_active: StrictBool


class Book(BaseModel):
    id: StrictInt
    title: str
    archived_at: AwareDatetime | None


def create_internal_client() -> httpx.AsyncClient | None:
    url = os.getenv("INTERNAL_GATEWAY_URL")
    if not url:
        return None
    try:
        gateway = httpx.URL(url)
    except httpx.InvalidURL:
        raise RuntimeError("Invalid INTERNAL_GATEWAY_URL") from None
    if (
        gateway.scheme != "https"
        or not gateway.host
        or gateway.userinfo
        or gateway.raw_path != b"/"
        or gateway.fragment
    ):
        raise RuntimeError("INTERNAL_GATEWAY_URL must be an HTTPS origin")

    key = os.getenv("INTERNAL_API_KEY")
    ca_file = os.getenv("TLS_CA_FILE")
    if not key or not key.isascii() or not key.isprintable() or key.strip() != key:
        raise RuntimeError("INTERNAL_API_KEY must be a valid header value")
    if not ca_file:
        raise RuntimeError("TLS_CA_FILE is required with INTERNAL_GATEWAY_URL")
    try:
        tls = ssl.create_default_context(cafile=ca_file)
    except (OSError, ValueError):
        raise RuntimeError("Cannot load TLS_CA_FILE") from None

    return httpx.AsyncClient(
        base_url=gateway,
        headers={"X-Internal-Key": key},
        verify=tls,
        timeout=httpx.Timeout(_NETWORK_BUDGET, connect=2.0),
        trust_env=False,
        follow_redirects=False,
    )


class InternalGateway:
    def __init__(self, client: httpx.AsyncClient | None) -> None:
        self._client = client
        self._deadline = monotonic() + _NETWORK_BUDGET

    async def _request(
        self, method: str, path: str, *, payload: dict[str, int | str] | None = None
    ) -> httpx.Response:
        remaining = self._deadline - monotonic()
        if self._client is None or remaining <= 0:
            raise DependencyUnavailable()
        try:
            async with asyncio.timeout(remaining):
                return await self._client.request(method, path, json=payload)
        except (httpx.RequestError, TimeoutError):
            raise DependencyUnavailable() from None

    async def validate_session(self, user_id: int, session_id: UUID, role: str) -> None:
        response = await self._request(
            "POST",
            "/users/internal/auth/validate",
            payload={"user_id": user_id, "session_id": str(session_id), "role": role},
        )
        if response.status_code == 401:
            raise invalid_session()
        if response.status_code == 403:
            raise HTTPException(status_code=403)
        if response.status_code != 200:
            raise DependencyUnavailable()
        try:
            session = SessionCheck.model_validate_json(response.content, strict=True)
        except ValidationError:
            raise DependencyUnavailable() from None
        if not session.valid:
            raise DependencyUnavailable()

    async def require_active_reader(self, reader_id: int) -> None:
        response = await self._get_resource(f"/users/internal/readers/{reader_id}")
        try:
            reader = Reader.model_validate_json(response.content, strict=True)
        except ValidationError:
            raise DependencyUnavailable() from None
        if reader.id != reader_id:
            raise DependencyUnavailable()
        if not reader.is_active:
            raise HTTPException(status_code=403)

    async def get_book(self, book_id: int) -> Book:
        response = await self._get_resource(f"/catalog/internal/books/{book_id}")
        try:
            book = Book.model_validate_json(response.content, strict=True)
        except ValidationError:
            raise DependencyUnavailable() from None
        if book.id != book_id:
            raise DependencyUnavailable()
        return book

    async def require_active_book(self, book_id: int) -> Book:
        book = await self.get_book(book_id)
        if book.archived_at is not None:
            raise HTTPException(status_code=404)
        return book

    async def _get_resource(self, path: str) -> httpx.Response:
        response = await self._request("GET", path)
        if response.status_code == 404:
            raise HTTPException(status_code=404)
        if response.status_code != 200:
            raise DependencyUnavailable()
        return response


def get_internal_gateway(request: Request) -> InternalGateway:
    return InternalGateway(request.app.state.internal_client)


GatewayDependency = Annotated[InternalGateway, Depends(get_internal_gateway)]
