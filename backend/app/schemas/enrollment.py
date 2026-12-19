"""Request/response contracts for ``/api/v1/enrollments``.

These models *are* the OpenAPI contract: the frontend types are generated from
them. Two shapes are deliberate:

* ``EnrollmentSummary`` carries the joined display names (``student_name``,
  ``school_year_name``, ``level_name``, ``section_name``) so the desk never has
  to fan out to resolve a row. None of those is a column; the service derives
  them in one query.
* ``EnrollmentDetail`` adds the audit-ish fields (``notes``, ``enrolled_by``,
  ``enrolled_by_name``) that a list does not need.

``allow_repeat`` is **not** a field of ``EnrollmentCreateRequest`` and
``extra="forbid"`` is what rejects it: a second active enrollment is the defect
the feature exists to prevent, so the flag must fail loudly as unknown input
(422) rather than be silently ignored. ``status`` is likewise absent from the
create body — a new enrollment is always ``enrolled``; later states go through
``POST /{id}/status``.

Integer fields are bounded by ``SQLITE_INT_MAX``: Pydantic accepts unbounded
Python ints, but SQLite rejects anything past 64 bits with an ``OverflowError``,
which would surface as a 500 instead of the contract's 422.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import ORMBase

EnrollmentStatus = Literal["enrolled", "dropped", "transferred_out", "completed"]
PlacementReason = Literal["previous_level", "no_history"]

# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1
NOTES_MAX_LENGTH = 2000
REASON_MAX_LENGTH = 500


def _clean_notes(value: object) -> object:
    """Trim notes; blank becomes ``null`` so "no note" has one representation."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned


class EnrollmentSummary(ORMBase):
    """One enrollment row with the names the desk shows."""

    id: int
    student_id: int
    student_no: str
    student_name: str
    school_year_id: int
    school_year_name: str
    level_id: int
    level_name: str
    section_id: int | None
    section_name: str | None
    status: EnrollmentStatus
    enrollment_date: dt.date
    created_at: dt.datetime
    updated_at: dt.datetime
    # F12: so the list can flag an unbilled student without a second call.
    unbilled: bool = False
    balance_minor: int | None = None

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


class EnrollmentDetail(EnrollmentSummary):
    """One enrollment with its notes and the actor who recorded it."""

    notes: str | None
    enrolled_by: int | None
    enrolled_by_name: str | None
    # F12: rows created by *this* request; always 0 on a read path.
    charges_posted: int = 0


class EnrollmentCreateRequest(BaseModel):
    """Registrar-created enrollment. ``enrollment_date`` defaults to today."""

    model_config = ConfigDict(extra="forbid")

    student_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    school_year_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    level_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    section_id: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)
    enrollment_date: dt.date | None = None
    notes: str | None = Field(default=None, max_length=NOTES_MAX_LENGTH)
    # F14: a graduated student is refused unless the registrar overrides it; the
    # audit row records that the override happened.
    allow_graduated: bool = False

    @field_validator("notes", mode="before")
    @classmethod
    def _notes(cls, value: object) -> object:
        return _clean_notes(value)


class EnrollmentUpdateRequest(BaseModel):
    """Placement change: level and/or section, plus notes.

    ``section_id: null`` explicitly clears the placement, while omitting it keeps
    the current section — the router passes only the keys the caller set, so the
    service can tell "omitted" from "cleared". ``enrollment_date`` and ``status``
    are deliberately absent: the first is the historical record, the second has
    its own endpoint.
    """

    model_config = ConfigDict(extra="forbid")

    level_id: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)
    section_id: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)
    notes: str | None = Field(default=None, max_length=NOTES_MAX_LENGTH)
    expected_updated_at: dt.datetime | None = None

    @field_validator("notes", mode="before")
    @classmethod
    def _notes(cls, value: object) -> object:
        return _clean_notes(value)


class EnrollmentStatusRequest(BaseModel):
    """A status transition, with the registrar's reason kept in ``notes``."""

    model_config = ConfigDict(extra="forbid")

    status: EnrollmentStatus
    reason: str | None = Field(default=None, max_length=REASON_MAX_LENGTH)

    @field_validator("reason", mode="before")
    @classmethod
    def _reason(cls, value: object) -> object:
        return _clean_notes(value)


class SuggestedPlacement(BaseModel):
    """The desk's convenience suggestion; never a recorded progression decision."""

    suggested_level_id: int | None
    suggested_section_id: int | None
    reason: PlacementReason
