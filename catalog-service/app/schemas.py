import re
from datetime import UTC, datetime
from typing import Annotated, Literal
from unicodedata import normalize
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator, AnyHttpUrl, BaseModel, BeforeValidator, ConfigDict, Field, StrictInt,
    StringConstraints, TypeAdapter,
)
from typing_extensions import TypedDict


def clean_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Недопустимый символ в строке")
    return normalize("NFC", value).strip()


def clean_name(value):
    return " ".join(clean_text(value).split()) if isinstance(value, str) else value


def normalized_isbn(value: str) -> str:
    isbn = re.sub(r"[\s-]+", "", value).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", isbn):
        digits = [int(digit) if digit != "X" else 10 for digit in isbn]
        if sum((10 - index) * digit for index, digit in enumerate(digits)) % 11 == 0:
            return isbn
    if re.fullmatch(r"[0-9]{13}", isbn) and isbn.startswith(("978", "979")):
        if sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(isbn)) % 10 == 0:
            return isbn
    raise ValueError("Некорректный ISBN")


def valid_year(year: int) -> int:
    if not 0 < year <= datetime.now(UTC).year:
        raise ValueError("Некорректный год издания")
    return year


_http_url = TypeAdapter(AnyHttpUrl)


def cover_url(value: str) -> str:
    value = clean_text(value)
    if any(ord(character) < 32 for character in value):
        raise ValueError("Недопустимый символ в URL")
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Укажите HTTP(S) URL обложки")
    _http_url.validate_python(value)
    return value


CleanText = Annotated[str, AfterValidator(clean_text)]
Title = Annotated[CleanText, StringConstraints(min_length=1, max_length=500)]
Language = Annotated[CleanText, StringConstraints(min_length=1, max_length=64)]
Publisher = Annotated[CleanText, StringConstraints(max_length=255)]
AuthorName = Annotated[str, BeforeValidator(clean_name), StringConstraints(min_length=1, max_length=255)]
GenreName = Annotated[str, BeforeValidator(clean_name), StringConstraints(min_length=1, max_length=100)]
Authors = Annotated[list[AuthorName], Field(min_length=1)]
Year = Annotated[StrictInt, AfterValidator(valid_year)]
ISBN = Annotated[str, AfterValidator(normalized_isbn)]
CoverURL = Annotated[str, AfterValidator(cover_url)]
BookId = Annotated[int, Field(ge=1, le=9223372036854775807)]


class BookWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title
    authors: Authors
    genres: list[GenreName]
    publication_year: Year
    language: Language
    isbn: ISBN | None = None
    description: CleanText | None = None
    publisher: Publisher | None = None
    cover_url: CoverURL | None = None


class BookPatch(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(extra="forbid")

    title: Title
    authors: Authors
    genres: list[GenreName]
    publication_year: Year
    language: Language
    isbn: ISBN | None
    description: CleanText | None
    publisher: Publisher | None
    cover_url: CoverURL | None


class Stock(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total: int
    available: int
    version: int
    as_of: datetime


class BookSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    archived_at: datetime | None


class BookRead(BookSummary):
    isbn: str | None
    publication_year: int
    description: str | None
    publisher: str | None
    language: str
    cover_url: str | None
    created_at: datetime
    updated_at: datetime
    authors: list[str]
    genres: list[str]
    stock: Stock


class GenreRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class Pagination(BaseModel):
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)


class StaffSearch(Pagination):
    q: CleanText | None = None
    archived: bool = False


class BookSearch(Pagination):
    q: CleanText | None = None
    author: CleanText | None = None
    isbn: ISBN | None = None
    genre: CleanText | None = None
    year: Annotated[int, AfterValidator(valid_year)] | None = None
    language: CleanText | None = None
    available: bool | None = None
    sort: Literal['title', 'year_desc', 'year_asc'] = 'title'


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int
