"""F12 · enrollment → tuition auto-posting — the PRD's hypothesis under test.

The hypothesis the whole product rests on: "the registrar enrolls a student once
and the accounting officer immediately sees and updates that student's tuition
balance". Every test here drives the HTTP surface, so the RED step fails
behaviourally (a 404 from the F01 stub router, then a missing response field)
rather than at collection with an ``ImportError``. Nothing in this module imports
an F12 module.

Recorded integration point (``A11-F12`` overrides the command file): the charge is
posted through ``ledger_service.post_entry`` **after** the enrollment commits, with
the deterministic key ``enrollment:{id}:fee:{item.id}``. Consequences pinned here:

* a failed charge leaves the enrollment created and ``unbilled: true``; the retry
  (drop → re-enroll) posts each item exactly once;
* a voided charge's ``(enrollment_id, fee_schedule_item_id)`` pair is a permanent
  tombstone — re-posting it is a 409 ``duplicate_charge_item``, so a re-activation
  after a void skips it rather than duplicating or resurrecting it;
* ``unbilled`` is the *effective* predicate: a reversed charge does not make the
  student look billed forever.

Amounts are integer minor units throughout; the response's balance is compared
against ``/api/v1/ledger/students/{id}/balance`` so the two cannot drift.
"""

from __future__ import annotations

import datetime as dt
import itertools

from app.config import settings
from sqlalchemy.exc import OperationalError

ENROLLMENTS_URL = "/api/v1/enrollments"
STUDENTS_URL = "/api/v1/students"
SCHOOL_YEARS_URL = "/api/v1/school-years"
LEVELS_URL = "/api/v1/levels"
FEE_URL = "/api/v1/fee-schedules"
LEDGER_URL = "/api/v1/ledger"

TUITION = 150_000
MISC = 5_000
LAB = 30_000
TOTAL = TUITION + MISC + LAB

TODAY = settings.today()
CURRENT_WINDOW = (TODAY - dt.timedelta(days=60), TODAY + dt.timedelta(days=300))

_counter = itertools.count(1)


def _suffix() -> str:
    return str(next(_counter))


def _year_name(window: tuple[dt.date, dt.date]) -> str:
    return f"{window[0].year}-{window[0].year + 1}"


def problem(response) -> dict:
    assert response.headers["content-type"].startswith("application/problem+json"), response.text
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], body
    return body


# ----------------------------------------------------------------- helpers ---
async def _admin(auth_client):
    return await auth_client("administrator")


async def _registrar(auth_client):
    user = await auth_client.create_user("registrar")
    return await auth_client(user)


async def _accounting(auth_client):
    user = await auth_client.create_user("accounting")
    return await auth_client(user)


async def _year(admin, window=CURRENT_WINDOW) -> dict:
    response = await admin.post(
        SCHOOL_YEARS_URL,
        json={
            "name": _year_name(window),
            "start_date": window[0].isoformat(),
            "end_date": window[1].isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _level(admin, **overrides: object) -> dict:
    sequence = _suffix()
    payload: dict[str, object] = {
        "name": f"Grade {sequence}",
        "code": f"G{sequence}",
        "stage": "primary",
        "ordinal": int(sequence),
    }
    payload.update(overrides)
    response = await admin.post(LEVELS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _student(registrar) -> dict:
    response = await registrar.post(
        STUDENTS_URL,
        json={
            "first_name": "Maria",
            "last_name": f"Santos {_suffix()}",
            "sex": "female",
            "birth_date": "2015-06-01",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _schedule(admin, year_id: int, level_id: int) -> dict:
    response = await admin.post(FEE_URL, json={"school_year_id": year_id, "level_id": level_id})
    assert response.status_code == 201, response.text
    return response.json()


async def _item(admin, schedule_id: int, **overrides: object) -> dict:
    payload: dict[str, object] = {
        "category": "tuition",
        "description": "Tuition fee",
        "amount_minor": TUITION,
    }
    payload.update(overrides)
    response = await admin.post(f"{FEE_URL}/{schedule_id}/items", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _three_item_schedule(admin, year_id: int, level_id: int) -> list[dict]:
    schedule = await _schedule(admin, year_id, level_id)
    return [
        await _item(admin, schedule["id"], category="tuition", description="Tuition fee"),
        await _item(
            admin,
            schedule["id"],
            category="misc",
            description="Miscellaneous fee",
            amount_minor=MISC,
            sort_order=1,
        ),
        await _item(
            admin,
            schedule["id"],
            category="lab",
            description="Laboratory fee",
            amount_minor=LAB,
            sort_order=2,
        ),
    ]


async def _enroll(registrar, *, student_id: int, year_id: int, level_id: int):
    return await registrar.post(
        ENROLLMENTS_URL,
        json={"student_id": student_id, "school_year_id": year_id, "level_id": level_id},
    )


async def _ledger(accounting, student_id: int, year_id: int) -> list[dict]:
    response = await accounting.get(
        f"{LEDGER_URL}/students/{student_id}/ledger", params={"school_year_id": year_id}
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _balance(accounting, student_id: int, year_id: int) -> dict:
    response = await accounting.get(
        f"{LEDGER_URL}/students/{student_id}/balance", params={"school_year_id": year_id}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _place(admin, registrar, *, with_schedule: bool = True):
    """A year, a level (optionally with a three-item schedule) and a student."""
    year = await _year(admin)
    level = await _level(admin)
    items = await _three_item_schedule(admin, year["id"], level["id"]) if with_schedule else []
    student = await _student(registrar)
    return year, level, items, student


# ---------------------------------------------------------------- posting ---
async def test_enrolling_into_a_three_item_level_posts_three_charges(auth_client):
    admin, registrar, accounting = await _admin(auth_client), await _registrar(auth_client), None
    year, level, items, student = await _place(admin, registrar)

    response = await _enroll(
        registrar,
        student_id=student["id"],
        year_id=year["id"],
        level_id=level["id"],
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["charges_posted"] == 3
    assert body["unbilled"] is False
    assert body["balance_minor"] == TOTAL

    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])
    assert len(rows) == 3
    assert [row["amount_minor"] for row in rows] == [TUITION, MISC, LAB]
    assert {row["fee_schedule_item_id"] for row in rows} == {item["id"] for item in items}
    assert {row["enrollment_id"] for row in rows} == {body["id"]}
    assert [row["description"] for row in rows] == [
        "Tuition - Tuition fee",
        "Misc - Miscellaneous fee",
        "Lab - Laboratory fee",
    ]
    assert all(row["entry_type"] == "charge" for row in rows)


async def test_the_hypothesis_accounting_sees_the_same_balance_with_no_further_writes(
    auth_client,
):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )
    assert created.status_code == 201, created.text

    accounting = await _accounting(auth_client)
    balance = await _balance(accounting, student["id"], year["id"])
    assert balance["balance_minor"] == created.json()["balance_minor"] == TOTAL
    assert balance["charges_minor"] == TOTAL
    assert balance["unbilled"] is False

    # The read is idempotent: no write happens on the accounting officer's screen.
    again = await _balance(accounting, student["id"], year["id"])
    assert again["balance_minor"] == TOTAL
    assert len(await _ledger(accounting, student["id"], year["id"])) == 3


async def test_a_zero_amount_fee_item_is_not_posted(auth_client):
    """``amount_minor >= 0`` is legal on a schedule; a 0 charge cannot be posted."""
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    level = await _level(admin)
    schedule = await _schedule(admin, year["id"], level["id"])
    await _item(admin, schedule["id"], description="Tuition fee")
    await _item(
        admin,
        schedule["id"],
        category="other",
        description="No charge",
        amount_minor=0,
        sort_order=1,
    )
    student = await _student(registrar)

    response = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["charges_posted"] == 1
    assert body["balance_minor"] == TUITION
    assert body["unbilled"] is False
    accounting = await _accounting(auth_client)
    assert len(await _ledger(accounting, student["id"], year["id"])) == 1


# -------------------------------------------------------------- idempotency ---
async def test_reactivating_a_dropped_enrollment_posts_nothing_new(auth_client):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )
    enrollment_id = created.json()["id"]

    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status",
        json={"status": "dropped", "reason": "family transfer"},
    )
    assert dropped.status_code == 200, dropped.text
    reactivated = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "enrolled"}
    )

    assert reactivated.status_code == 200, reactivated.text
    body = reactivated.json()
    assert body["charges_posted"] == 0
    assert body["balance_minor"] == TOTAL
    assert body["unbilled"] is False
    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])
    assert len(rows) == 3
    assert all(row["receipt_no"] is None for row in rows)


async def test_a_failed_charge_leaves_the_enrollment_unbilled_and_a_retry_posts_once(
    auth_client, monkeypatch
):
    """``A11-F12`` replaces the rollback test: no half-enrolled student, but no 500."""
    from app.services import ledger_service

    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar)

    def _explode(*_args: object, **_kwargs: object) -> None:
        # A database outage, not a code defect: only this class is survivable.
        raise OperationalError("INSERT INTO ledger_entries", {}, Exception("database is locked"))

    monkeypatch.setattr(ledger_service, "post_entry", _explode)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["charges_posted"] == 0
    assert body["unbilled"] is True
    assert body["balance_minor"] == 0
    enrollment_id = body["id"]

    monkeypatch.undo()
    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "dropped"}
    )
    assert dropped.status_code == 200, dropped.text
    retried = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "enrolled"}
    )

    assert retried.status_code == 200, retried.text
    assert retried.json()["charges_posted"] == 3
    assert retried.json()["unbilled"] is False
    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])
    assert len(rows) == 3
    assert sum(row["amount_minor"] for row in rows) == TOTAL


async def test_a_voided_charge_cannot_be_reposted_for_the_same_pair(auth_client):
    """The ``ux_ledger_charge_item`` pair is a permanent tombstone (``A11-F12``)."""
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, items, student = await _place(admin, registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )
    enrollment_id = created.json()["id"]
    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])

    voided = await accounting.post(
        f"{LEDGER_URL}/entries/{rows[0]['id']}/void", json={"reason": "wrong rate"}
    )
    assert voided.status_code == 201, voided.text

    reposted = await accounting.post(
        f"{LEDGER_URL}/entries",
        headers={"Idempotency-Key": f"repost-{enrollment_id}-{rows[0]['fee_schedule_item_id']}"},
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "entry_type": "charge",
            "amount_minor": rows[0]["amount_minor"],
            "description": "Tuition - Tuition fee",
            "enrollment_id": enrollment_id,
            "fee_schedule_item_id": rows[0]["fee_schedule_item_id"],
        },
    )

    assert reposted.status_code == 409, reposted.text
    assert problem(reposted)["code"] == "duplicate_charge_item"
    assert items  # the schedule is what the original charge came from


# ------------------------------------------------------------------ unbilled ---
async def test_enrolling_with_no_fee_schedule_is_201_unbilled_and_audited(auth_client, audit_rows):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar, with_schedule=False)

    response = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["unbilled"] is True
    assert body["charges_posted"] == 0
    assert body["balance_minor"] == 0
    accounting = await _accounting(auth_client)
    assert await _ledger(accounting, student["id"], year["id"]) == []

    unbilled = [row for row in await audit_rows() if row.action == "enrollment.unbilled"]
    assert len(unbilled) == 1
    assert unbilled[0].entity_type == "enrollment"
    assert unbilled[0].entity_id == body["id"]


async def test_the_unbilled_filter_lists_exactly_the_unbilled_enrollments(auth_client):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    billed_level = await _level(admin)
    await _three_item_schedule(admin, year["id"], billed_level["id"])
    unbilled_level = await _level(admin)
    billed_student = await _student(registrar)
    unbilled_student = await _student(registrar)

    billed = await _enroll(
        registrar,
        student_id=billed_student["id"],
        year_id=year["id"],
        level_id=billed_level["id"],
    )
    unbilled = await _enroll(
        registrar,
        student_id=unbilled_student["id"],
        year_id=year["id"],
        level_id=unbilled_level["id"],
    )
    assert billed.status_code == 201, billed.text
    assert unbilled.status_code == 201, unbilled.text

    response = await registrar.get(
        ENROLLMENTS_URL, params={"unbilled": "true", "school_year_id": year["id"]}
    )

    assert response.status_code == 200, response.text
    page = response.json()
    assert page["total"] == 1
    assert [item["id"] for item in page["items"]] == [unbilled.json()["id"]]
    assert page["items"][0]["unbilled"] is True
    assert page["items"][0]["balance_minor"] == 0


async def test_the_unbilled_filter_excludes_reversed_charges(auth_client):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    level = await _level(admin)
    schedule = await _schedule(admin, year["id"], level["id"])
    await _item(admin, schedule["id"])
    student = await _student(registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )
    enrollment_id = created.json()["id"]
    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])
    voided = await accounting.post(
        f"{LEDGER_URL}/entries/{rows[0]['id']}/void", json={"reason": "mis-posted"}
    )
    assert voided.status_code == 201, voided.text

    listed = await registrar.get(
        ENROLLMENTS_URL, params={"unbilled": "true", "school_year_id": year["id"]}
    )
    detail = await registrar.get(f"{ENROLLMENTS_URL}/{enrollment_id}")

    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [enrollment_id]
    assert detail.status_code == 200, detail.text
    assert detail.json()["unbilled"] is True
    assert detail.json()["balance_minor"] == 0


async def test_an_anonymous_unbilled_read_is_a_401(anon_client):
    response = await anon_client.get(ENROLLMENTS_URL, params={"unbilled": "true"})
    assert response.status_code == 401
    assert problem(response)["code"]


# ---------------------------------------------------------------- immutability ---
async def test_editing_the_fee_schedule_after_enrollment_does_not_change_the_charge(
    auth_client,
):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    level = await _level(admin)
    schedule = await _schedule(admin, year["id"], level["id"])
    item = await _item(admin, schedule["id"])
    student = await _student(registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )
    assert created.json()["balance_minor"] == TUITION

    edited = await admin.patch(
        f"{FEE_URL}/{schedule['id']}/items/{item['id']}", json={"amount_minor": 999_999}
    )
    assert edited.status_code == 200, edited.text

    detail = await registrar.get(f"{ENROLLMENTS_URL}/{created.json()['id']}")
    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])

    assert detail.status_code == 200, detail.text
    assert detail.json()["balance_minor"] == TUITION
    assert [row["amount_minor"] for row in rows] == [TUITION]


async def test_reactivating_after_a_schedule_edit_still_answers_200(auth_client):
    """An edited price must not turn the re-activation into a 409.

    The re-post is skipped on the charged *pair*, before the posting engine looks
    at the idempotency key: otherwise the changed amount would change the request
    hash and the deterministic key would answer ``idempotency_conflict``.
    """
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    level = await _level(admin)
    schedule = await _schedule(admin, year["id"], level["id"])
    item = await _item(admin, schedule["id"])
    student = await _student(registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )
    enrollment_id = created.json()["id"]
    edited = await admin.patch(
        f"{FEE_URL}/{schedule['id']}/items/{item['id']}", json={"amount_minor": 999_999}
    )
    assert edited.status_code == 200, edited.text

    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "dropped"}
    )
    reactivated = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "enrolled"}
    )

    assert dropped.status_code == 200, dropped.text
    assert reactivated.status_code == 200, reactivated.text
    body = reactivated.json()
    assert body["charges_posted"] == 0
    assert body["balance_minor"] == TUITION
    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])
    assert [row["amount_minor"] for row in rows] == [TUITION]


async def test_a_failed_posting_is_unbilled_even_when_another_enrollment_is_billed(
    auth_client, audit_rows, monkeypatch
):
    """The unbilled read is about *this* enrollment, not about the school.

    A correlated subquery that loses its correlation degrades into "does any
    enrollment have a charge?", which silently reports a failed posting as billed
    and drops the ``enrollment.unbilled`` control signal.
    """
    from app.services import ledger_service

    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    level = await _level(admin)
    await _three_item_schedule(admin, year["id"], level["id"])
    billed_student = await _student(registrar)
    failed_student = await _student(registrar)
    billed = await _enroll(
        registrar,
        student_id=billed_student["id"],
        year_id=year["id"],
        level_id=level["id"],
    )
    assert billed.json()["charges_posted"] == 3

    def _explode(*_args: object, **_kwargs: object) -> None:
        # A database outage, not a code defect: only this class is survivable.
        raise OperationalError("INSERT INTO ledger_entries", {}, Exception("database is locked"))

    monkeypatch.setattr(ledger_service, "post_entry", _explode)
    failed = await _enroll(
        registrar,
        student_id=failed_student["id"],
        year_id=year["id"],
        level_id=level["id"],
    )

    assert failed.status_code == 201, failed.text
    body = failed.json()
    assert body["charges_posted"] == 0
    assert body["unbilled"] is True
    assert body["balance_minor"] == 0

    listed = await registrar.get(
        ENROLLMENTS_URL, params={"unbilled": "true", "school_year_id": year["id"]}
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [body["id"]]

    rows = await audit_rows()
    assert [row.entity_id for row in rows if row.action == "enrollment.unbilled"] == [body["id"]]
    assert len([row for row in rows if row.action == "enrollment.charge_failed"]) == 3


async def test_an_authorization_failure_while_posting_is_not_swallowed(auth_client, monkeypatch):
    """A ledger 403 must surface, not be reported as a successful unbilled row."""
    from app.errors import Forbidden
    from app.services import ledger_service

    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar)

    def _forbid(*_args: object, **_kwargs: object) -> None:
        raise Forbidden("ledger write is not allowed", code="capability_not_allowed")

    monkeypatch.setattr(ledger_service, "post_entry", _forbid)
    response = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )

    assert response.status_code == 403, response.text
    assert problem(response)["code"] == "capability_not_allowed"


async def test_a_level_change_after_billing_does_not_bill_the_new_level(auth_client, audit_rows):
    """One enrollment, one price list.

    F10 lets the registrar correct a placement after charges exist. Re-posting from
    the *new* level would charge a second tuition for the same year, and no
    ``unbilled`` predicate could reveal it. The billing level is therefore frozen;
    the correction is audited and a re-price goes through F11's void + adjustment.
    """
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    first_level = await _level(admin)
    second_level = await _level(admin)
    await _three_item_schedule(admin, year["id"], first_level["id"])
    second_schedule = await _schedule(admin, year["id"], second_level["id"])
    await _item(admin, second_schedule["id"], amount_minor=250_000)
    student = await _student(registrar)
    created = await _enroll(
        registrar,
        student_id=student["id"],
        year_id=year["id"],
        level_id=first_level["id"],
    )
    enrollment_id = created.json()["id"]
    assert created.json()["balance_minor"] == TOTAL

    moved = await registrar.patch(
        f"{ENROLLMENTS_URL}/{enrollment_id}", json={"level_id": second_level["id"]}
    )
    assert moved.status_code == 200, moved.text
    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "dropped"}
    )
    assert dropped.status_code == 200, dropped.text
    reactivated = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "enrolled"}
    )

    assert reactivated.status_code == 200, reactivated.text
    body = reactivated.json()
    assert body["charges_posted"] == 0
    assert body["balance_minor"] == TOTAL
    assert body["unbilled"] is False
    accounting = await _accounting(auth_client)
    rows = await _ledger(accounting, student["id"], year["id"])
    assert len(rows) == 3

    markers = [
        row for row in await audit_rows() if row.action == "enrollment.level_changed_after_billing"
    ]
    assert len(markers) == 1
    assert markers[0].entity_id == enrollment_id
    assert str(second_level["id"]) in markers[0].after_json
    assert str(first_level["id"]) in markers[0].after_json


async def test_a_level_change_before_any_posting_bills_the_new_level(auth_client):
    """With nothing billed yet there is no price list to freeze, so the new one applies."""
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year = await _year(admin)
    unbilled_level = await _level(admin)
    priced_level = await _level(admin)
    schedule = await _schedule(admin, year["id"], priced_level["id"])
    await _item(admin, schedule["id"], amount_minor=250_000)
    student = await _student(registrar)
    created = await _enroll(
        registrar,
        student_id=student["id"],
        year_id=year["id"],
        level_id=unbilled_level["id"],
    )
    enrollment_id = created.json()["id"]
    assert created.json()["unbilled"] is True

    moved = await registrar.patch(
        f"{ENROLLMENTS_URL}/{enrollment_id}", json={"level_id": priced_level["id"]}
    )
    assert moved.status_code == 200, moved.text
    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "dropped"}
    )
    assert dropped.status_code == 200, dropped.text
    reactivated = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment_id}/status", json={"status": "enrolled"}
    )

    assert reactivated.status_code == 200, reactivated.text
    body = reactivated.json()
    assert body["charges_posted"] == 1
    assert body["balance_minor"] == 250_000
    assert body["unbilled"] is False


# --------------------------------------------------------------- read shape ---
async def test_the_detail_read_reports_the_charge_state_with_no_new_posting(auth_client):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )

    detail = await registrar.get(f"{ENROLLMENTS_URL}/{created.json()['id']}")

    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert set(body) >= {"charges_posted", "unbilled", "balance_minor"}
    assert body["charges_posted"] == 0  # a read never posts
    assert body["unbilled"] is False
    assert body["balance_minor"] == TOTAL


async def test_the_list_carries_the_unbilled_flag_and_balance(auth_client):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar)
    await _enroll(registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"])

    response = await registrar.get(ENROLLMENTS_URL, params={"student_id": student["id"]})

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["unbilled"] is False
    assert item["balance_minor"] == TOTAL


# ------------------------------------------------------------------- audit ---
async def test_every_posted_charge_and_the_unbilled_marker_are_audited(auth_client, audit_rows):
    admin, registrar = await _admin(auth_client), await _registrar(auth_client)
    year, level, _items, student = await _place(admin, registrar)
    created = await _enroll(
        registrar, student_id=student["id"], year_id=year["id"], level_id=level["id"]
    )
    rows = await audit_rows()

    posted = [row for row in rows if row.action == "ledger.posted"]
    assert len(posted) == 3
    charged = await _accounting(auth_client)
    entry_ids = {row["id"] for row in await _ledger(charged, student["id"], year["id"])}
    assert {row.entity_id for row in posted} == entry_ids
    assert all(row.entity_type == "ledger_entry" for row in posted)
    assert created.status_code == 201


async def test_accounting_can_read_but_not_create_the_charge(auth_client):
    accounting = await _accounting(auth_client)
    year, level, _items, student = await _place(
        await _admin(auth_client), await _registrar(auth_client)
    )

    response = await accounting.post(
        ENROLLMENTS_URL,
        json={"student_id": student["id"], "school_year_id": year["id"], "level_id": level["id"]},
    )

    assert response.status_code == 403
    assert problem(response)["code"]
