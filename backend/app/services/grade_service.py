"""The gradebook: a batch upsert per enrollment, plus the two read lists.

The write is a **full batch for one enrollment** and it is idempotent. Three
rules make that safe:

* every entry is validated (known subject, one subject per batch, two decimals)
  *before* a single row is touched, so a rejected batch writes nothing;
* an entry whose stored grade and remarks already match is left completely
  alone — no ``UPDATE``, no new ``recorded_at`` — which is what makes a repeated
  ``PUT`` a no-op rather than a rewrite;
* subjects omitted from ``entries`` are never deleted. "Full batch" describes the
  unit of atomicity, not the set of rows in the table.

``remarks`` is derived from the *enrollment's* level, not the subject's: the
level is where the school keeps its passing grade, and it is read once per batch
rather than per entry. All arithmetic is ``Decimal`` with an exact two-decimal
scale (see ``schemas.grade.as_decimal``); comparing a float against ``75`` would
flip ``74.99`` across the threshold.

One batch produces one audit row, because one batch is one registrar action on
one enrollment. A batch that changes nothing produces none, so the log records
edits rather than attempts.

The subject's code and name are joined for the response but never stored on the
row: a renamed subject must not leave a stale denominator on a transcript. The
list endpoints page over ``Grade`` alone and then fetch the page's subjects in
one extra select, so a page of 100 rows is two statements rather than 101.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.config import settings
from app.errors import Conflict, NotFound, ValidationFailed
from app.models.enrollment import Enrollment
from app.models.grade import Grade
from app.models.level import Level
from app.models.student import Student
from app.models.subject import Subject
from app.models.user import User
from app.pagination import Page, PageParams, paginate
from app.schemas.grade import GradeBatchResult, GradeEntry, GradeOut, Remark, as_decimal

# Level's own default, used only if a level row has vanished (it cannot: the
# enrollment's FK still points at it).
FALLBACK_PASSING_GRADE = Decimal("75.00")


def _derive_remarks(grade: Decimal, passing_grade: Decimal) -> Remark:
    """``passed`` at or above the level's threshold, ``failed`` below it."""
    return "passed" if grade >= passing_grade else "failed"


def _snapshot(row: Grade) -> dict[str, Any]:
    """The auditable part of one grade row; ``str`` keeps the scale readable."""
    return {"grade": str(as_decimal(row.grade)), "remarks": row.remarks}


def _grade_out(row: Grade, subject: Subject) -> GradeOut:
    """One response row, built explicitly because two fields come from a join."""
    return GradeOut(
        id=row.id,
        enrollment_id=row.enrollment_id,
        subject_id=row.subject_id,
        subject_code=subject.code,
        subject_name=subject.name,
        school_year_id=row.school_year_id,
        grade=float(as_decimal(row.grade)),
        remarks=cast("Remark | None", row.remarks),
        recorded_by=row.recorded_by,
        recorded_at=row.recorded_at,
    )


def _reject_duplicate_subjects(entries: list[GradeEntry]) -> None:
    """Two values for one ``(enrollment, subject)`` key cannot both be the grade.

    Raised with the index of the *second* occurrence, which is the entry the
    caller has to look at.
    """
    seen: set[int] = set()
    for index, entry in enumerate(entries):
        if entry.subject_id in seen:
            raise ValidationFailed(
                f"Entry {index} repeats subject {entry.subject_id}",
                code="duplicate_subject_id",
                errors=[
                    {
                        "loc": ["body", "entries", index, "subject_id"],
                        "type": "duplicate_subject_id",
                        "entry_index": index,
                        "message": f"Subject {entry.subject_id} appears more than once",
                    }
                ],
                extra={"entry_index": index},
            )
        seen.add(entry.subject_id)


async def _reject_unknown_subjects(db: AsyncSession, entries: list[GradeEntry]) -> None:
    """One select for the whole batch; the first unknown entry is the error."""
    wanted = {entry.subject_id for entry in entries}
    found = set((await db.execute(select(Subject.id).where(Subject.id.in_(wanted)))).scalars())
    for index, entry in enumerate(entries):
        if entry.subject_id in found:
            continue
        message = f"Subject {entry.subject_id} does not exist"
        raise ValidationFailed(
            f"Entry {index}: {message}",
            code="unknown_subject",
            errors=[
                {
                    "loc": ["body", "entries", index, "subject_id"],
                    "type": "unknown_subject",
                    "entry_index": index,
                    "message": message,
                }
            ],
            extra={"entry_index": index},
        )


async def _passing_grade(db: AsyncSession, enrollment: Enrollment) -> Decimal:
    """The enrollment's level threshold, or the school default if it is gone."""
    level = await db.get(Level, enrollment.level_id)
    if level is None:  # pragma: no cover - the FK keeps this unreachable
        return FALLBACK_PASSING_GRADE
    return as_decimal(level.passing_grade)


async def put_enrollment_grades(
    db: AsyncSession,
    *,
    actor: User,
    enrollment_id: int,
    entries: list[GradeEntry],
) -> GradeBatchResult:
    """Upsert one batch of grades for one enrollment; one audit row if changed."""
    enrollment = await db.get(Enrollment, enrollment_id)
    if enrollment is None:
        raise NotFound(f"Enrollment {enrollment_id} does not exist", code="enrollment_not_found")

    _reject_duplicate_subjects(entries)
    await _reject_unknown_subjects(db, entries)

    passing_grade = await _passing_grade(db, enrollment)
    wanted: dict[int, tuple[Decimal, str]] = {
        entry.subject_id: (
            as_decimal(entry.grade),
            entry.remarks or _derive_remarks(as_decimal(entry.grade), passing_grade),
        )
        for entry in entries
    }

    subject_ids = set(wanted)
    existing = {
        row.subject_id: row
        for row in (
            await db.execute(
                select(Grade).where(
                    Grade.enrollment_id == enrollment_id,
                    Grade.subject_id.in_(subject_ids),
                )
            )
        )
        .scalars()
        .all()
    }

    changed: dict[int, dict[str, Any]] = {}
    now = settings.now()
    try:
        for entry in entries:
            grade_value, remarks = wanted[entry.subject_id]
            row = existing.get(entry.subject_id)
            if row is None:
                row = Grade(
                    enrollment_id=enrollment.id,
                    subject_id=entry.subject_id,
                    school_year_id=enrollment.school_year_id,
                    grade=grade_value,
                    remarks=remarks,
                    recorded_by=actor.id,
                    recorded_at=now,
                )
                db.add(row)
                changed[entry.subject_id] = {
                    "before": None,
                    "after": {"grade": str(grade_value), "remarks": remarks},
                }
                continue
            if as_decimal(row.grade) == grade_value and row.remarks == remarks:
                # Identical repeat: nothing is written, so nothing is audited.
                continue
            before = _snapshot(row)
            row.grade = grade_value
            row.remarks = remarks
            row.recorded_by = actor.id
            row.recorded_at = now
            changed[entry.subject_id] = {"before": before, "after": _snapshot(row)}
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        if "UNIQUE" not in str(error.orig).upper():
            # A CHECK/NOT NULL/FK failure is a bug, never a lost race: report it
            # as one instead of handing back a 409 the caller could retry.
            raise
        # The unique constraint is the arbiter of a concurrent batch.
        raise Conflict(
            "A grade for this enrollment and subject already exists", code="grade_conflict"
        ) from None

    if changed:
        # ``before`` is NULL for a pure creation, the repo-wide way to tell a
        # create from an update; the per-subject entries keep their own pair.
        before = {
            str(key): value["before"]
            for key, value in changed.items()
            if value["before"] is not None
        }
        await audit.record(
            db,
            actor=actor,
            action="grades.upserted",
            entity_type="enrollment",
            entity_id=enrollment.id,
            before=before or None,
            after={str(key): value["after"] for key, value in changed.items()},
        )
    await db.commit()

    # Re-read so the response carries subject_code/name, the exact stored scale
    # and the generated ids, in request order.
    rows = {
        row.subject_id: row
        for row in (
            await db.execute(
                select(Grade).where(
                    Grade.enrollment_id == enrollment.id,
                    Grade.subject_id.in_(subject_ids),
                )
            )
        )
        .scalars()
        .all()
    }
    subjects = await _subjects_by_id(db, subject_ids)
    items = [_grade_out(rows[entry.subject_id], subjects[entry.subject_id]) for entry in entries]
    # ``saved`` counts the rows actually returned, so the two cannot disagree.
    return GradeBatchResult(saved=len(items), items=items)


async def _subjects_by_id(db: AsyncSession, subject_ids: set[int]) -> dict[int, Subject]:
    """One select for a whole page's subjects, never one per row."""
    if not subject_ids:
        return {}
    rows = (await db.execute(select(Subject).where(Subject.id.in_(subject_ids)))).scalars()
    return {row.id: row for row in rows}


async def list_grades(db: AsyncSession, *, enrollment_id: int, page: PageParams) -> Page[GradeOut]:
    """Every grade of one enrollment, in insertion order.

    ``enrollment_id`` is a *filter*, not an address: an unknown one is an empty
    page, the way every sibling list endpoint treats an unknown filter id. The
    ``PUT`` on the same key is the address, and that one is a 404.
    """
    statement = select(Grade).where(Grade.enrollment_id == enrollment_id).order_by(Grade.id)
    return await _page(db, await paginate(db, statement, page.page, page.page_size))


async def list_student_grades(
    db: AsyncSession, *, student_id: int, school_year_id: int | None, page: PageParams
) -> Page[GradeOut]:
    """Every grade of one student, across years unless a year is named.

    The year filter reads the denormalised ``grades.school_year_id`` rather than
    joining the enrollment for it — that column exists for exactly this query.
    """
    if await db.get(Student, student_id) is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")
    statement = (
        select(Grade)
        .join(Enrollment, Enrollment.id == Grade.enrollment_id)
        .where(Enrollment.student_id == student_id)
        .order_by(Grade.id)
    )
    if school_year_id is not None:
        statement = statement.where(Grade.school_year_id == school_year_id)
    return await _page(db, await paginate(db, statement, page.page, page.page_size))


async def _page(db: AsyncSession, raw: Page[Any]) -> Page[GradeOut]:
    """Decorate one page of grade rows into response models."""
    rows = list(raw.items)
    subjects = await _subjects_by_id(db, {row.subject_id for row in rows})
    return Page[GradeOut](
        items=[_grade_out(row, subjects[row.subject_id]) for row in rows],
        total=raw.total,
        page=raw.page,
        page_size=raw.page_size,
    )
