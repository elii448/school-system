"""Request/response contracts for ``/api/v1/auth``.

Response models list their fields explicitly: ``password_hash`` has no schema
field, so no response can leak it even by accident (PROTOCOL invariant 5).
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMBase, Role

# Policy floor for a new password (contract: min 12 characters).
MIN_PASSWORD_LENGTH = 12

# A rotation ticket is a few hundred characters; anything longer is not one.
ROTATION_TICKET_MAX_LENGTH = 1024


class LoginRequest(BaseModel):
    """Credentials.

    ``email`` stays a plain string on purpose: the contract has no
    "malformed email" failure mode, and a 422 from ``EmailStr`` would be a
    second, undocumented way for a login to fail.
    """

    email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)


class AuthUser(ORMBase):
    """The user payload returned by a successful login."""

    id: int
    email: str
    full_name: str
    role: Role
    must_change_password: bool


class LoginResponse(BaseModel):
    user: AuthUser


class MeResponse(ORMBase):
    """``GET /auth/me`` — the authenticated user, including the last login."""

    id: int
    email: str
    full_name: str
    role: Role
    must_change_password: bool
    last_login_at: dt.datetime | None = None

    @field_validator("last_login_at")
    @classmethod
    def _as_utc(cls, value: dt.datetime | None) -> dt.datetime | None:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=dt.UTC)
        return value


class ChangePasswordRequest(BaseModel):
    """A password change driven either by the session cookie or a ticket."""

    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)
    rotation_ticket: str | None = Field(default=None, max_length=ROTATION_TICKET_MAX_LENGTH)
