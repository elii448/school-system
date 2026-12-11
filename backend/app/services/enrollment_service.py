"""Enrollment core: create, list, read, change status, change placement, suggest.

Transaction discipline matches the other master-data services: one commit per
mutation with its audit row inside the same transaction, every rule violation
raised as an ``app.errors`` subclass, and the response re-selected after the
commit so it is identical to the following ``GET``.

Three rules are specific to enrollment:

* **The database owns the invariant.** ``_raise_if_active`` is a courtesy that
  produces a useful 409; the partial unique index ``ux_enrollments_active`` is
  the guard, and its ``IntegrityError`` is translated to the same 409. Catching
  it around the ``flush`` only — never around the request — is what keeps a later
  unrelated failure from being misreported as ``already_enrolled``.
* **Names are joined, never stored.** One statement selects the enrollment with
  its student, year, level, section and actor; the list hydrates a whole page in
  one further query, so a 60-student section is never N+1.
* **Statuses carry history.** A status change appends one server-authored line
  to ``notes``; a placement PATCH records the note it is given. No row is deleted.

Deliberately charge-free: F12 adds tuition posting *around* ``create_enrollment``
and F13 adds grades, so these functions are kept small and named for that seam.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import Select, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.config import settings
from app.errors import Conflict, NotFound, StaleWrite, ValidationFailed
from app.models.enrollment import Enrollment
from app.models.level import Level
from app.models.school_year import SchoolYear
from app.models.section import Section
from app.models.status_event import StatusEvent
from app.models.student import Student
from app.models.user import User
from app.pagination import Page, PageParams, paginate
from app.schemas.enrollment import (
    EnrollmentDetail,
    EnrollmentSummary,
    SuggestedPlacement,
)
from app.services import enrollment_charge_service

# The state machine. ``transferred_out`` and ``completed`` are terminal, and a
# same-status request is not a transition (it is a 409, not a no-op).
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "enrolled": frozenset({"dropped", "transferred_out", "completed"}),
    "dropped": frozenset({"enrolled"}),
    "transferred_out": frozenset(),
    "completed": frozenset(),
}

MUTABLE_FIELDS = frozenset({"level_id", "section_id", "notes"})


# ----------------------------------------------------------------- helpers ---
def _as_utc(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _snapshot(enrollment: Enrollment) -> dict[str, object]:
    """The auditable part of an enrollment row."""
    return {
        "status": enrollment.status,
        "level_id": enrollment.level_id,
        "section_id": enrollment.section_id,
        "enrollment_date": enrollment.enrollment_date.isoformat(),
        "notes": enrollment.notes,
    }


def _detail_statement() -> Select[Enrollment, Student, SchoolYear, Level, Section, User]:
    """Enrollment + every name the response needs, in one statement."""
    return (
        select(Enrollment, Student, SchoolYear, Level, Section, User)
        .join(Student, Student.id == Enrollment.student_id)
        .join(SchoolYear, SchoolYear.id == Enrollment.school_year_id)
        .join(Level, Level.id == Enrollment.level_id)
        .outerjoin(Section, Section.id == Enrollment.section_id)
        .outerjoin(User, User.id == Enrollment.enrolled_by)
    )


def _summary_from_row(row: Any) -> EnrollmentSummary:
    enrollment, student, year, level, section, _actor = row
    return EnrollmentSummary(
        id=enrollment.id,
        student_id=enrollment.student_id,
        student_no=student.student_no,
        student_name=student.full_name,
        school_year_id=enrollment.school_year_id,
        school_year_name=year.name,
        level_id=enrollment.level_id,
        level_name=level.name,
        section_id=enrollment.section_id,
        section_name=None if section is None else section.name,
        status=enrollment.status,
        enrollment_date=enrollment.enrollment_date,
        created_at=enrollment.created_at,
        updated_at=enrollment.updated_at,
    )


def _detail_from_row(row: Any) -> EnrollmentDetail:
    enrollment, student, year, level, section, actor = row
    return EnrollmentDetail(
        id=enrollment.id,
        student_id=enrollment.student_id,
        student_no=student.student_no,
        student_name=student.full_name,
        school_year_id=enrollment.school_year_id,
        school_year_name=year.name,
        level_id=enrollment.level_id,
        level_name=level.name,
        section_id=enrollment.section_id,
        section_name=None if section is None else section.name,
        status=enrollment.status,
        enrollment_date=enrollment.enrollment_date,
        created_at=enrollment.created_at,
        updated_at=enrollment.updated_at,
        notes=enrollment.notes,
        enrolled_by=enrollment.enrolled_by,
        enrolled_by_name=None if actor is None else actor.full_name,
    )


async def _load_detail(db: AsyncSession, enrollment_id: int) -> EnrollmentDetail:
    row = (await db.execute(_detail_statement().where(Enrollment.id == enrollment_id))).first()
    if row is None:
        raise NotFound(f"Enrollment {enrollment_id} does not exist", code="enrollment_not_found")
    return await enrollment_charge_service.decorate_detail(db, _detail_from_row(row))


def _section_mismatch(section_id: int, school_year_id: int, level_id: int) -> ValidationFailed:
    """One code for "missing", "wrong year" and "wrong level", per the contract."""
    detail = (
        f"Section {section_id} does not belong to school year {school_year_id} and level {level_id}"
    )
    return ValidationFailed(
        detail,
        code="section_mismatch",
        errors=[{"loc": ["body", "section_id"], "message": detail, "type": "value_error"}],
    )


def _field_error(code: str, field: str, detail: str) -> ValidationFailed:
    return ValidationFailed(
        detail,
        code=code,
        errors=[{"loc": ["body", field], "message": detail, "type": "value_error"}],
    )


def _integrity_message(error: IntegrityError) -> str:
    return str(getattr(error, "orig", error)).upper()


async def _ensure_section(
    db: AsyncSession, *, section_id: int, school_year_id: int, level_id: int
) -> Section:
    section = await db.get(Section, section_id)
    if section is None or section.school_year_id != school_year_id or section.level_id != level_id:
        raise _section_mismatch(section_id, school_year_id, level_id)
    return section


async def _active_conflict(
    db: AsyncSession, student_id: int, school_year_id: int
) -> Conflict | None:
    """The 409 body for an existing active enrollment, or ``None``."""
    statement = (
        select(
            Enrollment.id.label("enrollment_id"),
            Level.name.label("level_name"),
            Section.name.label("section_name"),
        )
        .join(Level, Level.id == Enrollment.level_id)
        .outerjoin(Section, Section.id == Enrollment.section_id)
        .where(
            Enrollment.student_id == student_id,
            Enrollment.school_year_id == school_year_id,
            Enrollment.status == "enrolled",
        )
        .limit(1)
    )
    row = (await db.execute(statement)).first()
    if row is None:
        return None
    return Conflict(
        "This student already has an active enrollment in this school year; "
        "change the existing record instead of creating another",
        code="already_enrolled",
        errors=[
            {
                "enrollment_id": row.enrollment_id,
                "level_name": row.level_name,
                "section_name": row.section_name,
            }
        ],
    )


async def _raise_if_active(db: AsyncSession, student_id: int, school_year_id: int) -> None:
    conflict = await _active_conflict(db, student_id, school_year_id)
    if conflict is not None:
        raise conflict


async def _has_graduated(db: AsyncSession, student_id: int) -> bool:
    """Whether the student carries a ``graduated`` decision, in any year.

    "Graduated" is derived from ``status_events`` rather than from a column on
    ``students``: F14 does not own that table, and a flag there could drift out of
    step with the append-only decision that produced it.
    """
    row = (
        await db.execute(
            select(StatusEvent.id)
            .where(
                StatusEvent.student_id == student_id,
                StatusEvent.decision == "graduated",
            )
            .limit(1)
        )
    ).first()
    return row is not None


def _append_status_note(notes: str | None, current: str, requested: str, reason: str | None) -> str:
    """One server-authored line per change, appended to whatever history exists."""
    line = f"{settings.today().isoformat()}: {current} -> {requested}"
    if reason:
        line = f"{line} ({reason})"
    return line if not notes else f"{notes}\n{line}"


# ------------------------------------------------------------------- reads ---
async def list_enrollments(
    db: AsyncSession,
    *,
    student_id: int | None,
    school_year_id: int | None,
    level_id: int | None,
    section_id: int | None,
    status: str | None,
    unbilled: bool | None,
    page: PageParams,
) -> Page[EnrollmentSummary]:
    """One page of enrollments, ordered by ``id``, names joined in one query.

    ``unbilled`` is F12's one filter: ``True`` keeps the enrollments with no
    effective charge, ``False`` the billed ones, ``None`` everything.
    """
    statement = select(Enrollment)
    if student_id is not None:
        statement = statement.where(Enrollment.student_id == student_id)
    if school_year_id is not None:
        statement = statement.where(Enrollment.school_year_id == school_year_id)
    if level_id is not None:
        statement = statement.where(Enrollment.level_id == level_id)
    if section_id is not None:
        statement = statement.where(Enrollment.section_id == section_id)
    if status is not None:
        statement = statement.where(Enrollment.status == status)
    if unbilled is not None:
        condition = enrollment_charge_service.unbilled_condition()
        statement = statement.where(condition if unbilled else ~condition)
    statement = statement.order_by(Enrollment.id)

    rows = await paginate(db, statement, page.page, page.page_size)
    items = list(rows.items)
    summaries: list[EnrollmentSummary] = []
    if items:
        ids = [item.id for item in items]
        hydrated = (await db.execute(_detail_statement().where(Enrollment.id.in_(ids)))).all()
        by_id = {row[0].id: _summary_from_row(row) for row in hydrated}
        summaries = [by_id[item.id] for item in items if item.id in by_id]

    return Page[EnrollmentSummary](
        items=await enrollment_charge_service.decorate_summaries(db, summaries),
        total=rows.total,
        page=rows.page,
        page_size=rows.page_size,
    )


async def get_enrollment(db: AsyncSession, enrollment_id: int) -> EnrollmentDetail:
    return await _load_detail(db, enrollment_id)


async def suggest_placement(
    db: AsyncSession, *, student_id: int, school_year_id: int
) -> SuggestedPlacement:
    """The level (and section) of the student's most recent *earlier* year.

    "Earlier" is a calendar fact: the previous year's ``start_date`` must precede
    the requested year's, so a student whose earliest enrollment is the requested
    year has no history by definition.
    """
    if await db.get(Student, student_id) is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")
    year = await db.get(SchoolYear, school_year_id)
    if year is None:
        raise NotFound(f"School year {school_year_id} does not exist", code="school_year_not_found")

    statement = (
        select(Enrollment.level_id, Enrollment.section_id)
        .join(SchoolYear, SchoolYear.id == Enrollment.school_year_id)
        .where(
            Enrollment.student_id == student_id,
            SchoolYear.start_date < year.start_date,
        )
        .order_by(SchoolYear.start_date.desc(), Enrollment.id.desc())
        .limit(1)
    )
    row = (await db.execute(statement)).first()
    if row is None:
        return SuggestedPlacement(
            suggested_level_id=None, suggested_section_id=None, reason="no_history"
        )
    return SuggestedPlacement(
        suggested_level_id=row.level_id,
        suggested_section_id=row.section_id,
        reason="previous_level",
    )


# ------------------------------------------------------------------ writes ---
async def create_enrollment(
    db: AsyncSession,
    *,
    actor: User,
    student_id: int,
    school_year_id: int,
    level_id: int,
    section_id: int | None,
    enrollment_date: dt.date | None,
    notes: str | None,
    allow_graduated: bool = False,
) -> EnrollmentDetail:
    """Create the one active enrollment for ``(student, year)``.

    Validation runs in the contract's order, so a request with two mistakes
    reports the earlier one. F12 hooks tuition posting after this returns — keep
    the function free of charge logic.
    """
    # 1. Student exists and is active.
    student = await db.get(Student, student_id)
    if student is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")
    if not student.is_active:
        raise _field_error("inactive_student", "student_id", f"Student {student_id} is not active")

    # 1b. A graduated student is not enrolled again unless the registrar says so
    # explicitly (``allow_graduated``), and that override is recorded in the audit
    # row — a bare flag on a non-graduated student leaves no trace.
    graduated = await _has_graduated(db, student_id)
    if graduated and not allow_graduated:
        raise Conflict(
            f"Student {student_id} has graduated and cannot be enrolled again",
            code="student_graduated",
            errors=[{"student_id": student_id}],
        )

    # 2. The school year exists. The registrar does not need it to be *active*:
    # enrolling into a future year is legitimate.
    year = await db.get(SchoolYear, school_year_id)
    if year is None:
        raise _field_error(
            "school_year_not_found",
            "school_year_id",
            f"School year {school_year_id} does not exist",
        )

    # 3. The level exists.
    if await db.get(Level, level_id) is None:
        raise _field_error("level_not_found", "level_id", f"Level {level_id} does not exist")

    # 4. The section, when given, belongs to this year and level.
    if section_id is not None:
        await _ensure_section(
            db, section_id=section_id, school_year_id=school_year_id, level_id=level_id
        )

    # 5. The enrollment date defaults to today in Asia/Manila and must fall inside
    # the school year's own range, inclusive.
    placed_on = enrollment_date if enrollment_date is not None else settings.today()
    if placed_on < year.start_date or placed_on > year.end_date:
        raise _field_error(
            "date_outside_year",
            "enrollment_date",
            f"{placed_on.isoformat()} is outside {year.name} "
            f"({year.start_date.isoformat()}..{year.end_date.isoformat()})",
        )

    # 6. A second active row for this pair is the defect this feature exists for.
    await _raise_if_active(db, student_id, school_year_id)

    enrollment = Enrollment(
        student_id=student_id,
        school_year_id=school_year_id,
        level_id=level_id,
        section_id=section_id,
        status="enrolled",
        enrollment_date=placed_on,
        notes=notes,
        enrolled_by=actor.id,
    )
    db.add(enrollment)
    try:
        # 7. The partial unique index is the final guard. Narrow scope: a later
        # failure (the audit insert, the commit) must not become a fake 409.
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        message = _integrity_message(error)
        if "FOREIGN KEY" in message:
            if section_id is not None:
                raise _section_mismatch(section_id, school_year_id, level_id) from None
            raise _field_error(
                "student_not_found", "student_id", "A referenced row disappeared"
            ) from None
        conflict = await _active_conflict(db, student_id, school_year_id)
        raise conflict or Conflict(
            "This student already has an active enrollment in this school year",
            code="already_enrolled",
        ) from None

    after = _snapshot(enrollment)
    if graduated:
        # Only reachable with ``allow_graduated``: an override that actually
        # happened, not a flag that was merely accepted.
        after["graduated_override"] = True
    await audit.record(
        db,
        actor=actor,
        action="enrollment.created",
        entity_type="enrollment",
        entity_id=enrollment.id,
        after=after,
    )
    await db.commit()
    return await _load_detail(db, enrollment.id)


async def apply_status_transition(
    db: AsyncSession,
    *,
    actor: User,
    enrollment: Enrollment,
    status: str,
    reason: str | None,
) -> str:
    """Validate and apply one allowed transition inside the caller's transaction.

    Returns the status the enrollment had **before** the transition. Deliberately
    no commit: F14 records a progression decision in the same transaction, so the
    event, the status change and both audit rows land or roll back together.
    ``change_status`` is the HTTP path and commits immediately after this returns.

    The caller must have gated ``actor`` on ``enrollment:write`` or ``grades:write``
    already; this seam does not re-check the capability.
    """
    current = enrollment.status
    if status not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise Conflict(
            f"Cannot change an enrollment from {current!r} to {status!r}",
            code="invalid_transition",
            extra={"current_status": current, "requested_status": status},
        )

    # F14's graduated guard belongs here too, not only on create: re-activating a
    # dropped row is the other door back into an enrollment, and a graduate has no
    # way back in. No override exists on this path, so the refusal is absolute.
    if status == "enrolled" and await _has_graduated(db, enrollment.student_id):
        raise Conflict(
            f"Student {enrollment.student_id} has graduated and cannot be enrolled again",
            code="student_graduated",
            errors=[{"student_id": enrollment.student_id}],
        )

    before = _snapshot(enrollment)
    # Captured before the flush: a rolled-back instance is expired, and reading
    # its attributes in an async session would need an implicit refresh.
    student_id = enrollment.student_id
    school_year_id = enrollment.school_year_id
    enrollment.status = status
    enrollment.notes = _append_status_note(enrollment.notes, current, status, reason)

    try:
        # Only ``dropped -> enrolled`` can re-arm the partial index.
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        message = _integrity_message(error)
        if "FOREIGN KEY" in message:
            raise _field_error(
                "level_not_found", "level_id", "A referenced row disappeared"
            ) from None
        conflict = await _active_conflict(db, student_id, school_year_id)
        raise conflict or Conflict(
            "This student already has an active enrollment in this school year",
            code="already_enrolled",
        ) from None

    await audit.record(
        db,
        actor=actor,
        action="enrollment.status_changed",
        entity_type="enrollment",
        entity_id=enrollment.id,
        before=before,
        after=_snapshot(enrollment),
    )
    return current


async def change_status(
    db: AsyncSession,
    *,
    actor: User,
    enrollment_id: int,
    status: str,
    reason: str | None,
) -> EnrollmentDetail:
    """Apply one allowed transition, appending the reason to ``notes``."""
    enrollment = await db.get(Enrollment, enrollment_id)
    if enrollment is None:
        raise NotFound(f"Enrollment {enrollment_id} does not exist", code="enrollment_not_found")

    await apply_status_transition(
        db, actor=actor, enrollment=enrollment, status=status, reason=reason
    )
    await db.commit()
    return await _load_detail(db, enrollment_id)


async def update_placement(
    db: AsyncSession,
    *,
    actor: User,
    enrollment_id: int,
    changes: dict[str, Any],
    expected_updated_at: dt.datetime | None,
) -> EnrollmentDetail:
    """Change the level and/or section, optionally guarded by the read token."""
    enrollment = await db.get(Enrollment, enrollment_id)
    if enrollment is None:
        raise NotFound(f"Enrollment {enrollment_id} does not exist", code="enrollment_not_found")

    expected = None if expected_updated_at is None else _as_utc(expected_updated_at)
    if expected is not None and _as_utc(enrollment.updated_at) != expected:
        raise StaleWrite("The enrollment changed since it was read", code="stale_write")

    # An explicit ``null`` section clears the placement; an omitted key keeps it.
    values: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in MUTABLE_FIELDS:
            continue
        if value is None and key == "level_id":
            continue
        values[key] = value
    if not values:
        return await _load_detail(db, enrollment_id)

    target_level = int(values.get("level_id", enrollment.level_id))
    target_section = values.get("section_id", enrollment.section_id)
    if "level_id" in values and await db.get(Level, target_level) is None:
        raise _field_error("level_not_found", "level_id", f"Level {target_level} does not exist")
    if target_section is not None:
        await _ensure_section(
            db,
            section_id=int(target_section),
            school_year_id=enrollment.school_year_id,
            level_id=target_level,
        )

    before = _snapshot(enrollment)
    statement = update(Enrollment).where(Enrollment.id == enrollment_id)
    if expected is not None:
        # Atomic guard: the row must still carry the token the client read.
        statement = statement.where(Enrollment.updated_at == expected)
    result = await db.execute(
        statement.values(**values).execution_options(synchronize_session=False)
    )
    if expected is not None and int(getattr(result, "rowcount", 0) or 0) == 0:
        raise StaleWrite("The enrollment changed since it was read", code="stale_write")

    await db.refresh(enrollment)
    await audit.record(
        db,
        actor=actor,
        action="enrollment.updated",
        entity_type="enrollment",
        entity_id=enrollment_id,
        before=before,
        after=_snapshot(enrollment),
    )
    await db.commit()
    return await _load_detail(db, enrollment_id)
