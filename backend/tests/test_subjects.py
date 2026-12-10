"""F05 · subjects — one global catalogue, not scoped to a level.

Every test drives the public HTTP contract at ``/api/v1/subjects``. Nothing here
imports an F05 model, schema or service: the evidence is the wire response, the
problem+json body and the pre-existing ``audit_rows`` fixture. That is also what
makes the RED step honest — before F05's routes exist these requests hit the F01
stub router (which has no routes), so every failure is behavioural (404/405), not
a collection error.

The contract's Traps section fixes three behaviours that are easy to get wrong:
uniqueness is case-insensitive *after trim* while the stored display value keeps
its case; ``q`` matches ``code`` or ``name`` case-insensitively; deactivation is
the only "delete" and it hides rows from the default list. A subject carries no
``level_id`` — curriculum mapping is deliberately deferred — so nothing here
mentions a level.
"""

from __future__ import annotations

import asyncio

import pytest

SUBJECTS_URL = "/api/v1/subjects"

SUBJECT_KEYS = {
    "id",
    "code",
    "name",
    "description",
    "is_active",
    "created_at",
    "updated_at",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}


def subject_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "code": "MAT101",
        "name": "Mathematics",
        "description": "Core mathematics",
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
    response = await admin.post(SUBJECTS_URL, json=subject_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ create ---
async def test_create_returns_201_and_the_subject_summary(auth_client, audit_rows):
    admin = await _admin(auth_client)

    response = await admin.post(
        SUBJECTS_URL,
        json={"code": "  MAT101  ", "name": " Mathematics ", "description": " Core "},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == SUBJECT_KEYS
    assert body["code"] == "MAT101"
    assert body["name"] == "Mathematics"
    assert body["description"] == "Core"
    assert body["is_active"] is True
    assert body["created_at"].endswith(("Z", "+00:00"))
    assert body["updated_at"].endswith(("Z", "+00:00"))

    created = [row for row in await audit_rows() if row.action == "subject.created"]
    assert len(created) == 1
    assert created[0].entity_type == "subject"
    assert created[0].entity_id == body["id"]


async def test_a_code_is_trimmed_before_its_length_is_checked(auth_client):
    admin = await _admin(auth_client)

    created = await _create(admin, code=" " + "M" * 32 + " ", name=" " + "N" * 120 + " ")

    assert created["code"] == "M" * 32
    assert created["name"] == "N" * 120


async def test_create_trims_whitespace_but_preserves_case(auth_client):
    admin = await _admin(auth_client)

    created = await _create(admin, code="  Mat101 ", name="  Mathematics  ")

    assert created["code"] == "Mat101"
    assert created["name"] == "Mathematics"


async def test_a_duplicate_code_is_a_409_case_insensitively_after_trim(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, code="MAT101")

    duplicate = await admin.post(SUBJECTS_URL, json=subject_payload(code="  mat101  "))

    assert duplicate.status_code == 409, duplicate.text
    assert problem(duplicate)["code"] == "subject_code_taken"


async def test_concurrent_duplicate_create_is_a_conflict_not_a_500(auth_client):
    first = await auth_client("administrator")
    second = await auth_client("administrator")
    payload = subject_payload(code="MAT101")

    responses = await asyncio.gather(
        first.post(SUBJECTS_URL, json=payload),
        second.post(SUBJECTS_URL, json=payload),
    )

    assert sorted(response.status_code for response in responses) == [201, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert problem(loser)["code"] in {"subject_code_taken", "subject_conflict"}


@pytest.mark.parametrize(
    "payload",
    [
        {"code": "   ", "name": "Mathematics"},
        {"code": "MAT101", "name": "   "},
        {"code": "M" * 33, "name": "Mathematics"},
        {"code": "MAT101", "name": "N" * 121},
        {"code": "MAT101"},
        {"name": "Mathematics"},
        {"code": 101, "name": "Mathematics"},
    ],
    ids=[
        "blank-code",
        "blank-name",
        "code-too-long",
        "name-too-long",
        "missing-name",
        "missing-code",
        "code-not-a-string",
    ],
)
async def test_an_invalid_create_payload_is_a_422(auth_client, payload):
    admin = await _admin(auth_client)

    response = await admin.post(SUBJECTS_URL, json=payload)

    assert response.status_code == 422, response.text
    problem(response)


async def test_only_an_administrator_can_create_a_subject(auth_client):
    for role in ("registrar", "accounting"):
        client = await auth_client(role)
        response = await client.post(SUBJECTS_URL, json=subject_payload())
        assert response.status_code == 403, f"{role}: {response.text}"
        problem(response)


# -------------------------------------------------------------------- read ---
async def test_get_by_id_and_an_unknown_id_is_a_404(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    detail = await admin.get(f"{SUBJECTS_URL}/{created['id']}")
    assert detail.status_code == 200
    assert detail.json() == created

    missing = await admin.get(f"{SUBJECTS_URL}/99999")
    assert missing.status_code == 404
    problem(missing)


async def test_list_is_ordered_by_code_within_the_envelope(auth_client):
    admin = await _admin(auth_client)
    for code, name in (("SCI101", "Science"), ("ENG101", "English"), ("MAT101", "Mathematics")):
        await _create(admin, code=code, name=name)

    listing = await admin.get(SUBJECTS_URL)

    assert listing.status_code == 200
    body = listing.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 3
    assert body["page"] == 1
    assert [item["code"] for item in body["items"]] == ["ENG101", "MAT101", "SCI101"]


@pytest.mark.parametrize(
    ("q", "expected_codes"),
    [
        ("mat", ["MAT101"]),
        ("MAT", ["MAT101"]),
        ("hemat", ["MAT101"]),
        ("101", ["ENG101", "MAT101", "SCI101"]),
        ("sci", ["SCI101"]),
        ("nothing-matches", []),
    ],
)
async def test_search_matches_code_and_name_case_insensitively(auth_client, q, expected_codes):
    admin = await _admin(auth_client)
    for code, name in (("SCI101", "Science"), ("ENG101", "English"), ("MAT101", "Mathematics")):
        await _create(admin, code=code, name=name)

    listing = await admin.get(SUBJECTS_URL, params={"q": q})

    assert listing.status_code == 200
    assert [item["code"] for item in listing.json()["items"]] == expected_codes


async def test_search_treats_like_metacharacters_literally(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, code="MAT101")

    listing = await admin.get(SUBJECTS_URL, params={"q": "MAT%"})

    assert listing.status_code == 200
    assert listing.json()["total"] == 0


async def test_list_pagination_pages_are_disjoint_and_ordered(auth_client):
    admin = await _admin(auth_client)
    for code in ("A101", "B101", "C101"):
        await _create(admin, code=code, name=f"Subject {code}")

    first_page = (await admin.get(SUBJECTS_URL, params={"page": 1, "page_size": 2})).json()
    second_page = (await admin.get(SUBJECTS_URL, params={"page": 2, "page_size": 2})).json()

    assert first_page["total"] == second_page["total"] == 3
    assert first_page["page"] == 1
    assert second_page["page_size"] == 2
    codes = [item["code"] for item in first_page["items"] + second_page["items"]]
    assert codes == ["A101", "B101", "C101"]
    assert len({item["id"] for item in first_page["items"] + second_page["items"]}) == 3


async def test_an_integer_path_past_the_sqlite_range_is_a_422(auth_client):
    admin = await _admin(auth_client)

    response = await admin.get(f"{SUBJECTS_URL}/{2**63}")

    assert response.status_code == 422, response.text
    problem(response)


async def test_non_administrators_can_read_subjects_but_not_write(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    for role in ("registrar", "accounting"):
        client = await auth_client(role)
        listing = await client.get(SUBJECTS_URL)
        detail = await client.get(f"{SUBJECTS_URL}/{created['id']}")
        create = await client.post(SUBJECTS_URL, json=subject_payload(code="NEW101"))
        patch = await client.patch(f"{SUBJECTS_URL}/{created['id']}", json={"name": "Nope"})

        assert listing.status_code == 200, f"{role}: {listing.text}"
        assert detail.status_code == 200, f"{role}: {detail.text}"
        assert create.status_code == 403, f"{role}: {create.text}"
        assert patch.status_code == 403, f"{role}: {patch.text}"
        problem(create)
        problem(patch)


async def test_an_anonymous_read_is_a_401(auth_client, anon_client):
    admin = await _admin(auth_client)
    await _create(admin)

    listing = await anon_client.get(SUBJECTS_URL)
    detail = await anon_client.get(f"{SUBJECTS_URL}/1")

    assert listing.status_code == 401
    assert detail.status_code == 401
    problem(listing)


# ------------------------------------------------------------------- patch ---
async def test_patch_is_audited_and_keeps_the_id(auth_client, audit_rows):
    admin = await _admin(auth_client)
    created = await _create(admin, name="Mathematics")

    response = await admin.patch(f"{SUBJECTS_URL}/{created['id']}", json={"name": "Maths"})

    assert response.status_code == 200, response.text
    assert response.json()["id"] == created["id"]
    assert response.json()["name"] == "Maths"

    updates = [row for row in await audit_rows() if row.action == "subject.updated"]
    assert len(updates) == 1
    assert updates[0].entity_type == "subject"
    assert updates[0].entity_id == created["id"]
    assert "Mathematics" in (updates[0].before_json or "")
    assert "Maths" in (updates[0].after_json or "")


async def test_patch_accepts_the_current_expected_updated_at(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{SUBJECTS_URL}/{created['id']}",
        json={"name": "Renamed", "expected_updated_at": created["updated_at"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Renamed"


async def test_a_stale_expected_updated_at_is_a_409(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)
    first = await admin.patch(
        f"{SUBJECTS_URL}/{created['id']}",
        json={"name": "First", "expected_updated_at": created["updated_at"]},
    )
    assert first.status_code == 200

    stale = await admin.patch(
        f"{SUBJECTS_URL}/{created['id']}",
        json={"name": "Second", "expected_updated_at": created["updated_at"]},
    )

    assert stale.status_code == 409, stale.text
    assert problem(stale)["code"] == "stale_write"


async def test_patch_of_an_unknown_subject_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.patch(f"{SUBJECTS_URL}/99999", json={"name": "Ghost"})

    assert response.status_code == 404
    problem(response)


async def test_patch_into_a_duplicate_code_is_a_409(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, code="MAT101", name="Mathematics")
    other = await _create(admin, code="SCI101", name="Science")

    response = await admin.patch(f"{SUBJECTS_URL}/{other['id']}", json={"code": "mat101"})

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "subject_code_taken"


async def test_patch_to_its_own_code_in_other_case_is_a_200(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, code="MAT101")

    response = await admin.patch(f"{SUBJECTS_URL}/{created['id']}", json={"code": "mat101"})

    assert response.status_code == 200, response.text
    assert response.json()["code"] == "mat101"


async def test_patch_can_deactivate_and_clear_the_description(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, description="Core mathematics")

    response = await admin.patch(
        f"{SUBJECTS_URL}/{created['id']}",
        json={"is_active": False, "description": None},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_active"] is False
    assert body["description"] is None


async def test_include_inactive_toggles_the_result_set(auth_client):
    admin = await _admin(auth_client)
    active = await _create(admin, code="MAT101", name="Mathematics")
    retired = await _create(admin, code="OLD101", name="Retired")

    patch = await admin.patch(f"{SUBJECTS_URL}/{retired['id']}", json={"is_active": False})
    assert patch.status_code == 200
    assert patch.json()["is_active"] is False

    default = (await admin.get(SUBJECTS_URL)).json()
    assert default["total"] == 1
    assert [item["id"] for item in default["items"]] == [active["id"]]

    everything = (await admin.get(SUBJECTS_URL, params={"include_inactive": True})).json()
    assert everything["total"] == 2
    assert {item["id"] for item in everything["items"]} == {active["id"], retired["id"]}


async def test_a_patch_with_a_blank_code_is_a_422(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(f"{SUBJECTS_URL}/{created['id']}", json={"code": "   "})

    assert response.status_code == 422, response.text
    problem(response)


async def test_concurrent_patches_with_one_token_settle_as_update_and_conflict(auth_client):
    admin = await _admin(auth_client)
    first = await auth_client("administrator")
    second = await auth_client("administrator")
    created = await _create(admin)
    token = created["updated_at"]

    responses = await asyncio.gather(
        first.patch(
            f"{SUBJECTS_URL}/{created['id']}",
            json={"name": "First", "expected_updated_at": token},
        ),
        second.patch(
            f"{SUBJECTS_URL}/{created['id']}",
            json={"name": "Second", "expected_updated_at": token},
        ),
    )

    assert sorted(response.status_code for response in responses) == [200, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert problem(loser)["code"] == "stale_write"
