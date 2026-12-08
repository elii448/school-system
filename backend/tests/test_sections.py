"""F04 · sections — the placement the registrar picks on enrollment day.

Sections are scoped to one ``(school_year_id, level_id)`` pair. ``school_years``
is owned by F06 and lands in the same wave, so there is deliberately no foreign
key on that column: these tests pass any positive integer and expect it to be
accepted. ``level_id`` is a real FK, and a dangling one is a body validation
failure (422), never a missing-resource 404.

Nothing here imports an F04 model, schema or service; like ``test_levels.py`` it
proves the contract over HTTP plus the pre-existing fixtures, so the RED step
fails behaviourally against the F01 stub router.
"""

from __future__ import annotations

import asyncio

import pytest

SECTIONS_URL = "/api/v1/sections"
LEVELS_URL = "/api/v1/levels"

SECTION_KEYS = {
    "id",
    "school_year_id",
    "level_id",
    "name",
    "capacity",
    "is_active",
    "created_at",
    "updated_at",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}


def section_payload(base_level_id: int, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "school_year_id": 7,
        "level_id": base_level_id,
        "name": "Section A",
    }
    payload.update(overrides)
    return payload


async def _admin(auth_client):
    return await auth_client("administrator")


async def _level(admin, *, name: str = "Grade 1", code: str = "G1", ordinal: int = 1) -> int:
    response = await admin.post(
        LEVELS_URL, json={"name": name, "code": code, "stage": "primary", "ordinal": ordinal}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _section(admin, level_id: int, **overrides: object) -> dict:
    response = await admin.post(SECTIONS_URL, json=section_payload(level_id, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ create ---
async def test_create_in_a_year_and_level(auth_client, audit_rows):
    admin = await _admin(auth_client)
    level_id = await _level(admin)

    response = await admin.post(SECTIONS_URL, json=section_payload(level_id))

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == SECTION_KEYS
    assert body["school_year_id"] == 7
    assert body["level_id"] == level_id
    assert body["name"] == "Section A"
    assert body["capacity"] is None
    assert body["is_active"] is True
    assert body["created_at"].endswith(("Z", "+00:00"))

    created = [row for row in await audit_rows() if row.action == "section.created"]
    assert len(created) == 1
    assert created[0].entity_type == "section"
    assert created[0].entity_id == body["id"]


async def test_a_duplicate_name_in_the_same_year_and_level_is_a_409(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    await _section(admin, level_id, name="Section A")

    response = await admin.post(SECTIONS_URL, json=section_payload(level_id, name="Section A"))

    assert response.status_code == 409, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"]


async def test_the_same_name_in_a_different_level_is_allowed(auth_client):
    admin = await _admin(auth_client)
    first = await _level(admin, name="Grade 1", code="G1", ordinal=1)
    second = await _level(admin, name="Grade 2", code="G2", ordinal=2)

    await _section(admin, first, name="Section A")
    created = await _section(admin, second, name="Section A")

    assert created["level_id"] == second


async def test_the_same_name_in_a_different_school_year_is_allowed(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)

    await _section(admin, level_id, school_year_id=7, name="Section A")
    created = await _section(admin, level_id, school_year_id=8, name="Section A")

    assert created["school_year_id"] == 8


async def test_concurrent_duplicate_create_is_a_conflict_not_a_500(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    payload = section_payload(level_id, name="Section A")

    first, second = await asyncio.gather(
        admin.post(SECTIONS_URL, json=payload),
        admin.post(SECTIONS_URL, json=payload),
    )

    assert sorted([first.status_code, second.status_code]) == [201, 409]
    conflict = first if first.status_code == 409 else second
    assert conflict.headers["content-type"].startswith("application/problem+json")
    assert conflict.json()["code"]


# -------------------------------------------------------------------- read ---
async def test_get_by_id_and_an_unknown_id_is_a_404(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)

    detail = await admin.get(f"{SECTIONS_URL}/{created['id']}")
    assert detail.status_code == 200
    assert detail.json() == created

    missing = await admin.get(f"{SECTIONS_URL}/99999")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")
    assert missing.json()["code"]


async def test_list_filters_by_school_year_and_by_year_plus_level(auth_client):
    admin = await _admin(auth_client)
    grade1 = await _level(admin, name="Grade 1", code="G1", ordinal=1)
    grade2 = await _level(admin, name="Grade 2", code="G2", ordinal=2)
    for level_id, year in ((grade1, 7), (grade1, 8), (grade2, 7)):
        await _section(admin, level_id, school_year_id=year, name="Section A")

    by_year = await admin.get(SECTIONS_URL, params={"school_year_id": 7})
    assert by_year.status_code == 200
    year_body = by_year.json()
    assert set(year_body) == ENVELOPE_KEYS
    assert year_body["total"] == 2
    assert {item["school_year_id"] for item in year_body["items"]} == {7}

    by_year_and_level = await admin.get(
        SECTIONS_URL, params={"school_year_id": 7, "level_id": grade2}
    )
    combined = by_year_and_level.json()
    assert combined["total"] == 1
    assert combined["items"][0]["level_id"] == grade2


async def test_list_is_ordered_by_level_then_name_then_year(auth_client):
    """The contract order is (level_id, name); the year and id are the tie-breaks
    that keep pagination deterministic when a name repeats across years."""
    admin = await _admin(auth_client)
    primary = await _level(admin, name="Grade 1", code="G1", ordinal=1)
    secondary = await _level(admin, name="Grade 7", code="G7", ordinal=7)
    for level_id, year, name in (
        (secondary, 7, "Alpha"),
        (primary, 7, "Beta"),
        (primary, 8, "Alpha"),
        (primary, 7, "Alpha"),
    ):
        await _section(admin, level_id, school_year_id=year, name=name)

    body = (await admin.get(SECTIONS_URL)).json()

    assert body["total"] == 4
    order = [(item["level_id"], item["name"], item["school_year_id"]) for item in body["items"]]
    assert order == sorted(order)
    assert order == [
        (primary, "Alpha", 7),
        (primary, "Alpha", 8),
        (primary, "Beta", 7),
        (secondary, "Alpha", 7),
    ]


async def test_include_inactive_toggles_the_section_list(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    active = await _section(admin, level_id, name="Section A")
    retired = await _section(admin, level_id, name="Section B")

    patch = await admin.patch(f"{SECTIONS_URL}/{retired['id']}", json={"is_active": False})
    assert patch.status_code == 200
    assert patch.json()["is_active"] is False

    default = (await admin.get(SECTIONS_URL)).json()
    assert default["total"] == 1
    assert [item["id"] for item in default["items"]] == [active["id"]]

    everything = (await admin.get(SECTIONS_URL, params={"include_inactive": "true"})).json()
    assert everything["total"] == 2


# -------------------------------------------------------------- validation ---
@pytest.mark.parametrize("capacity", [0, -1])
async def test_capacity_must_be_positive_when_present(auth_client, capacity):
    admin = await _admin(auth_client)
    level_id = await _level(admin)

    response = await admin.post(SECTIONS_URL, json=section_payload(level_id, capacity=capacity))

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"]


@pytest.mark.parametrize(
    "overrides",
    [{"school_year_id": 0}, {"school_year_id": -1}, {"level_id": 0}, {"name": "   "}],
    ids=["year-zero", "year-negative", "level-zero", "blank-name"],
)
async def test_an_invalid_create_payload_is_a_422(auth_client, overrides):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    payload = section_payload(level_id, **overrides)

    response = await admin.post(SECTIONS_URL, json=payload)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"]


async def test_an_unknown_level_id_is_a_422_not_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.post(SECTIONS_URL, json=section_payload(99999))

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"]


# ------------------------------------------------------------------- patch ---
async def test_patch_renames_and_audits(auth_client, audit_rows):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)

    response = await admin.patch(
        f"{SECTIONS_URL}/{created['id']}", json={"name": "Section B", "capacity": 30}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == created["id"]
    assert body["name"] == "Section B"
    assert body["capacity"] == 30

    updated = [row for row in await audit_rows() if row.action == "section.updated"]
    assert len(updated) == 1
    assert updated[0].entity_type == "section"
    assert updated[0].entity_id == created["id"]
    assert "Section A" in (updated[0].before_json or "")
    assert "Section B" in (updated[0].after_json or "")


async def test_capacity_null_clears_it_and_an_omitted_capacity_keeps_it(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id, capacity=30)

    renamed = await admin.patch(f"{SECTIONS_URL}/{created['id']}", json={"name": "Section B"})
    assert renamed.status_code == 200
    assert renamed.json()["capacity"] == 30

    cleared = await admin.patch(f"{SECTIONS_URL}/{created['id']}", json={"capacity": None})
    assert cleared.status_code == 200
    assert cleared.json()["capacity"] is None


async def test_patch_into_an_occupied_name_is_a_409(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    await _section(admin, level_id, name="Section A")
    second = await _section(admin, level_id, name="Section B")

    response = await admin.patch(f"{SECTIONS_URL}/{second['id']}", json={"name": "Section A"})

    assert response.status_code == 409, response.text
    assert response.json()["code"]


async def test_a_stale_expected_updated_at_is_a_409(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)

    response = await admin.patch(
        f"{SECTIONS_URL}/{created['id']}",
        json={"name": "Section B", "expected_updated_at": "2000-01-01T00:00:00Z"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "stale_write"


# -------------------------------------------------------------------- RBAC ---
@pytest.mark.parametrize("role", ["administrator", "registrar", "accounting"])
async def test_all_three_roles_can_read_sections(auth_client, role):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)
    reader = await auth_client(role)

    assert (await reader.get(SECTIONS_URL)).status_code == 200
    assert (await reader.get(f"{SECTIONS_URL}/{created['id']}")).status_code == 200


@pytest.mark.parametrize("role", ["registrar", "accounting"])
async def test_non_administrators_cannot_write_sections(auth_client, role):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)
    writer = await auth_client(role)

    post = await writer.post(SECTIONS_URL, json=section_payload(level_id, name="Section B"))
    assert post.status_code == 403
    assert post.headers["content-type"].startswith("application/problem+json")

    patch = await writer.patch(f"{SECTIONS_URL}/{created['id']}", json={"name": "Nope"})
    assert patch.status_code == 403


async def test_an_anonymous_read_is_a_401(anon_client):
    response = await anon_client.get(SECTIONS_URL)

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")


# ----------------------------------------------------- review hardening (S04) ---
async def test_a_duplicate_names_the_conflict_code(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    await _section(admin, level_id, name="Section A")

    response = await admin.post(SECTIONS_URL, json=section_payload(level_id, name="Section A"))

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "section_name_taken"


async def test_a_patch_with_an_invalid_capacity_is_a_422(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)

    response = await admin.patch(f"{SECTIONS_URL}/{created['id']}", json={"capacity": 0})

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_a_patch_with_an_unknown_level_id_is_a_422(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)

    response = await admin.patch(f"{SECTIONS_URL}/{created['id']}", json={"level_id": 99999})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "level_not_found"


async def test_a_second_patch_with_the_returned_token_succeeds(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)

    first = await admin.patch(f"{SECTIONS_URL}/{created['id']}", json={"name": "Section B"})
    assert first.status_code == 200, first.text

    second = await admin.patch(
        f"{SECTIONS_URL}/{created['id']}",
        json={"name": "Section C", "expected_updated_at": first.json()["updated_at"]},
    )

    assert second.status_code == 200, second.text
    assert second.json()["name"] == "Section C"


async def test_an_integer_past_the_sqlite_range_is_a_422(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)

    response = await admin.post(SECTIONS_URL, json=section_payload(level_id, school_year_id=2**63))

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_concurrent_patches_with_one_token_settle_as_update_and_conflict(auth_client):
    admin = await _admin(auth_client)
    level_id = await _level(admin)
    created = await _section(admin, level_id)
    token = created["updated_at"]

    first, second = await asyncio.gather(
        admin.patch(
            f"{SECTIONS_URL}/{created['id']}",
            json={"name": "Alpha", "expected_updated_at": token},
        ),
        admin.patch(
            f"{SECTIONS_URL}/{created['id']}",
            json={"name": "Beta", "expected_updated_at": token},
        ),
    )

    assert sorted([first.status_code, second.status_code]) == [200, 409], (first.text, second.text)
    loser = first if first.status_code == 409 else second
    assert loser.json()["code"] == "stale_write"
