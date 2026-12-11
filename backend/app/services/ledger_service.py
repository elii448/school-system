"""The ledger posting engine: the only writer of ``ledger_entries``.

Four operations, one transaction discipline:

* ``post_entry`` — validate, allocate a receipt for a payment, append one row,
  store the replayed response under the idempotency key and audit. All of it is
  one ``BEGIN IMMEDIATE`` transaction, so two concurrent requests cannot read the
  same ``next_value`` or both win the same idempotency key.
* ``void_entry`` — append the mirrored reversal. The original row is never
  touched; the reversal's ``receipt_no`` is ``NULL`` so the original keeps the
  number it was issued.
* ``list_entries`` / ``get_balance`` — reads over the **effective** rows.

Two interpretations of the contract are deliberately conservative and are
recorded in the session record:

1. **Effective means "not a reversal and not itself reversed."** The contract's
   prose says only "no row points at it", but a voided charge would then leave
   its own mirror (which nothing points at) contributing ``-amount`` — the
   "voided charge disappears from the balance" rule could never pass. Excluding
   reversals as well keeps a voided pair at exactly zero: nothing is deleted.
2. **The reversal does not copy the charge-dedupe pair.** Copying
   ``enrollment_id``/``fee_schedule_item_id`` onto a mirror whose
   ``entry_type`` is still ``charge`` would collide with
   ``ux_ledger_charge_item`` and make every F12 charge un-voidable. The mirror
   clears both; the original keeps them, so the same fee item still cannot be
   charged twice on one enrollment.

Validation of the two optional references uses ``Base.metadata.tables`` rather
than importing another feature's model module: F11 owns the ledger, not
enrollment or fee schedules, and this is the same pattern
``fee_schedule_service.item_in_use`` already uses in the other direction.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, case, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import audit
from app.config import settings, utcnow
from app.database import Base, begin_immediate
from app.errors import BadRequest, Conflict, NotFound, ValidationFailed
from app.models.document_sequence import DocumentSequence
from app.models.idempotency_key import IdempotencyKey as IdempotencyKeyRow
from app.models.ledger_entry import LedgerEntry
from app.models.school_year import SchoolYear
from app.models.student import Student
from app.models.user import User
from app.pagination import Page, PageParams, paginate
from app.schemas.ledger import (
    BalanceResponse,
    LedgerEntryCreateRequest,
    LedgerEntryResponse,
)

POST_ENDPOINT = "POST /api/v1/ledger/entries"
# The shared header dependency rejects only a blank key; a bounded key keeps
# the TEXT primary key from growing without limit.
MAX_IDEMPOTENCY_KEY_LENGTH = 255
RECEIPT_KIND = "receipt"
RECEIPT_PREFIX = "AR"
VOID_PREFIX = "VOID: "

# A distinct alias keeps the anti-reversal subquery independent of the outer row.
_Reversal = aliased(LedgerEntry)


@dataclass(frozen=True)
class Replay:
    """A stored idempotent response, replayed byte-for-byte by the router."""

    status_code: int
    body: str


# ----------------------------------------------------------------- helpers ---
def _utc(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _snapshot(entry: LedgerEntry) -> dict[str, object]:
    """The auditable part of a ledger row (no secrets live here at all)."""
    return {
        "student_id": entry.student_id,
        "school_year_id": entry.school_year_id,
        "entry_type": entry.entry_type,
        "amount_minor": entry.amount_minor,
        "description": entry.description,
        "fee_schedule_item_id": entry.fee_schedule_item_id,
        "enrollment_id": entry.enrollment_id,
        "receipt_no": entry.receipt_no,
        "payment_method": entry.payment_method,
        "reference_no": entry.reference_no,
        "paid_at": None if entry.paid_at is None else entry.paid_at.isoformat(),
        "adjustment_reason": entry.adjustment_reason,
        "reversal_of_id": entry.reversal_of_id,
        "posted_by": entry.posted_by,
        "posted_at": _utc(entry.posted_at).isoformat(),
    }


def _request_hash(payload: LedgerEntryCreateRequest) -> str:
    """SHA-256 of the canonical client body, **before** any server default.

    ``exclude_none`` is what makes an omitted ``paid_at`` hash the same on every
    retry; hashing after the service defaulted it would change the digest at
    midnight and report a legitimate replay as an idempotency conflict.
    """
    canonical = json.dumps(
        payload.model_dump(mode="json", exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _effective() -> ColumnElement[bool]:
    """SQL predicate for "counts towards the balance".

    A row is effective when it is not a reversal *and* nothing reverses it, so a
    voided pair contributes zero while both rows remain in the table.
    """
    reversed_ids = select(_Reversal.reversal_of_id).where(_Reversal.reversal_of_id.is_not(None))
    return and_(
        LedgerEntry.reversal_of_id.is_(None),
        LedgerEntry.id.not_in(reversed_ids),
    )


def _field_error(code: str, field: str, detail: str) -> ValidationFailed:
    return ValidationFailed(
        detail,
        code=code,
        errors=[{"loc": ["body", field], "message": detail, "type": "value_error"}],
    )


def _integrity_message(error: IntegrityError) -> str:
    return str(getattr(error, "orig", error)).upper()


async def _reference_exists(db: AsyncSession, table_name: str, row_id: int) -> bool:
    """Whether ``row_id`` exists in a table F11 references but does not own."""
    table = Base.metadata.tables.get(table_name)
    if table is None:
        return False
    statement = select(func.count()).select_from(table).where(table.c.id == row_id)
    return int((await db.execute(statement)).scalar_one()) > 0


async def _allocate_receipt_no(db: AsyncSession, year: SchoolYear) -> str:
    """Reserve the next receipt number for a year inside the caller's transaction.

    The upsert and the read-back share the caller's ``BEGIN IMMEDIATE`` lock, so
    two concurrent payments are serialised and can never observe the same
    ``next_value``. A rolled-back allocation may skip a value; reusing one is
    what the contract forbids, not skipping.
    """
    statement = (
        sqlite_insert(DocumentSequence)
        .values(kind=RECEIPT_KIND, school_year_id=year.id, next_value=1)
        .on_conflict_do_update(
            index_elements=["kind", "school_year_id"],
            set_={"next_value": DocumentSequence.next_value + 1},
        )
    )
    await db.execute(statement)
    value = (
        await db.execute(
            select(DocumentSequence.next_value).where(
                DocumentSequence.kind == RECEIPT_KIND,
                DocumentSequence.school_year_id == year.id,
            )
        )
    ).scalar_one()
    return f"{RECEIPT_PREFIX}-{year.start_date.year}-{int(value):06d}"


async def _lookup_replay(db: AsyncSession, *, key: str, request_hash: str) -> Replay | None:
    """The stored response for this key, or a 409 if the body differs."""
    stored = (
        await db.execute(select(IdempotencyKeyRow).where(IdempotencyKeyRow.key == key))
    ).scalar_one_or_none()
    if stored is None:
        return None
    if stored.request_hash != request_hash:
        raise Conflict(
            "This Idempotency-Key was already used for a different request body",
            code="idempotency_conflict",
        )
    return Replay(status_code=stored.status_code, body=stored.response_json)


# ------------------------------------------------------------------ writes ---
async def post_entry(
    db: AsyncSession,
    *,
    actor: User,
    payload: LedgerEntryCreateRequest,
    idempotency_key: str,
) -> LedgerEntryResponse | Replay:
    """Append one posting, or replay the response already stored for this key."""
    if len(idempotency_key) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise BadRequest(
            f"Idempotency-Key must be at most {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
            code="idempotency_key_too_long",
        )
    # Must be the first statement: a read first would open a deferred transaction
    # and make the write lock a no-op.
    await begin_immediate(db)

    request_hash = _request_hash(payload)
    replay = await _lookup_replay(db, key=idempotency_key, request_hash=request_hash)
    if replay is not None:
        # Release the write lock before the dependency teardown closes the session.
        await db.rollback()
        return replay

    # 1. The student: the subject of the ledger, so a dangling id is a 404.
    student = await db.get(Student, payload.student_id)
    if student is None:
        raise NotFound(f"Student {payload.student_id} does not exist", code="student_not_found")
    if not student.is_active:
        raise _field_error(
            "inactive_student",
            "student_id",
            f"Student {payload.student_id} is not active",
        )

    # 2. Body reference data: a bad id is a 422 field failure, not a 404.
    year = await db.get(SchoolYear, payload.school_year_id)
    if year is None:
        raise _field_error(
            "school_year_not_found",
            "school_year_id",
            f"School year {payload.school_year_id} does not exist",
        )
    if payload.enrollment_id is not None and not await _reference_exists(
        db, "enrollments", payload.enrollment_id
    ):
        raise _field_error(
            "enrollment_not_found",
            "enrollment_id",
            f"Enrollment {payload.enrollment_id} does not exist",
        )
    if payload.fee_schedule_item_id is not None and not await _reference_exists(
        db, "fee_schedule_items", payload.fee_schedule_item_id
    ):
        raise _field_error(
            "fee_schedule_item_not_found",
            "fee_schedule_item_id",
            f"Fee schedule item {payload.fee_schedule_item_id} does not exist",
        )

    # 3. The sign flip happens exactly once, here at the boundary.
    if payload.entry_type == "payment":
        amount_minor = -payload.amount_minor
        receipt_no = await _allocate_receipt_no(db, year)
        paid_at = payload.paid_at if payload.paid_at is not None else settings.today()
    else:
        amount_minor = payload.amount_minor
        receipt_no = None
        paid_at = payload.paid_at

    entry = LedgerEntry(
        student_id=payload.student_id,
        school_year_id=payload.school_year_id,
        entry_type=payload.entry_type,
        amount_minor=amount_minor,
        description=payload.description,
        fee_schedule_item_id=payload.fee_schedule_item_id,
        enrollment_id=payload.enrollment_id,
        receipt_no=receipt_no,
        payment_method=payload.payment_method,
        reference_no=payload.reference_no,
        paid_at=paid_at,
        adjustment_reason=payload.adjustment_reason,
        reversal_of_id=None,
        posted_by=actor.id,
        posted_at=utcnow(),
    )
    db.add(entry)
    try:
        # Narrow scope: a later failure (audit, idempotency insert, commit) must
        # not be misreported as a duplicate charge.
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        message = _integrity_message(error)
        if "RECEIPT_NO" in message:
            raise Conflict(
                "This receipt number is already in use", code="receipt_conflict"
            ) from None
        if "FEE_SCHEDULE_ITEM_ID" in message or "ENROLLMENT_ID" in message:
            raise Conflict(
                "This fee schedule item is already charged on this enrollment",
                code="duplicate_charge_item",
            ) from None
        raise

    response = LedgerEntryResponse.model_validate(entry)
    await audit.record(
        db,
        actor=actor,
        action="ledger.posted",
        entity_type="ledger_entry",
        entity_id=entry.id,
        after=_snapshot(entry),
    )
    # 4. Stored in the same transaction as the entry it describes.
    db.add(
        IdempotencyKeyRow(
            key=idempotency_key,
            endpoint=POST_ENDPOINT,
            request_hash=request_hash,
            status_code=201,
            response_json=response.model_dump_json(),
            created_at=utcnow(),
        )
    )
    await db.commit()
    return response


async def void_entry(
    db: AsyncSession, *, actor: User, entry_id: int, reason: str
) -> LedgerEntryResponse:
    """Append the mirrored reversal for ``entry_id``; never mutate the original."""
    await begin_immediate(db)

    original = await db.get(LedgerEntry, entry_id)
    if original is None:
        raise NotFound(f"Ledger entry {entry_id} does not exist", code="ledger_entry_not_found")
    already = (
        await db.execute(
            select(LedgerEntry.id).where(LedgerEntry.reversal_of_id == entry_id).limit(1)
        )
    ).scalar_one_or_none()
    if already is not None:
        raise Conflict(
            f"Ledger entry {entry_id} has already been reversed", code="already_reversed"
        )

    before = _snapshot(original)
    mirror = LedgerEntry(
        student_id=original.student_id,
        school_year_id=original.school_year_id,
        entry_type=original.entry_type,
        amount_minor=-original.amount_minor,
        description=f"{VOID_PREFIX}{original.description}",
        # The dedupe pair is cleared: with entry_type still 'charge', keeping it
        # would collide with ux_ledger_charge_item (see the module docstring).
        fee_schedule_item_id=None,
        enrollment_id=None,
        # The original keeps its number; a reversal is never issued one.
        receipt_no=None,
        payment_method=original.payment_method,
        reference_no=original.reference_no,
        paid_at=original.paid_at,
        adjustment_reason=original.adjustment_reason,
        reversal_of_id=original.id,
        posted_by=actor.id,
        posted_at=utcnow(),
    )
    db.add(mirror)
    await db.flush()

    response = LedgerEntryResponse.model_validate(mirror)
    await audit.record(
        db,
        actor=actor,
        action="ledger.voided",
        entity_type="ledger_entry",
        entity_id=original.id,
        before=before,
        after={**_snapshot(mirror), "reason": reason},
    )
    await db.commit()
    return response


# ------------------------------------------------------------------- reads ---
async def list_entries(
    db: AsyncSession,
    *,
    student_id: int,
    school_year_id: int | None,
    include_voided: bool,
    page: PageParams,
) -> Page[LedgerEntryResponse]:
    """One ordered page of a student's journal, effective rows by default."""
    if await db.get(Student, student_id) is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")

    statement = select(LedgerEntry).where(LedgerEntry.student_id == student_id)
    if school_year_id is not None:
        statement = statement.where(LedgerEntry.school_year_id == school_year_id)
    if not include_voided:
        statement = statement.where(_effective())
    statement = statement.order_by(LedgerEntry.id)

    rows = await paginate(db, statement, page.page, page.page_size)
    return Page[LedgerEntryResponse](
        items=[LedgerEntryResponse.model_validate(item) for item in rows.items],
        total=rows.total,
        page=rows.page,
        page_size=rows.page_size,
    )


async def get_balance(
    db: AsyncSession, *, student_id: int, school_year_id: int | None
) -> BalanceResponse:
    """The signed per-type sums, computed by one aggregate statement in SQL."""
    if await db.get(Student, student_id) is None:
        raise NotFound(f"Student {student_id} does not exist", code="student_not_found")

    filters: list[ColumnElement[bool]] = [
        LedgerEntry.student_id == student_id,
        _effective(),
    ]
    if school_year_id is not None:
        filters.append(LedgerEntry.school_year_id == school_year_id)

    statement = select(
        func.coalesce(
            func.sum(case((LedgerEntry.entry_type == "charge", LedgerEntry.amount_minor), else_=0)),
            0,
        ),
        func.coalesce(
            func.sum(
                case((LedgerEntry.entry_type == "payment", LedgerEntry.amount_minor), else_=0)
            ),
            0,
        ),
        func.coalesce(
            func.sum(
                case((LedgerEntry.entry_type == "adjustment", LedgerEntry.amount_minor), else_=0)
            ),
            0,
        ),
        func.coalesce(func.sum(LedgerEntry.amount_minor), 0),
    ).where(*filters)

    charges, payments, adjustments, balance = (await db.execute(statement)).one()
    return BalanceResponse(
        student_id=student_id,
        school_year_id=school_year_id,
        charges_minor=int(charges),
        payments_minor=int(payments),
        adjustments_minor=int(adjustments),
        balance_minor=int(balance),
        currency=settings.currency,
        unbilled=int(charges) == 0,
        as_of=utcnow(),
    )
