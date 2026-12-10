"""Request/response contracts for ``/api/v1/subjects``.

``code`` and ``name`` are trimmed before the length and blankness checks, so
``"  MAT101 "`` is accepted and stored as ``MAT101`` while ``"   "`` is a 422.
``description`` has no length cap: the contract sets none, and a blank value
means "no description", i.e. ``NULL``.

Integer path parameters are bounded by ``SQLITE_INT_MAX``: Pydantic accepts
unbounded Python ints, but SQLite rejects anything past 64 bits with an
``OverflowError``, which would surface as a 500 instead of the contract's 422.
The bound is upper-only — ``0`` is a legal integer that simply does not exist,
so it resolves to a 404 rather than a 422.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMBase

MAX_NAME_LENGTH = 120
MAX_CODE_LENGTH = 32
# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1


def _clean(value: object) -> object:
    """Trim a string and reject a blank one; let Pydantic reject other types."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    return cleaned


def _clean_optional(value: str | None) -> str | None:
    """Trim an optional text field; blank and null both mean "absent"."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class SubjectSummary(ORMBase):
    """One subject, exactly the columns the contract exposes."""

    id: int
    code: str
    name: str
    description: str | None
    is_active: bool
    created_at: dt.datetime
    updated_at: dt.datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


class SubjectCreateRequest(BaseModel):
    """Administrator-created subject. ``is_active`` is not accepted: new rows are active."""

    code: str = Field(min_length=1, max_length=MAX_CODE_LENGTH)
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    description: str | None = None

    @field_validator("code", "name", mode="before")
    @classmethod
    def _trim(cls, value: object) -> object:
        return _clean(value)

    @field_validator("description")
    @classmethod
    def _trim_description(cls, value: str | None) -> str | None:
        return _clean_optional(value)


class SubjectUpdateRequest(BaseModel):
    """Partial update; an omitted field is left alone.

    ``description`` keeps an explicit ``null`` (it clears the column) while every
    other field treats ``None`` as "not supplied". ``expected_updated_at`` is
    PROTOCOL's optimistic-concurrency convention: a mismatch is a 409
    ``stale_write``. It is not a subject column and is never persisted.
    """

    code: str | None = Field(default=None, min_length=1, max_length=MAX_CODE_LENGTH)
    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    description: str | None = None
    is_active: bool | None = None
    expected_updated_at: dt.datetime | None = None

    @field_validator("code", "name", mode="before")
    @classmethod
    def _trim(cls, value: object) -> object:
        return None if value is None else _clean(value)

    @field_validator("description")
    @classmethod
    def _trim_description(cls, value: str | None) -> str | None:
        return _clean_optional(value)
