"""``grades`` — one number per subject per enrollment, and nothing else.

The PRD defers report cards, so this table deliberately has no term, no
components (quiz/assignment/exam) and no weighting: those are card concerns and
adding them now would make every later back-fill ambiguous. One row is one
*result*, keyed by the pair that identifies it, so re-recording a subject is a
correction of the same row rather than a second history row. The audit log is the
history of edits; this table is the current truth.

Two shapes here are contract, not preference. ``UNIQUE (enrollment_id,
subject_id)`` is a real table constraint, because an application-only check lets
two concurrent batches write two grades for one subject. ``school_year_id`` is
denormalised and copied from the enrollment at write time: an enrollment's year
can never change, so the copy cannot drift, and reporting ("every grade in
2026-2027") stops needing a three-way join.

``grade`` is ``NUMERIC(5, 2)`` rather than the contract's ``NUMERIC(4, 2)``:
``(4, 2)`` cannot hold ``100.00``, which the contract's own 0-100 range allows.
``levels.passing_grade`` was widened for exactly this reason in F04, and the two
columns are compared with each other.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.config import utcnow
from app.database import Base, TimestampMixin

# ``remarks`` is an enum, never free text: a narrative remark would be a report
# card field and the PRD defers those.
REMARK_VALUES: tuple[str, ...] = ("passed", "failed", "incomplete")


class Grade(TimestampMixin, Base):
    __tablename__ = "grades"
    __table_args__ = (
        CheckConstraint("grade >= 0 AND grade <= 100", name="ck_grades_range"),
        CheckConstraint(
            "remarks IS NULL OR remarks IN ('passed', 'failed', 'incomplete')",
            name="ck_grades_remarks",
        ),
        # The real arbiter of "one grade per subject per enrollment": a
        # concurrent pair of batches cannot both win.
        UniqueConstraint("enrollment_id", "subject_id", name="ux_grades_enrollment_subject"),
        # Reporting reads, by year and subject. Kept verbatim (name and column
        # order) because it is contract.
        Index("ix_grades_student_year", "school_year_id", "subject_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"), nullable=False)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"), nullable=False)
    # Copied from the enrollment once, at write time; never updated afterwards.
    school_year_id: Mapped[int] = mapped_column(ForeignKey("school_years.id"), nullable=False)
    grade: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    remarks: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # NULL means "recorded by a process", never "no one"; the registrar's id
    # replaces it on the next correction.
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    recorded_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<Grade id={self.id} enrollment={self.enrollment_id} "
            f"subject={self.subject_id} grade={self.grade}>"
        )
