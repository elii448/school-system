"""Report aggregation for ``/api/v1/reports``.

Three rules shape every query here, and each exists because the report is
compared against the ledger by a human:

* **Effective entries only.** A voided posting is two rows: the original and the
  mirrored reversal that points at it through ``reversal_of_id``. Neither counts.
  The predicate is expressed as the contract's ``NOT EXISTS`` rather than by
  importing ``ledger_service._effective`` — a private helper of another feature
  is not an interface, and a report that silently changed meaning with F11's
  internals would be worse than one duplicated predicate that has its own test
  against ``/ledger/students/{id}/balance``.
* **Signs are used as stored.** Charges positive, payments negative, adjustments
  signed. Re-signing a payment here would make the totals contradict the ledger
  endpoint, which is the one comparison the PRD's success metric depends on.
* **Figures are summed in SQL over integer columns.** Python only adds the three
  already-summed integers of one row, so nothing accumulates in a float.

The *population* of a report is the year's enrolled-or-completed students.
``enrollments`` may hold several rows for one student in a year (a drop followed
by a re-enrollment); the report collapse keeps the ``enrolled`` row in preference
to ``completed`` and the newest row otherwise, so a student appears once, with
the placement that is actually current.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql import Subquery

from app.config import settings
from app.errors import NotFound
from app.models.enrollment import Enrollment
from app.models.ledger_entry import LedgerEntry
from app.models.level import Level
from app.models.school_year import SchoolYear
from app.models.section import Section
from app.models.student import Student
from app.models.user import User
from app.money import major
from app.pagination import PageParams
from app.schemas.reports import (
    AdjustmentRow,
    AdjustmentsResponse,
    EnrollmentSummaryResponse,
    EnrollmentSummaryRow,
    EnrollmentSummaryTotals,
    LedgerRow,
    LedgerSummaryResponse,
    LedgerTotals,
    LevelTotal,
)

#: Statuses that mean "this student is part of the year". ``dropped`` and
#: ``transferred_out`` are history, not membership.
POPULATION_STATUSES: tuple[str, ...] = ("enrolled", "completed")

#: Label for a student the registrar has not placed in a section yet.
UNPLACED = "Unplaced"

#: The reconciliation file's header, in order. Contract-fixed: the accounting
#: officer pastes these columns beside the legacy spreadsheet.
CSV_COLUMNS: tuple[str, ...] = (
    "student_no",
    "last_name",
    "first_name",
    "level",
    "section",
    "charges",
    "payments",
    "adjustments",
    "balance",
    "currency",
)


# ------------------------------------------------------------------ shared ---
def _effective() -> ColumnElement[bool]:
    """SQL predicate for "counts towards a report".

    A row is effective when it is not itself a reversal *and* nothing reverses
    it. Expressed as the contract's ``NOT EXISTS`` so the report does not depend
    on a private helper in ``ledger_service``.
    """
    reversal = aliased(LedgerEntry)
    reverses_me = (
        select(1).where(reversal.reversal_of_id == LedgerEntry.id).correlate(LedgerEntry).exists()
    )
    return and_(LedgerEntry.reversal_of_id.is_(None), ~reverses_me)


async def resolve_year(db: AsyncSession, school_year_id: int | None) -> SchoolYear:
    """The year a report is about: the one asked for, else the active year."""
    if school_year_id is not None:
        year = await db.get(SchoolYear, school_year_id)
        if year is None:
            raise NotFound(
                f"School year {school_year_id} does not exist",
                code="school_year_not_found",
            )
        return year

    statement = select(SchoolYear).where(SchoolYear.is_active.is_(True))
    year = (await db.execute(statement)).scalar_one_or_none()
    if year is None:
        raise NotFound(
            "No school year is active; pass ?school_year_id= to read a past year",
            code="no_school_year",
        )
    return year


def _population(year_id: int) -> Select[*tuple[Any, ...]]:
    """One row per student in the year, with the placement that is current."""
    # An ``enrolled`` row outranks a ``completed`` one (a re-enrollment), and the
    # newest row wins otherwise. Without the collapse, a dropped-then-enrolled
    # student would be counted twice by every ledger figure.
    priority = case((Enrollment.status == "enrolled", 0), else_=1)
    ranked = (
        select(
            Enrollment.student_id.label("student_id"),
            Enrollment.level_id.label("level_id"),
            Enrollment.section_id.label("section_id"),
            func.row_number()
            .over(
                partition_by=Enrollment.student_id,
                order_by=(priority, Enrollment.id.desc()),
            )
            .label("rank"),
        )
        .where(
            Enrollment.school_year_id == year_id,
            Enrollment.status.in_(POPULATION_STATUSES),
        )
        .subquery()
    )
    return (
        select(
            ranked.c.student_id,
            ranked.c.level_id,
            ranked.c.section_id,
            Level.name.label("level_name"),
            Section.name.label("section_name"),
        )
        .select_from(ranked)
        .join(Level, Level.id == ranked.c.level_id)
        .outerjoin(Section, Section.id == ranked.c.section_id)
        .where(ranked.c.rank == 1)
    )


def _sums_by_student(year_id: int) -> Subquery:
    """Per-student signed sums over the year's effective entries, in SQL."""
    return (
        select(
            LedgerEntry.student_id.label("student_id"),
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.entry_type == "charge", LedgerEntry.amount_minor),
                        else_=0,
                    )
                ),
                0,
            ).label("charges_minor"),
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.entry_type == "payment", LedgerEntry.amount_minor),
                        else_=0,
                    )
                ),
                0,
            ).label("payments_minor"),
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.entry_type == "adjustment", LedgerEntry.amount_minor),
                        else_=0,
                    )
                ),
                0,
            ).label("adjustments_minor"),
        )
        .where(LedgerEntry.school_year_id == year_id, _effective())
        .group_by(LedgerEntry.student_id)
        .subquery()
    )


def _ledger_query(year_id: int) -> Select[*tuple[Any, ...]]:
    """The ledger rows for one year, ordered so pagination is stable."""
    population = _population(year_id).subquery()
    sums = _sums_by_student(year_id)
    return (
        select(
            Student,
            population.c.level_name,
            population.c.section_name,
            func.coalesce(sums.c.charges_minor, 0).label("charges_minor"),
            func.coalesce(sums.c.payments_minor, 0).label("payments_minor"),
            func.coalesce(sums.c.adjustments_minor, 0).label("adjustments_minor"),
        )
        .select_from(population)
        .join(Student, Student.id == population.c.student_id)
        .outerjoin(sums, sums.c.student_id == population.c.student_id)
        # ``student_no`` is unique; ``id`` is the contract-required tiebreaker.
        .order_by(Student.student_no, Student.id)
    )


# -------------------------------------------------------- enrollment summary ---
async def enrollment_summary(db: AsyncSession, year: SchoolYear) -> EnrollmentSummaryResponse:
    """Enrollments for the year, grouped by level, section and status."""
    grouped = (
        select(
            Enrollment.level_id,
            Level.name.label("level_name"),
            Enrollment.section_id,
            Section.name.label("section_name"),
            Enrollment.status,
            func.count(Enrollment.id).label("count"),
        )
        .join(Level, Level.id == Enrollment.level_id)
        .outerjoin(Section, Section.id == Enrollment.section_id)
        .where(Enrollment.school_year_id == year.id)
        .group_by(
            Enrollment.level_id,
            Level.name,
            Level.ordinal,
            Enrollment.section_id,
            Section.name,
            Enrollment.status,
        )
        # Level order first (Kinder before Grade 1), then section, then status —
        # SQLite sorts NULL first, which is exactly "unplaced before sectioned".
        .order_by(
            Level.ordinal,
            func.coalesce(Section.name, ""),
            Enrollment.section_id,
            Enrollment.status,
        )
    )
    rows = [
        EnrollmentSummaryRow(
            level_id=level_id,
            level_name=level_name,
            section_id=section_id,
            section_name=section_name if section_name is not None else UNPLACED,
            status=status,
            count=int(count),
        )
        for level_id, level_name, section_id, section_name, status, count in (
            await db.execute(grouped)
        ).all()
    ]

    by_level_statement = (
        select(Level.id, Level.name, func.count(Enrollment.id))
        .join(Enrollment, Enrollment.level_id == Level.id)
        .where(Enrollment.school_year_id == year.id)
        .group_by(Level.id, Level.name, Level.ordinal)
        .order_by(Level.ordinal)
    )
    by_level = [
        LevelTotal(level_id=level_id, level_name=level_name, count=int(count))
        for level_id, level_name, count in (await db.execute(by_level_statement)).all()
    ]

    return EnrollmentSummaryResponse(
        school_year_id=year.id,
        school_year_name=year.name,
        rows=rows,
        totals=EnrollmentSummaryTotals(
            by_level=by_level,
            all=sum(total.count for total in by_level),
        ),
    )


# ------------------------------------------------------------ ledger summary ---
async def ledger_summary(
    db: AsyncSession, year: SchoolYear, page: PageParams
) -> LedgerSummaryResponse:
    """Per-student signed totals for the year, paginated over the students."""
    query = _ledger_query(year.id)

    # Totals describe the year, not the page: they are aggregated over the very
    # same query the rows come from, so "totals == sum of rows" cannot drift.
    totals_source = query.order_by(None).subquery()
    charges_total, payments_total, adjustments_total, students, unbilled = (
        await db.execute(
            select(
                func.coalesce(func.sum(totals_source.c.charges_minor), 0),
                func.coalesce(func.sum(totals_source.c.payments_minor), 0),
                func.coalesce(func.sum(totals_source.c.adjustments_minor), 0),
                func.count(),
                func.coalesce(
                    func.sum(case((totals_source.c.charges_minor == 0, 1), else_=0)),
                    0,
                ),
            ).select_from(totals_source)
        )
    ).one()

    page_rows: list[tuple[Any, ...]] = [
        tuple(row)
        for row in (
            await db.execute(query.offset((page.page - 1) * page.page_size).limit(page.page_size))
        ).all()
    ]
    rows = []
    for student, level_name, section_name, charges, payments, adjustments in page_rows:
        charges_minor, payments_minor, adjustments_minor = (
            int(charges),
            int(payments),
            int(adjustments),
        )
        rows.append(
            LedgerRow(
                student_id=student.id,
                student_no=student.student_no,
                student_name=student.full_name,
                level_name=level_name,
                section_name=section_name if section_name is not None else UNPLACED,
                charges_minor=charges_minor,
                payments_minor=payments_minor,
                adjustments_minor=adjustments_minor,
                balance_minor=charges_minor + payments_minor + adjustments_minor,
                unbilled=charges_minor == 0,
            )
        )

    return LedgerSummaryResponse(
        school_year_id=year.id,
        currency=settings.currency,
        rows=rows,
        totals=LedgerTotals(
            charges_minor=int(charges_total),
            payments_minor=int(payments_total),
            adjustments_minor=int(adjustments_total),
            balance_minor=int(charges_total) + int(payments_total) + int(adjustments_total),
            students=int(students),
            unbilled=int(unbilled),
        ),
        page=page.page,
        page_size=page.page_size,
        total=int(students),
    )


# -------------------------------------------------------------- adjustments ---
async def adjustments_report(
    db: AsyncSession, year: SchoolYear, reason: str | None
) -> AdjustmentsResponse:
    """The year's effective ``adjustment`` postings, optionally by reason."""
    query = (
        select(
            LedgerEntry.id,
            LedgerEntry.posted_at,
            Student,
            LedgerEntry.amount_minor,
            LedgerEntry.adjustment_reason,
            LedgerEntry.description,
            User.full_name.label("posted_by_name"),
        )
        .join(Student, Student.id == LedgerEntry.student_id)
        .outerjoin(User, User.id == LedgerEntry.posted_by)
        .where(
            LedgerEntry.school_year_id == year.id,
            LedgerEntry.entry_type == "adjustment",
            _effective(),
        )
        .order_by(LedgerEntry.posted_at, LedgerEntry.id)
    )
    if reason is not None:
        query = query.where(LedgerEntry.adjustment_reason == reason)

    rows: list[tuple[Any, ...]] = [tuple(row) for row in (await db.execute(query)).all()]

    # Count and sum in SQL over the same rows, so the log's own total cannot
    # disagree with the list it accompanies.
    source = query.order_by(None).subquery()
    total, total_minor = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(source.c.amount_minor), 0),
            ).select_from(source)
        )
    ).one()

    return AdjustmentsResponse(
        rows=[
            AdjustmentRow(
                id=int(row_id),
                posted_at=posted_at,
                student_id=student.id,
                student_no=student.student_no,
                student_name=student.full_name,
                amount_minor=int(amount_minor),
                adjustment_reason=adjustment_reason,
                description=description,
                posted_by_name=posted_by_name,
            )
            for (
                row_id,
                posted_at,
                student,
                amount_minor,
                adjustment_reason,
                description,
                posted_by_name,
            ) in rows
        ],
        total=int(total),
        total_minor=int(total_minor),
    )


# ---------------------------------------------------------------------- CSV ---
#: Excel evaluates a cell whose text starts with one of these, so a surname
#: entered as ``=cmd|...`` would run as a formula the moment the accounting
#: officer opens the file — which is the file's entire purpose. A leading
#: apostrophe is the spreadsheet's "treat as text" marker. Amount columns are
#: contract-fixed numeric strings and are never neutralised: a credit
#: legitimately starts with ``-``.
#:
#: The prefix list is F09's (``backup_service._FORMULA_PREFIXES``, used by its
#: ``_csv_value``) restated rather than imported: the two exports must stay in
#: step, and a shared constant would be a shared file neither feature owns.
_FORMULA_LEADERS: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def _csv_text(value: str) -> str:
    """Defuse a spreadsheet formula while leaving ordinary text untouched."""
    return "'" + value if value.startswith(_FORMULA_LEADERS) else value


async def reconciliation_csv(db: AsyncSession, year: SchoolYear) -> str:
    """The whole year as a ``\\r\\n``-terminated UTF-8 CSV body, BOM included.

    Amounts are major units with two decimals and no separators because the file
    is pasted into a spreadsheet beside the legacy figures; the BOM is what makes
    Excel decode ``ñ`` in a surname correctly.
    """
    rows: list[tuple[Any, ...]] = [
        tuple(row) for row in (await db.execute(_ledger_query(year.id))).all()
    ]

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for student, level_name, section_name, charges, payments, adjustments in rows:
        charges_minor, payments_minor, adjustments_minor = (
            int(charges),
            int(payments),
            int(adjustments),
        )
        writer.writerow(
            [
                _csv_text(student.student_no),
                _csv_text(student.last_name),
                _csv_text(student.first_name),
                _csv_text(level_name),
                _csv_text(section_name if section_name is not None else UNPLACED),
                # Integer arithmetic only: a -250 amount is "-2.50".
                major(charges_minor),
                major(payments_minor),
                major(adjustments_minor),
                major(charges_minor + payments_minor + adjustments_minor),
                settings.currency,
            ]
        )
    return "\ufeff" + buffer.getvalue()
