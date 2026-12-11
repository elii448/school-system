"""F11 · ledger property test — a random journal must balance to its own rows.

The journal is generated from a fixed seed (two of them, so a failure reproduces
exactly) and applied through the public API: 200 entries split across five
students, mixing charges, payments and signed adjustments, then a deterministic
sample is voided. The assertion is an identity, not a fixture expectation:

    balance_minor == SUM(amount_minor) of the effective rows
    charges_minor + payments_minor + adjustments_minor == balance_minor

The oracle is independent of the service: the balance endpoint is compared with
raw SQL over ``ledger_entries``, and with a Python-tracked running total built
only from the posted responses. "Effective" is the contract's intent — a row
counts only when it is neither a reversal nor itself reversed — so a voided pair
contributes exactly zero while both rows stay in the table.

Receipt allocation and the charge-dedupe index are exercised by the HTTP suite;
this file deliberately posts no enrollment/fee-schedule pair because F12 owns
that linkage.
"""

from __future__ import annotations

import random

import pytest
from app.config import settings
from sqlalchemy import text

LEDGER_URL = "/api/v1/ledger"
ENTRIES_URL = f"{LEDGER_URL}/entries"
STUDENTS_URL = "/api/v1/students"
SCHOOL_YEARS_URL = "/api/v1/school-years"

YEAR = ("2026-2027", "2026-06-01", "2027-03-31")

STUDENT_COUNT = 5
ENTRY_COUNT = 200
VOID_COUNT = 20
SEEDS = (20260101, 777)

ENTRY_TYPES = ("charge", "payment", "adjustment")
TYPE_WEIGHTS = (5, 4, 1)
PAYMENT_METHODS = ("cash", "check", "bank_transfer", "online")
ADJUSTMENT_REASONS = ("correction", "discount", "scholarship", "penalty", "writeoff", "refund")

EFFECTIVE_SUMS = text(
    """
    SELECT
        COALESCE(SUM(CASE WHEN le.entry_type = 'charge' THEN le.amount_minor ELSE 0 END), 0),
        COALESCE(SUM(CASE WHEN le.entry_type = 'payment' THEN le.amount_minor ELSE 0 END), 0),
        COALESCE(SUM(CASE WHEN le.entry_type = 'adjustment' THEN le.amount_minor ELSE 0 END), 0),
        COALESCE(SUM(le.amount_minor), 0)
    FROM ledger_entries AS le
    WHERE le.student_id = :student_id
      AND le.reversal_of_id IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM ledger_entries AS r WHERE r.reversal_of_id = le.id
      )
    """
)


async def _year(admin) -> dict:
    response = await admin.post(
        SCHOOL_YEARS_URL,
        json={"name": YEAR[0], "start_date": YEAR[1], "end_date": YEAR[2]},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _student(registrar, sequence: int) -> dict:
    response = await registrar.post(
        STUDENTS_URL,
        json={
            "first_name": "Property",
            "last_name": f"Student {sequence}",
            "sex": "male",
            "birth_date": "2014-04-02",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _body(rng: random.Random, student_id: int, year_id: int) -> tuple[dict, int]:
    """One random journal line and the amount that should land in the balance."""
    kind = rng.choices(ENTRY_TYPES, weights=TYPE_WEIGHTS)[0]
    if kind == "charge":
        amount = rng.randint(1, 500_000)
        return (
            {
                "student_id": student_id,
                "school_year_id": year_id,
                "entry_type": "charge",
                "amount_minor": amount,
                "description": "Tuition",
            },
            amount,
        )
    if kind == "payment":
        amount = rng.randint(1, 300_000)
        return (
            {
                "student_id": student_id,
                "school_year_id": year_id,
                "entry_type": "payment",
                "amount_minor": amount,
                "description": "Payment",
                "payment_method": rng.choice(PAYMENT_METHODS),
                "reference_no": f"REF-{amount}",
            },
            -amount,
        )
    amount = rng.choice((-1, 1)) * rng.randint(1, 100_000)
    return (
        {
            "student_id": student_id,
            "school_year_id": year_id,
            "entry_type": "adjustment",
            "amount_minor": amount,
            "description": "Adjustment",
            "adjustment_reason": rng.choice(ADJUSTMENT_REASONS),
        },
        amount,
    )


@pytest.mark.parametrize("seed", SEEDS)
async def test_a_random_journal_balances_to_its_effective_rows(auth_client, session, seed):
    admin = await auth_client("administrator")
    registrar_user = await auth_client.create_user("registrar")
    registrar = await auth_client(registrar_user)
    accounting = await auth_client("accounting")
    year = await _year(admin)
    students = [await _student(registrar, index) for index in range(STUDENT_COUNT)]

    rng = random.Random(seed)
    expected = {student["id"]: 0 for student in students}
    posted: list[dict] = []

    for index in range(ENTRY_COUNT):
        student = rng.choice(students)
        body, signed = _body(rng, student["id"], year["id"])
        response = await accounting.post(
            ENTRIES_URL,
            json=body,
            headers={"Idempotency-Key": f"seed-{seed}-entry-{index}"},
        )
        assert response.status_code == 201, response.text
        entry = response.json()
        assert entry["amount_minor"] == signed, (body, entry)
        expected[student["id"]] += signed
        posted.append({"id": entry["id"], "student_id": student["id"], "amount_minor": signed})

    voided = rng.sample(posted, VOID_COUNT)
    for entry in voided:
        response = await accounting.post(
            f"{ENTRIES_URL}/{entry['id']}/void", json={"reason": "property drill"}
        )
        assert response.status_code == 201, response.text
        expected[entry["student_id"]] -= entry["amount_minor"]

    assert len({entry["student_id"] for entry in posted}) == STUDENT_COUNT
    assert len(voided) == VOID_COUNT

    for student in students:
        student_id = student["id"]
        response = await accounting.get(f"{LEDGER_URL}/students/{student_id}/balance")
        assert response.status_code == 200, response.text
        balance = response.json()

        charges, payments, adjustments, total = (
            await session.execute(EFFECTIVE_SUMS, {"student_id": student_id})
        ).one()

        assert balance["balance_minor"] == expected[student_id]
        assert balance["balance_minor"] == int(total)
        assert (
            balance["charges_minor"],
            balance["payments_minor"],
            balance["adjustments_minor"],
        ) == (
            int(charges),
            int(payments),
            int(adjustments),
        )
        assert (
            balance["charges_minor"] + balance["payments_minor"] + balance["adjustments_minor"]
            == balance["balance_minor"]
        )
        assert balance["currency"] == settings.currency
        assert balance["unbilled"] == (balance["charges_minor"] == 0)
