"""F05 · teachers — records only, never logins.

Every test drives the public HTTP contract at ``/api/v1/teachers``. The one
deliberate exception is the final test, which inspects ``Teacher.__table__``:
the contract asks for proof that a teacher row has no credential or role column,
and that proof has to look at the model. A stub that has no model at all cannot
make that test red, so it is written after the model exists and acts as a guard
against a later "convenience" ``user_id``.

Teachers are master data the administrator owns and all three roles read. The
ordering trap is real: ``last_name`` alone is not a total order, so the fourth
test creates two teachers with identical names and paginates one row at a time.
"""

from __future__ import annotations

import asyncio

import pytest

TEACHERS_URL = "/api/v1/teachers"
LOGIN_URL = "/api/v1/auth/login"
USERS_URL = "/api/v1/users"

TEACHER_KEYS = {
    "id",
    "employee_no",
    "first_name",
    "last_name",
    "middle_name",
    "is_active",
    "created_at",
    "updated_at",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}


def teacher_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "employee_no": "T-001",
        "first_name": "Maria",
        "last_name": "Santos",
        "middle_name": "Cruz",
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
    response = await admin.post(TEACHERS_URL, json=teacher_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ create ---
async def test_create_returns_201_and_the_teacher_summary(auth_client, audit_rows):
    admin = await _admin(auth_client)

    response = await admin.post(
        TEACHERS_URL,
        json={
            "employee_no": "  T-001  ",
            "first_name": " Maria ",
            "last_name": " Santos ",
            "middle_name": " Cruz ",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == TEACHER_KEYS
    assert body["employee_no"] == "T-001"
    assert body["first_name"] == "Maria"
    assert body["last_name"] == "Santos"
    assert body["middle_name"] == "Cruz"
    assert body["is_active"] is True
    assert body["created_at"].endswith(("Z", "+00:00"))
    assert body["updated_at"].endswith(("Z", "+00:00"))

    created = [row for row in await audit_rows() if row.action == "teacher.created"]
    assert len(created) == 1
    assert created[0].entity_type == "teacher"
    assert created[0].entity_id == body["id"]


async def test_a_missing_middle_name_is_null(auth_client):
    admin = await _admin(auth_client)

    response = await admin.post(
        TEACHERS_URL,
        json={"employee_no": "T-001", "first_name": "Maria", "last_name": "Santos"},
    )

    assert response.status_code == 201, response.text
    assert response.json()["middle_name"] is None


@pytest.mark.parametrize("middle_name", ["", "   "], ids=["empty", "whitespace"])
async def test_create_normalises_a_blank_middle_name_to_null(auth_client, middle_name):
    admin = await _admin(auth_client)

    created = await _create(admin, middle_name=middle_name)

    assert created["middle_name"] is None


async def test_create_trims_whitespace_but_preserves_case(auth_client):
    admin = await _admin(auth_client)

    created = await _create(
        admin, employee_no="  t-001 ", first_name="  maria ", last_name=" SANtos "
    )

    assert created["employee_no"] == "t-001"
    assert created["first_name"] == "maria"
    assert created["last_name"] == "SANtos"


async def test_a_duplicate_employee_no_is_a_409_case_insensitively_after_trim(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, employee_no="T-001")

    duplicate = await admin.post(TEACHERS_URL, json=teacher_payload(employee_no="  t-001  "))

    assert duplicate.status_code == 409, duplicate.text
    assert problem(duplicate)["code"] == "teacher_employee_no_taken"


async def test_concurrent_duplicate_create_is_a_conflict_not_a_500(auth_client):
    first = await auth_client("administrator")
    second = await auth_client("administrator")
    payload = teacher_payload(employee_no="T-001")

    responses = await asyncio.gather(
        first.post(TEACHERS_URL, json=payload),
        second.post(TEACHERS_URL, json=payload),
    )

    assert sorted(response.status_code for response in responses) == [201, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert problem(loser)["code"] in {"teacher_employee_no_taken", "teacher_conflict"}


@pytest.mark.parametrize(
    "payload",
    [
        {"employee_no": "   ", "first_name": "Maria", "last_name": "Santos"},
        {"employee_no": "T-001", "first_name": "   ", "last_name": "Santos"},
        {"employee_no": "T-001", "first_name": "Maria", "last_name": "   "},
        {"employee_no": "T" * 33, "first_name": "Maria", "last_name": "Santos"},
        {"employee_no": "T-001", "first_name": "M" * 121, "last_name": "Santos"},
        {"employee_no": "T-001", "first_name": "Maria", "last_name": "S" * 121},
        {"employee_no": "T-001", "last_name": "Santos"},
        {"first_name": "Maria", "last_name": "Santos"},
    ],
    ids=[
        "blank-employee-no",
        "blank-first-name",
        "blank-last-name",
        "employee-no-too-long",
        "first-name-too-long",
        "last-name-too-long",
        "missing-first-name",
        "missing-employee-no",
    ],
)
async def test_empty_name_is_a_422(auth_client, payload):
    admin = await _admin(auth_client)

    response = await admin.post(TEACHERS_URL, json=payload)

    assert response.status_code == 422, response.text
    problem(response)


async def test_only_an_administrator_can_create_a_teacher(auth_client):
    for role in ("registrar", "accounting"):
        client = await auth_client(role)
        response = await client.post(TEACHERS_URL, json=teacher_payload())
        assert response.status_code == 403, f"{role}: {response.text}"
        problem(response)


# -------------------------------------------------------------------- read ---
async def test_get_by_id_and_an_unknown_id_is_a_404(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    detail = await admin.get(f"{TEACHERS_URL}/{created['id']}")
    assert detail.status_code == 200
    assert detail.json() == created

    missing = await admin.get(f"{TEACHERS_URL}/99999")
    assert missing.status_code == 404
    problem(missing)


async def test_list_is_ordered_by_last_name_then_first_name_then_id(auth_client):
    admin = await _admin(auth_client)
    first_maria = await _create(admin, employee_no="T-001", first_name="Maria", last_name="Santos")
    juan = await _create(admin, employee_no="T-002", first_name="Juan", last_name="Santos")
    ana = await _create(admin, employee_no="T-003", first_name="Ana", last_name="Reyes")
    second_maria = await _create(admin, employee_no="T-004", first_name="Maria", last_name="Santos")

    listing = await admin.get(TEACHERS_URL)

    assert listing.status_code == 200
    body = listing.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 4
    assert [item["id"] for item in body["items"]] == [
        ana["id"],
        juan["id"],
        first_maria["id"],
        second_maria["id"],
    ]


async def test_pagination_does_not_skip_rows_with_equal_names(auth_client):
    admin = await _admin(auth_client)
    created = []
    for employee_no in ("T-001", "T-002", "T-003"):
        created.append(
            await _create(admin, employee_no=employee_no, first_name="Ana", last_name="Dela Cruz")
        )

    seen: list[int] = []
    for page in (1, 2, 3):
        body = (await admin.get(TEACHERS_URL, params={"page": page, "page_size": 1})).json()
        assert body["total"] == 3
        seen.extend(item["id"] for item in body["items"])

    assert sorted(seen) == sorted(item["id"] for item in created)
    assert len(seen) == len(set(seen)) == 3


@pytest.mark.parametrize(
    ("q", "expected_numbers"),
    [
        # Ordered by (last_name, first_name, id): Juan sorts before Maria, so the
        # contract's order puts T-002 first even though T-001 was created first.
        ("santos", ["T-002", "T-001"]),
        ("mar", ["T-001"]),
        ("juan", ["T-002"]),
        ("t-00", ["T-002", "T-001"]),
        ("nothing-matches", []),
    ],
)
async def test_search_matches_name_and_employee_no(auth_client, q, expected_numbers):
    admin = await _admin(auth_client)
    await _create(admin, employee_no="T-001", first_name="Maria", last_name="Santos")
    await _create(admin, employee_no="T-002", first_name="Juan", last_name="Santos")

    listing = await admin.get(TEACHERS_URL, params={"q": q})

    assert listing.status_code == 200
    assert [item["employee_no"] for item in listing.json()["items"]] == expected_numbers


async def test_an_integer_path_past_the_sqlite_range_is_a_422(auth_client):
    admin = await _admin(auth_client)

    response = await admin.get(f"{TEACHERS_URL}/{2**63}")

    assert response.status_code == 422, response.text
    problem(response)


async def test_non_administrators_can_read_teachers_but_not_write(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    for role in ("registrar", "accounting"):
        client = await auth_client(role)
        listing = await client.get(TEACHERS_URL)
        detail = await client.get(f"{TEACHERS_URL}/{created['id']}")
        create = await client.post(TEACHERS_URL, json=teacher_payload(employee_no="T-999"))
        patch = await client.patch(f"{TEACHERS_URL}/{created['id']}", json={"first_name": "Nope"})

        assert listing.status_code == 200, f"{role}: {listing.text}"
        assert detail.status_code == 200, f"{role}: {detail.text}"
        assert create.status_code == 403, f"{role}: {create.text}"
        assert patch.status_code == 403, f"{role}: {patch.text}"
        problem(create)
        problem(patch)


async def test_an_anonymous_read_is_a_401(auth_client, anon_client):
    admin = await _admin(auth_client)
    await _create(admin)

    listing = await anon_client.get(TEACHERS_URL)
    detail = await anon_client.get(f"{TEACHERS_URL}/1")

    assert listing.status_code == 401
    assert detail.status_code == 401
    problem(listing)


# ------------------------------------------------------------------- patch ---
async def test_patch_is_audited_and_keeps_the_id(auth_client, audit_rows):
    admin = await _admin(auth_client)
    created = await _create(admin, first_name="Maria")

    response = await admin.patch(f"{TEACHERS_URL}/{created['id']}", json={"first_name": "Marisol"})

    assert response.status_code == 200, response.text
    assert response.json()["id"] == created["id"]
    assert response.json()["first_name"] == "Marisol"

    updates = [row for row in await audit_rows() if row.action == "teacher.updated"]
    assert len(updates) == 1
    assert updates[0].entity_type == "teacher"
    assert updates[0].entity_id == created["id"]
    assert "Maria" in (updates[0].before_json or "")
    assert "Marisol" in (updates[0].after_json or "")


async def test_patch_accepts_the_current_expected_updated_at(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(
        f"{TEACHERS_URL}/{created['id']}",
        json={"last_name": "Reyes", "expected_updated_at": created["updated_at"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["last_name"] == "Reyes"


async def test_a_stale_expected_updated_at_is_a_409(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)
    first = await admin.patch(
        f"{TEACHERS_URL}/{created['id']}",
        json={"last_name": "First", "expected_updated_at": created["updated_at"]},
    )
    assert first.status_code == 200

    stale = await admin.patch(
        f"{TEACHERS_URL}/{created['id']}",
        json={"last_name": "Second", "expected_updated_at": created["updated_at"]},
    )

    assert stale.status_code == 409, stale.text
    assert problem(stale)["code"] == "stale_write"


async def test_patch_of_an_unknown_teacher_is_a_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.patch(f"{TEACHERS_URL}/99999", json={"last_name": "Ghost"})

    assert response.status_code == 404
    problem(response)


async def test_patch_into_a_duplicate_employee_no_is_a_409(auth_client):
    admin = await _admin(auth_client)
    await _create(admin, employee_no="T-001")
    other = await _create(admin, employee_no="T-002")

    response = await admin.patch(f"{TEACHERS_URL}/{other['id']}", json={"employee_no": "t-001"})

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "teacher_employee_no_taken"


async def test_patch_can_deactivate_and_clear_the_middle_name(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin, middle_name="Cruz")

    response = await admin.patch(
        f"{TEACHERS_URL}/{created['id']}",
        json={"is_active": False, "middle_name": ""},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_active"] is False
    assert body["middle_name"] is None


async def test_include_inactive_toggles_the_result_set(auth_client):
    admin = await _admin(auth_client)
    active = await _create(admin, employee_no="T-001", last_name="Active")
    retired = await _create(admin, employee_no="T-002", last_name="Retired")

    patch = await admin.patch(f"{TEACHERS_URL}/{retired['id']}", json={"is_active": False})
    assert patch.status_code == 200
    assert patch.json()["is_active"] is False

    default = (await admin.get(TEACHERS_URL)).json()
    assert default["total"] == 1
    assert [item["id"] for item in default["items"]] == [active["id"]]

    everything = (await admin.get(TEACHERS_URL, params={"include_inactive": True})).json()
    assert everything["total"] == 2
    assert {item["id"] for item in everything["items"]} == {active["id"], retired["id"]}


async def test_a_patch_with_a_blank_first_name_is_a_422(auth_client):
    admin = await _admin(auth_client)
    created = await _create(admin)

    response = await admin.patch(f"{TEACHERS_URL}/{created['id']}", json={"first_name": "   "})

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
            f"{TEACHERS_URL}/{created['id']}",
            json={"last_name": "First", "expected_updated_at": token},
        ),
        second.patch(
            f"{TEACHERS_URL}/{created['id']}",
            json={"last_name": "Second", "expected_updated_at": token},
        ),
    )

    assert sorted(response.status_code for response in responses) == [200, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert problem(loser)["code"] == "stale_write"


# --------------------------------------------------- the credentials proof ---
async def test_a_teacher_row_has_no_credentials_and_cannot_authenticate(auth_client):
    """The contract's hardest rule: a teacher row can never authenticate.

    The exact column set is the strongest available proof — a later
    "convenience" ``user_id`` or ``password_hash`` would fail it — and the
    login attempt proves there is no code path that turns a teacher into an
    account. ``GET /users?q=`` is the contract's "no matching row" check without
    importing the user model.
    """
    # The contract asks for proof that the model has no credential or role
    # column; that is the single F05 import this suite is allowed.
    from app.models.teacher import Teacher

    assert set(Teacher.__table__.columns.keys()) == TEACHER_KEYS
    for forbidden in ("password", "password_hash", "role", "email", "user_id"):
        assert forbidden not in Teacher.__table__.columns, forbidden

    admin = await _admin(auth_client)
    created = await _create(admin, employee_no="T-001")

    # The record itself is readable master data...
    listing = await admin.get(TEACHERS_URL)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    # ...but it is not an account: no user row carries its employee number, and
    # a teacher-shaped login is a 401. Authentication resolves through `users`
    # only, so there is no path from this row to a session.
    users = await admin.get(USERS_URL, params={"q": created["employee_no"]})
    assert users.status_code == 200
    assert users.json()["total"] == 0

    login = await admin.post(
        LOGIN_URL,
        json={"email": f"{created['employee_no']}@example.com", "password": "irrelevant123"},
    )
    assert login.status_code == 401, login.text
    problem(login)
