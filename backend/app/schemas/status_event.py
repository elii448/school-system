"""Request/response contracts for ``/api/v1/status-events``.

``decision`` is a closed enum here rather than a free string: an arbitrary value
would reach the CHECK constraint as a 500 instead of the contract's 422.

``StatusEventCreateRequest`` accepts ``from_level_id``/``to_level_id`` and then
**ignores** them, because the contract says the levels are derived. Rejecting them
as unknown input would be stricter than the contract and would break a client that
echoes back what it just read; accepting and dropping them is what keeps the API
from recording a progression that did not happen. ``decided_by`` is the opposite
case: it is absent from the model and ``extra="forbid"`` rejects it, so the actor
is always the authenticated user.

``StatusEventOut`` carries the joined names (``from_level_name``,
``to_level_name``, ``decided_by_name``) rather than ids alone: the progression
panel shows "Grade 3 → Grade 4", and a client should not have to fan out to
resolve two levels per row.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import ORMBase

# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError (a 500).
SQLITE_INT_MAX = 2**63 - 1

NOTES_MAX_LENGTH = 2000

Decision = Literal["promoted", "retained", "graduated", "transferred_out", "transferred_in"]


def _clean_notes(value: object) -> object:
    """Trim notes; blank becomes ``null`` so "no note" has one representation."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    return cleaned or None


class StatusEventOut(ORMBase):
    """One decision, with the level and actor names resolved for display."""

    id: int
    student_id: int
    school_year_id: int
    decision: Decision
    from_level_id: int | None
    from_level_name: str | None
    to_level_id: int | None
    to_level_name: str | None
    effective_date: dt.date
    notes: str | None
    decided_by: int | None
    decided_by_name: str | None


class StatusEventCreateRequest(BaseModel):
    """A manual progression decision.

    ``effective_date`` defaults to today in ``Asia/Manila`` and must fall inside
    the named school year. The two level fields are accepted for compatibility and
    ignored — see the module docstring.
    """

    model_config = ConfigDict(extra="forbid")

    student_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    school_year_id: int = Field(gt=0, le=SQLITE_INT_MAX)
    decision: Decision
    effective_date: dt.date | None = None
    notes: str | None = Field(default=None, max_length=NOTES_MAX_LENGTH)
    # Ignored on purpose: derived from the year's enrollment and the level ladder.
    from_level_id: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)
    to_level_id: int | None = Field(default=None, gt=0, le=SQLITE_INT_MAX)

    @field_validator("notes", mode="before")
    @classmethod
    def _notes(cls, value: object) -> object:
        return _clean_notes(value)
