"""Schemas for ``/api/v1/reports`` — the OpenAPI contract F20's UI generates from.

Everything here is read-only and derived: no table backs these models, and no
field is stored. The three shapes are deliberately *not* the ``Page[T]``
envelope, because the reporting contract needs totals that describe the whole
year while the ledger rows are paginated — a page envelope implies
``total`` counts the rows, and here ``totals`` must survive a ``?page=2``.

Two counting units are easy to confuse and both appear in the contract:
``EnrollmentSummaryTotals.all`` counts *enrollments* (a student with a dropped
row and a live row contributes two), while ``LedgerTotals.students`` counts
*distinct students* in the year's population. They are documented per field.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, field_validator

#: Anything larger than this overflows SQLite's signed 64-bit integer and would
#: surface as a plain-text 500 instead of the 422 the client can act on.
SQLITE_INT_MAX = 2**63 - 1


class EnrollmentSummaryRow(BaseModel):
    """One ``(level, section, status)`` cell of the enrollment summary."""

    level_id: int
    level_name: str
    #: NULL means the registrar has not placed the student in a section yet.
    section_id: int | None
    #: ``"Unplaced"`` when ``section_id`` is NULL.
    section_name: str
    status: str
    count: int


class LevelTotal(BaseModel):
    """Enrollments in one level, across every status."""

    level_id: int
    level_name: str
    count: int


class EnrollmentSummaryTotals(BaseModel):
    by_level: list[LevelTotal]
    #: Total *enrollment rows* for the year, not distinct students.
    all: int


class EnrollmentSummaryResponse(BaseModel):
    school_year_id: int
    school_year_name: str
    rows: list[EnrollmentSummaryRow]
    totals: EnrollmentSummaryTotals


class LedgerRow(BaseModel):
    """One student's signed ledger totals for the year, in minor units."""

    student_id: int
    student_no: str
    student_name: str
    level_name: str
    section_name: str
    charges_minor: int
    payments_minor: int
    adjustments_minor: int
    #: Always ``charges_minor + payments_minor + adjustments_minor``.
    balance_minor: int
    #: True when the student has no charge posted for the year.
    unbilled: bool


class LedgerTotals(BaseModel):
    """Year-wide sums; they must equal the sum of every row, on any page."""

    charges_minor: int
    payments_minor: int
    adjustments_minor: int
    balance_minor: int
    students: int
    unbilled: int


class LedgerSummaryResponse(BaseModel):
    school_year_id: int
    currency: str
    rows: list[LedgerRow]
    totals: LedgerTotals
    page: int
    page_size: int
    #: Number of student rows in the whole population, not on this page.
    total: int


class AdjustmentRow(BaseModel):
    """One effective ``adjustment`` posting — the manual-correction log."""

    id: int
    posted_at: dt.datetime
    student_id: int
    student_no: str
    student_name: str
    #: Signed minor units: a discount is negative, a penalty positive.
    amount_minor: int
    adjustment_reason: str | None
    description: str
    #: NULL when the posting has no actor (an import or a backfill).
    posted_by_name: str | None

    @field_validator("posted_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


class AdjustmentsResponse(BaseModel):
    rows: list[AdjustmentRow]
    total: int
    #: Signed sum of ``rows``; the number the accounting officer must explain.
    total_minor: int
