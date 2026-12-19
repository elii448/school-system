"""``ledger_entries`` — the append-only journal a student's balance is summed from.

The table is a journal, not a balance sheet: every row is one immutable posting,
and a mistake is corrected by *appending* a mirrored reversal that points at the
original through ``reversal_of_id``. There is therefore no ``updated_at`` and no
service path that issues ``UPDATE`` or ``DELETE`` — the ledger's credibility
depends on that being structurally true, not merely conventional.

The sign convention is fixed at the boundary and stored as-is:

* ``charge``      positive (tuition ₱5,000.00 is ``500000``);
* ``payment``     **negative** (₱2,000.00 paid is ``-200000``);
* ``adjustment``  signed and non-zero (a discount is negative, a penalty positive).

The balance is ``SUM(amount_minor)`` over the *effective* rows, so a positive
balance means the student owes. Storing payments negative is what makes that one
sum work; subtracting payments again in a report would double-count them.

Three constraints are the contract's, restated here so the database enforces
them even against hand-written SQL:

* the four value ``CHECK``s (``entry_type``, ``amount_minor != 0``, and the two
  nullable enumerations);
* a **partial** unique receipt index, because only payments carry a number and
  many rows are legitimately ``NULL``;
* ``ux_ledger_charge_item``, the partial unique index F12 relies on to stop the
  same fee item being charged twice on one enrollment. Its predicate is
  reproduced verbatim: a malformed ``sqlite_where`` would silently become a
  global unique index and forbid the second charge altogether.

``fee_schedule_item_id`` and ``enrollment_id`` are **bare integers, not foreign
keys**, because the contract's DDL says so: F12 supplies them, existence is
checked by the posting service, and ``fee_schedule_service.item_in_use`` (which
predates this table) performs its own reference check. Adding a real FK here
would turn that pre-existing check-then-delete path into an unhandled
``IntegrityError``.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.config import utcnow
from app.database import Base

ENTRY_TYPES: tuple[str, ...] = ("charge", "payment", "adjustment")
PAYMENT_METHODS: tuple[str, ...] = ("cash", "check", "bank_transfer", "online")
ADJUSTMENT_REASONS: tuple[str, ...] = (
    "correction",
    "discount",
    "scholarship",
    "penalty",
    "writeoff",
    "refund",
)


class LedgerEntry(Base):
    """One immutable posting in the student ledger."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('charge', 'payment', 'adjustment')",
            name="ck_ledger_entries_entry_type",
        ),
        CheckConstraint("amount_minor != 0", name="ck_ledger_entries_amount_minor"),
        CheckConstraint(
            "payment_method IS NULL OR "
            "payment_method IN ('cash', 'check', 'bank_transfer', 'online')",
            name="ck_ledger_entries_payment_method",
        ),
        CheckConstraint(
            "adjustment_reason IS NULL OR adjustment_reason IN "
            "('correction', 'discount', 'scholarship', 'penalty', 'writeoff', 'refund')",
            name="ck_ledger_entries_adjustment_reason",
        ),
        # The one read path that matters: a student's journal for one year.
        Index("ix_ledger_entries_student_year", "student_id", "school_year_id"),
        # Receipt numbers are unique when present; the partial predicate is what
        # lets every non-payment row keep the number NULL.
        Index(
            "ux_ledger_entries_receipt_no",
            "receipt_no",
            unique=True,
            sqlite_where=text("receipt_no IS NOT NULL"),
        ),
        # F12's dedupe guard. Verbatim against the contract: one charge per
        # (enrollment, fee item). A reversal must therefore clear both columns.
        Index(
            "ux_ledger_charge_item",
            "enrollment_id",
            "fee_schedule_item_id",
            unique=True,
            sqlite_where=text(
                "entry_type = 'charge' AND enrollment_id IS NOT NULL "
                "AND fee_schedule_item_id IS NOT NULL"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), nullable=False)
    school_year_id: Mapped[int] = mapped_column(ForeignKey("school_years.id"), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(20), nullable=False)
    # Signed minor units: charge > 0, payment < 0, adjustment signed non-zero.
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # Bare integers, deliberately not FKs — see the module docstring.
    fee_schedule_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enrollment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Allocated once for a payment and never reused, not even after a void.
    receipt_no: Mapped[str | None] = mapped_column(String(20), nullable=True)
    payment_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reference_no: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_at: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    adjustment_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # NULL on an original posting; the id of the row this one reverses otherwise.
    reversal_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("ledger_entries.id"), nullable=True
    )
    posted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    posted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<LedgerEntry id={self.id} type={self.entry_type!r} "
            f"amount_minor={self.amount_minor} student={self.student_id}>"
        )
