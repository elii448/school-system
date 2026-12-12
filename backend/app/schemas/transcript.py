"""Response contracts for ``/api/v1/transcripts``.

The transcript is a **derived** document: no table backs these models and no
field is stored. Every value is read from ``enrollments``, ``grades`` and
``status_events`` at request time, which is why the module declares no model
class of its own.

Three shapes here are contract, not preference:

* ``average`` is a JSON **number**, exactly like ``GradeOut.grade``. The mean is
  computed on ``Decimal`` values and rounded HALF_UP by the service; exactly one
  ``float()`` happens at this boundary. Annotating the field ``Decimal`` would
  put a *string* on the wire (Pydantic v2 serialises ``Decimal`` that way) and
  contradict the contract's ``number``. "Two decimals" is a statement about value
  precision, never about formatting.
* ``level_id``, ``level_name``, ``section_id``, ``section_name`` and
  ``enrollment_status`` are nullable. A year can carry a status event with no
  enrollment at all (the contract says to render it rather than drop it), and a
  section is unplaced until the registrar picks one. A placeholder like
  ``"Unplaced"`` would be the gap-filling the feature rules forbid; ``null`` is
  the honest value.
* The student block is the five contract fields and no more. ``address``,
  ``guardian_*`` and ``is_active`` are deliberately absent: a transcript is an
  academic record, not a profile.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, field_validator

from app.schemas.enrollment import EnrollmentStatus
from app.schemas.grade import Remark, as_decimal
from app.schemas.status_event import Decision
from app.schemas.student import Sex

# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError (a 500).
SQLITE_INT_MAX = 2**63 - 1

OverallStatus = Literal["graduated", "transferred_out", "enrolled", "inactive", "no_record"]


class TranscriptStudent(BaseModel):
    """The five identity fields a transcript header shows."""

    id: int
    student_no: str
    full_name: str
    sex: Sex
    birth_date: dt.date


class TranscriptSubject(BaseModel):
    """One subject's result inside one year of the transcript.

    ``remarks`` is the stored enum, never re-derived: an incomplete result is
    listed as ``incomplete`` rather than being hidden or turned into a failure.
    """

    subject_id: int
    code: str
    name: str
    grade: float
    remarks: Remark | None

    @field_validator("grade", mode="before")
    @classmethod
    def _two_decimal_number(cls, value: object) -> float:
        """``Numerical(5,2)`` reads back as ``Decimal``; the wire carries a number."""
        return float(as_decimal(value))


class TranscriptYear(BaseModel):
    """One enrollment's year, plus the decision and grades attached to it."""

    school_year_id: int
    school_year_name: str
    level_id: int | None
    level_name: str | None
    section_id: int | None
    section_name: str | None
    enrollment_status: EnrollmentStatus | None
    subjects: list[TranscriptSubject]
    average: float | None
    decision: Decision | None
    decision_date: dt.date | None
    decision_notes: str | None

    @field_validator("average", mode="before")
    @classmethod
    def _average_number(cls, value: object) -> float | None:
        """Convert only. The service already rounded HALF_UP, so re-rounding here
        would hide a missing rule instead of surfacing it."""
        if value is None or isinstance(value, float):
            return value
        return float(Decimal(str(value)))


class Transcript(BaseModel):
    """The whole document: every year ever recorded, oldest first."""

    student: TranscriptStudent
    years: list[TranscriptYear]
    overall_status: OverallStatus
    generated_at: dt.datetime

    @field_validator("generated_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value
