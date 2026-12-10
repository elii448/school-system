"""F08 · fee schedules — the price list the ledger will eventually read.

A schedule is a header scoped to one ``(school_year_id, level_id)`` pair plus an
ordered list of line items. Totals are never stored: every read recomputes the
four category sums and the grand total from the items with SQL ``SUM``, so the
price list cannot drift away from what it charges.

Like ``test_sections.py`` this suite proves the contract over HTTP plus the
pre-existing fixtures; nothing here imports an F08 model, schema or service, so
the RED step fails behaviourally against the F01 stub router. The two raw-session
tests prove the *database* enforces the invariants (unique pair, cascade,
category CHECK, non-negative amount) rather than the service alone.

The ``item_in_use`` guard is exercised by every item deletion: ``ledger_entries``
does not exist yet at this session, and the guard must tolerate that and answer
"not in use" instead of raising.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

FEE_URL = "/api/v1/fee-schedules"
YEARS_URL = "/api/v1/school-years"
LEVELS_URL = "/api/v1/levels"

SUMMARY_KEYS = {
    "id",
    "school_year_id",
    "level_id",
    "level_name",
    "school_year_name",
    "item_count",
    "tuition_minor",
    "misc_minor",
    "lab_minor",
    "other_minor",
    "total_minor",
    "is_complete",
}
ITEM_KEYS = {"id", "category", "description", "amount_minor", "sort_order"}
DETAIL_KEYS = SUMMARY_KEYS | {"items", "notes"}
ENVELOPE_KEYS = {"items", "total", "page", "page_size"}

TUITION = 150_000
TUITION_SECOND = 250_000
MISC = 5_000
LAB = 30_000


# ------------------------------------------------------------------ helpers ---
async def _admin(auth_client):
    return await auth_client("administrator")


async def _year(
    admin,
    *,
    name: str = "2026-2027",
    start_date: str = "2026-06-01",
    end_date: str = "2027-03-31",
) -> int:
    response = await admin.post(
        YEARS_URL, json={"name": name, "start_date": start_date, "end_date": end_date}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _level(admin, *, name: str = "Grade 1", code: str = "G1", ordinal: int = 1) -> int:
    response = await admin.post(
        LEVELS_URL, json={"name": name, "code": code, "stage": "primary", "ordinal": ordinal}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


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


async def _detail(admin, schedule_id: int) -> dict:
    response = await admin.get(f"{FEE_URL}/{schedule_id}")
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------------- create ---
async def test_create_a_schedule_names_the_year_and_level(auth_client, audit_rows):
    admin = await _admin(auth_client)
    year_id = await _year(admin, name="2026-2027")
    level_id = await _level(admin, name="Grade 1", code="G1")

    response = await admin.post(FEE_URL, json={"school_year_id": year_id, "level_id": level_id})

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == SUMMARY_KEYS
    assert body["school_year_id"] == year_id
    assert body["level_id"] == level_id
    assert body["school_year_name"] == "2026-2027"
    assert body["level_name"] == "Grade 1"
    assert body["item_count"] == 0
    assert body["tuition_minor"] == 0
    assert body["misc_minor"] == 0
    assert body["lab_minor"] == 0
    assert body["other_minor"] == 0
    assert body["total_minor"] == 0
    assert body["is_complete"] is False

    created = [row for row in await audit_rows() if row.action == "fee_schedule.created"]
    assert len(created) == 1
    assert created[0].entity_type == "fee_schedule"
    assert created[0].entity_id == body["id"]


async def test_a_second_schedule_for_the_same_pair_is_a_409_schedule_exists(auth_client):
    admin = await _admin(auth_client)
    year_id = await _year(admin)
    level_id = await _level(admin)
    await _schedule(admin, year_id, level_id)

    response = await admin.post(FEE_URL, json={"school_year_id": year_id, "level_id": level_id})

    assert response.status_code == 409, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "schedule_exists"


async def test_the_same_level_in_a_different_year_is_allowed(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    first_year = await _year(admin)
    second_year = await _year(
        admin, name="2027-2028", start_date="2027-06-01", end_date="2028-03-31"
    )

    first = await _schedule(admin, first_year, level_id)
    second = await _schedule(admin, second_year, level_id)

    assert first["school_year_id"] != second["school_year_id"]
    assert second["level_id"] == level_id


async def test_concurrent_duplicate_creates_settle_as_created_and_conflict(auth_client):
    admin = await _admin(auth_client)
    year_id = await _year(admin)
    level_id = await _level(admin)
    payload = {"school_year_id": year_id, "level_id": level_id}

    first, second = await asyncio.gather(
        admin.post(FEE_URL, json=payload),
        admin.post(FEE_URL, json=payload),
    )

    assert sorted([first.status_code, second.status_code]) == [201, 409], (first.text, second.text)
    conflict = first if first.status_code == 409 else second
    assert conflict.json()["code"] == "schedule_exists"


@pytest.mark.parametrize(
    "overrides",
    [{"school_year_id": 0}, {"level_id": 0}, {"level_id": 2**63}],
    ids=["year-zero", "level-zero", "level-past-sqlite-range"],
)
async def test_an_invalid_create_payload_is_a_422(auth_client, overrides):
    admin = await _admin(auth_client)
    year_id = await _year(admin)
    level_id = await _level(admin)
    payload = {"school_year_id": year_id, "level_id": level_id, **overrides}

    response = await admin.post(FEE_URL, json=payload)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_a_dangling_level_or_year_is_a_422_not_a_404(auth_client):
    admin = await _admin(auth_client)
    year_id = await _year(admin)
    level_id = await _level(admin)

    bad_level = await admin.post(FEE_URL, json={"school_year_id": year_id, "level_id": 99999})
    assert bad_level.status_code == 422, bad_level.text
    assert bad_level.json()["code"] == "level_not_found"

    bad_year = await admin.post(FEE_URL, json={"school_year_id": 99999, "level_id": level_id})
    assert bad_year.status_code == 422, bad_year.text
    assert bad_year.json()["code"] == "school_year_not_found"


# -------------------------------------------------------------------- items ---
async def test_items_sum_into_their_category_and_grand_totals(auth_client, audit_rows):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)
    await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION_SECOND)
    await _item(admin, schedule["id"], category="misc", amount_minor=MISC)
    await _item(admin, schedule["id"], category="lab", amount_minor=LAB)

    detail = await _detail(admin, schedule["id"])

    assert set(detail) == DETAIL_KEYS
    assert detail["item_count"] == 4
    assert detail["tuition_minor"] == TUITION + TUITION_SECOND
    assert detail["misc_minor"] == MISC
    assert detail["lab_minor"] == LAB
    assert detail["other_minor"] == 0
    assert detail["total_minor"] == TUITION + TUITION_SECOND + MISC + LAB
    assert len(detail["items"]) == 4

    created = [row for row in await audit_rows() if row.action == "fee_schedule.item_created"]
    assert len(created) == 4
    assert {row.entity_type for row in created} == {"fee_schedule_item"}
    assert {row.entity_id for row in created} == {item["id"] for item in detail["items"]}
    assert all(row.after_json for row in created)


async def test_is_complete_is_false_until_a_tuition_item_exists(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    await _item(admin, schedule["id"], category="misc", amount_minor=MISC)
    await _item(admin, schedule["id"], category="lab", amount_minor=LAB)
    assert (await _detail(admin, schedule["id"]))["is_complete"] is False

    await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)
    assert (await _detail(admin, schedule["id"]))["is_complete"] is True


async def test_sort_order_defaults_incrementally_and_an_explicit_one_is_kept(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    first = await _item(admin, schedule["id"], description="First")
    second = await _item(admin, schedule["id"], description="Second")
    explicit = await _item(admin, schedule["id"], description="Explicit", sort_order=10)
    after_explicit = await _item(admin, schedule["id"], description="After explicit")

    assert first["sort_order"] == 0
    assert second["sort_order"] == 1
    assert explicit["sort_order"] == 10
    assert after_explicit["sort_order"] == 11


async def test_the_detail_lists_items_in_sort_order(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    await _item(admin, schedule["id"], description="Last", sort_order=20)
    await _item(admin, schedule["id"], description="First", sort_order=0)
    await _item(admin, schedule["id"], description="Middle", sort_order=10)

    detail = await _detail(admin, schedule["id"])

    assert [item["description"] for item in detail["items"]] == ["First", "Middle", "Last"]
    assert [item["sort_order"] for item in detail["items"]] == [0, 10, 20]


@pytest.mark.parametrize(
    "overrides",
    [
        {"amount_minor": -1},
        {"amount_minor": 100_000_001},
        {"amount_minor": 1.5},
        {"category": "books"},
        {"description": "   "},
        {"description": "x" * 121},
    ],
    ids=[
        "negative-amount",
        "amount-above-cap",
        "float-amount",
        "unknown-category",
        "blank-description",
        "description-too-long",
    ],
)
async def test_an_invalid_item_payload_is_a_422(auth_client, overrides):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    payload: dict[str, object] = {
        "category": "tuition",
        "description": "Tuition fee",
        "amount_minor": TUITION,
    }
    payload.update(overrides)

    response = await admin.post(f"{FEE_URL}/{schedule['id']}/items", json=payload)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_the_amount_cap_is_inclusive(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    item = await _item(admin, schedule["id"], amount_minor=100_000_000)

    assert item["amount_minor"] == 100_000_000


async def test_adding_an_item_to_an_unknown_schedule_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.post(
        f"{FEE_URL}/99999/items",
        json={"category": "tuition", "description": "Tuition fee", "amount_minor": TUITION},
    )

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "fee_schedule_not_found"


async def test_patching_an_amount_changes_the_computed_totals(auth_client, audit_rows):
    """Totals are computed on read, so a patch is visible without touching the header."""
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    item = await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)

    before = await _detail(admin, schedule["id"])
    assert before["total_minor"] == TUITION

    response = await admin.patch(
        f"{FEE_URL}/{schedule['id']}/items/{item['id']}", json={"amount_minor": 999_00}
    )

    assert response.status_code == 200, response.text
    assert response.json()["amount_minor"] == 999_00
    after = await _detail(admin, schedule["id"])
    assert after["tuition_minor"] == 999_00
    assert after["total_minor"] == 999_00

    updated = [row for row in await audit_rows() if row.action == "fee_schedule.item_updated"]
    assert len(updated) == 1
    assert updated[0].entity_id == item["id"]
    assert str(TUITION) in (updated[0].before_json or "")
    assert "99900" in (updated[0].after_json or "")


async def test_patching_an_item_category_moves_money_between_buckets(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    item = await _item(admin, schedule["id"], category="misc", amount_minor=MISC)

    response = await admin.patch(
        f"{FEE_URL}/{schedule['id']}/items/{item['id']}",
        json={"category": "tuition", "description": "Now tuition"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["category"] == "tuition"
    assert body["description"] == "Now tuition"
    detail = await _detail(admin, schedule["id"])
    assert detail["misc_minor"] == 0
    assert detail["tuition_minor"] == MISC
    assert detail["is_complete"] is True


async def test_patching_an_unknown_item_is_a_404(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    response = await admin.patch(
        f"{FEE_URL}/{schedule['id']}/items/99999", json={"amount_minor": 1}
    )

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "fee_schedule_item_not_found"


async def test_deleting_an_item_removes_it_and_recomputes_totals(auth_client, audit_rows):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    keep = await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)
    drop = await _item(admin, schedule["id"], category="lab", amount_minor=LAB)

    response = await admin.delete(f"{FEE_URL}/{schedule['id']}/items/{drop['id']}")

    assert response.status_code == 204, response.text
    detail = await _detail(admin, schedule["id"])
    assert [item["id"] for item in detail["items"]] == [keep["id"]]
    assert detail["lab_minor"] == 0
    assert detail["total_minor"] == TUITION

    deleted = [row for row in await audit_rows() if row.action == "fee_schedule.item_deleted"]
    assert len(deleted) == 1
    assert deleted[0].entity_id == drop["id"]


async def test_deleting_an_item_is_allowed_while_ledger_entries_is_absent(auth_client):
    """The guard answers "not in use" when the F11 table does not exist yet."""
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    item = await _item(admin, schedule["id"])

    response = await admin.delete(f"{FEE_URL}/{schedule['id']}/items/{item['id']}")

    assert response.status_code == 204, response.text


async def test_deleting_an_unknown_item_is_a_404(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    response = await admin.delete(f"{FEE_URL}/{schedule['id']}/items/99999")

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "fee_schedule_item_not_found"


# ---------------------------------------------------------------- copy-from ---
async def test_copy_from_duplicates_every_item_into_another_schedule(auth_client, audit_rows):
    admin = await _admin(auth_client)
    source_level = await _level(admin, name="Grade 1", code="G1", ordinal=1)
    target_level = await _level(admin, name="Grade 2", code="G2", ordinal=2)
    year_id = await _year(admin)
    source = await _schedule(admin, year_id, source_level)
    target = await _schedule(admin, year_id, target_level)
    await _item(admin, source["id"], category="tuition", amount_minor=TUITION)
    await _item(admin, source["id"], category="misc", amount_minor=MISC)
    await _item(admin, source["id"], category="lab", amount_minor=LAB)

    response = await admin.post(f"{FEE_URL}/{target['id']}/copy-from/{source['id']}")

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert body["id"] == target["id"]
    assert body["item_count"] == 3
    assert body["total_minor"] == TUITION + MISC + LAB
    assert body["tuition_minor"] == TUITION
    assert body["misc_minor"] == MISC
    assert body["lab_minor"] == LAB
    assert body["is_complete"] is True

    source_detail = await _detail(admin, source["id"])
    assert source_detail["item_count"] == 3
    assert source_detail["total_minor"] == TUITION + MISC + LAB

    copied = [row for row in await audit_rows() if row.action == "fee_schedule.copied"]
    assert len(copied) == 1
    assert copied[0].entity_id == target["id"]


async def test_copy_from_into_a_schedule_that_already_has_items_is_a_409(auth_client):
    admin = await _admin(auth_client)
    source_level = await _level(admin, name="Grade 1", code="G1", ordinal=1)
    target_level = await _level(admin, name="Grade 2", code="G2", ordinal=2)
    year_id = await _year(admin)
    source = await _schedule(admin, year_id, source_level)
    target = await _schedule(admin, year_id, target_level)
    await _item(admin, source["id"], category="tuition", amount_minor=TUITION)
    await _item(admin, target["id"], category="misc", amount_minor=MISC)

    response = await admin.post(f"{FEE_URL}/{target['id']}/copy-from/{source['id']}")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "copy_target_not_empty"
    assert (await _detail(admin, target["id"]))["misc_minor"] == MISC


async def test_copy_from_with_mode_replace_discards_the_targets_items(auth_client):
    admin = await _admin(auth_client)
    source_level = await _level(admin, name="Grade 1", code="G1", ordinal=1)
    target_level = await _level(admin, name="Grade 2", code="G2", ordinal=2)
    year_id = await _year(admin)
    source = await _schedule(admin, year_id, source_level)
    target = await _schedule(admin, year_id, target_level)
    await _item(admin, source["id"], category="tuition", amount_minor=TUITION)
    await _item(admin, target["id"], category="misc", amount_minor=MISC)
    await _item(admin, target["id"], category="lab", amount_minor=LAB)

    response = await admin.post(f"{FEE_URL}/{target['id']}/copy-from/{source['id']}?mode=replace")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["item_count"] == 1
    assert body["total_minor"] == TUITION
    assert body["misc_minor"] == 0
    assert body["lab_minor"] == 0
    assert [item["category"] for item in body["items"]] == ["tuition"]


async def test_copy_from_an_unknown_source_is_a_404(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    target = await _schedule(admin, await _year(admin), level_id)

    response = await admin.post(f"{FEE_URL}/{target['id']}/copy-from/99999")

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "source_schedule_not_found"


async def test_copy_onto_itself_is_a_409(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    await _item(admin, schedule["id"])

    response = await admin.post(f"{FEE_URL}/{schedule['id']}/copy-from/{schedule['id']}")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "copy_source_is_target"
    assert (await _detail(admin, schedule["id"]))["item_count"] == 1


# --------------------------------------------------------------------- read ---
async def test_get_by_id_returns_items_notes_and_totals(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    await _item(admin, schedule["id"], category="other", amount_minor=7_500)
    patched = await admin.patch(f"{FEE_URL}/{schedule['id']}", json={"notes": "Lab fee included"})
    assert patched.status_code == 200, patched.text

    detail = await _detail(admin, schedule["id"])

    assert set(detail) == DETAIL_KEYS
    assert detail["notes"] == "Lab fee included"
    assert detail["other_minor"] == 7_500
    assert detail["total_minor"] == 7_500
    assert detail["items"][0]["category"] == "other"


async def test_get_of_an_unknown_schedule_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.get(f"{FEE_URL}/99999")

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "fee_schedule_not_found"


async def test_the_list_filters_by_year_and_by_year_plus_level(auth_client):
    admin = await _admin(auth_client)
    grade1 = await _level(admin, name="Grade 1", code="G1", ordinal=1)
    grade2 = await _level(admin, name="Grade 2", code="G2", ordinal=2)
    first_year = await _year(admin)
    second_year = await _year(
        admin, name="2027-2028", start_date="2027-06-01", end_date="2028-03-31"
    )
    for level_id, year_id in ((grade1, first_year), (grade1, second_year), (grade2, first_year)):
        await _schedule(admin, year_id, level_id)

    by_year = await admin.get(FEE_URL, params={"school_year_id": first_year})
    assert by_year.status_code == 200
    year_body = by_year.json()
    assert set(year_body) == ENVELOPE_KEYS
    assert year_body["total"] == 2
    assert {item["school_year_id"] for item in year_body["items"]} == {first_year}

    combined = (
        await admin.get(FEE_URL, params={"school_year_id": first_year, "level_id": grade2})
    ).json()
    assert combined["total"] == 1
    assert combined["items"][0]["level_id"] == grade2


async def test_the_list_is_ordered_by_id_and_never_carries_items(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    year_id = await _year(admin)
    second_year = await _year(
        admin, name="2027-2028", start_date="2027-06-01", end_date="2028-03-31"
    )
    first = await _schedule(admin, year_id, level_id)
    second = await _schedule(admin, second_year, level_id)

    body = (await admin.get(FEE_URL)).json()

    assert [item["id"] for item in body["items"]] == [first["id"], second["id"]]
    assert all(set(item) == SUMMARY_KEYS for item in body["items"])


async def test_the_list_recomputes_totals_for_every_row(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)
    await _item(admin, schedule["id"], category="lab", amount_minor=LAB)

    body = (await admin.get(FEE_URL)).json()

    row = body["items"][0]
    assert row["item_count"] == 2
    assert row["tuition_minor"] == TUITION
    assert row["lab_minor"] == LAB
    assert row["total_minor"] == TUITION + LAB


async def test_patch_notes_and_audit_the_change(auth_client, audit_rows):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    response = await admin.patch(f"{FEE_URL}/{schedule['id']}", json={"notes": "Billed monthly"})

    assert response.status_code == 200, response.text
    assert response.json()["notes"] == "Billed monthly"
    updated = [row for row in await audit_rows() if row.action == "fee_schedule.updated"]
    assert len(updated) == 1
    assert updated[0].entity_id == schedule["id"]
    assert "Billed monthly" in (updated[0].after_json or "")


async def test_patching_an_unknown_schedule_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.patch(f"{FEE_URL}/99999", json={"notes": "nope"})

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "fee_schedule_not_found"


async def test_deleting_a_whole_schedule_is_not_offered(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    response = await admin.delete(f"{FEE_URL}/{schedule['id']}")

    assert response.status_code == 405, response.text


# --------------------------------------------------------------------- RBAC ---
@pytest.mark.parametrize("role", ["administrator", "registrar", "accounting"])
async def test_all_three_roles_read_schedules(auth_client, role):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    reader = await auth_client(role)

    assert (await reader.get(FEE_URL)).status_code == 200
    assert (await reader.get(f"{FEE_URL}/{schedule['id']}")).status_code == 200


@pytest.mark.parametrize("role", ["registrar", "accounting"])
async def test_non_administrators_cannot_write_schedules(auth_client, role):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    year_id = await _year(admin)
    schedule = await _schedule(admin, year_id, level_id)
    item = await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)
    writer = await auth_client(role)

    create = await writer.post(FEE_URL, json={"school_year_id": year_id, "level_id": level_id})
    assert create.status_code == 403, create.text
    assert create.headers["content-type"].startswith("application/problem+json")

    patch = await writer.patch(f"{FEE_URL}/{schedule['id']}", json={"notes": "nope"})
    assert patch.status_code == 403

    add_item = await writer.post(
        f"{FEE_URL}/{schedule['id']}/items",
        json={"category": "misc", "description": "Nope", "amount_minor": 1},
    )
    assert add_item.status_code == 403

    patch_item = await writer.patch(
        f"{FEE_URL}/{schedule['id']}/items/{item['id']}", json={"amount_minor": 1}
    )
    assert patch_item.status_code == 403

    delete_item = await writer.delete(f"{FEE_URL}/{schedule['id']}/items/{item['id']}")
    assert delete_item.status_code == 403

    copy = await writer.post(f"{FEE_URL}/{schedule['id']}/copy-from/{schedule['id']}")
    assert copy.status_code == 403


async def test_an_anonymous_read_is_a_401(anon_client):
    response = await anon_client.get(FEE_URL)

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")


# ------------------------------------------------- database-level invariants ---
async def test_the_unique_pair_is_enforced_by_the_database(auth_client, session):
    admin = await _admin(auth_client)
    year_id = await _year(admin)
    level_id = await _level(admin)
    await _schedule(admin, year_id, level_id)

    with pytest.raises(IntegrityError):
        await session.execute(
            text(
                "INSERT INTO fee_schedules (school_year_id, level_id) VALUES (:year_id, :level_id)"
            ),
            {"year_id": year_id, "level_id": level_id},
        )
        await session.commit()
    await session.rollback()


async def test_deleting_a_schedule_row_cascades_to_its_items(auth_client, session):
    """Proves ``ON DELETE CASCADE`` *and* that the connection has foreign_keys=ON."""
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)
    await _item(admin, schedule["id"], category="lab", amount_minor=LAB)

    await session.execute(text("DELETE FROM fee_schedules WHERE id = :id"), {"id": schedule["id"]})
    await session.commit()

    remaining = (
        await session.execute(
            text("SELECT COUNT(*) FROM fee_schedule_items WHERE fee_schedule_id = :id"),
            {"id": schedule["id"]},
        )
    ).scalar_one()
    assert remaining == 0


async def test_the_category_and_amount_checks_are_database_constraints(auth_client, session):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    with pytest.raises(IntegrityError):
        await session.execute(
            text(
                "INSERT INTO fee_schedule_items "
                "(fee_schedule_id, category, description, amount_minor, sort_order) "
                "VALUES (:id, 'tuition', 'Negative', -1, 0)"
            ),
            {"id": schedule["id"]},
        )
        await session.commit()
    await session.rollback()

    with pytest.raises(IntegrityError):
        await session.execute(
            text(
                "INSERT INTO fee_schedule_items "
                "(fee_schedule_id, category, description, amount_minor, sort_order) "
                "VALUES (:id, 'books', 'Bad category', 100, 0)"
            ),
            {"id": schedule["id"]},
        )
        await session.commit()
    await session.rollback()


# ------------------------------------------------- review hardening (S08) ---
async def test_foreign_keys_pragma_is_on_for_the_test_connection(session):
    """The cascade below can only fire because the pragma listener is attached."""
    pragma = (await session.execute(text("PRAGMA foreign_keys"))).scalar_one()

    assert int(pragma) == 1


async def test_total_minor_is_not_a_stored_column(auth_client, session):
    """Totals are derived on read; a stored column could drift from the items."""
    schedule_columns = {
        row[1] for row in (await session.execute(text("PRAGMA table_info(fee_schedules)"))).all()
    }
    item_columns = {
        row[1]
        for row in (await session.execute(text("PRAGMA table_info(fee_schedule_items)"))).all()
    }

    assert "total_minor" not in schedule_columns
    assert "total_minor" not in item_columns
    assert {"id", "school_year_id", "level_id", "notes"} <= schedule_columns
    assert {
        "id",
        "fee_schedule_id",
        "category",
        "description",
        "amount_minor",
        "sort_order",
    } <= item_columns


async def test_sort_order_defaults_are_scoped_to_one_schedule(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    first = await _schedule(admin, await _year(admin), level_id)
    second_year = await _year(
        admin, name="2027-2028", start_date="2027-06-01", end_date="2028-03-31"
    )
    second = await _schedule(admin, second_year, level_id)

    first_item = await _item(admin, first["id"])
    second_item = await _item(admin, second["id"])

    assert first_item["sort_order"] == 0
    assert second_item["sort_order"] == 0


async def test_patching_an_item_of_another_schedule_is_a_404(auth_client):
    """An item id is scoped to its schedule, so a cross-schedule write is a 404."""
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    year_id = await _year(admin)
    other_year = await _year(
        admin, name="2027-2028", start_date="2027-06-01", end_date="2028-03-31"
    )
    first = await _schedule(admin, year_id, level_id)
    second = await _schedule(admin, other_year, level_id)
    foreign_item = await _item(admin, second["id"])

    patched = await admin.patch(
        f"{FEE_URL}/{first['id']}/items/{foreign_item['id']}", json={"amount_minor": 1}
    )
    deleted = await admin.delete(f"{FEE_URL}/{first['id']}/items/{foreign_item['id']}")

    assert patched.status_code == 404, patched.text
    assert patched.json()["code"] == "fee_schedule_item_not_found"
    assert deleted.status_code == 404, deleted.text
    assert (await _detail(admin, second["id"]))["item_count"] == 1


async def test_an_unknown_copy_mode_is_a_422(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    response = await admin.post(
        f"{FEE_URL}/{schedule['id']}/copy-from/{schedule['id']}?mode=append"
    )

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_an_anonymous_write_is_a_401(anon_client):
    response = await anon_client.post(FEE_URL, json={"school_year_id": 1, "level_id": 1})

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")


# ------------------------------------------------- review hardening (S08) ---
async def test_copy_onto_itself_with_mode_replace_cannot_wipe_the_schedule(auth_client):
    """A self copy would delete the target, then re-read the now-empty source."""
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    await _item(admin, schedule["id"], category="tuition", amount_minor=TUITION)
    await _item(admin, schedule["id"], category="lab", amount_minor=LAB)

    response = await admin.post(
        f"{FEE_URL}/{schedule['id']}/copy-from/{schedule['id']}?mode=replace"
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "copy_source_is_target"
    detail = await _detail(admin, schedule["id"])
    assert detail["item_count"] == 2
    assert detail["total_minor"] == TUITION + LAB


async def test_an_out_of_range_page_is_a_422_not_a_500(auth_client):
    """The offset is derived, so an unbounded ``page`` can overflow SQLite's int64."""
    admin = await _admin(auth_client)

    response = await admin.get(FEE_URL, params={"page": 10**18})

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "page_out_of_range"


async def test_sort_order_cannot_be_the_last_sqlite_integer(auth_client):
    """The next default order is ``max + 1``, which must itself stay representable."""
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)

    response = await admin.post(
        f"{FEE_URL}/{schedule['id']}/items",
        json={
            "category": "tuition",
            "description": "Tuition fee",
            "amount_minor": TUITION,
            "sort_order": 2**63,
        },
    )

    assert response.status_code == 422, response.text


async def test_the_next_default_sort_order_after_the_cap_is_a_422(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    schedule = await _schedule(admin, await _year(admin), level_id)
    await _item(admin, schedule["id"], sort_order=2**63 - 2)

    response = await admin.post(
        f"{FEE_URL}/{schedule['id']}/items",
        json={"category": "misc", "description": "One too far", "amount_minor": 1},
    )

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "sort_order_exhausted"
