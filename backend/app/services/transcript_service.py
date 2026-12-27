"""The derived transcript of records — read-only, computed per request.

Nothing here is stored: the transcript is a read model over facts other features
already own, and the derivation rules are the contract's. Four of them shape this
module:

* **One year per enrollment row, ever.** A student who dropped and re-enrolled in
  the same year keeps both rows, because the history is the point; they are
  ordered by the school year's ``start_date`` (ids are insertion order, and a
  later year's row can be written first) with the enrollment id as the tie-break
  inside a year.
* **A year that has a decision but no enrollment is rendered, not dropped.**
  Its placement fields are ``null`` — the event names a decision, not a section,
  and inventing one would be filling a gap the records do not have.
* **Grades belong to an enrollment, never to a year.** The grade query is keyed
  on ``enrollment_id``; keyed on the year it would leak a dropped row's results
  into the re-enrolled row's list.
* **``average`` is a Python mean of ``Decimal`` values**, excluding
  ``remark = 'incomplete'`` and rounded ``ROUND_HALF_UP``. SQL ``AVG`` is never
  used: it returns a float, and ``round()``/``quantize`` default to banker's
  rounding, which would turn 80.005 into 80.00.

The whole document is five statements — the student lookup, the active year, the
year spine, the decisions and the grades — and then pure Python. Nothing walks the
years and re-queries inside the loop.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.errors import NotFound
from app.models.enrollment import Enrollment
from app.models.grade import Grade
from app.models.level import Level
from app.models.school_year import SchoolYear
from app.models.section import Section
from app.models.status_event import StatusEvent
from app.models.student import Student
from app.models.subject import Subject
from app.schemas.enrollment import EnrollmentStatus
from app.schemas.grade import Remark, as_decimal
from app.schemas.status_event import Decision
from app.schemas.student import Sex
from app.schemas.transcript import (
    OverallStatus,
    Transcript,
    TranscriptStudent,
    TranscriptSubject,
    TranscriptYear,
)

CENT = Decimal("0.01")


def _average(grades: list[Grade]) -> Decimal | None:
    """The mean of the gradeable results, half-up to two decimals.

    An ``incomplete`` result is excluded here but still listed by the caller: the
    transcript shows the record, and "no average yet" is a null, not a zero.
    """
    values = [as_decimal(row.grade) for row in grades if row.remarks != "incomplete"]
    if not values:
        return None
    mean = sum(values, Decimal("0")) / len(values)
    return mean.quantize(CENT, rounding=ROUND_HALF_UP)


def _overall_status(
    *,
    any_graduated: bool,
    latest_decision: str | None,
    enrolled_in_active_year: bool,
    has_enrollments: bool,
) -> OverallStatus:
    """The contract's ladder, first match wins.

    ``no_record`` describes a student with no enrollment rows at all — not one
    whose history is only a decision — and it sits after the two facts that can
    outlive the rows. ``inactive`` is the catch-all: a student who exists and has
    history but is neither graduated, transferred out, nor enrolled today.
    """
    if any_graduated:
        return "graduated"
    if latest_decision == "transferred_out":
        return "transferred_out"
    if enrolled_in_active_year:
        return "enrolled"
    if not has_enrollments:
        return "no_record"
    return "inactive"


def _decision_fields(
    event: StatusEvent | None,
) -> tuple[Decision | None, dt.date | None, str | None]:
    """The decision columns for one year, or three nulls when there is none."""
    if event is None:
        return None, None, None
    return cast("Decision", event.decision), event.effective_date, event.notes


async def build_transcript(db: AsyncSession, *, student_id: int) -> Transcript:
    """Assemble one student's transcript, or 404 when the id names no student.

    A deactivated (soft-deleted) student is still readable: the row exists, and
    its history is exactly what a transcript is for.
    """
    student = await db.get(Student, student_id)
    if student is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")

    # At most one row: ux_school_years_active is a partial unique index.
    active_year_id = (
        await db.execute(select(SchoolYear.id).where(SchoolYear.is_active.is_(True)).limit(1))
    ).scalar_one_or_none()

    # The year spine: one row per enrollment, names joined, oldest year first.
    spine = (
        await db.execute(
            select(Enrollment, SchoolYear, Level, Section)
            .join(SchoolYear, SchoolYear.id == Enrollment.school_year_id)
            .join(Level, Level.id == Enrollment.level_id)
            .outerjoin(Section, Section.id == Enrollment.section_id)
            .where(Enrollment.student_id == student_id)
            .order_by(SchoolYear.start_date, SchoolYear.id, Enrollment.id)
        )
    ).all()

    # The decisions, with their year so a decision-only year can name itself.
    event_rows = (
        await db.execute(
            select(StatusEvent, SchoolYear)
            .join(SchoolYear, SchoolYear.id == StatusEvent.school_year_id)
            .where(StatusEvent.student_id == student_id)
            .order_by(SchoolYear.start_date, StatusEvent.id)
        )
    ).all()

    enrollment_ids = [enrollment.id for enrollment, _year, _level, _section in spine]
    grade_rows = (
        (
            await db.execute(
                select(Grade, Subject.code, Subject.name)
                .join(Subject, Subject.id == Grade.subject_id)
                .where(Grade.enrollment_id.in_(enrollment_ids))
                .order_by(Subject.code, Grade.id)
            )
        ).all()
        if enrollment_ids
        else []
    )

    subjects_by_enrollment: dict[int, list[TranscriptSubject]] = defaultdict(list)
    grades_by_enrollment: dict[int, list[Grade]] = defaultdict(list)
    for grade, code, name in grade_rows:
        subjects_by_enrollment[grade.enrollment_id].append(
            TranscriptSubject(
                subject_id=grade.subject_id,
                code=code,
                name=name,
                grade=float(as_decimal(grade.grade)),
                remarks=cast("Remark | None", grade.remarks),
            )
        )
        grades_by_enrollment[grade.enrollment_id].append(grade)

    events_by_year = {event.school_year_id: event for event, _year in event_rows}

    # (start_date, school_year_id, enrollment_id, row) — sorted once below.
    ordered: list[tuple[dt.date, int, int, TranscriptYear]] = []
    for enrollment, year, level, section in spine:
        decision, decision_date, decision_notes = _decision_fields(events_by_year.get(year.id))
        average = _average(grades_by_enrollment.get(enrollment.id, []))
        ordered.append(
            (
                year.start_date,
                year.id,
                enrollment.id,
                TranscriptYear(
                    school_year_id=year.id,
                    school_year_name=year.name,
                    level_id=level.id,
                    level_name=level.name,
                    section_id=section.id if section is not None else None,
                    section_name=section.name if section is not None else None,
                    enrollment_status=cast("EnrollmentStatus", enrollment.status),
                    subjects=subjects_by_enrollment.get(enrollment.id, []),
                    average=float(average) if average is not None else None,
                    decision=decision,
                    decision_date=decision_date,
                    decision_notes=decision_notes,
                ),
            )
        )

    # A decision-only year: rendered with a null placement, never dropped. The
    # sentinel 0 keeps it first inside its own year rather than at a random index.
    enrolled_year_ids = {year.id for _enrollment, year, _level, _section in spine}
    for event, year in event_rows:
        if year.id in enrolled_year_ids:
            continue
        decision, decision_date, decision_notes = _decision_fields(event)
        ordered.append(
            (
                year.start_date,
                year.id,
                0,
                TranscriptYear(
                    school_year_id=year.id,
                    school_year_name=year.name,
                    level_id=None,
                    level_name=None,
                    section_id=None,
                    section_name=None,
                    enrollment_status=None,
                    subjects=[],
                    average=None,
                    decision=decision,
                    decision_date=decision_date,
                    decision_notes=decision_notes,
                ),
            )
        )

    ordered.sort(key=lambda row: (row[0], row[1], row[2]))

    any_graduated = any(event.decision == "graduated" for event, _year in event_rows)
    latest_decision = event_rows[-1][0].decision if event_rows else None
    enrolled_in_active_year = active_year_id is not None and any(
        enrollment.status == "enrolled" and enrollment.school_year_id == active_year_id
        for enrollment, _year, _level, _section in spine
    )

    return Transcript(
        student=TranscriptStudent(
            id=student.id,
            student_no=student.student_no,
            full_name=student.full_name,
            sex=cast("Sex", student.sex),
            birth_date=student.birth_date,
        ),
        years=[row[3] for row in ordered],
        overall_status=_overall_status(
            any_graduated=any_graduated,
            latest_decision=latest_decision,
            enrolled_in_active_year=enrolled_in_active_year,
            has_enrollments=bool(spine),
        ),
        generated_at=settings.now(),
    )
