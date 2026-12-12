"""Teacher master data: list, read, create and patch.

The service owns the rules and the transaction boundary: the audit row is written
in the same transaction as the change, and each mutation commits exactly once.
Rule violations are raised as ``app.errors`` subclasses (the F02 precedent), so
the router only parses, gates and serialises.

``employee_no`` is UNIQUE COLLATE NOCASE, so ``==`` already compares
case-insensitively. The pre-check exists only to produce the specific
``teacher_employee_no_taken`` code; under a create race the unique index is the
only arbiter, and the loser must get a 409 ``teacher_conflict`` rather than a 500.

The stale-write check is a Python comparison **plus** a conditional ``UPDATE``
whose ``WHERE`` repeats the token. ``BEGIN IMMEDIATE`` is not usable on a request
route (``get_current_user`` has already opened a transaction on this session), so
without the conditional statement two concurrent PATCHes could both pass the
read-time check and the later commit would silently discard the earlier one.

A teacher is data, never a login: nothing here creates or touches a ``users`` row.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.errors import Conflict, NotFound, StaleWrite
from app.models.teacher import Teacher
from app.models.user import User
from app.pagination import Page, PageParams, paginate

MUTABLE_FIELDS = frozenset({"employee_no", "first_name", "last_name", "middle_name", "is_active"})


def _as_utc(value: dt.datetime) -> dt.datetime:
    """Normalise a stored (possibly naive) timestamp before comparing it."""
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _snapshot(teacher: Teacher) -> dict[str, object]:
    """The auditable part of a teacher row — never a credential, because there is none."""
    return {
        "employee_no": teacher.employee_no,
        "first_name": teacher.first_name,
        "last_name": teacher.last_name,
        "middle_name": teacher.middle_name,
        "is_active": teacher.is_active,
    }


def _escape_like(text: str) -> str:
    """Escape the LIKE metacharacters so a search for ``100%`` means literally that."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _employee_no_taken(
    db: AsyncSession, employee_no: str, *, exclude_id: int | None = None
) -> bool:
    """``teachers.employee_no`` is UNIQUE COLLATE NOCASE, so ``==`` is case-insensitive."""
    statement = select(Teacher.id).where(Teacher.employee_no == employee_no)
    if exclude_id is not None:
        statement = statement.where(Teacher.id != exclude_id)
    result = await db.execute(statement.limit(1))
    return result.scalar_one_or_none() is not None


async def list_teachers(
    db: AsyncSession,
    *,
    q: str | None,
    include_inactive: bool,
    page: PageParams,
) -> Page[Teacher]:
    """One page of teachers, active only unless asked otherwise.

    Every result — filtered by ``q`` or not — is ordered by
    ``(last_name, first_name, id)``, which is the contract's order. The ``id``
    tiebreaker is not decoration: two teachers may share a name, and without it
    pagination could skip or repeat a row.
    """
    statement = select(Teacher)
    if not include_inactive:
        statement = statement.where(Teacher.is_active.is_(True))
    needle = q.strip() if q else ""
    if needle:
        pattern = f"%{_escape_like(needle)}%"
        statement = statement.where(
            or_(
                Teacher.employee_no.ilike(pattern, escape="\\"),
                Teacher.first_name.ilike(pattern, escape="\\"),
                Teacher.last_name.ilike(pattern, escape="\\"),
                Teacher.middle_name.ilike(pattern, escape="\\"),
            )
        )
    statement = statement.order_by(Teacher.last_name, Teacher.first_name, Teacher.id)
    return await paginate(db, statement, page.page, page.page_size)


async def get_teacher(db: AsyncSession, teacher_id: int) -> Teacher:
    teacher = await db.get(Teacher, teacher_id)
    if teacher is None:
        raise NotFound(f"Teacher {teacher_id} does not exist", code="teacher_not_found")
    return teacher


async def create_teacher(
    db: AsyncSession,
    *,
    actor: User,
    employee_no: str,
    first_name: str,
    last_name: str,
    middle_name: str | None,
) -> Teacher:
    """Create one teacher; a case-insensitive duplicate ``employee_no`` is a 409."""
    if await _employee_no_taken(db, employee_no):
        raise Conflict(
            f"Employee number {employee_no!r} is already taken",
            code="teacher_employee_no_taken",
        )
    teacher = Teacher(
        employee_no=employee_no,
        first_name=first_name,
        last_name=last_name,
        middle_name=middle_name,
        is_active=True,
    )
    db.add(teacher)
    try:
        await db.flush()
        await audit.record(
            db,
            actor=actor,
            action="teacher.created",
            entity_type="teacher",
            entity_id=teacher.id,
            after=_snapshot(teacher),
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict(
            "A teacher with that employee number already exists",
            code="teacher_conflict",
        ) from None
    return teacher


async def update_teacher(
    db: AsyncSession,
    *,
    actor: User,
    teacher_id: int,
    changes: dict[str, Any],
    expected_updated_at: dt.datetime | None,
) -> Teacher:
    """Apply a partial update, refusing a stale write and a duplicate employee number."""
    teacher = await db.get(Teacher, teacher_id)
    if teacher is None:
        raise NotFound(f"Teacher {teacher_id} does not exist", code="teacher_not_found")

    expected = None if expected_updated_at is None else _as_utc(expected_updated_at)
    if expected is not None and _as_utc(teacher.updated_at) != expected:
        raise StaleWrite("The teacher changed since it was read", code="stale_write")

    # ``None`` is "not supplied" for every field except ``middle_name``, where it
    # is the meaningful "clear it" value produced by a blank input.
    values = {
        key: value
        for key, value in changes.items()
        if key in MUTABLE_FIELDS and (value is not None or key == "middle_name")
    }
    if not values:
        return teacher

    before = _snapshot(teacher)
    employee_no = values.get("employee_no")
    if employee_no is not None and await _employee_no_taken(db, employee_no, exclude_id=teacher_id):
        raise Conflict(
            f"Employee number {employee_no!r} is already taken",
            code="teacher_employee_no_taken",
        )

    statement = update(Teacher).where(Teacher.id == teacher_id)
    if expected is not None:
        # Atomic guard: the row must still carry the token the client read.
        statement = statement.where(Teacher.updated_at == expected)
    try:
        result = await db.execute(
            statement.values(**values).execution_options(synchronize_session=False)
        )
        if expected is not None and int(getattr(result, "rowcount", 0) or 0) == 0:
            raise StaleWrite("The teacher changed since it was read", code="stale_write")
        await db.refresh(teacher)
        await audit.record(
            db,
            actor=actor,
            action="teacher.updated",
            entity_type="teacher",
            entity_id=teacher.id,
            before=before,
            after=_snapshot(teacher),
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict(
            "A teacher with that employee number already exists",
            code="teacher_conflict",
        ) from None
    return teacher
