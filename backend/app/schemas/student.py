"""Request/response contracts for ``/api/v1/students``.

The list and the detail are deliberately different models. ``StudentSummary`` is
what a search result shows — names, number, sex, birth date, activity — and it
must not carry the guardian's contact details: a list runs on enrollment day in
front of whoever is at the desk, and the contact is the detail view's business.
``StudentDetail`` adds ``address``, the guardian fields and ``created_by``.

Input is normalised before it is validated. Names are trimmed and must survive
trimming (1–80 characters); an empty ``middle_name`` or ``suffix`` becomes
``null`` rather than an empty string, so "no middle name" has exactly one
representation. ``student_no`` is optional: omitting it means "generate one".
``allow_duplicate`` is an explicit acknowledgement of the duplicate warning, not
a validation rule.

``birth_date`` is bounded at both ends in one validator: not before 1900, not in
the future. Both are body failures (422), not conflicts.

Integer path parameters are bounded by ``SQLITE_INT_MAX`` for the same reason as
``app.schemas.subject``: Pydantic accepts unbounded ints but SQLite rejects
anything past 64 bits with ``OverflowError``, which would be a 500 instead of the
contract's 422.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, field_validator

from app.config import utcnow
from app.schemas.common import ORMBase

NAME_MAX_LENGTH = 80
ADDRESS_MAX_LENGTH = 300
GUARDIAN_NAME_MAX_LENGTH = 200
GUARDIAN_CONTACT_MAX_LENGTH = 40
STUDENT_NO_MAX_LENGTH = 32
BIRTH_DATE_MIN = dt.date(1900, 1, 1)
# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1

Sex = Literal["male", "female"]


def _clean_name(value: object) -> object:
    """Trim a required name and refuse one that is blank after trimming."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    if len(cleaned) > NAME_MAX_LENGTH:
        raise ValueError(f"must be at most {NAME_MAX_LENGTH} characters")
    return cleaned


def _clean_optional(value: object, *, maximum: int) -> object:
    """Trim an optional text field; blank becomes ``null``, never ``""``."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > maximum:
        raise ValueError(f"must be at most {maximum} characters")
    return cleaned


def _check_birth_date(value: dt.date) -> dt.date:
    """A student is born between 1900 and today; the future is not a typo."""
    if value < BIRTH_DATE_MIN:
        raise ValueError("must not be before 1900-01-01")
    if value > utcnow().date():
        raise ValueError("must not be in the future")
    return value


class StudentSummary(ORMBase):
    """One row of a student list. No guardian contact, no address."""

    id: int
    student_no: str
    first_name: str
    middle_name: str | None
    last_name: str
    suffix: str | None
    full_name: str
    sex: Sex
    birth_date: dt.date
    is_active: bool
    created_at: dt.datetime
    updated_at: dt.datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


class StudentDetail(StudentSummary):
    """One student with the fields the desk only needs on the detail screen."""

    address: str | None
    guardian_name: str | None
    guardian_contact: str | None
    created_by: int | None


class StudentCreateRequest(BaseModel):
    """Registrar-created student; ``student_no`` omitted means "generate"."""

    first_name: str
    last_name: str
    middle_name: str | None = None
    suffix: str | None = None
    sex: Sex
    birth_date: dt.date
    address: str | None = None
    guardian_name: str | None = None
    guardian_contact: str | None = None
    student_no: str | None = None
    allow_duplicate: bool = False

    @field_validator("first_name", "last_name", mode="before")
    @classmethod
    def _names(cls, value: object) -> object:
        return _clean_name(value)

    @field_validator("middle_name", "suffix", mode="before")
    @classmethod
    def _optional_names(cls, value: object) -> object:
        return _clean_optional(value, maximum=NAME_MAX_LENGTH)

    @field_validator("address", mode="before")
    @classmethod
    def _address(cls, value: object) -> object:
        return _clean_optional(value, maximum=ADDRESS_MAX_LENGTH)

    @field_validator("guardian_name", mode="before")
    @classmethod
    def _guardian_name(cls, value: object) -> object:
        return _clean_optional(value, maximum=GUARDIAN_NAME_MAX_LENGTH)

    @field_validator("guardian_contact", mode="before")
    @classmethod
    def _guardian_contact(cls, value: object) -> object:
        return _clean_optional(value, maximum=GUARDIAN_CONTACT_MAX_LENGTH)

    @field_validator("student_no", mode="before")
    @classmethod
    def _student_no(cls, value: object) -> object:
        return _clean_optional(value, maximum=STUDENT_NO_MAX_LENGTH)

    @field_validator("birth_date")
    @classmethod
    def _birth_date(cls, value: dt.date) -> dt.date:
        return _check_birth_date(value)


class StudentUpdateRequest(BaseModel):
    """Partial update; an omitted field is left alone.

    ``student_no`` and ``created_by`` are deliberately absent: the identifier is
    minted once and never edited, and the actor is a record of who created the
    row, not something a later registrar may reassign. ``is_active`` is how the
    soft delete happens — there is no DELETE route.
    """

    first_name: str | None = None
    last_name: str | None = None
    middle_name: str | None = None
    suffix: str | None = None
    sex: Sex | None = None
    birth_date: dt.date | None = None
    address: str | None = None
    guardian_name: str | None = None
    guardian_contact: str | None = None
    is_active: bool | None = None
    expected_updated_at: dt.datetime | None = None

    @field_validator("first_name", "last_name", mode="before")
    @classmethod
    def _names(cls, value: object) -> object:
        return None if value is None else _clean_name(value)

    @field_validator("middle_name", "suffix", mode="before")
    @classmethod
    def _optional_names(cls, value: object) -> object:
        return _clean_optional(value, maximum=NAME_MAX_LENGTH)

    @field_validator("address", mode="before")
    @classmethod
    def _address(cls, value: object) -> object:
        return _clean_optional(value, maximum=ADDRESS_MAX_LENGTH)

    @field_validator("guardian_name", mode="before")
    @classmethod
    def _guardian_name(cls, value: object) -> object:
        return _clean_optional(value, maximum=GUARDIAN_NAME_MAX_LENGTH)

    @field_validator("guardian_contact", mode="before")
    @classmethod
    def _guardian_contact(cls, value: object) -> object:
        return _clean_optional(value, maximum=GUARDIAN_CONTACT_MAX_LENGTH)

    @field_validator("birth_date")
    @classmethod
    def _birth_date(cls, value: dt.date | None) -> dt.date | None:
        return None if value is None else _check_birth_date(value)
