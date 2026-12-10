"""Request/response contracts for ``/api/v1/teachers``.

``middle_name`` is the only nullable name: a blank or whitespace value normalises
to ``NULL`` on create and on patch, so ``PATCH {"middle_name": ""}`` clears it.
The other names must survive trimming: a blank ``first_name`` or ``last_name`` is
a 422, never a silent ``NULL``.

Integer path ids are bounded by ``SQLITE_INT_MAX``. Pydantic accepts unbounded
Python ints, but SQLite rejects anything past 64 bits with an ``OverflowError``,
which would surface as a 500 instead of the contract's 422.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMBase

MAX_EMPLOYEE_NO_LENGTH = 32
MAX_NAME_LENGTH = 120
# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1


class TeacherSummary(ORMBase):
    """One teacher, exactly the columns the contract exposes."""

    id: int
    employee_no: str
    first_name: str
    last_name: str
    middle_name: str | None
    is_active: bool
    created_at: dt.datetime
    updated_at: dt.datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


def _trim(value: object) -> object:
    """Strip a string; leave any other type for Pydantic to reject."""
    return value.strip() if isinstance(value, str) else value


def _blank_to_none(value: object) -> object:
    """``""`` and whitespace become ``NULL``; a real name is trimmed."""
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


class TeacherCreateRequest(BaseModel):
    """Administrator-created teacher. ``is_active`` is not accepted: new rows start active."""

    employee_no: str = Field(min_length=1, max_length=MAX_EMPLOYEE_NO_LENGTH)
    first_name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    last_name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    middle_name: str | None = Field(default=None, max_length=MAX_NAME_LENGTH)

    @field_validator("employee_no", "first_name", "last_name", mode="before")
    @classmethod
    def _strip_required(cls, value: object) -> object:
        return _trim(value)

    @field_validator("middle_name", mode="before")
    @classmethod
    def _normalise_middle_name(cls, value: object) -> object:
        return _blank_to_none(value)


class TeacherUpdateRequest(BaseModel):
    """Partial update; an omitted field is left alone.

    ``middle_name`` is the one nullable column, so an explicit blank clears it.
    For every other field an explicit ``null`` means "not supplied" and the
    service drops it from the update values.

    ``expected_updated_at`` is the optimistic-concurrency convention: a mismatch
    is a 409 ``stale_write``. It is not a teacher column and is never persisted.
    """

    employee_no: str | None = Field(default=None, min_length=1, max_length=MAX_EMPLOYEE_NO_LENGTH)
    first_name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    last_name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    middle_name: str | None = Field(default=None, max_length=MAX_NAME_LENGTH)
    is_active: bool | None = None
    expected_updated_at: dt.datetime | None = None

    @field_validator("employee_no", "first_name", "last_name", mode="before")
    @classmethod
    def _strip_required(cls, value: object) -> object:
        return _trim(value)

    @field_validator("middle_name", mode="before")
    @classmethod
    def _normalise_middle_name(cls, value: object) -> object:
        return _blank_to_none(value)
