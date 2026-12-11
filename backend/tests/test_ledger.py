"""F11 · the ledger posting engine — append-only, signed, idempotent.

The first block is deliberate DDL proof: it talks to SQLite through the raw
``session`` fixture because the facts it establishes (the three tables, the four
``CHECK``s, the partial unique receipt index, the charge-dedupe index and the
``ON CONFLICT`` sequence upsert) are schema facts, not application checks. The
ledger is append-only, so the only legal mutation anywhere here is an ``INSERT``.

Everything after that drives the public HTTP contract under ``/api/v1/ledger``:
post a charge/payment/adjustment, replay an idempotent post, allocate a gapless
receipt number, void by mirrored reversal, list effective entries and read the
balance. Every amount is an integer minor unit, and the sign convention is the
contract's: charges positive, payments stored negative once at the boundary,
adjustments signed.

Nothing in this module imports an F11 model, schema or service, so the RED step
fails behaviourally against the F01 stub router (404s and missing tables) rather
than at collection time with ``ImportError``. School-year windows and receipt
prefixes are fixed dates (2026-2027 and 2025-2026) because the receipt format
``AR-{year}-{seq}`` is part of the contract, not a calendar fact.
"""

from __future__ import annotations

import asyncio
import itertools

import pytest
from app.config import settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

LEDGER_URL = "/api/v1/ledger"
ENTRIES_URL = f"{LEDGER_URL}/entries"
STUDENTS_URL = "/api/v1/students"
SCHOOL_YEARS_URL = "/api/v1/school-years"

CURRENT_YEAR = ("2026-2027", "2026-06-01", "2027-03-31")
PREVIOUS_YEAR = ("2025-2026", "2025-06-01", "2026-03-31")

ENTRY_KEYS = {
    "id",
    "student_id",
    "school_year_id",
    "entry_type",
    "amount_minor",
    "description",
    "fee_schedule_item_id",
    "enrollment_id",
    "receipt_no",
    "payment_method",
    "reference_no",
    "paid_at",
    "adjustment_reason",
    "reversal_of_id",
    "posted_by",
    "posted_at",
    "created_at",
    "currency",
}

BALANCE_KEYS = {
    "student_id",
    "school_year_id",
    "charges_minor",
    "payments_minor",
    "adjustments_minor",
    "balance_minor",
    "currency",
    "unbilled",
    "as_of",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}

LEDGER_COLUMNS = {
    "id",
    "student_id",
    "school_year_id",
    "entry_type",
    "amount_minor",
    "description",
    "fee_schedule_item_id",
    "enrollment_id",
    "receipt_no",
    "payment_method",
    "reference_no",
    "paid_at",
    "adjustment_reason",
    "reversal_of_id",
    "posted_by",
    "posted_at",
    "created_at",
}

_counter = itertools.count(1)

INSERT_LEDGER = text(
    """
    INSERT INTO ledger_entries (
        student_id, school_year_id, entry_type, amount_minor, description,
        fee_schedule_item_id, enrollment_id, receipt_no, payment_method,
        reference_no, paid_at, adjustment_reason, reversal_of_id, posted_by, posted_at
    ) VALUES (
        :student_id, :school_year_id, :entry_type, :amount_minor, :description,
        :fee_schedule_item_id, :enrollment_id, :receipt_no, :payment_method,
        :reference_no, :paid_at, :adjustment_reason, :reversal_of_id, :posted_by, :posted_at
    )
    """
)


def problem(response) -> dict:
    """Assert the RFC 7807 content type and return the parsed body."""
    assert response.headers["content-type"].startswith("application/problem+json"), response.text
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], body
    return body


# ----------------------------------------------------------------- helpers ---
async def _admin(auth_client):
    return await auth_client("administrator")


async def _registrar(auth_client):
    user = await auth_client.create_user("registrar")
    return await auth_client(user), user


async def _accounting(auth_client):
    user = await auth_client.create_user("accounting")
    return await auth_client(user), user


async def _year(admin, spec=CURRENT_YEAR) -> dict:
    response = await admin.post(
        SCHOOL_YEARS_URL,
        json={"name": spec[0], "start_date": spec[1], "end_date": spec[2]},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _student(registrar, **overrides: object) -> dict:
    sequence = next(_counter)
    payload: dict[str, object] = {
        "first_name": "Juan",
        "last_name": f"Dela Cruz {sequence}",
        "sex": "male",
        "birth_date": "2015-06-01",
    }
    payload.update(overrides)
    response = await registrar.post(STUDENTS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _post_entry(client, body: dict, *, key: str | None = None):
    headers = {} if key is None else {"Idempotency-Key": key}
    return await client.post(ENTRIES_URL, json=body, headers=headers)


def _charge(student_id: int, year_id: int, amount: int = 500_000, **overrides: object) -> dict:
    body: dict[str, object] = {
        "student_id": student_id,
        "school_year_id": year_id,
        "entry_type": "charge",
        "amount_minor": amount,
        "description": "Tuition",
    }
    body.update(overrides)
    return body


def _payment(student_id: int, year_id: int, amount: int = 200_000, **overrides: object) -> dict:
    body: dict[str, object] = {
        "student_id": student_id,
        "school_year_id": year_id,
        "entry_type": "payment",
        "amount_minor": amount,
        "description": "Cash payment",
        "payment_method": "cash",
    }
    body.update(overrides)
    return body


def _adjustment(student_id: int, year_id: int, amount: int = -50_000, **overrides: object) -> dict:
    body: dict[str, object] = {
        "student_id": student_id,
        "school_year_id": year_id,
        "entry_type": "adjustment",
        "amount_minor": amount,
        "description": "Sibling discount",
        "adjustment_reason": "discount",
    }
    body.update(overrides)
    return body


async def _balance(client, student_id: int, year_id: int | None = None) -> dict:
    params = {} if year_id is None else {"school_year_id": year_id}
    response = await client.get(f"{LEDGER_URL}/students/{student_id}/balance", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def _ledger(client, student_id: int, **params: object) -> dict:
    response = await client.get(f"{LEDGER_URL}/students/{student_id}/ledger", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def _raw_insert(session, *, student_id: int, school_year_id: int, **overrides: object) -> int:
    values: dict[str, object] = {
        "student_id": student_id,
        "school_year_id": school_year_id,
        "entry_type": "charge",
        "amount_minor": 100_000,
        "description": "Raw row",
        "fee_schedule_item_id": None,
        "enrollment_id": None,
        "receipt_no": None,
        "payment_method": None,
        "reference_no": None,
        "paid_at": None,
        "adjustment_reason": None,
        "reversal_of_id": None,
        "posted_by": None,
        "posted_at": "2026-12-11 00:00:00",
    }
    values.update(overrides)
    result = await session.execute(INSERT_LEDGER, values)
    await session.commit()
    return int(result.lastrowid or 0)


# ----------------------------------------------------- DDL / raw constraints ---
async def test_the_three_tables_and_the_ledger_columns_match_the_contract(auth_client, session):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin)
    await _student(registrar)

    names = {
        row[0]
        for row in (
            await session.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name IN ('ledger_entries', 'document_sequences', 'idempotency_keys')"
                )
            )
        ).all()
    }
    assert names == {"ledger_entries", "document_sequences", "idempotency_keys"}

    columns = {
        row[1] for row in (await session.execute(text("PRAGMA table_info(ledger_entries)"))).all()
    }
    assert columns == LEDGER_COLUMNS

    sequence_columns = {
        row[1]
        for row in (await session.execute(text("PRAGMA table_info(document_sequences)"))).all()
    }
    assert sequence_columns == {"kind", "school_year_id", "next_value"}
    assert year["id"] > 0


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("amount_minor", 0),
        ("entry_type", "refund"),
        ("payment_method", "crypto"),
        ("adjustment_reason", "bribe"),
    ],
)
async def test_the_check_constraints_reject_bad_rows(auth_client, session, column, value):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    overrides: dict[str, object] = {column: value}
    if column == "payment_method":
        overrides["entry_type"] = "payment"
    if column == "adjustment_reason":
        overrides["entry_type"] = "adjustment"

    with pytest.raises(IntegrityError):
        await _raw_insert(
            session,
            student_id=student["id"],
            school_year_id=year["id"],
            **overrides,
        )
    await session.rollback()


async def test_the_charge_dedupe_index_rejects_a_duplicate_pair(auth_client, session):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    pair = {"fee_schedule_item_id": 202, "enrollment_id": 101}

    await _raw_insert(session, student_id=student["id"], school_year_id=year["id"], **pair)
    with pytest.raises(IntegrityError):
        await _raw_insert(session, student_id=student["id"], school_year_id=year["id"], **pair)
    await session.rollback()


async def test_the_charge_dedupe_index_is_partial_on_the_optional_pair(auth_client, session):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    # A null pair is never deduped, and neither is one half of the pair.
    await _raw_insert(session, student_id=student["id"], school_year_id=year["id"])
    await _raw_insert(
        session,
        student_id=student["id"],
        school_year_id=year["id"],
        enrollment_id=101,
    )
    await _raw_insert(
        session,
        student_id=student["id"],
        school_year_id=year["id"],
        fee_schedule_item_id=202,
    )
    # A different pair is a different charge.
    await _raw_insert(
        session,
        student_id=student["id"],
        school_year_id=year["id"],
        enrollment_id=101,
        fee_schedule_item_id=203,
    )

    count = (
        await session.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE entry_type = 'charge'")
        )
    ).scalar_one()
    assert count == 4


async def test_receipt_numbers_are_unique_only_where_not_null(auth_client, session):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    await _raw_insert(
        session,
        student_id=student["id"],
        school_year_id=year["id"],
        entry_type="payment",
        amount_minor=-100,
        receipt_no="AR-2026-000001",
    )
    with pytest.raises(IntegrityError):
        await _raw_insert(
            session,
            student_id=student["id"],
            school_year_id=year["id"],
            entry_type="payment",
            amount_minor=-100,
            receipt_no="AR-2026-000001",
        )
    await session.rollback()

    # Many NULL receipt numbers are legal — only payments carry one.
    await _raw_insert(session, student_id=student["id"], school_year_id=year["id"])
    await _raw_insert(session, student_id=student["id"], school_year_id=year["id"])
    nulls = (
        await session.execute(text("SELECT COUNT(*) FROM ledger_entries WHERE receipt_no IS NULL"))
    ).scalar_one()
    assert nulls == 2


async def test_the_document_sequence_upsert_increments_atomically(auth_client, session):
    admin = await _admin(auth_client)
    year = await _year(admin)
    statement = text(
        """
        INSERT INTO document_sequences (kind, school_year_id, next_value)
        VALUES ('receipt', :year_id, 1)
        ON CONFLICT(kind, school_year_id) DO UPDATE SET next_value = next_value + 1
        """
    )
    read = text(
        "SELECT next_value FROM document_sequences "
        "WHERE kind = 'receipt' AND school_year_id = :year_id"
    )

    await session.execute(statement, {"year_id": year["id"]})
    await session.commit()
    assert (await session.execute(read, {"year_id": year["id"]})).scalar_one() == 1

    await session.execute(statement, {"year_id": year["id"]})
    await session.commit()
    assert (await session.execute(read, {"year_id": year["id"]})).scalar_one() == 2


# ------------------------------------------------------------------ posting ---
async def test_a_charge_a_payment_and_a_discount_balance_to_the_signed_sum(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, accounting_user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    student_id, year_id = student["id"], year["id"]

    charge = await _post_entry(
        accounting,
        _charge(student_id, year_id, 500_000, description="Tuition"),
        key="charge-1",
    )
    assert charge.status_code == 201, charge.text
    assert set(charge.json()) == ENTRY_KEYS
    assert charge.json()["amount_minor"] == 500_000
    assert charge.json()["receipt_no"] is None
    assert charge.json()["posted_by"] == accounting_user.id
    assert charge.json()["currency"] == settings.currency

    payment = await _post_entry(
        accounting,
        _payment(student_id, year_id, 200_000),
        key="payment-1",
    )
    assert payment.status_code == 201, payment.text
    assert payment.json()["amount_minor"] == -200_000
    assert payment.json()["receipt_no"] == "AR-2026-000001"
    assert payment.json()["paid_at"] == settings.today().isoformat()

    adjustment = await _post_entry(
        accounting,
        _adjustment(student_id, year_id, -50_000),
        key="adjustment-1",
    )
    assert adjustment.status_code == 201, adjustment.text
    assert adjustment.json()["amount_minor"] == -50_000

    balance = await _balance(accounting, student_id, year_id)
    assert set(balance) == BALANCE_KEYS
    assert balance["charges_minor"] == 500_000
    assert balance["payments_minor"] == -200_000
    assert balance["adjustments_minor"] == -50_000
    assert balance["balance_minor"] == 250_000
    assert balance["unbilled"] is False
    assert balance["currency"] == settings.currency


async def test_receipt_numbers_are_gapless_and_independent_per_year(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    current = await _year(admin)
    previous = await _year(admin, PREVIOUS_YEAR)
    student = await _student(registrar)
    student_id = student["id"]

    first = await _post_entry(accounting, _payment(student_id, current["id"]), key="p1")
    second = await _post_entry(accounting, _payment(student_id, current["id"]), key="p2")
    other_year = await _post_entry(accounting, _payment(student_id, previous["id"]), key="p3")

    assert first.json()["receipt_no"] == "AR-2026-000001"
    assert second.json()["receipt_no"] == "AR-2026-000002"
    assert other_year.json()["receipt_no"] == "AR-2025-000001"


async def test_a_non_payment_is_never_allocated_a_receipt(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    for index, body in enumerate(
        (
            _charge(student["id"], year["id"]),
            _adjustment(student["id"], year["id"]),
        )
    ):
        response = await _post_entry(accounting, body, key=f"non-payment-{index}")
        assert response.status_code == 201, response.text
        assert response.json()["receipt_no"] is None


@pytest.mark.parametrize(
    "body_factory",
    [
        pytest.param(lambda s, y: _charge(s, y, -100), id="negative-charge"),
        pytest.param(lambda s, y: _charge(s, y, 0), id="zero-charge"),
        pytest.param(lambda s, y: _charge(s, y, 5_000.0), id="float-charge"),
        pytest.param(lambda s, y: _charge(s, y, 1.5), id="fractional-charge"),
        pytest.param(lambda s, y: _adjustment(s, y, 0), id="zero-adjustment"),
        pytest.param(
            lambda s, y: {
                **_payment(s, y),
                "payment_method": None,
            },
            id="payment-without-method",
        ),
        pytest.param(
            lambda s, y: {
                **_adjustment(s, y),
                "adjustment_reason": None,
            },
            id="adjustment-without-reason",
        ),
        pytest.param(
            lambda s, y: _charge(s, y, 2**63),
            id="amount-beyond-sqlite",
        ),
        pytest.param(
            lambda s, y: _charge(s, y, -(2**63)),
            id="negative-amount-beyond-sqlite",
        ),
        pytest.param(
            lambda s, y: _charge(s, y, 100_000_000_001),
            id="amount-above-cap",
        ),
    ],
)
async def test_invalid_bodies_are_422(auth_client, body_factory):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    response = await _post_entry(accounting, body_factory(student["id"], year["id"]), key="invalid")

    assert response.status_code == 422, response.text
    problem(response)


async def test_an_unknown_student_is_a_404(auth_client):
    admin = await _admin(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)

    response = await _post_entry(accounting, _charge(999_999, year["id"]), key="missing-student")

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "student_not_found"


async def test_an_inactive_student_is_a_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    deactivated = await registrar.patch(
        f"{STUDENTS_URL}/{student['id']}", json={"is_active": False}
    )
    assert deactivated.status_code == 200, deactivated.text

    response = await _post_entry(accounting, _charge(student["id"], year["id"]), key="inactive")

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "inactive_student"


async def test_an_unknown_school_year_is_a_422(auth_client):
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    student = await _student(registrar)

    response = await _post_entry(accounting, _charge(student["id"], 999_999), key="missing-year")

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "school_year_not_found"


async def test_an_unknown_enrollment_is_a_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    response = await _post_entry(
        accounting,
        _charge(student["id"], year["id"], enrollment_id=999_999),
        key="missing-enrollment",
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "enrollment_not_found"


async def test_an_unknown_fee_schedule_item_is_a_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    response = await _post_entry(
        accounting,
        _charge(student["id"], year["id"], fee_schedule_item_id=999_999),
        key="missing-fee-item",
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "fee_schedule_item_not_found"


# -------------------------------------------------------------- idempotency ---
async def test_a_missing_idempotency_key_is_a_400(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    response = await _post_entry(accounting, _charge(student["id"], year["id"]), key=None)

    assert response.status_code == 400, response.text
    assert problem(response)["code"] == "idempotency_key_required"


async def test_an_overlong_idempotency_key_is_a_400(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    response = await _post_entry(accounting, _charge(student["id"], year["id"]), key="k" * 256)

    assert response.status_code == 400, response.text
    assert problem(response)["code"] == "idempotency_key_too_long"


async def test_a_replayed_key_returns_the_identical_body_and_creates_no_second_row(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    body = _charge(student["id"], year["id"])

    first = await _post_entry(accounting, body, key="replay-1")
    replay = await _post_entry(accounting, body, key="replay-1")

    assert first.status_code == 201, first.text
    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()
    listing = await _ledger(accounting, student["id"])
    assert listing["total"] == 1


async def test_the_same_key_with_a_different_body_is_a_409(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    first = await _post_entry(
        accounting, _charge(student["id"], year["id"], 500_000), key="conflict-1"
    )
    assert first.status_code == 201, first.text

    second = await _post_entry(
        accounting, _charge(student["id"], year["id"], 600_000), key="conflict-1"
    )

    assert second.status_code == 409, second.text
    assert problem(second)["code"] == "idempotency_conflict"


async def test_a_replay_after_a_void_returns_the_original_stored_body(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    body = _charge(student["id"], year["id"])

    first = await _post_entry(accounting, body, key="replay-after-void")
    voided = await accounting.post(
        f"{ENTRIES_URL}/{first.json()['id']}/void", json={"reason": "wrong student"}
    )
    assert voided.status_code == 201, voided.text

    replay = await _post_entry(accounting, body, key="replay-after-void")

    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()


async def test_a_replay_writes_no_second_audit_row(auth_client, audit_rows):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    body = _charge(student["id"], year["id"])

    await _post_entry(accounting, body, key="audit-replay")
    await _post_entry(accounting, body, key="audit-replay")

    recorded = [row for row in await audit_rows() if row.action == "ledger.posted"]
    assert len(recorded) == 1


# --------------------------------------------------------------------- void ---
async def test_a_void_posts_a_mirror_and_leaves_the_original_row_untouched(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    original = await _post_entry(
        accounting, _charge(student["id"], year["id"], 500_000), key="void-charge"
    )
    assert original.status_code == 201, original.text
    original_body = original.json()

    voided = await accounting.post(
        f"{ENTRIES_URL}/{original_body['id']}/void", json={"reason": "wrong student"}
    )

    assert voided.status_code == 201, voided.text
    mirror = voided.json()
    assert set(mirror) == ENTRY_KEYS
    assert mirror["amount_minor"] == -500_000
    assert mirror["entry_type"] == "charge"
    assert mirror["reversal_of_id"] == original_body["id"]
    assert mirror["description"] == f"VOID: {original_body['description']}"
    assert mirror["receipt_no"] is None

    listing = await _ledger(accounting, student["id"], include_voided=True)
    rows = {row["id"]: row for row in listing["items"]}
    assert rows[original_body["id"]] == original_body
    assert rows[mirror["id"]]["reversal_of_id"] == original_body["id"]


async def test_a_double_void_is_a_409_already_reversed(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    original = await _post_entry(accounting, _charge(student["id"], year["id"]), key="double-void")
    url = f"{ENTRIES_URL}/{original.json()['id']}/void"

    first = await accounting.post(url, json={"reason": "wrong student"})
    assert first.status_code == 201, first.text
    second = await accounting.post(url, json={"reason": "again"})

    assert second.status_code == 409, second.text
    assert problem(second)["code"] == "already_reversed"


async def test_voiding_an_unknown_entry_is_a_404(auth_client):
    accounting, _user = await _accounting(auth_client)

    response = await accounting.post(f"{ENTRIES_URL}/999999/void", json={"reason": "nope"})

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "ledger_entry_not_found"


async def test_a_void_without_a_reason_is_a_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    original = await _post_entry(
        accounting, _charge(student["id"], year["id"]), key="void-no-reason"
    )

    response = await accounting.post(
        f"{ENTRIES_URL}/{original.json()['id']}/void", json={"reason": "   "}
    )

    assert response.status_code == 422, response.text
    problem(response)


async def test_a_voided_payment_keeps_its_receipt_number_and_never_reuses_it(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    first = await _post_entry(accounting, _payment(student["id"], year["id"]), key="retain-1")
    assert first.json()["receipt_no"] == "AR-2026-000001"
    voided = await accounting.post(
        f"{ENTRIES_URL}/{first.json()['id']}/void", json={"reason": "bounced check"}
    )
    assert voided.status_code == 201, voided.text
    second = await _post_entry(accounting, _payment(student["id"], year["id"]), key="retain-2")

    assert second.json()["receipt_no"] == "AR-2026-000002"

    listing = await _ledger(accounting, student["id"], include_voided=True)
    rows = {row["id"]: row for row in listing["items"]}
    assert rows[first.json()["id"]]["receipt_no"] == "AR-2026-000001"
    assert rows[voided.json()["id"]]["receipt_no"] is None


async def test_voiding_a_charge_with_the_dedupe_pair_nulls_it_on_the_mirror(auth_client, session):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    raw_id = await _raw_insert(
        session,
        student_id=student["id"],
        school_year_id=year["id"],
        enrollment_id=101,
        fee_schedule_item_id=202,
    )

    voided = await accounting.post(f"{ENTRIES_URL}/{raw_id}/void", json={"reason": "re-bill"})

    assert voided.status_code == 201, voided.text
    mirror = voided.json()
    assert mirror["reversal_of_id"] == raw_id
    assert mirror["enrollment_id"] is None
    assert mirror["fee_schedule_item_id"] is None


async def test_two_concurrent_voids_produce_exactly_one_reversal(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, accounting_user = await _accounting(auth_client)
    other = await auth_client(accounting_user)
    year = await _year(admin)
    student = await _student(registrar)
    original = await _post_entry(accounting, _charge(student["id"], year["id"]), key="race-void")
    url = f"{ENTRIES_URL}/{original.json()['id']}/void"

    first, second = await asyncio.gather(
        accounting.post(url, json={"reason": "race a"}),
        other.post(url, json={"reason": "race b"}),
    )

    assert sorted([first.status_code, second.status_code]) == [201, 409], (
        first.text,
        second.text,
    )
    loser = second if second.status_code == 409 else first
    assert problem(loser)["code"] == "already_reversed"
    listing = await _ledger(accounting, student["id"], include_voided=True)
    assert listing["total"] == 2


async def test_two_concurrent_payments_receive_distinct_receipt_numbers(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, accounting_user = await _accounting(auth_client)
    other = await auth_client(accounting_user)
    year = await _year(admin)
    student = await _student(registrar)
    body = _payment(student["id"], year["id"])

    first, second = await asyncio.gather(
        _post_entry(accounting, body, key="race-pay-a"),
        _post_entry(other, body, key="race-pay-b"),
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert {first.json()["receipt_no"], second.json()["receipt_no"]} == {
        "AR-2026-000001",
        "AR-2026-000002",
    }


async def test_a_replayed_payment_does_not_allocate_a_second_receipt(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    body = _payment(student["id"], year["id"])

    first = await _post_entry(accounting, body, key="pay-replay")
    replay = await _post_entry(accounting, body, key="pay-replay")
    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()
    assert first.json()["receipt_no"] == "AR-2026-000001"

    next_payment = await _post_entry(accounting, body, key="pay-next")
    assert next_payment.json()["receipt_no"] == "AR-2026-000002"


async def test_voiding_a_reversal_leaves_the_balance_at_zero(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    original = await _post_entry(
        accounting, _charge(student["id"], year["id"], 500_000), key="void-chain"
    )
    mirror = await accounting.post(
        f"{ENTRIES_URL}/{original.json()['id']}/void", json={"reason": "wrong student"}
    )
    assert mirror.status_code == 201, mirror.text

    grandchild = await accounting.post(
        f"{ENTRIES_URL}/{mirror.json()['id']}/void", json={"reason": "void the void"}
    )

    assert grandchild.status_code == 201, grandchild.text
    assert grandchild.json()["reversal_of_id"] == mirror.json()["id"]
    assert grandchild.json()["amount_minor"] == 500_000
    balance = await _balance(accounting, student["id"], year["id"])
    assert balance["balance_minor"] == 0
    listing = await _ledger(accounting, student["id"], include_voided=True)
    assert listing["total"] == 3


# --------------------------------------------------------------------- reads ---
async def test_the_ledger_is_an_id_ordered_page_envelope(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    for index, body in enumerate(
        (
            _charge(student["id"], year["id"]),
            _payment(student["id"], year["id"]),
            _adjustment(student["id"], year["id"]),
        )
    ):
        assert (await _post_entry(accounting, body, key=f"list-{index}")).status_code == 201

    listing = await _ledger(accounting, student["id"])

    assert set(listing) == ENVELOPE_KEYS
    assert listing["total"] == 3
    ids = [item["id"] for item in listing["items"]]
    assert ids == sorted(ids)
    assert all(set(item) == ENTRY_KEYS for item in listing["items"])


async def test_the_ledger_filters_by_school_year_and_paginates(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    current = await _year(admin)
    previous = await _year(admin, PREVIOUS_YEAR)
    student = await _student(registrar)

    for index in range(3):
        assert (
            await _post_entry(
                accounting, _charge(student["id"], current["id"]), key=f"page-{index}"
            )
        ).status_code == 201
    assert (
        await _post_entry(accounting, _charge(student["id"], previous["id"]), key="page-prev")
    ).status_code == 201

    filtered = await _ledger(accounting, student["id"], school_year_id=current["id"])
    page_one = await _ledger(accounting, student["id"], page=1, page_size=2)
    page_two = await _ledger(accounting, student["id"], page=2, page_size=2)

    assert filtered["total"] == 3
    assert page_one["total"] == 4
    assert len(page_one["items"]) == 2
    assert len(page_two["items"]) == 2
    assert page_one["page_size"] == 2


async def test_a_voided_charge_is_hidden_by_default_and_visible_with_include_voided(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    original = await _post_entry(accounting, _charge(student["id"], year["id"]), key="hidden")
    voided = await accounting.post(
        f"{ENTRIES_URL}/{original.json()['id']}/void", json={"reason": "wrong student"}
    )
    assert voided.status_code == 201, voided.text

    hidden = await _ledger(accounting, student["id"])
    visible = await _ledger(accounting, student["id"], include_voided=True)

    assert hidden["total"] == 0
    assert hidden["items"] == []
    assert visible["total"] == 2
    assert {row["reversal_of_id"] for row in visible["items"]} == {None, original.json()["id"]}


async def test_the_ledger_for_an_unknown_student_is_a_404(auth_client):
    accounting, _user = await _accounting(auth_client)

    response = await accounting.get(f"{LEDGER_URL}/students/999999/ledger")

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "student_not_found"


# ------------------------------------------------------------------ balance ---
async def test_an_overpayment_is_a_negative_credit_never_zero(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    await _post_entry(accounting, _charge(student["id"], year["id"], 100_000), key="credit-charge")
    await _post_entry(
        accounting, _payment(student["id"], year["id"], 250_000), key="credit-payment"
    )

    balance = await _balance(accounting, student["id"], year["id"])

    assert balance["balance_minor"] == -150_000
    assert balance["charges_minor"] == 100_000
    assert balance["payments_minor"] == -250_000


async def test_a_voided_charge_leaves_no_trace_in_the_balance(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    original = await _post_entry(
        accounting, _charge(student["id"], year["id"], 500_000), key="balance-void"
    )
    assert (
        await accounting.post(
            f"{ENTRIES_URL}/{original.json()['id']}/void", json={"reason": "wrong student"}
        )
    ).status_code == 201

    balance = await _balance(accounting, student["id"], year["id"])

    assert balance["charges_minor"] == 0
    assert balance["balance_minor"] == 0
    assert balance["unbilled"] is True


async def test_a_student_with_no_entries_has_a_zero_balance_and_is_unbilled(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    balance = await _balance(accounting, student["id"], year["id"])

    assert balance["charges_minor"] == 0
    assert balance["payments_minor"] == 0
    assert balance["adjustments_minor"] == 0
    assert balance["balance_minor"] == 0
    assert balance["unbilled"] is True


async def test_the_balance_filters_by_year_and_carries_a_utc_as_of(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    current = await _year(admin)
    previous = await _year(admin, PREVIOUS_YEAR)
    student = await _student(registrar)

    await _post_entry(
        accounting, _charge(student["id"], current["id"], 300_000), key="year-current"
    )
    await _post_entry(
        accounting, _charge(student["id"], previous["id"], 100_000), key="year-previous"
    )

    current_balance = await _balance(accounting, student["id"], current["id"])
    all_years = await _balance(accounting, student["id"])

    assert current_balance["balance_minor"] == 300_000
    assert all_years["balance_minor"] == 400_000
    assert all_years["school_year_id"] is None
    assert current_balance["as_of"].endswith(("Z", "+00:00"))


async def test_the_balance_for_an_unknown_student_is_a_404(auth_client):
    accounting, _user = await _accounting(auth_client)

    response = await accounting.get(f"{LEDGER_URL}/students/999999/balance")

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "student_not_found"


# --------------------------------------------------------------------- authz ---
async def test_accounting_writes_and_all_three_roles_read(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    posted = await _post_entry(accounting, _charge(student["id"], year["id"]), key="roles-post")
    assert posted.status_code == 201, posted.text

    for reader in (admin, registrar, accounting):
        listing = await reader.get(f"{LEDGER_URL}/students/{student['id']}/ledger")
        balance = await reader.get(f"{LEDGER_URL}/students/{student['id']}/balance")
        assert listing.status_code == 200, listing.text
        assert balance.status_code == 200, balance.text


async def test_a_registrar_write_is_a_403(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    response = await _post_entry(
        registrar, _charge(student["id"], year["id"]), key="registrar-write"
    )

    assert response.status_code == 403, response.text
    assert problem(response)["code"] == "capability_not_allowed"


async def test_an_anonymous_read_is_a_401(auth_client, anon_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin)
    student = await _student(registrar)
    assert year["id"] > 0

    response = await anon_client.get(f"{LEDGER_URL}/students/{student['id']}/balance")

    assert response.status_code == 401, response.text


# --------------------------------------------------------------------- audit ---
async def test_posting_and_voiding_are_audited_without_secrets(auth_client, audit_rows):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    accounting, _user = await _accounting(auth_client)
    year = await _year(admin)
    student = await _student(registrar)

    posted = await _post_entry(
        accounting, _charge(student["id"], year["id"], 500_000), key="audit-post"
    )
    voided = await accounting.post(
        f"{ENTRIES_URL}/{posted.json()['id']}/void", json={"reason": "wrong student"}
    )
    assert voided.status_code == 201, voided.text

    rows = await audit_rows()
    by_action = {row.action: row for row in rows if row.action.startswith("ledger.")}

    assert set(by_action) == {"ledger.posted", "ledger.voided"}
    assert by_action["ledger.posted"].entity_type == "ledger_entry"
    assert by_action["ledger.posted"].entity_id == posted.json()["id"]
    assert by_action["ledger.voided"].entity_id == posted.json()["id"]
    assert "wrong student" in (by_action["ledger.voided"].after_json or "")
    for row in by_action.values():
        payload = (row.after_json or "").lower()
        assert "password" not in payload
        assert "token" not in payload
        assert "secret" not in payload
