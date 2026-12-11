"""``status_events`` — one append-only progression decision per student per year.

The school decides promotion, retention, graduation and transfers *by hand*, so
this table records a decision rather than computing one: there is no algorithm
here, no ranking and no merit rule. Four shapes are contract, not preference:

* **Append-only.** No ``updated_at`` and no update/delete endpoint. A wrong
  decision is corrected by a decision for a later year (or a documented manual
  fix), never by editing this row — which is why the module deliberately does not
  use ``TimestampMixin``.
* **One decision per pair.** ``UNIQUE (student_id, school_year_id)`` is a real
  table constraint: an application-only check lets two concurrent requests write
  two contradictory decisions for one year.
* **The levels are derived.** ``from_level_id``/``to_level_id`` are copied from
  the year's enrollment and the level ladder at write time; the request body may
  carry them but they are ignored, because accepting them would let the API
  record a progression that never happened. ``transferred_in`` is the one
  asymmetric case: ``from_level_id`` is NULL.
* **The actor is recorded, not the authority.** ``decided_by`` plus the audit log
  preserves who decided while the PRD's open question ("who may decide") stays
  open, so an approval step can be layered on later without a schema change.

``effective_date`` is a ``DATE`` for the same reason ``enrollments.enrollment_date``
is: a decision takes effect on a school day, and a datetime would make "inside the
school year" depend on a clock.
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
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.config import utcnow
from app.database import Base

DECISION_VALUES: tuple[str, ...] = (
    "promoted",
    "retained",
    "graduated",
    "transferred_out",
    "transferred_in",
)


class StatusEvent(Base):
    """One progression/transfer decision for one student in one school year."""

    __tablename__ = "status_events"
    __table_args__ = (
        # The contract's CHECK: exactly the five decisions, so an arbitrary value
        # is a database error rather than a silently-accepted row.
        CheckConstraint(
            "decision IN ('promoted', 'retained', 'graduated', 'transferred_out', "
            "'transferred_in')",
            name="ck_status_events_decision",
        ),
        # The real arbiter of "one decision per student per year": a concurrent
        # pair of requests cannot both win.
        UniqueConstraint("student_id", "school_year_id", name="ux_status_events_student_year"),
        # "This student's history" and "everyone decided in this year".
        Index("ix_status_events_student", "student_id", "school_year_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), nullable=False)
    school_year_id: Mapped[int] = mapped_column(ForeignKey("school_years.id"), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    # The level the student leaves (NULL for a transfer in) and moves to (NULL for
    # graduation and a transfer out). Both are derived, never client-supplied.
    from_level_id: Mapped[int | None] = mapped_column(ForeignKey("levels.id"), nullable=True)
    to_level_id: Mapped[int | None] = mapped_column(ForeignKey("levels.id"), nullable=True)
    effective_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # NULL means "recorded by a process", never "no one"; every HTTP write sets it.
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # The only timestamp: the record of when the row was written, not of the event.
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<StatusEvent id={self.id} student={self.student_id} "
            f"year={self.school_year_id} decision={self.decision!r}>"
        )
