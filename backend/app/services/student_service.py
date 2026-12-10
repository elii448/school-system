"""Students: search, read, create with a duplicate warning, and soft delete.

Two rules drive the write paths:

* **Number allocation and the duplicate check happen under the write lock.**
  ``create_student`` issues ``BEGIN IMMEDIATE`` (``app.database.begin_immediate``)
  before it reads anything, because a plain check-then-insert lets two registrars
  at two desks mint the same ``student_no``. The lock is what makes the count,
  the duplicate query and the insert one serialised unit.
* **Nothing is deleted.** ``is_active = False`` is the only removal; the row,
  its number and its history stay. A deactivated student still counts toward the
  year's sequence, so its number is never reissued.

The duplicate warning compares the *normalised* triple (trimmed, case-folded
last name, first name, birth date) against **active** students only. The warning
is advisory: ``allow_duplicate`` turns the 409 into a create and is audited as
``student.created_duplicate`` so twins are visible in the trail. A duplicate
``student_no`` is a hard 409 regardless of that flag.

Generation is ``YYYY-NNNN``: the UTC year of creation and one more than the
number of students created in it, skipping any number an explicit value already
took. If a write race still loses the unique index, the create retries once with
a freshly counted number and then answers 409.

Every mutation audits in the same transaction. A PATCH that would change nothing
writes no row and leaves ``updated_at`` alone.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.config import utcnow
from app.database import begin_immediate
from app.errors import Conflict, NotFound, StaleWrite
from app.models.student import Student
from app.models.user import User
from app.pagination import Page, PageParams, paginate
from app.schemas.student import StudentCreateRequest

# ``student_no``/``created_by`` are minted once: identifier and provenance are
# not editable. ``is_active`` is mutable because it is the soft delete.
MUTABLE_FIELDS = frozenset(
    {
        "first_name",
        "middle_name",
        "last_name",
        "suffix",
        "sex",
        "birth_date",
        "address",
        "guardian_name",
        "guardian_contact",
        "is_active",
    }
)

# Columns that can genuinely be cleared with an explicit ``null``. Everything
# else is NOT NULL, so a null there means "not supplied".
NULLABLE_FIELDS = frozenset(
    {"middle_name", "suffix", "address", "guardian_name", "guardian_contact"}
)

# Enough candidates for the registrar to recognise a twin; never a whole list.
DUPLICATE_CANDIDATE_LIMIT = 5


def _as_utc(value: dt.datetime) -> dt.datetime:
    """Normalise a stored (possibly naive) timestamp before comparing it."""
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _snapshot(student: Student) -> dict[str, object]:
    """The auditable part of a student row."""
    return {
        "student_no": student.student_no,
        "first_name": student.first_name,
        "middle_name": student.middle_name,
        "last_name": student.last_name,
        "suffix": student.suffix,
        "sex": student.sex,
        "birth_date": student.birth_date.isoformat(),
        "address": student.address,
        "guardian_name": student.guardian_name,
        "guardian_contact": student.guardian_contact,
        "is_active": student.is_active,
    }


def _candidate(student: Student) -> dict[str, object]:
    """The duplicate-warning shape the contract fixes: number, name and id."""
    return {
        "student_no": student.student_no,
        "full_name": student.full_name,
        "id": student.id,
    }


async def _load(db: AsyncSession, student_id: int) -> Student:
    student = await db.get(Student, student_id)
    if student is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")
    return student


async def _student_no_taken(db: AsyncSession, student_no: str) -> bool:
    statement = select(Student.id).where(Student.student_no == student_no).limit(1)
    return (await db.execute(statement)).scalar_one_or_none() is not None


def _fold_name(value: str) -> str:
    """Case-fold a name for comparison.

    SQLite's ``lower()`` folds ASCII only, so a duplicate check written as
    ``func.lower(col) == value.lower()`` silently misses ``Jose``/``JOSÉ``.
    Folding both sides in Python keeps the comparison symmetric for every
    script; the rows are narrowed by the indexed ``birth_date`` first, so this
    never scans the table.
    """
    return value.strip().casefold()


async def _duplicate_matches(
    db: AsyncSession,
    *,
    first_name: str,
    last_name: str,
    birth_date: dt.date,
) -> list[Student]:
    """Active students with the same normalised name and birth date."""
    statement = (
        select(Student)
        .where(Student.is_active.is_(True), Student.birth_date == birth_date)
        .order_by(Student.id)
    )
    candidates = (await db.execute(statement)).scalars().all()
    wanted_first = _fold_name(first_name)
    wanted_last = _fold_name(last_name)
    matches = [
        student
        for student in candidates
        if _fold_name(student.first_name) == wanted_first
        and _fold_name(student.last_name) == wanted_last
    ]
    return matches[:DUPLICATE_CANDIDATE_LIMIT]


async def _students_created_in(db: AsyncSession, year: int) -> int:
    start = dt.datetime(year, 1, 1, tzinfo=dt.UTC)
    end = dt.datetime(year + 1, 1, 1, tzinfo=dt.UTC)
    statement = (
        select(func.count())
        .select_from(Student)
        .where(Student.created_at >= start, Student.created_at < end)
    )
    return int((await db.execute(statement)).scalar_one())


async def _next_student_no(db: AsyncSession) -> str:
    """``YYYY-NNNN`` for the current UTC year, skipping numbers already in use.

    Called with the write lock held, so the count and the insert cannot race
    with another create.
    """
    year = utcnow().year
    number = await _students_created_in(db, year) + 1
    while number <= 9999:
        candidate = f"{year}-{number:04d}"
        if not await _student_no_taken(db, candidate):
            return candidate
        number += 1
    raise Conflict("Could not allocate a student number", code="student_no_taken")


async def list_students(
    db: AsyncSession, *, q: str, is_active: bool, page: PageParams
) -> Page[Student]:
    """One page of students, active by default, in the contract's order.

    ``q`` matches an exact ``student_no`` prefix or a case-insensitive substring
    of any name part. Matching is done on ``lower(column)`` and the term is
    escaped, so ``%`` and ``_`` are literal characters rather than wildcards.
    """
    statement = select(Student).where(Student.is_active.is_(is_active))
    term = q.strip()
    if term:
        lowered = term.lower()
        name_matches = [
            func.lower(Student.first_name).contains(lowered, autoescape=True),
            func.lower(Student.middle_name).contains(lowered, autoescape=True),
            func.lower(Student.last_name).contains(lowered, autoescape=True),
            func.lower(Student.suffix).contains(lowered, autoescape=True),
        ]
        statement = statement.where(
            or_(Student.student_no.startswith(term, autoescape=True), *name_matches)
        )
    # Written explicitly: ``paginate`` only injects ``ORDER BY id`` when the
    # statement carries no ordering at all, so this is the contract's order.
    statement = statement.order_by(Student.last_name, Student.first_name, Student.id)
    return await paginate(db, statement, page.page, page.page_size)


async def get_student(db: AsyncSession, student_id: int) -> Student:
    return await _load(db, student_id)


async def create_student(db: AsyncSession, *, actor: User, data: StudentCreateRequest) -> Student:
    """Create one student, refusing a taken number or a probable duplicate."""
    conflict: Conflict | None = None
    for _attempt in range(2):
        await begin_immediate(db)
        try:
            if data.student_no is not None and await _student_no_taken(db, data.student_no):
                raise Conflict(
                    f"Student number {data.student_no!r} is already taken",
                    code="student_no_taken",
                )

            matches = await _duplicate_matches(
                db,
                first_name=data.first_name,
                last_name=data.last_name,
                birth_date=data.birth_date,
            )
            if matches and not data.allow_duplicate:
                raise Conflict(
                    "An active student with the same name and birth date already exists",
                    code="possible_duplicate",
                    errors=[_candidate(match) for match in matches],
                )

            student_no = data.student_no or await _next_student_no(db)
            student = Student(
                student_no=student_no,
                first_name=data.first_name,
                middle_name=data.middle_name,
                last_name=data.last_name,
                suffix=data.suffix,
                sex=data.sex,
                birth_date=data.birth_date,
                address=data.address,
                guardian_name=data.guardian_name,
                guardian_contact=data.guardian_contact,
                is_active=True,
                created_by=actor.id,
            )
            db.add(student)
            await db.flush()
            await audit.record(
                db,
                actor=actor,
                action=(
                    "student.created_duplicate"
                    if matches and data.allow_duplicate
                    else "student.created"
                ),
                entity_type="student",
                entity_id=student.id,
                after=_snapshot(student),
            )
            await db.commit()
            return student
        except IntegrityError:
            # The unique index is the arbiter: an explicit number is a 409, a
            # generated one gets exactly one recount before it is a 409 too.
            await db.rollback()
            conflict = Conflict(
                "That student number was taken by another request", code="student_no_taken"
            )
            if data.student_no is not None:
                raise conflict from None
    raise conflict or Conflict("Could not create the student", code="student_no_taken")


async def update_student(
    db: AsyncSession,
    *,
    actor: User,
    student_id: int,
    changes: dict[str, Any],
    expected_updated_at: dt.datetime | None,
) -> Student:
    """Apply a partial update, including the soft delete via ``is_active``."""
    await begin_immediate(db)
    student = await _load(db, student_id)

    if expected_updated_at is not None and _as_utc(student.updated_at) != _as_utc(
        expected_updated_at
    ):
        raise StaleWrite("The student changed since it was read", code="stale_write")

    values: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in MUTABLE_FIELDS:
            continue
        if value is None and key not in NULLABLE_FIELDS:
            continue
        if getattr(student, key) == value:
            continue
        values[key] = value

    if not values:
        # Close the write lock before the no-op response. Rollback expires the
        # instance, so reload it to keep the router's model_validate safe.
        await db.rollback()
        await db.refresh(student)
        return student

    before = _snapshot(student)
    # The write lock is already held, so the read-time comparison above is
    # authoritative; no conditional WHERE is needed to close the race.
    await db.execute(
        update(Student)
        .where(Student.id == student_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await db.refresh(student)

    action = "student.updated"
    if "is_active" in values:
        action = "student.deactivated" if values["is_active"] is False else "student.reactivated"
    await audit.record(
        db,
        actor=actor,
        action=action,
        entity_type="student",
        entity_id=student_id,
        before=before,
        after=_snapshot(student),
    )
    await db.commit()
    return student
