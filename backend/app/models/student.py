"""``students`` — the single record every later feature hangs off.

The registrar enters a student once; enrollment, grades and the ledger all point
back at this row. Two consequences shape the table:

* **Nothing here is ever hard-deleted.** ``is_active`` is the soft delete, and a
  deactivated student keeps its number and its history. ``student_no`` is
  therefore ``UNIQUE`` across the whole table — a number is never reused, not
  even for an inactive student.
* **Search happens on enrollment day**, so the two lookups are indexed: the
  ordering index is on the raw ``(last_name, first_name)`` columns, while name
  matching uses ``lower(...)`` in the query and deliberately does *not* rely on
  SQLite's ``NOCASE`` collation (ASCII-only). ``ix_students_birth`` backs the
  birth-date part of the duplicate check.

There is no student login and no ``user_id`` here: a student is never a
``users`` row. ``created_by`` records the staff member who entered the student,
which is nullable because later imports may not have an actor.

Names are stored trimmed and in their original case; the case-folded comparison
is done by the service's duplicate query, not by a collation on the column.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin

SEX_VALUES: tuple[str, ...] = ("male", "female")


class Student(TimestampMixin, Base):
    __tablename__ = "students"
    __table_args__ = (
        # The contract's CHECK: a student is male or female, nothing else.
        CheckConstraint("sex IN ('male', 'female')", name="ck_students_sex"),
        # Ordering (last_name, first_name, id) and the birth-date lookup.
        Index("ix_students_last_first", "last_name", "first_name"),
        Index("ix_students_birth", "birth_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # "YYYY-NNNN" when generated; an explicit registrar-supplied value is kept
    # verbatim. UNIQUE for the whole table: numbers are never reused.
    student_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    first_name: Mapped[str] = mapped_column(String(80), nullable=False)
    middle_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_name: Mapped[str] = mapped_column(String(80), nullable=False)
    suffix: Mapped[str | None] = mapped_column(String(80), nullable=True)
    sex: Mapped[str] = mapped_column(String(6), nullable=False)
    birth_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    guardian_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Free-form: a phone number, a messenger handle or "c/o grandmother".
    guardian_contact: Mapped[str | None] = mapped_column(String(40), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("1")
    )
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    @property
    def full_name(self) -> str:
        """``First [Middle] Last [Suffix]`` — the name the duplicate warning shows."""
        parts = (self.first_name, self.middle_name, self.last_name, self.suffix)
        return " ".join(part for part in parts if part)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Student id={self.id} student_no={self.student_no!r} active={self.is_active}>"
