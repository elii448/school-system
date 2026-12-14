"""Request/response contracts for ``/api/v1/school-years``.

``name`` is normalised before it is validated: trimmed, an en dash
(``U+2013``) folded to a hyphen, then matched against ``YYYY-YYYY``. So
``" 2026–2027 "`` is accepted and stored as ``"2026-2027"`` while ``"2026/2027"``
is a 422.

``is_active`` appears in **neither** request model. Activation has its own
endpoint, so a body field could not be honoured without making the invariant
(one active year, no deactivation) bypassable; the service also whitelists the
mutable columns as a second line of defence.

The two dates are ``date``, not ``datetime``: a year is a calendar range, and
mixing naive and aware values on SQLite fails silently. The *ordering* of the
pair is not checked here: the service owns it, after merging a PATCH against
the stored row, so every inverted or empty range — on create, with both dates
in a PATCH, or with one date merged in — is the same 422
``invalid_date_range``.

Integer path parameters are bounded by ``SQLITE_INT_MAX`` for the same reason as
``app.schemas.subject``: Pydantic accepts unbounded ints but SQLite rejects
anything past 64 bits with ``OverflowError``, which would be a 500 instead of
the contract's 422.
"""

from __future__ import annotations

import datetime as dt
import re

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMBase

# "2026-2027" — exactly four digits, a hyphen, four digits.
NAME_PATTERN = re.compile(r"[0-9]{4}-[0-9]{4}")
NAME_MAX_LENGTH = 9
# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1

_EN_DASH = "\u2013"


def _normalise_name(value: object) -> object:
    """Trim, fold the en dash, then require the ``YYYY-YYYY`` shape."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    cleaned = cleaned.replace(_EN_DASH, "-")
    if not NAME_PATTERN.fullmatch(cleaned):
        raise ValueError("must be a school year like 2026-2027")
    return cleaned


class SchoolYearSummary(ORMBase):
    """One school year, exactly the columns the contract exposes."""

    id: int
    name: str
    start_date: dt.date
    end_date: dt.date
    is_active: bool
    created_at: dt.datetime
    updated_at: dt.datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


class SchoolYearCreateRequest(BaseModel):
    """Administrator-created year. It is created inactive; activation is separate."""

    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    start_date: dt.date
    end_date: dt.date

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, value: object) -> object:
        return _normalise_name(value)


class SchoolYearUpdateRequest(BaseModel):
    """Partial update; an omitted field is left alone.

    ``expected_updated_at`` is PROTOCOL's optimistic-concurrency token and is
    never persisted. ``is_active`` is deliberately absent: it is not a body
    field, so a PATCH cannot activate or deactivate a year.

    The range ordering is checked by the service against the merged row: only
    the service can see what a one-date patch will actually produce, and keeping
    the check in one place gives every inverted range the same problem code.
    """

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX_LENGTH)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    expected_updated_at: dt.datetime | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, value: object) -> object:
        return None if value is None else _normalise_name(value)
