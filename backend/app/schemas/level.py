"""Request/response contracts for ``/api/v1/levels``.

``passing_grade`` is a ``Decimal`` in Python and a two-decimal JSON **string** on
the wire (``"75.00"``). JSON has no fixed-scale number, so emitting a bare number
would either drop the trailing zeros or go through a float; a float is exactly
the silent conversion the feature file's Traps section forbids. Clients render
the string verbatim and never parse it as a binary float.

Integer fields are bounded by ``SQLITE_INT_MAX``: Pydantic accepts unbounded
Python ints, but SQLite rejects anything past 64 bits with an ``OverflowError``,
which would surface as a 500 instead of the contract's 422.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PlainSerializer, field_validator

from app.schemas.common import ORMBase

LevelStage = Literal["primary", "secondary", "tertiary"]

MAX_NAME_LENGTH = 120
MAX_CODE_LENGTH = 20
# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1
DEFAULT_PASSING_GRADE = Decimal("75.00")

# Always two decimals, from the Decimal itself: "75" -> "75.00", "75.5" -> "75.50".
PassingGrade = Annotated[
    Decimal,
    PlainSerializer(lambda value: format(value, ".2f"), return_type=str, when_used="always"),
]


class LevelSummary(ORMBase):
    """One level, exactly the columns the contract exposes."""

    id: int
    name: str
    code: str
    stage: LevelStage
    ordinal: int
    passing_grade: PassingGrade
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


class LevelCreateRequest(BaseModel):
    """Administrator-created level. ``is_active`` is not accepted: new rows are active."""

    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    code: str = Field(min_length=1, max_length=MAX_CODE_LENGTH)
    stage: LevelStage
    ordinal: int = Field(ge=0, le=SQLITE_INT_MAX)
    passing_grade: Decimal = Field(default=DEFAULT_PASSING_GRADE, ge=0, le=100, decimal_places=2)

    @field_validator("name", "code")
    @classmethod
    def _trim(cls, value: str) -> str:
        return _clean(value)


class LevelUpdateRequest(BaseModel):
    """Partial update; an omitted field is left alone.

    ``expected_updated_at`` is PROTOCOL's optimistic-concurrency convention: a
    mismatch is a 409 ``stale_write``. It is not a level column and is never
    persisted.
    """

    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    code: str | None = Field(default=None, min_length=1, max_length=MAX_CODE_LENGTH)
    stage: LevelStage | None = None
    ordinal: int | None = Field(default=None, ge=0, le=SQLITE_INT_MAX)
    passing_grade: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)
    is_active: bool | None = None
    expected_updated_at: dt.datetime | None = None

    @field_validator("name", "code")
    @classmethod
    def _trim(cls, value: str | None) -> str | None:
        return None if value is None else _clean(value)
