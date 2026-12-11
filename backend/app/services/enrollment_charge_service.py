"""F12 · enrollment → tuition auto-posting: the seam that closes the loop.

The PRD's hypothesis is that the registrar enrolls a student once and the
accounting officer immediately sees the balance. This module is the only place
that turns a fee schedule into charges, and it deliberately owns no transaction of
its own:

* Charges are posted through :func:`app.services.ledger_service.post_entry` — the
  one writer of ``ledger_entries`` — so receipt numbering, the audit row, the
  append-only rule and the idempotency store behave exactly as they do on the
  HTTP posting path. ``A11-F12`` retargets the contract to that seam, which is a
  *committing* seam: ``post_entry`` takes ``BEGIN IMMEDIATE`` itself, so this
  module must never hold an open transaction when it calls in. Every read it does
  first is closed with a read-only ``commit()`` (``expire_on_commit=False``, so
  the caller's ORM objects stay usable) rather than ``rollback()``, which would
  expire them and turn the next attribute access into an async lazy-load.
* **Idempotency is per fee item**, keyed ``enrollment:{id}:fee:{item_id}``. A
  re-activation replays the stored response instead of duplicating a charge, and
  a partial failure is retried safely, item by item.
* **The price is frozen at enrollment time.** The schedule is read once; a later
  schedule edit never mutates a posted row. The ledger is append-only, so the
  correction path is a void plus an adjustment (F11), never an ``UPDATE``. For the
  same reason the **billing level** is frozen: once an enrollment has charges, a
  later placement correction does not re-bill the new level's price list — that
  would charge one student two tuition rates for one year and nothing in
  ``unbilled`` would reveal it. The mismatch is audited instead.
* **A missing schedule is not an error.** The school may enroll before fees are
  finalised; the enrollment is then ``unbilled`` — a visible, queryable state
  (``GET /enrollments?unbilled=true``) and a report (F15).
* **A ledger outage must not block the registrar.** A per-item failure is skipped
  and audited as ``enrollment.charge_failed``; the enrollment stays created and
  ``unbilled``, which is the state a retry can fix. That replaces the command
  file's "the whole enrollment rolls back" test, per ``A11-F12``.

``unbilled`` is the *effective* predicate, shared with the balance so the two can
never disagree: a charge counts only when it is not a reversal and nothing
reverses it. Without the second half, a voided tuition charge would leave the
student looking billed forever.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.errors import Conflict, Forbidden, InternalError, Unauthorized
from app.models.enrollment import Enrollment
from app.models.fee_schedule import FeeSchedule, FeeScheduleItem
from app.models.ledger_entry import LedgerEntry
from app.models.user import User
from app.permissions import has_capability
from app.schemas.enrollment import EnrollmentDetail, EnrollmentSummary
from app.schemas.ledger import LedgerEntryCreateRequest
from app.services import ledger_service

CHARGE_ENTRY_TYPE = "charge"
# One deterministic key per (enrollment, fee item): a replay, never a duplicate.
IDEMPOTENCY_KEY_TEMPLATE = "enrollment:{enrollment_id}:fee:{item_id}"
UNBILLED_ACTION = "enrollment.unbilled"
CHARGE_FAILED_ACTION = "enrollment.charge_failed"
LEVEL_CHANGED_ACTION = "enrollment.level_changed_after_billing"


@dataclass(frozen=True)
class ChargeResult:
    """What the posting attempt produced, for the response and for logging."""

    posted: int
    skipped: int
    unbilled: bool
    balance_minor: int


# ------------------------------------------------------- shared predicates ---
def _has_effective_charge() -> ColumnElement[bool]:
    """Correlated ``EXISTS``: this enrollment has a live charge row.

    ``ledger_service._effective()`` is reused deliberately rather than restated:
    F15 and F11 must answer "does this row count?" identically, and a second copy
    of ``reversal_of_id IS NULL AND nothing reverses it`` is exactly how the
    unbilled flag and the balance drift apart.
    """
    return (
        select(LedgerEntry.id)
        .where(
            LedgerEntry.enrollment_id == Enrollment.id,
            LedgerEntry.entry_type == CHARGE_ENTRY_TYPE,
            ledger_service._effective(),
        )
        .exists()
    )


def unbilled_condition() -> ColumnElement[bool]:
    """``WHERE`` fragment: the enrollment has no effective charge (its own year)."""
    return ~_has_effective_charge()


# ------------------------------------------------------------------ reads ---
async def _billed_level_id(db: AsyncSession, enrollment_id: int) -> int | None:
    """The level this enrollment's charges came from, or ``None`` if it never billed.

    Read back through ``fee_schedule_items`` on purpose: a *voided* charge keeps its
    pair (the tombstone is permanent), so the governing price list stays pinned even
    after a correction.
    """
    statement = (
        select(FeeSchedule.level_id)
        .join(FeeScheduleItem, FeeScheduleItem.fee_schedule_id == FeeSchedule.id)
        .join(LedgerEntry, LedgerEntry.fee_schedule_item_id == FeeScheduleItem.id)
        .where(
            LedgerEntry.enrollment_id == enrollment_id,
            LedgerEntry.entry_type == CHARGE_ENTRY_TYPE,
        )
        .limit(1)
    )
    return (await db.execute(statement)).scalar_one_or_none()


async def _schedule_items(
    db: AsyncSession, *, school_year_id: int, level_id: int
) -> list[tuple[int, str, str, int]]:
    """The priced lines for ``(year, level)``, as plain tuples in display order.

    Columns, not ORM instances: the caller closes the read transaction before
    posting, and an expired ORM row would be unreadable without a lazy load.
    """
    statement = (
        select(
            FeeScheduleItem.id,
            FeeScheduleItem.category,
            FeeScheduleItem.description,
            FeeScheduleItem.amount_minor,
        )
        .join(FeeSchedule, FeeSchedule.id == FeeScheduleItem.fee_schedule_id)
        .where(
            FeeSchedule.school_year_id == school_year_id,
            FeeSchedule.level_id == level_id,
        )
        .order_by(FeeScheduleItem.sort_order, FeeScheduleItem.id)
    )
    return [(row[0], row[1], row[2], row[3]) for row in (await db.execute(statement)).all()]


async def _charged_item_ids(db: AsyncSession, enrollment_id: int) -> set[int]:
    """Fee items that already own a charge row on this enrollment.

    The predicate is deliberately wider than ``_effective()``: ``ux_ledger_charge_item``
    is a permanent tombstone, so a *voided* charge still owns its pair. Skipping
    those items before calling ``post_entry`` matters for two reasons: a re-post
    of the same pair is a 409 ``duplicate_charge_item``, and — worse — if the fee
    schedule's amount was edited in between, the payload hash changes and the
    deterministic key answers 409 ``idempotency_conflict``. A re-activation must
    not fail because a price list was corrected.
    """
    rows = await db.execute(
        select(LedgerEntry.fee_schedule_item_id).where(
            LedgerEntry.enrollment_id == enrollment_id,
            LedgerEntry.entry_type == CHARGE_ENTRY_TYPE,
            LedgerEntry.fee_schedule_item_id.is_not(None),
        )
    )
    # The WHERE clause already excludes NULL; the filter is for the type checker.
    return {int(value) for value in rows.scalars().all() if value is not None}


async def _balance_minor(db: AsyncSession, *, student_id: int, school_year_id: int) -> int:
    """The student's year balance, through the ledger's own read path."""
    balance = await ledger_service.get_balance(
        db, student_id=student_id, school_year_id=school_year_id
    )
    return balance.balance_minor


async def _is_unbilled(db: AsyncSession, enrollment_id: int) -> bool:
    """Whether *this* enrollment has no effective charge.

    The id is bound explicitly rather than correlated: a bare
    ``select(_has_effective_charge())`` has no outer ``FROM`` for ``Enrollment``,
    so SQLAlchemy puts ``enrollments`` inside the subquery and the predicate
    degrades into "does *some* enrollment have a charge?" — which reports a
    partially failed posting as billed in any school that has any charge at all.
    """
    statement = select(
        select(LedgerEntry.id)
        .where(
            LedgerEntry.enrollment_id == enrollment_id,
            LedgerEntry.entry_type == CHARGE_ENTRY_TYPE,
            ledger_service._effective(),
        )
        .exists()
    )
    return not bool((await db.execute(statement)).scalar_one())


async def charge_state(
    db: AsyncSession, enrollments: Sequence[EnrollmentSummary]
) -> dict[int, tuple[bool, int]]:
    """``{enrollment_id: (unbilled, balance_minor)}`` for a page, in two queries.

    Deliberately batched: the list endpoint must flag an unbilled student without
    a second call and without an N+1 per row.
    """
    if not enrollments:
        return {}

    ids = [item.id for item in enrollments]
    charged = set(
        (
            await db.execute(
                select(LedgerEntry.enrollment_id)
                .where(
                    LedgerEntry.enrollment_id.in_(ids),
                    LedgerEntry.entry_type == CHARGE_ENTRY_TYPE,
                    ledger_service._effective(),
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )

    student_ids = {item.student_id for item in enrollments}
    year_ids = {item.school_year_id for item in enrollments}
    totals = await db.execute(
        select(
            LedgerEntry.student_id,
            LedgerEntry.school_year_id,
            func.coalesce(func.sum(LedgerEntry.amount_minor), 0),
        )
        .where(
            LedgerEntry.student_id.in_(student_ids),
            LedgerEntry.school_year_id.in_(year_ids),
            ledger_service._effective(),
        )
        .group_by(LedgerEntry.student_id, LedgerEntry.school_year_id)
    )
    balances = {(row[0], row[1]): int(row[2]) for row in totals.all()}

    return {
        item.id: (
            item.id not in charged,
            balances.get((item.student_id, item.school_year_id), 0),
        )
        for item in enrollments
    }


async def decorate_summaries(
    db: AsyncSession, enrollments: Sequence[EnrollmentSummary]
) -> list[EnrollmentSummary]:
    """Fill ``unbilled``/``balance_minor`` on a page of summaries."""
    state = await charge_state(db, enrollments)
    return [
        item.model_copy(update={"unbilled": state[item.id][0], "balance_minor": state[item.id][1]})
        for item in enrollments
    ]


async def decorate_detail(db: AsyncSession, detail: EnrollmentDetail) -> EnrollmentDetail:
    """Fill the charge fields on a read path; a read never posts, so posted is 0."""
    state = await charge_state(db, [detail])
    unbilled, balance = state[detail.id]
    return detail.model_copy(
        update={
            "charges_posted": 0,
            "unbilled": unbilled,
            "balance_minor": balance,
        }
    )


def apply_result(detail: EnrollmentDetail, result: ChargeResult) -> EnrollmentDetail:
    """The create/re-activate response: the same detail plus what was just posted."""
    return detail.model_copy(
        update={
            "charges_posted": result.posted,
            "unbilled": result.unbilled,
            "balance_minor": result.balance_minor,
        }
    )


# ----------------------------------------------------------------- writes ---
async def _record_unbilled(
    db: AsyncSession, *, actor: User, enrollment_id: int, reason: str
) -> None:
    """The queryable signal that tuition was not (fully) posted. Committed here."""
    await audit.record(
        db,
        actor=actor,
        action=UNBILLED_ACTION,
        entity_type="enrollment",
        entity_id=enrollment_id,
        after={"reason": reason},
    )
    await db.commit()


async def _record_level_change(
    db: AsyncSession,
    *,
    actor: User,
    enrollment_id: int,
    billed_level_id: int,
    level_id: int,
) -> None:
    """A placement correction after billing: the charges stay on the billed level."""
    await audit.record(
        db,
        actor=actor,
        action=LEVEL_CHANGED_ACTION,
        entity_type="enrollment",
        entity_id=enrollment_id,
        after={
            "reason": "level_changed_after_billing",
            "billed_level_id": billed_level_id,
            "current_level_id": level_id,
        },
    )
    await db.commit()


async def _record_failure(
    db: AsyncSession,
    *,
    actor: User,
    actor_id: int,
    enrollment_id: int,
    item_id: int,
    error: Exception,
) -> None:
    """Audit one skipped item, then leave the session usable for the next one."""
    await db.rollback()
    # ``rollback`` expires every instance, so the actor needs re-loading before
    # any attribute access; a stale object would raise MissingGreenlet.
    fresh = await db.get(User, actor_id)
    # ``audit.record`` accepts a missing actor; losing the row would erase the only
    # trace that this item was skipped.
    await audit.record(
        db,
        actor=fresh,
        action=CHARGE_FAILED_ACTION,
        entity_type="enrollment",
        entity_id=enrollment_id,
        after={
            "fee_schedule_item_id": item_id,
            "error": type(error).__name__,
            "code": getattr(error, "code", None),
        },
    )
    await db.commit()


async def post_enrollment_charges(
    db: AsyncSession, enrollment: Enrollment | EnrollmentDetail, actor: User
) -> ChargeResult:
    """Post one charge per schedule item for this enrollment, idempotently.

    Returns what happened; never raises for a per-item ledger failure, because the
    enrollment is already committed and ``unbilled`` is the honest, retryable state.
    """
    # Defence in depth: the router already gates the request, but this function
    # writes ledger rows, and ``POST /ledger/entries`` is accounting-only. Rather
    # than leaving that boundary implicitly bypassed, the seam names the two
    # capabilities that may legitimately cause a posting.
    if not (
        has_capability(actor.role, "enrollment:write") or has_capability(actor.role, "ledger:write")
    ):
        raise Forbidden(
            "Posting enrollment charges requires enrollment:write or ledger:write",
            code="capability_not_allowed",
            extra={"required_capability": "enrollment:write"},
        )

    enrollment_id = enrollment.id
    student_id = enrollment.student_id
    school_year_id = enrollment.school_year_id
    level_id = enrollment.level_id
    actor_id = actor.id

    billed_level_id = await _billed_level_id(db, enrollment_id)
    # The schedule that governs this enrollment is the one it was first billed
    # from; a placement correction after billing must not add a second price list.
    target_level_id = billed_level_id if billed_level_id is not None else level_id
    items = await _schedule_items(db, school_year_id=school_year_id, level_id=target_level_id)
    charged = await _charged_item_ids(db, enrollment_id)
    # ``post_entry`` opens with BEGIN IMMEDIATE; a live read transaction would make
    # it a no-op. ``commit`` (not ``rollback``) keeps the ORM instances unexpired.
    await db.commit()

    if billed_level_id is not None and billed_level_id != level_id:
        await _record_level_change(
            db,
            actor=actor,
            enrollment_id=enrollment_id,
            billed_level_id=billed_level_id,
            level_id=level_id,
        )

    if not items:
        balance_minor = await _balance_minor(
            db, student_id=student_id, school_year_id=school_year_id
        )
        await _record_unbilled(db, actor=actor, enrollment_id=enrollment_id, reason="no_schedule")
        return ChargeResult(posted=0, skipped=0, unbilled=True, balance_minor=balance_minor)

    posted = 0
    skipped = 0
    failures = 0
    for item_id, category, description, amount_minor in items:
        if item_id in charged:
            skipped += 1
            continue
        if amount_minor <= 0:
            # ``amount_minor >= 0`` is legal on a schedule, but the ledger's CHECK
            # forbids a zero posting. A zero line is simply not billable.
            skipped += 1
            continue
        key = IDEMPOTENCY_KEY_TEMPLATE.format(enrollment_id=enrollment_id, item_id=item_id)
        try:
            # Built inside the guard: an out-of-contract schedule row must become a
            # recorded per-item failure, not a 500 after the other charges committed.
            payload = LedgerEntryCreateRequest(
                student_id=student_id,
                school_year_id=school_year_id,
                entry_type=CHARGE_ENTRY_TYPE,
                amount_minor=amount_minor,
                description=f"{category.title()} - {description}",
                enrollment_id=enrollment_id,
                fee_schedule_item_id=item_id,
            )
            result = await ledger_service.post_entry(
                db, actor=actor, payload=payload, idempotency_key=key
            )
        except (Forbidden, Unauthorized, InternalError):
            # An authorization failure or a bug is never "unbilled": reporting it as
            # success would hide a security event behind a normal 201.
            raise
        except Conflict as error:
            if error.code == "duplicate_charge_item":
                # ``ux_ledger_charge_item`` is a permanent tombstone: this pair was
                # charged (and possibly voided) in this enrollment's lifetime.
                skipped += 1
                continue
            raise
        except SQLAlchemyError as error:
            # Only a database outage is survivable: the enrollment is already
            # committed and ``unbilled`` is the honest, retryable state. A bad
            # reference or a code defect stays loud rather than shipping green.
            await _record_failure(
                db,
                actor=actor,
                actor_id=actor_id,
                enrollment_id=enrollment_id,
                item_id=item_id,
                error=error,
            )
            skipped += 1
            failures += 1
            continue
        if isinstance(result, ledger_service.Replay):
            skipped += 1
        else:
            posted += 1

    balance_minor = await _balance_minor(db, student_id=student_id, school_year_id=school_year_id)
    unbilled = await _is_unbilled(db, enrollment_id)
    if unbilled:
        await _record_unbilled(
            db,
            actor=actor,
            enrollment_id=enrollment_id,
            reason="charge_failed" if failures else "no_effective_charge",
        )
    return ChargeResult(
        posted=posted,
        skipped=skipped,
        unbilled=unbilled,
        balance_minor=balance_minor,
    )
