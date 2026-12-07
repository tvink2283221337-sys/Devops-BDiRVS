from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (AfterValidator, BaseModel, ConfigDict, EmailStr, Field,
                      StringConstraints, model_validator)

Role = Literal["reader", "librarian", "admin"]
Username = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=3, max_length=64)]
Email = Annotated[EmailStr, AfterValidator(str.lower), Field(max_length=254)]
Password = Annotated[str, Field(min_length=8, max_length=128)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
UserID = Annotated[int, Field(gt=0, le=9223372036854775807)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Register(Input):
    username: Username
    email: Email
    password: Password
    first_name: Name
    last_name: Name
    middle_name: Name | None = None
    phone: Phone | None = None


class Login(Input):
    username: Username
    password: Password


class Patch(Input):
    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set:
            raise ValueError("Передайте изменённые поля")
        for field in self.model_fields_set - {"middle_name", "phone"}:
            if getattr(self, field) is None:
                raise ValueError("Обязательное поле не может быть null")
        return self


class ProfilePatch(Patch):
    username: Username | None = None
    email: Email | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    middle_name: Name | None = None
    phone: Phone | None = None


class AccountPatch(Patch):
    role: Role | None = None
    is_active: bool | None = None


class PasswordChange(Input):
    old_password: Password
    new_password: Password


class Validation(Input):
    user_id: UserID
    session_id: UUID
    role: Role


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    email: str
    first_name: str
    last_name: str
    middle_name: str | None
    phone: str | None
    role: Role
    is_active: bool
    archived_at: datetime | None
    created_at: datetime


class UserPage(BaseModel):
    items: list[UserOut]
    total: int
    page: int
    page_size: int


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = 1800
    user: UserOut
