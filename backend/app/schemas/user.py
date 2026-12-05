"""Request/response contracts for ``/api/v1/users``.

Response models list their fields explicitly, which is what keeps
``password_hash`` out of every payload (PROTOCOL invariant 5). The service
creates the credential; no schema ever accepts or returns one except the
one-time ``temporary_password`` in a create/reset response.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.common import ORMBase, Role

MAX_EMAIL_LENGTH = 255
MAX_FULL_NAME_LENGTH = 200


def as_utc(value: dt.datetime | None) -> dt.datetime | None:
    """SQLite returns naive datetimes; the wire contract is UTC-aware."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=dt.UTC)
    return value


def _clean_full_name(value: str) -> str:
    """Trim, and reject a name that is only whitespace."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("full_name must not be blank")
    return cleaned


class UserSummary(ORMBase):
    """One staff account: the only user shape any endpoint returns.

    ``password_hash`` is deliberately absent — a field that does not exist
    cannot leak.
    """

    id: int
    email: str
    full_name: str
    role: Role
    is_active: bool
    must_change_password: bool
    last_login_at: dt.datetime | None = None
    created_at: dt.datetime

    @field_validator("last_login_at", "created_at")
    @classmethod
    def _utc(cls, value: dt.datetime | None) -> dt.datetime | None:
        return as_utc(value)


class UserCreateRequest(BaseModel):
    """Administrator-created account. The role is one of the three PRD roles."""

    email: EmailStr = Field(max_length=MAX_EMAIL_LENGTH)
    full_name: str = Field(min_length=1, max_length=MAX_FULL_NAME_LENGTH)
    role: Role

    @field_validator("full_name")
    @classmethod
    def _strip(cls, value: str) -> str:
        return _clean_full_name(value)


class UserUpdateRequest(BaseModel):
    """Partial update.

    Exactly the three fields the contract fixes. There is no
    ``expected_updated_at`` here on purpose: F03's patch body is specified
    without it, and an unknown key is ignored rather than a new 422 path.
    """

    full_name: str | None = Field(default=None, min_length=1, max_length=MAX_FULL_NAME_LENGTH)
    role: Role | None = None
    is_active: bool | None = None

    @field_validator("full_name")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return None if value is None else _clean_full_name(value)


class UserCreatedResponse(BaseModel):
    """The only time the temporary password is ever returned."""

    user: UserSummary
    temporary_password: str


class TemporaryPasswordResponse(BaseModel):
    """A reset's one-time password."""

    temporary_password: str
