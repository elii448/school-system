"""Request/response contracts for ``/api/v1/sections``.

A section is scoped to ``(school_year_id, level_id)``. ``school_year_id`` is a
plain positive integer here — F06 owns the ``school_years`` table and lands in
the same wave — so the schema validates the shape and the service validates that
the level exists.

Integer fields are bounded by ``SQLITE_INT_MAX``: Pydantic accepts unbounded
Python ints, but SQLite rejects anything past 64 bits with an ``OverflowError``,
which would surface as a 500 instead of the contract's 422.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMBase

MAX_NAME_LENGTH = 120
# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1


class SectionSummary(ORMBase):
    """One section, exactly the columns the contract exposes."""

    id: int
    school_year_id: int
    level_id: int
    name: str
    capacity: int | None
    is_active: bool
    created_at: dt.datetime
    updated_at: dt.datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


def _clean(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    return cleaned


class SectionCreateRequest(BaseModel):
    """Administrator-created section. ``capacity`` absent means unbounded."""

    school_year_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    level_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    capacity: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)

    @field_validator("name")
    @classmethod
    def _trim(cls, value: str) -> str:
        return _clean(value)


class SectionUpdateRequest(BaseModel):
    """Partial update; an omitted field is left alone.

    ``capacity: null`` explicitly clears the capacity, while omitting it keeps
    the current value — which is why the service compares the set fields rather
    than treating ``None`` as absent.
    """

    school_year_id: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)
    level_id: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)
    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    capacity: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)
    is_active: bool | None = None
    expected_updated_at: dt.datetime | None = None

    @field_validator("name")
    @classmethod
    def _trim(cls, value: str | None) -> str | None:
        return None if value is None else _clean(value)
