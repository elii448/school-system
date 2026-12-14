"""``school_years`` — the annual period that scopes every other record.

Exactly one year is active at a time, so the enrollment desk, the ledger and
grading never ask which year they are working in. That invariant is enforced by
the database, not by application checks: ``ux_school_years_active`` is a
**partial** unique index over ``is_active`` with ``WHERE is_active = 1``. A plain
``unique=True`` on the column would permit only one *inactive* year too, and a
school needs several historical years at once.

There is no ``term``/``semester``/``period`` column. Terms arrive later as a
nullable ``term_id`` on the records that need them, so a year never has to be
redefined when that happens. Nothing here is ever hard-deleted: a year other
records point at must keep existing, and there is no "deactivate" endpoint —
changing the active year means activating another one.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import Boolean, Date, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin


class SchoolYear(TimestampMixin, Base):
    __tablename__ = "school_years"
    __table_args__ = (
        # Partial: many inactive rows are legal, a second active row is not.
        Index(
            "ux_school_years_active",
            "is_active",
            unique=True,
            sqlite_where=text("is_active = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # "2026-2027" is 9 characters; the en dash form is normalised to a hyphen.
    name: Mapped[str] = mapped_column(String(9), nullable=False, unique=True)
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    end_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<SchoolYear id={self.id} name={self.name!r} active={self.is_active}>"
