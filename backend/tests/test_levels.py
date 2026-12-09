"""F04 · levels — stage, progression order and the passing grade.

Every test drives the public HTTP contract at ``/api/v1/levels``. Nothing here
imports an F04 model, schema or service: the evidence is the wire response, the
problem+json body and the pre-existing ``audit_rows`` fixture. That is also what
makes the RED step honest — before F04's routes exist these requests hit the F01
stub router (which has no routes), so every failure is behavioural (404/405), not
a collection error.

The contract names three unique columns (``name``, ``code``, ``ordinal``) and its
Tests section requires all three duplicates to be a 409, so all three are
asserted here. ``passing_grade`` is a two-decimal JSON string: Pydantic cannot
emit a bare JSON number with trailing zeros, and a float would silently lose the
scale the Traps section forbids.
"""

from __future__ import annotations

import asyncio

import pytest

LEVELS_URL = "/api/v1/levels"

LEVEL_KEYS = {
    "id",
    "name",
    "code",
    "stage",
    "ordinal",
    "passing_grade",
    "is_active",
    "created_at",
    "updated_at",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}


def level_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "Grade 1",
        "code": "G1",
        "stage": "primary",
        "ordinal": 1,
    }
    payload.update(overrides)
    return payload


async def _admin(auth_client):
    return await auth_client("administrator")


async def _create(admin, **overrides: object) -> dict:
    response = await admin.post(LEVELS_URL, json=level_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ create ---
async def test_create_returns_201_and_the_level_summary(auth_client, audit_rows):
    admin = await _admin(auth_client)

    response = await admin.post(
        LEVELS_URL,
        json={"name": "  Grade 1  ", "code": " G1 ", "stage": "primary", "ordinal": 1},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == LEVEL_KEYS
    assert body["name"] == "Grade 1"
    assert body["code"] == "G1"
    assert body["stage"] == "primary"
    assert body["ordinal"] == 1
    assert body["passing_grade"] == "75.00"
    assert body["is_active"] is True
    assert body["created_at"].endswith(("Z", "+00:00"))
    assert body["updated_at"].endswith(("Z", "+00:00"))

    created = [row for row in await audit_rows() if row.action == "level.created"]
    assert len(created) == 1
    assert created[0].entity_type == "level"
    assert created[0].entity_id == body["id"]


async def test_passing_grade_is_an_exact_two_decimal_string(auth_client):
    admin = await _admin(auth_client)

    half = await _create(admin, name="Grade 1", code="G1", ordinal=1, passing_grade=75.5)
    whole = await _create(admin, name="Grade 2", code="G2", ordinal=2, passing_grade=80)

    assert half["passing_grade"] == "75.50"
    assert whole["passing_grade"] == "80.00"
    assert isinstance(half["passing_grade"], str)


@pytest.mark.parametrize("passing_grade", [0, 100])
async def test_passing_grade_bounds_are_inclusive(auth_client, passing_grade):
    admin = await _admin(auth_client)

    created = await _create(admin, passing_grade=passing_grade)

    assert created["passing_grade"] == f"{passing_grade:.2f}"


# -------------------------------------------------------------------- read ---
async def test_get_by_id_and_an_unknown_id_is_a_404(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, name="Kinder", code="K0", ordinal=0)

    detail = await admin.get(f"{LEVELS_URL}/{created['id']}")
    assert detail.status_code == 200
    assert detail.json() == created

    missing = await admin.get(f"{LEVELS_URL}/99999")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")
    assert missing.json()["code"]


async def test_list_is_ordered_by_ordinal_within_the_envelope(auth_client):
    admin = await _admin(auth_client)
    for ordinal, name, code in ((2, "Grade 2", "G2"), (0, "Kinder", "K0"), (1, "Grade 1", "G1")):
        await _create(admin, name=name, code=code, ordinal=ordinal)

    listing = await admin.get(LEVELS_URL)

    assert listing.status_code == 200
    body = listing.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 3
    assert body["page"] == 1
    assert [item["ordinal"] for item in body["items"]] == [0, 1, 2]


async def test_include_inactive_toggles_the_result_set(auth_client):
    admin = await _admin(auth_client)
    active = await _create(admin, name="Grade 1", code="G1", ordinal=1)
    retired = await _create(admin, name="Grade 2", code="G2", ordinal=2)

    patch = await admin.patch(f"{LEVELS_URL}/{retired['id']}", json={"is_active": False})
    assert patch.status_code == 200
    assert patch.json()["is_active"] is False

    default = (await admin.get(LEVELS_URL)).json()
    assert default["total"] == 1
    assert [item["id"] for item in default["items"]] == [active["id"]]

    everything = (await admin.get(LEVELS_URL, params={"include_inactive": "true"})).json()
    assert everything["total"] == 2
    assert {item["id"] for item in everything["items"]} == {active["id"], retired["id"]}


# -------------------------------------------------------------- duplicates ---
@pytest.mark.parametrize(
    "conflicting",
    [
        {"name": "Grade 1", "code": "G2", "ordinal": 2},
        {"name": "Grade 2", "code": "G1", "ordinal": 2},
        {"name": "Grade 2", "code": "G2", "ordinal": 1},
    ],
    ids=["duplicate-name", "duplicate-code", "duplicate-ordinal"],
)
async def test_a_duplicate_name_code_or_ordinal_is_a_409(auth_client, conflicting):
    admin = await _admin(auth_client)
    await _create(admin)

    response = await admin.post(LEVELS_URL, json=level_payload(**conflicting))

    assert response.status_code == 409, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"]


async def test_concurrent_duplicate_create_is_a_conflict_not_a_500(auth_client):
    """Two identical in-flight creates: only the unique index can arbitrate."""
    admin = await _admin(auth_client)
    payload = level_payload(name="Grade 3", code="G3", ordinal=3)

    first, second = await asyncio.gather(
        admin.post(LEVELS_URL, json=payload),
        admin.post(LEVELS_URL, json=payload),
    )

    assert sorted([first.status_code, second.status_code]) == [201, 409]
    conflict = first if first.status_code == 409 else second
    assert conflict.headers["content-type"].startswith("application/problem+json")
    assert conflict.json()["code"]


# -------------------------------------------------------------- validation ---
@pytest.mark.parametrize(
    "overrides",
    [
        {"stage": "kindergarten"},
        {"passing_grade": 101},
        {"passing_grade": -1},
        {"passing_grade": 75.125},
        {"ordinal": -1},
        {"name": "   "},
        {"code": "   "},
    ],
    ids=[
        "unknown-stage",
        "grade-above-100",
        "grade-below-0",
        "grade-three-decimals",
        "negative-ordinal",
        "blank-name",
        "blank-code",
    ],
)
async def test_an_invalid_create_payload_is_a_422(auth_client, overrides):
    admin = await _admin(auth_client)

    response = await admin.post(LEVELS_URL, json=level_payload(**overrides))

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"]


# ------------------------------------------------------------------- patch ---
async def test_patch_is_audited_and_keeps_the_id(auth_client, audit_rows):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{LEVELS_URL}/{created['id']}",
        json={"name": "Grade One", "passing_grade": 80},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == created["id"]
    assert body["name"] == "Grade One"
    assert body["passing_grade"] == "80.00"

    updated = [row for row in await audit_rows() if row.action == "level.updated"]
    assert len(updated) == 1
    assert updated[0].entity_type == "level"
    assert updated[0].entity_id == created["id"]
    assert "Grade 1" in (updated[0].before_json or "")
    assert "Grade One" in (updated[0].after_json or "")


async def test_patch_accepts_the_current_expected_updated_at(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{LEVELS_URL}/{created['id']}",
        json={"name": "Grade One", "expected_updated_at": created["updated_at"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Grade One"


async def test_a_stale_expected_updated_at_is_a_409(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{LEVELS_URL}/{created['id']}",
        json={"name": "Grade One", "expected_updated_at": "2000-01-01T00:00:00Z"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "stale_write"


async def test_patch_of_an_unknown_level_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.patch(f"{LEVELS_URL}/99999", json={"name": "Ghost"})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_patch_into_a_duplicate_name_is_a_409(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, name="Grade 1", code="G1", ordinal=1)
    second = await _create(admin, name="Grade 2", code="G2", ordinal=2)

    response = await admin.patch(f"{LEVELS_URL}/{second['id']}", json={"name": "Grade 1"})

    assert response.status_code == 409, response.text
    assert response.json()["code"]


# -------------------------------------------------------------------- RBAC ---
@pytest.mark.parametrize("role", ["registrar", "accounting"])
async def test_non_administrators_can_read_levels_but_not_write(auth_client, role):
    admin = await _admin(auth_client)
    created = await _create(admin)
    reader = await auth_client(role)

    assert (await reader.get(LEVELS_URL)).status_code == 200
    assert (await reader.get(f"{LEVELS_URL}/{created['id']}")).status_code == 200

    post = await reader.post(LEVELS_URL, json=level_payload(name="Grade 9", code="G9", ordinal=9))
    assert post.status_code == 403
    assert post.headers["content-type"].startswith("application/problem+json")

    patch = await reader.patch(f"{LEVELS_URL}/{created['id']}", json={"name": "Nope"})
    assert patch.status_code == 403


async def test_an_anonymous_read_is_a_401(anon_client):
    response = await anon_client.get(LEVELS_URL)

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")


# ----------------------------------------------------- review hardening (S04) ---
@pytest.mark.parametrize(
    ("conflicting", "expected_code"),
    [
        ({"name": "Grade 1", "code": "G2", "ordinal": 2}, "level_name_taken"),
        ({"name": "Grade 2", "code": "G1", "ordinal": 2}, "level_code_taken"),
        ({"name": "Grade 2", "code": "G2", "ordinal": 1}, "level_ordinal_taken"),
    ],
    ids=["name", "code", "ordinal"],
)
async def test_a_duplicate_names_the_conflicting_column(auth_client, conflicting, expected_code):
    """The three UNIQUE columns get distinct problem codes, not one generic 409."""
    admin = await _admin(auth_client)
    await _create(admin)

    response = await admin.post(LEVELS_URL, json=level_payload(**conflicting))

    assert response.status_code == 409, response.text
    assert response.json()["code"] == expected_code


async def test_a_patch_with_an_invalid_passing_grade_is_a_422(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(f"{LEVELS_URL}/{created['id']}", json={"passing_grade": 101})

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"]


async def test_a_second_patch_with_the_returned_token_succeeds(auth_client):
    """The client workflow the token exists for: PATCH, then PATCH with its updated_at."""
    admin = await _admin(auth_client)
    created = await _create(admin)

    first = await admin.patch(f"{LEVELS_URL}/{created['id']}", json={"name": "Grade One"})
    assert first.status_code == 200, first.text

    second = await admin.patch(
        f"{LEVELS_URL}/{created['id']}",
        json={"name": "Grade One A", "expected_updated_at": first.json()["updated_at"]},
    )

    assert second.status_code == 200, second.text
    assert second.json()["name"] == "Grade One A"


async def test_an_integer_past_the_sqlite_range_is_a_422(auth_client):
    """An unbounded int would reach SQLite and raise OverflowError (a 500)."""
    admin = await _admin(auth_client)

    response = await admin.post(LEVELS_URL, json=level_payload(ordinal=2**63))

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_concurrent_patches_with_one_token_settle_as_update_and_conflict(auth_client):
    """Two PATCHes carrying the same token: the conditional UPDATE lets only one win."""
    admin = await _admin(auth_client)
    created = await _create(admin)
    token = created["updated_at"]

    first, second = await asyncio.gather(
        admin.patch(
            f"{LEVELS_URL}/{created['id']}",
            json={"name": "Alpha", "expected_updated_at": token},
        ),
        admin.patch(
            f"{LEVELS_URL}/{created['id']}",
            json={"name": "Beta", "expected_updated_at": token},
        ),
    )

    assert sorted([first.status_code, second.status_code]) == [200, 409], (first.text, second.text)
    loser = first if first.status_code == 409 else second
    assert loser.json()["code"] == "stale_write"
