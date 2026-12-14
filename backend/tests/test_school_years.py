"""F06 · school years — at most one active year, enforced by the database.

Most tests drive the public HTTP contract at ``/api/v1/school-years``. The
first three are deliberately raw: they talk to SQLite directly because the
invariant they prove (``ux_school_years_active``, a *partial* unique index that
permits many inactive years but only one active one) is a DDL fact, not an
application check. ``Base.metadata.create_all`` in the ``engine`` fixture is
what puts the index there, so a raw ``UPDATE`` that would create a second
active year must raise ``IntegrityError``.

A new year is never created active — activation is its own endpoint — so the
*default* list is empty until a year is activated and ``?include_inactive=true``
is what exposes history. Every range in this file is inclusive: two years may
not share even one day, and ``other.end_date + 1 day`` is the first legal start.

PATCH cannot touch ``is_active``: that column is not in the request schema and
the service whitelists only ``name``/``start_date``/``end_date``, so toggling a
year is only possible through ``POST /{id}/activate``. A patch that merges to no
effective change is a no-op 200 with no audit row.

Activation is idempotent and serialised by ``BEGIN IMMEDIATE``: activating the
already-active year returns 200 without a write or an audit row, and concurrent
activations cannot leave two active rows behind. The audit row captures the
*previous* active id, read after the lock and before the updates.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

YEARS_URL = "/api/v1/school-years"
ACTIVE_URL = f"{YEARS_URL}/active"

YEAR_KEYS = {
    "id",
    "name",
    "start_date",
    "end_date",
    "is_active",
    "created_at",
    "updated_at",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}


def year_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "2026-2027",
        "start_date": "2026-06-01",
        "end_date": "2027-03-31",
    }
    payload.update(overrides)
    return payload


def problem(response) -> dict:
    """Assert the RFC 7807 content type and return the parsed body."""
    assert response.headers["content-type"].startswith("application/problem+json"), response.text
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], body
    return body


async def _admin(auth_client):
    return await auth_client("administrator")


async def _create(admin, **overrides: object) -> dict:
    response = await admin.post(YEARS_URL, json=year_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


async def _activate(admin, year_id: int, *, expected: int = 200):
    response = await admin.post(f"{YEARS_URL}/{year_id}/activate")
    assert response.status_code == expected, response.text
    return response.json()


async def _active_names(client) -> list[str]:
    listing = await client.get(YEARS_URL, params={"include_inactive": True})
    assert listing.status_code == 200, listing.text
    return [item["name"] for item in listing.json()["items"] if item["is_active"]]


async def _seed_two_years(admin) -> tuple[dict, dict]:
    """2024-2025 and 2025-2026, both inactive; the ranges share no day."""
    first = await _create(admin, name="2024-2025", start_date="2024-06-01", end_date="2025-03-31")
    second = await _create(admin, name="2025-2026", start_date="2025-06-01", end_date="2026-03-31")
    return first, second


# ------------------------------------------------------------- invariants ---
async def test_the_active_index_is_partial_and_permits_many_inactive_years(session):
    """The index must carry ``WHERE is_active = 1``; a plain UNIQUE would allow one row total."""
    statement = text(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'ux_school_years_active'"
    )
    ddl = (await session.execute(statement)).scalar_one_or_none()

    assert ddl is not None, "ux_school_years_active is missing"
    normalised = " ".join(ddl.split())
    assert "UNIQUE" in normalised.upper(), normalised
    assert "WHERE is_active = 1" in normalised, normalised


async def test_a_second_raw_active_row_is_rejected_by_the_partial_index(session):
    """Several inactive years coexist; a second ``is_active = 1`` is an IntegrityError."""
    for name, start, end in (
        ("2024-2025", "2024-06-01", "2025-03-31"),
        ("2025-2026", "2025-06-01", "2026-03-31"),
        ("2026-2027", "2026-06-01", "2027-03-31"),
    ):
        await session.execute(
            text(
                "INSERT INTO school_years (name, start_date, end_date, is_active) "
                "VALUES (:name, :start, :end, 0)"
            ),
            {"name": name, "start": start, "end": end},
        )
    await session.commit()

    await session.execute(text("UPDATE school_years SET is_active = 1 WHERE name = '2024-2025'"))
    await session.commit()

    # SQLite evaluates the partial index on the UPDATE itself, so the statement
    # and the commit are wrapped together: the failure may surface at either.
    with pytest.raises(IntegrityError):
        await session.execute(
            text("UPDATE school_years SET is_active = 1 WHERE name = '2025-2026'")
        )
        await session.commit()
    await session.rollback()


async def test_a_raw_insert_that_omits_is_active_stores_zero(session):
    """The column's server default is 0: a new year is never active by accident."""
    await session.execute(
        text(
            "INSERT INTO school_years (name, start_date, end_date) "
            "VALUES ('2026-2027', '2026-06-01', '2027-03-31')"
        )
    )
    await session.commit()

    stored = (
        await session.execute(text("SELECT is_active FROM school_years WHERE name = '2026-2027'"))
    ).scalar_one()

    assert stored == 0


# ------------------------------------------------------------------ create ---
async def test_create_returns_201_and_the_year_summary(auth_client, audit_rows):
    admin = await _admin(auth_client)

    response = await admin.post(
        YEARS_URL,
        json={"name": "2026-2027", "start_date": "2026-06-01", "end_date": "2027-03-31"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == YEAR_KEYS
    assert body["name"] == "2026-2027"
    assert body["start_date"] == "2026-06-01"
    assert body["end_date"] == "2027-03-31"
    assert body["is_active"] is False
    assert body["created_at"].endswith(("Z", "+00:00"))
    assert body["updated_at"].endswith(("Z", "+00:00"))

    created = [row for row in await audit_rows() if row.action == "school_year.created"]
    assert len(created) == 1
    assert created[0].entity_type == "school_year"
    assert created[0].entity_id == body["id"]


async def test_a_client_supplied_is_active_is_ignored_on_create(auth_client):
    admin = await _admin(auth_client)

    created = await _create(admin, is_active=True)

    assert created["is_active"] is False


async def test_an_en_dash_name_is_normalised_to_a_hyphen(auth_client):
    admin = await _admin(auth_client)

    created = await _create(admin, name=" 2026\u20132027 ")

    assert created["name"] == "2026-2027"


async def test_a_duplicate_name_is_a_409(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, name="2026-2027")

    duplicate = await admin.post(
        YEARS_URL,
        json=year_payload(name="2026-2027", start_date="2027-06-01", end_date="2028-03-31"),
    )

    assert duplicate.status_code == 409, duplicate.text
    assert problem(duplicate)["code"] == "school_year_name_taken"


@pytest.mark.parametrize(
    "name",
    [
        "2026/2027",
        "26-27",
        "2026-27",
        "2026-2027-2028",
        "2026 2027",
        "   ",
        "",
        2026,
    ],
    ids=[
        "slash",
        "two-digit-years",
        "one-two-digit-year",
        "three-groupings",
        "space-separator",
        "blank",
        "empty",
        "not-a-string",
    ],
)
async def test_an_invalid_name_format_is_a_422(auth_client, name):
    admin = await _admin(auth_client)

    response = await admin.post(YEARS_URL, json=year_payload(name=name))

    assert response.status_code == 422, response.text
    problem(response)


async def test_a_missing_name_is_a_422(auth_client):
    admin = await _admin(auth_client)
    payload = year_payload()
    payload.pop("name")

    response = await admin.post(YEARS_URL, json=payload)

    assert response.status_code == 422, response.text
    problem(response)


async def test_a_name_with_non_ascii_digits_is_a_422(auth_client):
    """A year name must be ASCII digits; Unicode digits are rejected."""
    admin = await _admin(auth_client)

    names = (
        "\u0662\u0660\u0662\u0666-\u0662\u0660\u0662\u0667",
        "\uff12\uff10\uff12\uff16-\uff12\uff10\uff12\uff17",
    )
    for name in names:
        response = await admin.post(YEARS_URL, json=year_payload(name=name))

        assert response.status_code == 422, f"{name!r}: {response.text}"
        problem(response)


@pytest.mark.parametrize(
    "overrides",
    [
        {"start_date": "not-a-date"},
        {"end_date": "not-a-date"},
        {"start_date": None},
    ],
    ids=["start-not-a-date", "end-not-a-date", "start-null"],
)
async def test_a_malformed_date_is_a_422(auth_client, overrides):
    admin = await _admin(auth_client)

    response = await admin.post(YEARS_URL, json=year_payload(**overrides))

    assert response.status_code == 422, response.text
    problem(response)


@pytest.mark.parametrize(
    "overrides",
    [
        {"start_date": "2027-03-31", "end_date": "2026-06-01"},
        {"start_date": "2026-06-01", "end_date": "2026-06-01"},
    ],
    ids=["end-before-start", "end-equals-start"],
)
async def test_create_with_an_inverted_range_is_a_422_invalid_date_range(auth_client, overrides):
    admin = await _admin(auth_client)

    response = await admin.post(YEARS_URL, json=year_payload(**overrides))

    assert response.status_code == 422, response.text
    body = problem(response)
    assert body["code"] == "invalid_date_range"
    assert body["errors"][0]["loc"] == ["body", "end_date"]


# ------------------------------------------------------------------ overlap ---
@pytest.mark.parametrize(
    ("start_date", "end_date"),
    [
        ("2025-06-01", "2026-03-31"),
        ("2025-08-01", "2025-12-31"),
        ("2024-01-01", "2026-12-31"),
        ("2024-01-01", "2024-07-01"),
        ("2026-01-01", "2026-12-31"),
        ("2025-03-31", "2025-05-30"),
    ],
    ids=[
        "identical",
        "contained",
        "spanning",
        "overlaps-start",
        "overlaps-end",
        "shared-boundary",
    ],
)
async def test_an_overlapping_range_is_a_409(auth_client, start_date, end_date):
    admin = await _admin(auth_client)
    await _seed_two_years(admin)

    response = await admin.post(
        YEARS_URL,
        json=year_payload(name="2026-2027", start_date=start_date, end_date=end_date),
    )

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "overlapping_year"


async def test_the_overlap_detail_names_the_colliding_year(auth_client):
    admin = await _admin(auth_client)
    await _seed_two_years(admin)

    response = await admin.post(
        YEARS_URL,
        json=year_payload(name="2026-2027", start_date="2025-07-01", end_date="2025-08-01"),
    )

    assert response.status_code == 409, response.text
    assert "2025-2026" in problem(response)["detail"]


async def test_the_day_after_another_year_ends_is_a_legal_start(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, name="2025-2026", start_date="2025-06-01", end_date="2026-03-31")

    created = await _create(admin, name="2026-2027", start_date="2026-04-01", end_date="2027-03-31")
    earlier = await _create(admin, name="2024-2025", start_date="2024-06-01", end_date="2025-05-31")

    assert created["start_date"] == "2026-04-01"
    assert earlier["end_date"] == "2025-05-31"


# -------------------------------------------------------------------- read ---
async def test_get_by_id_and_an_unknown_id_is_a_404(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    detail = await admin.get(f"{YEARS_URL}/{created['id']}")

    assert detail.status_code == 200
    assert detail.json() == created

    missing = await admin.get(f"{YEARS_URL}/99999")
    assert missing.status_code == 404
    assert problem(missing)["code"] == "school_year_not_found"


async def test_the_list_is_ordered_by_start_date_descending(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, name="2024-2025", start_date="2024-06-01", end_date="2025-03-31")
    await _create(admin, name="2026-2027", start_date="2026-06-01", end_date="2027-03-31")
    await _create(admin, name="2025-2026", start_date="2025-06-01", end_date="2026-03-31")

    listing = await admin.get(YEARS_URL, params={"include_inactive": True})

    assert listing.status_code == 200
    body = listing.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 3
    assert [item["name"] for item in body["items"]] == ["2026-2027", "2025-2026", "2024-2025"]


async def test_the_default_list_hides_inactive_years(auth_client):
    admin = await _admin(auth_client)
    await _create(admin)

    default = await admin.get(YEARS_URL)
    everything = await admin.get(YEARS_URL, params={"include_inactive": True})

    assert default.status_code == 200
    assert default.json()["items"] == []
    assert default.json()["total"] == 0
    assert everything.json()["total"] == 1


async def test_an_integer_path_past_the_sqlite_range_is_a_422(auth_client):
    admin = await _admin(auth_client)

    response = await admin.get(f"{YEARS_URL}/{2**63}")

    assert response.status_code == 422, response.text
    problem(response)


async def test_a_negative_path_id_past_the_sqlite_range_is_a_422(auth_client):
    admin = await _admin(auth_client)

    response = await admin.get(f"{YEARS_URL}/{-(2**63) - 1}")

    assert response.status_code == 422, response.text
    problem(response)


async def test_an_ordinary_negative_path_id_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.get(f"{YEARS_URL}/-1")

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "school_year_not_found"


async def test_registrar_and_accounting_read_but_cannot_create(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    for role in ("registrar", "accounting"):
        client = await auth_client(role)
        listing = await client.get(YEARS_URL)
        listing_all = await client.get(YEARS_URL, params={"include_inactive": True})
        detail = await client.get(f"{YEARS_URL}/{created['id']}")
        create = await client.post(YEARS_URL, json=year_payload(name="2030-2031"))

        assert listing.status_code == 200, f"{role}: {listing.text}"
        assert listing_all.status_code == 200, f"{role}: {listing_all.text}"
        assert detail.status_code == 200, f"{role}: {detail.text}"
        assert create.status_code == 403, f"{role}: {create.text}"
        problem(create)


async def test_an_anonymous_read_is_a_401(auth_client, anon_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    listing = await anon_client.get(YEARS_URL)
    detail = await anon_client.get(f"{YEARS_URL}/{created['id']}")

    assert listing.status_code == 401
    assert detail.status_code == 401
    problem(listing)


# ------------------------------------------------------------------- patch ---
async def test_patch_is_audited_and_keeps_the_id(auth_client, audit_rows):
    admin = await _admin(auth_client)
    created = await _create(admin, name="2026-2027")

    response = await admin.patch(f"{YEARS_URL}/{created['id']}", json={"name": "2027-2028"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == created["id"]
    assert body["name"] == "2027-2028"

    updates = [row for row in await audit_rows() if row.action == "school_year.updated"]
    assert len(updates) == 1
    assert updates[0].entity_type == "school_year"
    assert updates[0].entity_id == created["id"]
    assert "2026-2027" in (updates[0].before_json or "")
    assert "2027-2028" in (updates[0].after_json or "")


async def test_patch_normalises_an_en_dash_name(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, name="2026-2027")

    response = await admin.patch(f"{YEARS_URL}/{created['id']}", json={"name": "2027\u20132028"})

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "2027-2028"


async def test_patch_accepts_the_current_expected_updated_at(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{YEARS_URL}/{created['id']}",
        json={"name": "2027-2028", "expected_updated_at": created["updated_at"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "2027-2028"


async def test_a_stale_expected_updated_at_is_a_409(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)
    first = await admin.patch(
        f"{YEARS_URL}/{created['id']}",
        json={"name": "2027-2028", "expected_updated_at": created["updated_at"]},
    )
    assert first.status_code == 200

    stale = await admin.patch(
        f"{YEARS_URL}/{created['id']}",
        json={"name": "2028-2029", "expected_updated_at": created["updated_at"]},
    )

    assert stale.status_code == 409, stale.text
    assert problem(stale)["code"] == "stale_write"


async def test_concurrent_patches_with_one_token_settle_as_update_and_conflict(auth_client):
    admin = await _admin(auth_client)
    first = await auth_client("administrator")
    second = await auth_client("administrator")
    created = await _create(admin)
    token = created["updated_at"]

    responses = await asyncio.gather(
        first.patch(
            f"{YEARS_URL}/{created['id']}",
            json={"name": "2027-2028", "expected_updated_at": token},
        ),
        second.patch(
            f"{YEARS_URL}/{created['id']}",
            json={"name": "2028-2029", "expected_updated_at": token},
        ),
    )

    assert sorted(response.status_code for response in responses) == [200, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert problem(loser)["code"] == "stale_write"


async def test_patch_of_an_unknown_year_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.patch(f"{YEARS_URL}/99999", json={"name": "2027-2028"})

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "school_year_not_found"


async def test_patch_into_a_duplicate_name_is_a_409(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, name="2026-2027")
    other = await _create(admin, name="2027-2028", start_date="2027-06-01", end_date="2028-03-31")

    response = await admin.patch(f"{YEARS_URL}/{other['id']}", json={"name": "2026-2027"})

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "school_year_name_taken"


async def test_patch_to_its_own_name_is_a_200(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, name="2026-2027")

    response = await admin.patch(f"{YEARS_URL}/{created['id']}", json={"name": "2026-2027"})

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "2026-2027"


async def test_a_one_date_patch_that_inverts_the_merged_range_is_a_422(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, start_date="2026-06-01", end_date="2027-03-31")

    response = await admin.patch(f"{YEARS_URL}/{created['id']}", json={"end_date": "2026-01-01"})

    assert response.status_code == 422, response.text
    body = problem(response)
    assert body["code"] == "invalid_date_range"
    assert body["errors"][0]["loc"] == ["body", "end_date"]


async def test_a_patch_with_both_dates_inverted_is_a_422_invalid_date_range(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, start_date="2026-06-01", end_date="2027-03-31")

    response = await admin.patch(
        f"{YEARS_URL}/{created['id']}",
        json={"start_date": "2027-03-31", "end_date": "2026-06-01"},
    )

    assert response.status_code == 422, response.text
    body = problem(response)
    assert body["code"] == "invalid_date_range"
    assert body["errors"][0]["loc"] == ["body", "end_date"]


async def test_a_one_date_patch_into_an_overlap_is_a_409(auth_client):
    admin = await _admin(auth_client)
    first, second = await _seed_two_years(admin)

    response = await admin.patch(f"{YEARS_URL}/{second['id']}", json={"start_date": "2025-03-01"})

    assert response.status_code == 409, response.text
    body = problem(response)
    assert body["code"] == "overlapping_year"
    assert "2024-2025" in body["detail"]


async def test_patch_cannot_set_is_active(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{YEARS_URL}/{created['id']}", json={"is_active": True, "name": "2027-2028"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_active"] is False
    assert body["name"] == "2027-2028"


async def test_an_explicit_null_is_ignored_and_writes_no_audit_row(auth_client, audit_rows):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{YEARS_URL}/{created['id']}",
        json={"name": None, "start_date": None, "end_date": None},
    )

    assert response.status_code == 200, response.text
    assert response.json() == created
    assert [row for row in await audit_rows() if row.action == "school_year.updated"] == []


async def test_a_one_date_patch_is_accepted_when_the_merged_range_stays_valid(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, start_date="2026-06-01", end_date="2027-03-31")

    response = await admin.patch(f"{YEARS_URL}/{created['id']}", json={"end_date": "2027-05-31"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["start_date"] == "2026-06-01"
    assert body["end_date"] == "2027-05-31"


async def test_a_patch_with_an_invalid_name_is_a_422(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(f"{YEARS_URL}/{created['id']}", json={"name": "2026/2027"})

    assert response.status_code == 422, response.text
    problem(response)


async def test_registrar_and_accounting_cannot_patch(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    for role in ("registrar", "accounting"):
        client = await auth_client(role)
        response = await client.patch(f"{YEARS_URL}/{created['id']}", json={"name": "2027-2028"})

        assert response.status_code == 403, f"{role}: {response.text}"
        problem(response)


# -------------------------------------------------------------- activation ---
async def test_active_is_a_404_no_active_year_before_any_activation(auth_client):
    """Also proves route order: an int path param would answer 422 for ``active``."""
    admin = await _admin(auth_client)
    await _seed_two_years(admin)

    response = await admin.get(ACTIVE_URL)

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "no_active_year"


async def test_activation_marks_the_target_and_returns_the_summary(auth_client):
    admin = await _admin(auth_client)
    first, _ = await _seed_two_years(admin)

    body = await _activate(admin, first["id"])

    assert set(body) == YEAR_KEYS
    assert body["id"] == first["id"]
    assert body["is_active"] is True
    assert (await admin.get(ACTIVE_URL)).json()["id"] == first["id"]


async def test_activating_another_year_clears_the_previous_in_one_call(auth_client):
    admin = await _admin(auth_client)
    first, second = await _seed_two_years(admin)
    await _activate(admin, first["id"])

    await _activate(admin, second["id"])

    assert (await admin.get(ACTIVE_URL)).json()["id"] == second["id"]
    assert (await admin.get(f"{YEARS_URL}/{first['id']}")).json()["is_active"] is False
    assert await _active_names(admin) == [second["name"]]
    # The default list now contains exactly the active year.
    default = (await admin.get(YEARS_URL)).json()
    assert [item["id"] for item in default["items"]] == [second["id"]]


async def test_activating_the_already_active_year_is_a_noop_200(auth_client, audit_rows):
    admin = await _admin(auth_client)
    first, _ = await _seed_two_years(admin)
    activated = await _activate(admin, first["id"])

    again = await _activate(admin, first["id"])

    assert again["is_active"] is True
    assert again["updated_at"] == activated["updated_at"]
    rows = [row for row in await audit_rows() if row.action == "school_year.activated"]
    assert len(rows) == 1


async def test_activating_an_unknown_year_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.post(f"{YEARS_URL}/99999/activate")

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "school_year_not_found"


async def test_the_activation_audit_row_names_the_previous_active_year(auth_client, audit_rows):
    admin = await _admin(auth_client)
    first, second = await _seed_two_years(admin)
    await _activate(admin, first["id"])

    await _activate(admin, second["id"])

    rows = [row for row in await audit_rows() if row.action == "school_year.activated"]
    assert len(rows) == 2
    # The first activation replaced nothing, and must say so.
    assert json.loads(rows[0].before_json or "{}")["previous_active_id"] is None
    latest = rows[-1]
    assert latest.entity_type == "school_year"
    assert latest.entity_id == second["id"]
    assert f'"previous_active_id": {first["id"]}' in (latest.before_json or "")
    assert '"is_active": true' in (latest.after_json or "")


async def test_concurrent_activations_of_different_years_leave_exactly_one_active(
    auth_client, audit_rows
):
    admin = await _admin(auth_client)
    first, second = await _seed_two_years(admin)
    other = await auth_client("administrator")

    responses = await asyncio.gather(
        admin.post(f"{YEARS_URL}/{first['id']}/activate"),
        other.post(f"{YEARS_URL}/{second['id']}/activate"),
    )

    assert sorted(response.status_code for response in responses) == [200, 200]
    assert len(await _active_names(admin)) == 1

    # Discriminating evidence for the lock: a serialised pair writes one audit
    # row per activation, and the second row names the year the first replaced.
    rows = [row for row in await audit_rows() if row.action == "school_year.activated"]
    assert len(rows) == 2
    assert {rows[0].entity_id, rows[1].entity_id} == {first["id"], second["id"]}
    assert json.loads(rows[0].before_json or "{}")["previous_active_id"] is None
    assert json.loads(rows[1].before_json or "{}")["previous_active_id"] == rows[0].entity_id


async def test_concurrent_activations_of_the_same_year_write_one_audit_row(auth_client, audit_rows):
    admin = await _admin(auth_client)
    first, _ = await _seed_two_years(admin)
    other = await auth_client("administrator")

    responses = await asyncio.gather(
        admin.post(f"{YEARS_URL}/{first['id']}/activate"),
        other.post(f"{YEARS_URL}/{first['id']}/activate"),
    )

    assert sorted(response.status_code for response in responses) == [200, 200]
    assert len(await _active_names(admin)) == 1
    rows = [row for row in await audit_rows() if row.action == "school_year.activated"]
    assert len(rows) == 1


async def test_registrar_and_accounting_cannot_activate(auth_client):
    admin = await _admin(auth_client)
    first, _ = await _seed_two_years(admin)

    for role in ("registrar", "accounting"):
        client = await auth_client(role)
        response = await client.post(f"{YEARS_URL}/{first['id']}/activate")

        assert response.status_code == 403, f"{role}: {response.text}"
        problem(response)
