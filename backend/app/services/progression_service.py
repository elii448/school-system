"""Progression: one append-only decision per student per school year.

The registrar decides; this service only records. Five rules make that honest:

* **One transaction.** The event row, the enrollment status change and both audit
  rows (``enrollment.status_changed`` from F10's helper plus
  ``progression.decided``) land or roll back together. A decision that exists
  without the status it describes would be a lie, and a status change without its
  decision would be unexplainable.
* **The levels are derived, never trusted.** The year's enrollment supplies
  ``from_level_id``; the next rung is found by ``ordinal + 1``, never by id, so a
  re-seeded level table cannot silently promote a student two years.
* **The database arbitrates duplicates.** ``_existing_event`` is a courtesy that
  produces a useful 409 before a row is written; the
  ``UNIQUE (student_id, school_year_id)`` constraint is the guard, and only its
  ``IntegrityError`` is translated to the same 409.
* **The side effect is delegated.** ``enrollment_service.apply_status_transition``
  owns the state machine, so a ``dropped`` enrollment that cannot become
  ``completed`` fails with F10's own ``invalid_transition`` 409 instead of being
  forced by a raw ``UPDATE``.
* **Names are joined, never stored.** One statement hydrates a whole page with the
  two level names and the actor, so a 20-row history is two selects rather than 41.

``transferred_in`` is the one decision that changes no enrollment status: the
student has just arrived, and the enrollment row already says ``enrolled``.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import audit
from app.config import settings
from app.errors import Conflict, NotFound, ValidationFailed
from app.models.enrollment import Enrollment
from app.models.level import Level
from app.models.school_year import SchoolYear
from app.models.status_event import StatusEvent
from app.models.student import Student
from app.models.user import User
from app.pagination import Page, PageParams, paginate
from app.schemas.status_event import Decision, StatusEventOut
from app.services import enrollment_service

# decision -> the enrollment status it implies. ``transferred_in`` is absent on
# purpose: arriving from another school changes nothing about this enrollment.
ENROLLMENT_EFFECT: dict[str, str] = {
    "promoted": "completed",
    "retained": "completed",
    "graduated": "completed",
    "transferred_out": "transferred_out",
}

# Two aliases because one row names two levels; the actor joins once.
FromLevel = aliased(Level)
ToLevel = aliased(Level)


# ----------------------------------------------------------------- helpers ---
def _field_error(code: str, field: str, detail: str) -> ValidationFailed:
    return ValidationFailed(
        detail,
        code=code,
        errors=[{"loc": ["body", field], "message": detail, "type": "value_error"}],
    )


def _integrity_message(error: IntegrityError) -> str:
    return str(getattr(error, "orig", error)).upper()


def _detail_statement() -> Select[StatusEvent, Level, Level, User]:
    """Event + both level names + the deciding user, in one statement."""
    return (
        select(StatusEvent, FromLevel, ToLevel, User)
        .outerjoin(FromLevel, FromLevel.id == StatusEvent.from_level_id)
        .outerjoin(ToLevel, ToLevel.id == StatusEvent.to_level_id)
        .outerjoin(User, User.id == StatusEvent.decided_by)
    )


def _event_out(row: Any) -> StatusEventOut:
    event, from_level, to_level, actor = row
    return StatusEventOut(
        id=event.id,
        student_id=event.student_id,
        school_year_id=event.school_year_id,
        decision=event.decision,
        from_level_id=event.from_level_id,
        from_level_name=None if from_level is None else from_level.name,
        to_level_id=event.to_level_id,
        to_level_name=None if to_level is None else to_level.name,
        effective_date=event.effective_date,
        notes=event.notes,
        decided_by=event.decided_by,
        decided_by_name=None if actor is None else actor.full_name,
    )


async def _page(db: AsyncSession, raw: Page[Any]) -> Page[StatusEventOut]:
    """Decorate one page of event rows into response models."""
    rows = list(raw.items)
    if not rows:
        return Page[StatusEventOut](
            items=[], total=raw.total, page=raw.page, page_size=raw.page_size
        )
    hydrated = (
        await db.execute(_detail_statement().where(StatusEvent.id.in_([row.id for row in rows])))
    ).all()
    by_id = {row[0].id: row for row in hydrated}
    return Page[StatusEventOut](
        items=[_event_out(by_id[row.id]) for row in rows if row.id in by_id],
        total=raw.total,
        page=raw.page,
        page_size=raw.page_size,
    )


async def _load_event(db: AsyncSession, event_id: int) -> StatusEventOut:
    row = (await db.execute(_detail_statement().where(StatusEvent.id == event_id))).first()
    if row is None:  # pragma: no cover - just committed, so it cannot be gone
        raise NotFound(f"Status event {event_id} does not exist", code="status_event_not_found")
    return _event_out(row)


async def _year_enrollment(
    db: AsyncSession, student_id: int, school_year_id: int
) -> Enrollment | None:
    """The student's enrollment for the year: the active one, else the latest row.

    Several rows can exist for a pair (a drop and a re-enrollment); the ``enrolled``
    one is the placement the decision is about, and the newest row is the fallback
    when the year ended with no active row.
    """
    rows = list(
        (
            await db.execute(
                select(Enrollment)
                .where(
                    Enrollment.student_id == student_id,
                    Enrollment.school_year_id == school_year_id,
                )
                .order_by(Enrollment.id)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return None
    for row in rows:
        if row.status == "enrolled":
            return row
    return rows[-1]


async def _existing_event(db: AsyncSession, student_id: int, school_year_id: int) -> bool:
    row = (
        await db.execute(
            select(StatusEvent.id)
            .where(
                StatusEvent.student_id == student_id,
                StatusEvent.school_year_id == school_year_id,
            )
            .limit(1)
        )
    ).first()
    return row is not None


async def _derive_levels(
    db: AsyncSession, *, decision: Decision, enrollment: Enrollment
) -> tuple[int | None, int | None]:
    """``(from_level_id, to_level_id)`` for one decision, per the contract table."""
    level_id = enrollment.level_id
    if decision == "transferred_in":
        return None, level_id
    if decision in ("graduated", "transferred_out"):
        return level_id, None
    if decision == "retained":
        return level_id, level_id

    # ``promoted``: the next rung is ``ordinal + 1``, never "the next id". Tertiary
    # and secondary share one sequence in this MVP, so ordinals are the ladder.
    level = await db.get(Level, level_id)
    if level is None:  # pragma: no cover - the FK keeps this unreachable
        raise _field_error("no_next_level", "decision", f"Level {level_id} does not exist")
    next_level = (
        await db.execute(select(Level).where(Level.ordinal == level.ordinal + 1))
    ).scalar_one_or_none()
    if next_level is None:
        raise ValidationFailed(
            f"{level.name} is the highest level; there is no level to promote to",
            code="no_next_level",
            errors=[
                {
                    "loc": ["body", "decision"],
                    "message": f"No level follows {level.name} (ordinal {level.ordinal})",
                    "type": "value_error",
                }
            ],
        )
    return level_id, next_level.id


# ------------------------------------------------------------------- reads ---
async def list_status_events(
    db: AsyncSession,
    *,
    student_id: int | None,
    school_year_id: int | None,
    decision: str | None,
    page: PageParams,
) -> Page[StatusEventOut]:
    """One page of decisions, ordered by ``id``."""
    statement = select(StatusEvent)
    if student_id is not None:
        statement = statement.where(StatusEvent.student_id == student_id)
    if school_year_id is not None:
        statement = statement.where(StatusEvent.school_year_id == school_year_id)
    if decision is not None:
        statement = statement.where(StatusEvent.decision == decision)
    statement = statement.order_by(StatusEvent.id)
    return await _page(db, await paginate(db, statement, page.page, page.page_size))


async def student_history(
    db: AsyncSession, *, student_id: int, page: PageParams
) -> Page[StatusEventOut]:
    """One student's decisions, oldest school year first.

    Ordered by the year's ``start_date`` rather than by ``school_year_id``: ids are
    insertion order, and a year entered out of order would otherwise read backwards.
    """
    if await db.get(Student, student_id) is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")
    statement = (
        select(StatusEvent)
        .join(SchoolYear, SchoolYear.id == StatusEvent.school_year_id)
        .where(StatusEvent.student_id == student_id)
        .order_by(SchoolYear.start_date, StatusEvent.id)
    )
    return await _page(db, await paginate(db, statement, page.page, page.page_size))


# ------------------------------------------------------------------ writes ---
async def create_decision(
    db: AsyncSession,
    *,
    actor: User,
    student_id: int,
    school_year_id: int,
    decision: Decision,
    effective_date: dt.date | None,
    notes: str | None,
) -> StatusEventOut:
    """Record one decision and apply its enrollment side effect atomically."""
    student = await db.get(Student, student_id)
    if student is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")

    year = await db.get(SchoolYear, school_year_id)
    if year is None:
        raise _field_error(
            "school_year_not_found",
            "school_year_id",
            f"School year {school_year_id} does not exist",
        )

    enrollment = await _year_enrollment(db, student_id, school_year_id)
    if enrollment is None:
        raise ValidationFailed(
            f"Student {student_id} has no enrollment in school year {school_year_id}; "
            "a progression decision is about a placement that exists",
            code="no_enrollment",
            errors=[
                {
                    "loc": ["body", "student_id"],
                    "message": "No enrollment for this student in this school year",
                    "type": "value_error",
                }
            ],
        )

    if await _existing_event(db, student_id, school_year_id):
        raise Conflict(
            f"Student {student_id} already has a decision for school year {school_year_id}",
            code="already_decided",
            errors=[{"student_id": student_id, "school_year_id": school_year_id}],
        )

    from_level_id, to_level_id = await _derive_levels(db, decision=decision, enrollment=enrollment)

    # Today in Asia/Manila; a decision takes effect on a school day inside the year.
    decided_on = effective_date if effective_date is not None else settings.today()
    if decided_on < year.start_date or decided_on > year.end_date:
        raise _field_error(
            "date_outside_year",
            "effective_date",
            f"{decided_on.isoformat()} is outside {year.name} "
            f"({year.start_date.isoformat()}..{year.end_date.isoformat()})",
        )

    event = StatusEvent(
        student_id=student_id,
        school_year_id=school_year_id,
        decision=decision,
        from_level_id=from_level_id,
        to_level_id=to_level_id,
        effective_date=decided_on,
        notes=notes,
        decided_by=actor.id,
    )
    db.add(event)
    try:
        # The unique constraint is the final guard; narrow scope so a later
        # failure (the status change, the audit, the commit) is not a fake 409.
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        message = _integrity_message(error)
        if "UNIQUE" in message and "STATUS_EVENTS" in message:
            raise Conflict(
                f"Student {student_id} already has a decision for school year {school_year_id}",
                code="already_decided",
            ) from None
        raise

    # The state machine owns the side effect: a dropped enrollment that cannot
    # become ``completed`` raises F10's own 409 and rolls the event back with it.
    effect = ENROLLMENT_EFFECT.get(decision)
    # Captured from the state machine itself, so the audited "before" is exactly
    # the status it saw. ``transferred_in`` changes nothing, so it keeps the value.
    before_status = enrollment.status
    if effect is not None:
        before_status = await enrollment_service.apply_status_transition(
            db,
            actor=actor,
            enrollment=enrollment,
            status=effect,
            reason=f"progression: {decision}",
        )

    await audit.record(
        db,
        actor=actor,
        action="progression.decided",
        entity_type="status_event",
        entity_id=event.id,
        after={
            "student_id": student_id,
            "school_year_id": school_year_id,
            "decision": decision,
            "from_level_id": from_level_id,
            "to_level_id": to_level_id,
            "effective_date": decided_on.isoformat(),
            "notes": notes,
            "decided_by": actor.id,
            "enrollment_id": enrollment.id,
            "enrollment_status_before": before_status,
            "enrollment_status_after": enrollment.status,
        },
    )
    await db.commit()
    return await _load_event(db, event.id)
