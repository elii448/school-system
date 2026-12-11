"""``enrollments`` — the registrar's placement of one student in one school year.

This row is the hinge every accounting, grading and reporting feature hangs off,
so the invariant is enforced by the database rather than by the form that writes
it: at most one ``status = 'enrolled'`` row per ``(student_id, school_year_id)``.
That is a **partial** unique index (``ux_enrollments_active``), not a plain
``unique=True`` on the pair — a plain unique index would also forbid re-enrolling
a student after a drop, while the history is kept as separate rows with statuses.

Nothing is ever hard-deleted here. ``dropped``, ``transferred_out`` and
``completed`` are history; a status change appends its reason to ``notes``
instead of overwriting the previous one, while a placement edit sets the note.

``enrollment_date`` is a ``DATE``, not a datetime: a school day is a calendar
fact, and storing a datetime would make the "inside the school year" comparison
depend on a clock. ``student_name`` is deliberately **not** a column — it is
derived by joining ``students`` at read time, so a corrected name never has to be
back-filled into enrollment rows.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin

STATUS_VALUES: tuple[str, ...] = ("enrolled", "dropped", "transferred_out", "completed")


class Enrollment(TimestampMixin, Base):
    __tablename__ = "enrollments"
    __table_args__ = (
        # The contract's CHECK: exactly the four statuses the state machine knows.
        CheckConstraint(
            "status IN ('enrolled', 'dropped', 'transferred_out', 'completed')",
            name="ck_enrollments_status",
        ),
        # The invariant. ``sqlite_where`` must stay verbatim: a malformed predicate
        # silently produces a *global* unique index and re-enrollment becomes
        # impossible everywhere.
        Index(
            "ux_enrollments_active",
            "student_id",
            "school_year_id",
            unique=True,
            sqlite_where=text("status = 'enrolled'"),
        ),
        # Enrollment-week reads: "who is in this year/level" and "this student's history".
        Index("ix_enrollments_year", "school_year_id", "level_id"),
        Index("ix_enrollments_student", "student_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), nullable=False)
    school_year_id: Mapped[int] = mapped_column(ForeignKey("school_years.id"), nullable=False)
    level_id: Mapped[int] = mapped_column(ForeignKey("levels.id"), nullable=False)
    # NULL means "placement pending": the student is enrolled in the year but the
    # registrar has not picked a section yet.
    section_id: Mapped[int | None] = mapped_column(ForeignKey("sections.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    enrollment_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    # Accumulates one line per status change; never rewritten.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    enrolled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<Enrollment id={self.id} student={self.student_id} "
            f"year={self.school_year_id} status={self.status!r}>"
        )
