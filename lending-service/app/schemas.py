from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


_MAX_BIGINT = 2**63 - 1
RecordId = Annotated[int, Field(ge=1, le=_MAX_BIGINT)]
BodyId = Annotated[int, Field(strict=True, ge=1, le=_MAX_BIGINT)]
CopyCondition = Literal["new", "good", "fair", "damaged"]
CopyStatus = Literal["available", "reserved", "loaned", "damaged", "written_off"]
ReservationStatus = Literal["waiting", "ready", "fulfilled", "cancelled", "expired"]
LoanStatus = Literal["active", "overdue", "returned"]
ViolationKind = Literal["overdue", "damage"]


class WriteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PageParams(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class Page[Item](BaseModel):
    items: list[Item]
    total: int
    page: int
    page_size: int


class CopyFilters(PageParams):
    book_id: RecordId | None = None
    status: CopyStatus | None = None


class CopyCreate(WriteBody):
    book_id: BodyId
    quantity: int = Field(strict=True, ge=1, le=1000)
    condition: CopyCondition


class CopyPatch(WriteBody):
    condition: CopyCondition | None = None
    status: Literal["available", "damaged", "written_off"] | None = None

    @field_validator("condition", "status")
    @classmethod
    def supplied_fields_must_have_values(cls, value):
        if value is None:
            raise ValueError("Use a status or condition, or omit the field")
        return value


class CopyView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    inventory_code: str
    status: CopyStatus
    condition: CopyCondition
    created_at: datetime


class CopiesCreated(BaseModel):
    items: list[CopyView]


class ReservationCreate(WriteBody):
    book_id: BodyId


class ReservationFilters(PageParams):
    status: ReservationStatus | None = None


class StaffReservationFilters(ReservationFilters):
    book_id: RecordId | None = None
    reader_id: RecordId | None = None


class ReservationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reader_id: int
    book_id: int
    copy_id: int | None
    status: ReservationStatus
    created_at: datetime
    ready_at: datetime | None
    expires_at: datetime | None
    closed_at: datetime | None
    queue_position: int | None = None


class LoanCreate(WriteBody):
    reader_id: BodyId
    copy_id: BodyId
    reservation_id: BodyId | None = None


class LoanReturn(WriteBody):
    condition: CopyCondition
    note: str | None = None

    @field_validator("note")
    @classmethod
    def note_can_be_stored_as_text(cls, value: str | None) -> str | None:
        if value is not None:
            if "\x00" in value:
                raise ValueError("Note must be valid text")
            value.encode("utf-8")
        return value


class LoanFilters(PageParams):
    status: LoanStatus | None = None


class StaffLoanFilters(LoanFilters):
    reader_id: RecordId | None = None


class LoanView(BaseModel):
    id: int
    reader_id: int
    copy_id: int
    book_id: int
    reservation_id: int | None
    issued_by: int
    returned_by: int | None
    issued_at: datetime
    due_at: datetime
    returned_at: datetime | None
    extension_count: int
    condition_at_issue: CopyCondition
    condition_at_return: CopyCondition | None
    return_note: str | None
    status: LoanStatus


class StaffViolationFilters(PageParams):
    reader_id: RecordId | None = None
    kind: ViolationKind | None = None


class ViolationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reader_id: int
    loan_id: int
    kind: ViolationKind
    created_at: datetime
    recorded_by: int | None
    note: str | None


class ReaderSummary(BaseModel):
    active_loans: int
    active_reservations: int
    overdue_loans: int
    overdue_count: int
    damage_count: int
