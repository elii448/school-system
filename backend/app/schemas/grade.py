"""Request/response contracts for ``/api/v1/grades``.

``grade`` is a JSON **number** on the wire — the contract says so explicitly and
it differs from ``levels.passing_grade``, which is a two-decimal string. A
``float`` field is what keeps the generated OpenAPI honest: annotating
``Decimal`` would emit ``anyOf: [number, string]`` and the web client would
generate a union type. JSON numbers cannot carry trailing zeros, so ``85.50`` is
emitted as ``85.5``; "two decimals" is a statement about value precision, not
about formatting, and the database column still stores the exact scale.

Three-decimal input is **rejected**, never rounded: a rounded grade is an
incorrect legal record. ``multiple_of`` states the rule and the explicit
validator proves it, because a silently-accepted ``75.555`` would be a wrong
transcript later. ``remarks`` is a closed enum here rather than a free string:
an arbitrary value would reach the CHECK constraint as a 500 instead of a 422.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMBase

# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError (a 500).
SQLITE_INT_MAX = 2**63 - 1

# One page's worth of subjects is the useful upper bound for a single batch.
MAX_BATCH_ENTRIES = 100

CENT = Decimal("0.01")

Remark = Literal["passed", "failed", "incomplete"]


def as_decimal(value: object) -> Decimal:
    """Normalise a stored numeric to an exact two-decimal ``Decimal``.

    SQLite hands a ``NUMERIC`` column back as a float in raw SQL, so a bare
    ``Decimal(float)`` would carry the binary error into the threshold
    comparison ("74.99 >= 75" must not depend on float representation). Every
    conversion in F13 goes through here.
    """
    return Decimal(str(value)).quantize(CENT)


class GradeEntry(BaseModel):
    """One subject's result inside a batch write."""

    subject_id: int = Field(ge=1, le=SQLITE_INT_MAX)
    # Pydantic accepts a Decimal constraint and compares exactly; its stub
    # only advertises float, so the ignore is about the stub, not the behaviour.
    grade: Decimal = Field(
        ge=0,
        le=100,
        multiple_of=CENT,  # pyright: ignore[reportArgumentType]
    )
    remarks: Remark | None = None

    @field_validator("grade")
    @classmethod
    def _exactly_two_places(cls, value: Decimal) -> Decimal:
        """Reject a third decimal place instead of rounding it away."""
        quantized = value.quantize(CENT)
        if quantized != value:
            raise ValueError("grade must have at most two decimal places")
        return quantized


class GradeBatchRequest(BaseModel):
    """A full batch write for one enrollment.

    An empty batch is a 422 rather than a no-op: it has no meaning ("save zero
    grades") and would produce an ambiguous audit entry. Omitting a subject that
    already has a grade means "leave it alone", never "clear it".
    """

    entries: list[GradeEntry] = Field(min_length=1, max_length=MAX_BATCH_ENTRIES)


class GradeOut(ORMBase):
    """One grade, with the subject's identity joined in for a transcript."""

    id: int
    enrollment_id: int
    subject_id: int
    subject_code: str
    subject_name: str
    school_year_id: int
    grade: float
    remarks: Remark | None
    recorded_by: int | None
    recorded_at: dt.datetime

    @field_validator("grade", mode="before")
    @classmethod
    def _two_decimal_number(cls, value: object) -> float:
        return float(as_decimal(value))

    @field_validator("recorded_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


class GradeBatchResult(BaseModel):
    """The batch's receipt: how many entries were accepted, and their rows."""

    saved: int
    items: list[GradeOut]
