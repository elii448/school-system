"""``fee_schedules`` and ``fee_schedule_items`` — the price list per year and level.

A schedule is a **line-item** price list, not a single rate column: one row per
``(school_year_id, level_id)`` with an ordered set of categorised items, so a
tuition line, a laboratory line and a miscellaneous line coexist under one
header and a finer structure can grow later without redefining what a rate
means.

Two deliberate omissions:

* **No totals column.** ``tuition_minor``/``misc_minor``/``lab_minor``/
  ``other_minor``/``total_minor`` are recomputed from the items on every read
  (``fee_schedule_service``'s single aggregate query). A stored total can drift
  from the rows it summarises, and a price list that disagrees with itself is
  worse than a slow read.
* **No ORM ``relationship()``.** An async session lazy-loads on first attribute
  access and raises ``MissingGreenlet``; every read here goes through an explicit
  join or an explicit item select instead.

``amount_minor`` is a non-negative integer in the currency's minor unit — never a
float, never a Decimal. Discounts are adjustment entries on the ledger (F11), not
negative fee items, so the schedule stays a price list.

``fee_schedule_items.fee_schedule_id`` is ``ON DELETE CASCADE``: deleting a
schedule row takes its items with it at the database level (verified in
``tests/test_fee_schedules.py`` against the ``foreign_keys=ON`` pragma). The API
does not offer a schedule delete; the constraint exists so the row cannot be
orphaned by maintenance or a future feature.
"""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin

# The four fixed categories. A CHECK, not a lookup table: the PRD fixes them.
CATEGORY_VALUES: tuple[str, ...] = ("tuition", "misc", "lab", "other")
MAX_DESCRIPTION_LENGTH = 120


class FeeSchedule(TimestampMixin, Base):
    """One price list for one level in one school year."""

    __tablename__ = "fee_schedules"
    __table_args__ = (
        # Real UNIQUE so a concurrent duplicate create fails at the database,
        # not only in the service's pre-check.
        UniqueConstraint(
            "school_year_id",
            "level_id",
            name="uq_fee_schedules_year_level",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    school_year_id: Mapped[int] = mapped_column(ForeignKey("school_years.id"), nullable=False)
    level_id: Mapped[int] = mapped_column(ForeignKey("levels.id"), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<FeeSchedule id={self.id} year={self.school_year_id} level={self.level_id}>"


class FeeScheduleItem(TimestampMixin, Base):
    """One priced line on a schedule."""

    __tablename__ = "fee_schedule_items"
    __table_args__ = (
        CheckConstraint(
            "category IN ('tuition', 'misc', 'lab', 'other')",
            name="ck_fee_items_category",
        ),
        CheckConstraint("amount_minor >= 0", name="ck_fee_items_amount_minor"),
        Index("ix_fee_items_schedule", "fee_schedule_id", "sort_order"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fee_schedule_id: Mapped[int] = mapped_column(
        ForeignKey("fee_schedules.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str] = mapped_column(String(MAX_DESCRIPTION_LENGTH), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<FeeScheduleItem id={self.id} category={self.category!r} "
            f"amount_minor={self.amount_minor}>"
        )
