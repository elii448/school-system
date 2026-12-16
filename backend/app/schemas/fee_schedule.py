"""Request/response contracts for ``/api/v1/fee-schedules``.

The summary is **assembled**, never validated from an ORM row: ``level_name`` and
``school_year_name`` come from joins and the five money/count fields come from a
SQL aggregate, so it is a plain ``BaseModel`` rather than ``ORMBase``. The item
shape *is* one row, so it keeps ``from_attributes``.

No ``currency`` and no ``created_at``/``updated_at`` fields: the contract's Shapes
block is explicit, and adding fields is out of scope (recorded as an open
question in the S08 session record).

``amount_minor`` is bounded inclusively at ``100_000_000`` (₱1,000,000.00) and is
rejected when it is a float — Pydantic's ``int`` accepts ``1.0`` only if the
value is integral, and ``1.5`` is a validation error, which is what we want.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMBase

MAX_AMOUNT_MINOR = 100_000_000
MAX_DESCRIPTION_LENGTH = 120
# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1

FeeCategory = Literal["tuition", "misc", "lab", "other"]


class FeeScheduleSummary(BaseModel):
    """One schedule header plus its derived totals and completeness flag."""

    id: int
    school_year_id: int
    level_id: int
    level_name: str
    school_year_name: str
    item_count: int
    tuition_minor: int
    misc_minor: int
    lab_minor: int
    other_minor: int
    total_minor: int
    is_complete: bool


class FeeScheduleItem(ORMBase):
    """One priced line, exactly the columns the contract exposes."""

    id: int
    category: FeeCategory
    description: str
    amount_minor: int
    sort_order: int


class FeeScheduleDetail(FeeScheduleSummary):
    """A schedule with its ordered items and its notes."""

    items: list[FeeScheduleItem]
    notes: str | None


class FeeScheduleCreateRequest(BaseModel):
    """Administrator-created schedule header. Items are added separately."""

    school_year_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    level_id: int = Field(gt=0, le=SQLITE_INT_MAX)


class FeeScheduleUpdateRequest(BaseModel):
    """Only ``notes`` is mutable on the header; the year+level pair is its identity."""

    notes: str | None = None

    @field_validator("notes")
    @classmethod
    def _trim(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class FeeScheduleItemCreateRequest(BaseModel):
    """A new line. ``sort_order`` absent means "next in this schedule"."""

    category: FeeCategory
    description: str = Field(min_length=1, max_length=MAX_DESCRIPTION_LENGTH)
    amount_minor: int = Field(ge=0, le=MAX_AMOUNT_MINOR)
    # One below SQLITE_INT_MAX so the derived next value can never overflow.
    sort_order: int | None = Field(default=None, ge=0, le=SQLITE_INT_MAX - 1)

    @field_validator("description")
    @classmethod
    def _clean(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class FeeScheduleItemUpdateRequest(BaseModel):
    """Partial item update; an omitted field is left alone."""

    category: FeeCategory | None = None
    description: str | None = Field(default=None, min_length=1, max_length=MAX_DESCRIPTION_LENGTH)
    amount_minor: int | None = Field(default=None, ge=0, le=MAX_AMOUNT_MINOR)
    # One below SQLITE_INT_MAX so the derived next value can never overflow.
    sort_order: int | None = Field(default=None, ge=0, le=SQLITE_INT_MAX - 1)

    @field_validator("description")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned
