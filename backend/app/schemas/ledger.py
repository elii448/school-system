"""Request/response contracts for ``/api/v1/ledger``.

These models are the OpenAPI contract; the frontend types are generated from
them. Three design points are deliberate:

* **A float in a money field is rejected, not rounded.** Pydantic's lax ``int``
  would happily accept ``5000.0``; ``_no_float`` runs before validation so the
  contract's "any float in a request body → 422" holds for ``5000.0`` as well as
  for ``1.5``. Booleans are rejected for the same reason.
* **The sign rules are body-level 422s.** ``amount_minor`` is bounded but not
  signed at the field level — the meaning depends on ``entry_type`` — so one
  model validator expresses "a charge is positive, a payment is positive on
  input and gets negated once at the boundary, an adjustment is signed and
  non-zero".
* **``paid_at`` is not defaulted here.** Defaulting it in the model would make
  the idempotency hash change at midnight and turn a legitimate replay into a
  409; the service defaults it at insert time instead.

Responses carry ``currency`` because PROTOCOL invariant 1 requires every
money-bearing response to say which currency its minor units belong to.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.config import settings
from app.schemas.common import ORMBase

# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
SQLITE_INT_MAX = 2**63 - 1
# PHP 1,000,000,000.00 in minor units. Far above any school fee and far below
# the point where SUM(amount_minor) can overflow SQLite's signed 64-bit integer,
# so an append-only journal cannot poison a balance with a handful of rows.
MAX_AMOUNT_MINOR = 100_000_000_000
DESCRIPTION_MAX_LENGTH = 500
REFERENCE_MAX_LENGTH = 120
REASON_MAX_LENGTH = 500

EntryType = Literal["charge", "payment", "adjustment"]
PaymentMethod = Literal["cash", "check", "bank_transfer", "online"]
AdjustmentReason = Literal["correction", "discount", "scholarship", "penalty", "writeoff", "refund"]


def _no_float(value: object) -> object:
    """Reject a fractional or float money value before Pydantic can coerce it."""
    if isinstance(value, (float, Decimal, bool)):
        raise ValueError("must be an integer minor-unit amount, never a float")
    return value


# Positive integer identifier: path/body ids, safe against negative and 64-bit overflow.
Identifier = Annotated[int, BeforeValidator(_no_float), Field(gt=0, le=SQLITE_INT_MAX)]
OptionalIdentifier = Annotated[
    int | None, BeforeValidator(_no_float), Field(default=None, gt=0, le=SQLITE_INT_MAX)
]
# Signed integer amount, bounded symmetrically. The sign is validated against
# ``entry_type`` below; the bound rejects both an oversized posting and the
# int64 minimum, whose negation is not representable (void would crash).
AmountMinor = Annotated[
    int,
    BeforeValidator(_no_float),
    Field(ge=-MAX_AMOUNT_MINOR, le=MAX_AMOUNT_MINOR),
]


def _clean_text(value: object, *, maximum: int) -> object:
    """Trim; a blank optional string becomes ``None`` so "absent" is unambiguous."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > maximum:
        raise ValueError(f"must be at most {maximum} characters")
    return cleaned


class LedgerEntryCreateRequest(BaseModel):
    """One posting. ``entry_type`` decides which optional fields are required."""

    model_config = ConfigDict(extra="forbid")

    student_id: Identifier
    school_year_id: Identifier
    entry_type: EntryType
    # Charge: positive. Payment: positive on input (stored negated). Adjustment: signed.
    amount_minor: AmountMinor
    description: str = Field(min_length=1, max_length=DESCRIPTION_MAX_LENGTH)
    fee_schedule_item_id: OptionalIdentifier = None
    enrollment_id: OptionalIdentifier = None
    payment_method: PaymentMethod | None = None
    reference_no: str | None = Field(default=None, max_length=REFERENCE_MAX_LENGTH)
    paid_at: dt.date | None = None
    adjustment_reason: AdjustmentReason | None = None

    @field_validator("description", mode="before")
    @classmethod
    def _description(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned

    @field_validator("reference_no", mode="before")
    @classmethod
    def _reference_no(cls, value: object) -> object:
        return _clean_text(value, maximum=REFERENCE_MAX_LENGTH)

    @model_validator(mode="after")
    def _check_sign_rules(self) -> LedgerEntryCreateRequest:
        if self.entry_type == "charge" and self.amount_minor <= 0:
            raise ValueError("a charge must be a positive amount")
        if self.entry_type == "payment":
            if self.amount_minor <= 0:
                raise ValueError("a payment must be a positive amount on input")
            if self.payment_method is None:
                raise ValueError("a payment requires payment_method")
        if self.entry_type == "adjustment":
            if self.amount_minor == 0:
                raise ValueError("an adjustment must be non-zero")
            if self.adjustment_reason is None:
                raise ValueError("an adjustment requires adjustment_reason")
        return self


class LedgerVoidRequest(BaseModel):
    """The reason is kept in the audit trail; the mirror carries the prefix only."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=REASON_MAX_LENGTH)

    @field_validator("reason", mode="before")
    @classmethod
    def _reason(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class LedgerEntryResponse(ORMBase):
    """One journal row, exactly the stored columns plus the currency marker."""

    id: int
    student_id: int
    school_year_id: int
    entry_type: EntryType
    amount_minor: int
    description: str
    fee_schedule_item_id: int | None
    enrollment_id: int | None
    receipt_no: str | None
    payment_method: PaymentMethod | None
    reference_no: str | None
    paid_at: dt.date | None
    adjustment_reason: AdjustmentReason | None
    reversal_of_id: int | None
    posted_by: int | None
    posted_at: dt.datetime
    created_at: dt.datetime
    currency: str = Field(default_factory=lambda: settings.currency)

    @field_validator("posted_at", "created_at")
    @classmethod
    def _utc(cls, value: dt.datetime) -> dt.datetime:
        """SQLite returns naive datetimes; the wire contract is UTC-aware."""
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


class BalanceResponse(BaseModel):
    """The signed per-type sums over the effective rows. Never clamped to zero."""

    student_id: int
    # ``None`` when the caller asked for the student's balance across all years.
    school_year_id: int | None
    charges_minor: int
    payments_minor: int
    adjustments_minor: int
    balance_minor: int
    currency: str
    # ``True`` when nothing has been charged yet, so the desk can prompt for F12.
    unbilled: bool
    as_of: dt.datetime
