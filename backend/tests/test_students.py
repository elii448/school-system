"""F07 · students — the single record every later feature hangs off.

The first block is deliberately raw: it talks to SQLite directly because the
facts it proves (the ``students`` table shape, ``UNIQUE(student_no)``, the
``CHECK`` on ``sex``, the two search indexes and the ``created_by`` foreign key)
are DDL facts, not application checks. ``Base.metadata.create_all`` in the
``engine`` fixture is what puts them there, so a duplicate insert must raise
``IntegrityError`` from the database itself.

Everything after that drives the public HTTP contract at ``/api/v1/students``:
search, the duplicate warning, generated ``student_no`` and soft delete. The
role rules come from ``app/permissions.py``: registrar holds ``students:write``,
while administrator and accounting hold ``students:read`` only — there is no
student login and nothing here creates a ``users`` row.

Search ordering is ``(last_name, first_name, id)``; the last key is what makes
pages deterministic when a class shares a surname. Case-insensitive matching is
done with ``lower(...)`` in the query rather than ``NOCASE`` collation, which
SQLite only honours for ASCII.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

STUDENTS_URL = "/api/v1/students"

SUMMARY_KEYS = {
    "id",
    "student_no",
    "first_name",
    "middle_name",
    "last_name",
    "suffix",
    "full_name",
    "sex",
    "birth_date",
    "is_active",
    "created_at",
    "updated_at",
}

DETAIL_KEYS = SUMMARY_KEYS | {"address", "guardian_name", "guardian_contact", "created_by"}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}

CONTRACT_COLUMNS = {
    "id",
    "student_no",
    "first_name",
    "middle_name",
    "last_name",
    "suffix",
    "sex",
    "birth_date",
    "address",
    "guardian_name",
    "guardian_contact",
    "is_active",
    "created_by",
    "created_at",
    "updated_at",
}


def student_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "first_name": "Juan",
        "last_name": "Dela Cruz",
        "sex": "male",
        "birth_date": "2015-06-01",
    }
    payload.update(overrides)
    return payload


def problem(response) -> dict:
    """Assert the RFC 7807 content type and return the parsed body."""
    assert response.headers["content-type"].startswith("application/problem+json"), response.text
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], body
    return body


async def _registrar(auth_client):
    return await auth_client("registrar")


async def _create(client, **overrides: object) -> dict:
    response = await client.post(STUDENTS_URL, json=student_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def _raw_insert(session, **values: object):
    """One minimal raw row: only the NOT NULL columns the contract requires."""
    row: dict[str, object] = {
        "student_no": "2026-0001",
        "first_name": "Juan",
        "last_name": "Dela Cruz",
        "sex": "male",
        "birth_date": "2015-06-01",
        "is_active": 1,
    }
    row.update(values)
    columns = ", ".join(row)
    placeholders = ", ".join(f":{key}" for key in row)
    return session.execute(text(f"INSERT INTO students ({columns}) VALUES ({placeholders})"), row)


# ------------------------------------------------------------- DDL proofs ---
async def test_students_table_carries_every_contract_column(session):
    """The table is the contract's, not a convenient subset."""
    rows = (await session.execute(text("PRAGMA table_info(students)"))).all()
    columns = {row[1] for row in rows}

    assert columns >= CONTRACT_COLUMNS, sorted(CONTRACT_COLUMNS - columns)
    by_name = {row[1]: row for row in rows}
    assert by_name["student_no"][3] == 1, "student_no must be NOT NULL"
    assert by_name["first_name"][3] == 1
    assert by_name["last_name"][3] == 1
    assert by_name["sex"][3] == 1
    assert by_name["birth_date"][3] == 1
    assert by_name["is_active"][3] == 1
    assert by_name["middle_name"][3] == 0
    assert by_name["created_by"][3] == 0


async def test_the_two_search_indexes_exist(session):
    """Ordering needs the raw-column index; birth-date lookup needs its own."""
    rows = (
        await session.execute(
            text(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'students'"
            )
        )
    ).all()
    by_name = {row[0]: " ".join((row[1] or "").split()) for row in rows}

    assert "ix_students_last_first" in by_name, by_name
    assert "ix_students_birth" in by_name, by_name
    assert "last_name" in by_name["ix_students_last_first"]
    assert "first_name" in by_name["ix_students_last_first"]
    assert "birth_date" in by_name["ix_students_birth"]


async def test_student_no_is_unique_in_the_database(session):
    """Two raw rows with the same number must not coexist."""
    await _raw_insert(session)
    with pytest.raises(IntegrityError):
        await _raw_insert(session)


async def test_sex_check_constraint_rejects_other_values(session):
    """``sex IN ('male','female')`` is a column constraint, not a schema-only rule."""
    with pytest.raises(IntegrityError):
        await _raw_insert(session, student_no="2026-0002", sex="other")


async def test_created_by_foreign_key_is_enforced(session):
    """A student points at a real staff user or at nobody."""
    with pytest.raises(IntegrityError):
        await _raw_insert(session, student_no="2026-0003", created_by=999_999)


# --------------------------------------------------------------- creation ---
async def test_create_generates_a_year_prefixed_increasing_student_no(auth_client, freeze_time):
    """``YYYY-NNNN``, starting at 0001 in the UTC year of creation."""
    registrar = await _registrar(auth_client)
    with freeze_time("2026-03-01 10:00:00"):
        first = await _create(registrar, first_name="Ana", last_name="Reyes")
        second = await _create(registrar, first_name="Ben", last_name="Reyes")

    assert re.fullmatch(r"[0-9]{4}-[0-9]{4}", first["student_no"]), first["student_no"]
    assert first["student_no"] == "2026-0001"
    assert second["student_no"] == "2026-0002"


async def test_create_accepts_an_explicit_student_no(auth_client):
    """The registrar may supply a number from the legacy system."""
    registrar = await _registrar(auth_client)

    created = await _create(registrar, student_no="2026-9012")

    assert created["student_no"] == "2026-9012"


async def test_duplicate_student_no_is_a_409_even_with_allow_duplicate(auth_client):
    """A taken number is a conflict regardless of the duplicate-person flag."""
    registrar = await _registrar(auth_client)
    await _create(registrar, student_no="2026-0042", first_name="Ana", last_name="Reyes")

    for allow in (False, True):
        response = await registrar.post(
            STUDENTS_URL,
            json=student_payload(
                student_no="2026-0042",
                first_name="Ben",
                last_name="Santos",
                allow_duplicate=allow,
            ),
        )
        assert response.status_code == 409, response.text
        assert problem(response)["code"] == "student_no_taken"


async def test_create_returns_the_detail_contract(auth_client):
    """No field appears that the contract does not list."""
    registrar = await _registrar(auth_client)

    created = await _create(
        registrar,
        middle_name="Santos",
        suffix="Jr.",
        address="12 Mabini St",
        guardian_name="Maria Dela Cruz",
        guardian_contact="0917 000 0000",
    )

    assert set(created) == DETAIL_KEYS
    assert created["full_name"] == "Juan Santos Dela Cruz Jr."
    assert created["is_active"] is True
    assert created["created_by"] is not None


async def test_create_trims_names_and_clears_blank_optionals(auth_client):
    """Stored names are trimmed; an empty optional name is ``null``, not ``""``."""
    registrar = await _registrar(auth_client)

    created = await _create(
        registrar,
        first_name="  Juan  ",
        last_name=" Dela Cruz ",
        middle_name="   ",
        suffix="",
    )

    assert created["first_name"] == "Juan"
    assert created["last_name"] == "Dela Cruz"
    assert created["middle_name"] is None
    assert created["suffix"] is None
    assert created["full_name"] == "Juan Dela Cruz"


async def test_a_blank_required_name_is_422(auth_client):
    registrar = await _registrar(auth_client)

    response = await registrar.post(STUDENTS_URL, json=student_payload(first_name="   "))

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "validation_failed"


# ------------------------------------------------------ duplicate warning ---
async def test_duplicate_name_and_birth_date_is_a_409_naming_the_candidate(auth_client):
    """Case-insensitive name + same birth date, with the candidate in ``errors``."""
    registrar = await _registrar(auth_client)
    first = await _create(registrar, middle_name="Santos")

    response = await registrar.post(
        STUDENTS_URL,
        json=student_payload(first_name="JUAN", last_name="dela cruz"),
    )

    assert response.status_code == 409, response.text
    body = problem(response)
    assert body["code"] == "possible_duplicate"
    assert body["errors"] == [
        {
            "student_no": first["student_no"],
            "full_name": "Juan Santos Dela Cruz",
            "id": first["id"],
        }
    ]


async def test_allow_duplicate_creates_the_twin_and_audits_it(auth_client, audit_rows):
    """Twins exist; the warning is advisory, not a block."""
    registrar = await _registrar(auth_client)
    first = await _create(registrar)
    twin = await _create(registrar, allow_duplicate=True)

    assert twin["id"] != first["id"]
    listing = await registrar.get(STUDENTS_URL)
    assert listing.json()["total"] == 2

    actions = [row.action for row in await audit_rows()]
    assert "student.created_duplicate" in actions
    assert actions.count("student.created") == 1


async def test_the_duplicate_sequence_only_allows_the_flagged_request(auth_client):
    """Without the flag it is a 409; with it, both records exist."""
    registrar = await _registrar(auth_client)
    await _create(registrar)
    blocked = await registrar.post(STUDENTS_URL, json=student_payload())
    assert blocked.status_code == 409
    await _create(registrar, allow_duplicate=True)

    listing = await registrar.get(STUDENTS_URL, params={"page_size": 100})
    assert listing.json()["total"] == 2


async def test_a_different_birth_date_is_not_a_duplicate(auth_client):
    """Name alone is not enough: the triple is (last, first, birth_date)."""
    registrar = await _registrar(auth_client)
    await _create(registrar, birth_date="2015-06-01")

    created = await _create(registrar, birth_date="2015-06-02")

    assert created["student_no"]


# ------------------------------------------------------- search & paging ---
async def test_search_matches_student_no_prefix_and_a_name_substring(auth_client):
    """A number prefix, a first-name substring and a middle-name substring."""
    registrar = await _registrar(auth_client)
    ana = await _create(
        registrar,
        student_no="2026-0101",
        first_name="Ana",
        last_name="Reyes",
        middle_name="Clarita",
    )
    await _create(registrar, student_no="2026-0199", first_name="Ben", last_name="Santos")

    by_number = await registrar.get(STUDENTS_URL, params={"q": "2026-0101"})
    by_first = await registrar.get(STUDENTS_URL, params={"q": "ANA"})
    by_middle = await registrar.get(STUDENTS_URL, params={"q": "clarita"})

    assert [item["id"] for item in by_number.json()["items"]] == [ana["id"]]
    assert [item["id"] for item in by_first.json()["items"]] == [ana["id"]]
    assert [item["id"] for item in by_middle.json()["items"]] == [ana["id"]]


async def test_search_orders_by_last_name_then_first_name(auth_client):
    """Contract order, not insertion order."""
    registrar = await _registrar(auth_client)
    await _create(registrar, student_no="2026-3003", first_name="Zoe", last_name="Abad")
    await _create(registrar, student_no="2026-3001", first_name="Adam", last_name="Abad")
    await _create(registrar, student_no="2026-3002", first_name="Amy", last_name="Abad")

    listing = await registrar.get(STUDENTS_URL, params={"q": "abad"})

    assert [item["first_name"] for item in listing.json()["items"]] == ["Adam", "Amy", "Zoe"]


async def test_search_treats_like_wildcards_literally(auth_client):
    """``%`` and ``_`` are characters, not patterns — otherwise ``%`` lists everybody."""
    registrar = await _registrar(auth_client)
    await _create(registrar, student_no="2026-4001", first_name="Ana", last_name="Reyes")

    for term in ("%", "_", "%%"):
        listing = await registrar.get(STUDENTS_URL, params={"q": term})
        assert listing.status_code == 200, listing.text
        assert listing.json()["total"] == 0, (term, listing.json())


async def test_pagination_is_deterministic_with_many_identical_last_names(auth_client):
    """Pages partition the result set once; identical names fall back to ``id``."""
    registrar = await _registrar(auth_client)
    for index in range(22):
        await _create(
            registrar,
            student_no=f"2026-{5000 + index:04d}",
            first_name=f"Student{index:02d}",
            last_name="Dela Cruz",
        )
    # Three rows share last *and* first name, so only the id tiebreak orders them.
    twins = [
        await _create(
            registrar,
            student_no=f"2026-{6000 + index:04d}",
            first_name="Twin",
            last_name="Dela Cruz",
            birth_date=f"2015-06-0{index + 1}",
        )
        for index in range(3)
    ]

    first = await registrar.get(STUDENTS_URL, params={"page": 1, "page_size": 10})
    again = await registrar.get(STUDENTS_URL, params={"page": 1, "page_size": 10})
    second = await registrar.get(STUDENTS_URL, params={"page": 2, "page_size": 10})
    third = await registrar.get(STUDENTS_URL, params={"page": 3, "page_size": 10})

    pages = [first.json(), second.json(), third.json()]
    assert [page["total"] for page in pages] == [25, 25, 25]
    assert first.json()["items"] == again.json()["items"]
    ids = [item["id"] for page in pages for item in page["items"]]
    assert len(ids) == len(set(ids)) == 25
    twin_order = [
        item["id"] for page in pages for item in page["items"] if item["first_name"] == "Twin"
    ]
    assert twin_order == [student["id"] for student in twins]


async def test_list_returns_the_summary_contract_without_guardian_contact(auth_client):
    """The list must not leak the detail-only fields."""
    registrar = await _registrar(auth_client)
    await _create(
        registrar,
        address="12 Mabini St",
        guardian_name="Maria Dela Cruz",
        guardian_contact="0917 000 0000",
    )

    listing = await registrar.get(STUDENTS_URL)
    item = listing.json()["items"][0]

    assert set(listing.json()) == ENVELOPE_KEYS
    assert set(item) == SUMMARY_KEYS
    assert "guardian_contact" not in listing.text


# ------------------------------------------------------------ validation ---
async def test_future_birth_date_is_rejected_on_create_and_patch(auth_client):
    """A birth date cannot be in the future, whether posted or patched."""
    registrar = await _registrar(auth_client)
    future = "2999-01-01"

    created = await registrar.post(STUDENTS_URL, json=student_payload(birth_date=future))
    assert created.status_code == 422, created.text
    assert problem(created)["code"] == "validation_failed"

    existing = await _create(registrar)
    patched = await registrar.patch(f"{STUDENTS_URL}/{existing['id']}", json={"birth_date": future})
    assert patched.status_code == 422, patched.text


async def test_birth_date_before_1900_is_rejected(auth_client):
    registrar = await _registrar(auth_client)

    response = await registrar.post(STUDENTS_URL, json=student_payload(birth_date="1899-12-31"))

    assert response.status_code == 422, response.text


async def test_patch_normalises_blank_middle_name_and_bounds_address(auth_client):
    """``""`` clears an optional name; the address caps at 300 characters."""
    registrar = await _registrar(auth_client)
    created = await _create(registrar, middle_name="Santos")
    url = f"{STUDENTS_URL}/{created['id']}"

    cleared = await registrar.patch(url, json={"middle_name": "   "})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["middle_name"] is None
    assert cleared.json()["full_name"] == "Juan Dela Cruz"

    too_long = await registrar.patch(url, json={"address": "x" * 400})
    assert too_long.status_code == 422, too_long.text

    longest = await registrar.patch(url, json={"address": "y" * 300})
    assert longest.status_code == 200, longest.text
    assert len(longest.json()["address"]) == 300


async def test_unknown_student_is_404_on_read_and_patch(auth_client):
    registrar = await _registrar(auth_client)

    read = await registrar.get(f"{STUDENTS_URL}/999999")
    patched = await registrar.patch(f"{STUDENTS_URL}/999999", json={"first_name": "Nobody"})

    assert read.status_code == 404 and problem(read)["code"] == "student_not_found"
    assert patched.status_code == 404 and problem(patched)["code"] == "student_not_found"


async def test_patch_rejects_a_stale_expected_updated_at(auth_client):
    """PROTOCOL's optimistic-concurrency token, compared against the stored row."""
    registrar = await _registrar(auth_client)
    created = await _create(registrar)
    url = f"{STUDENTS_URL}/{created['id']}"

    stale = await registrar.patch(
        url,
        json={"first_name": "Changed", "expected_updated_at": "2000-01-01T00:00:00Z"},
    )
    assert stale.status_code == 409, stale.text
    assert problem(stale)["code"] == "stale_write"

    fresh = await registrar.patch(
        url,
        json={"first_name": "Changed", "expected_updated_at": created["updated_at"]},
    )
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["first_name"] == "Changed"

    # The successful write must have moved ``updated_at``: the old token is now
    # stale, which is what proves ``onupdate`` is firing rather than a no-op.
    repeat = await registrar.patch(
        url,
        json={"first_name": "Again", "expected_updated_at": created["updated_at"]},
    )
    assert repeat.status_code == 409, repeat.text
    assert problem(repeat)["code"] == "stale_write"


async def test_patch_cannot_change_the_identifier(auth_client):
    """``student_no`` and ``created_by`` are minted once and stay put."""
    registrar = await _registrar(auth_client)
    created = await _create(registrar, student_no="2026-7001")

    patched = await registrar.patch(
        f"{STUDENTS_URL}/{created['id']}",
        json={"student_no": "HACKED-1", "created_by": 999_999},
    )

    assert patched.status_code == 200, patched.text
    assert patched.json()["student_no"] == "2026-7001"
    assert patched.json()["created_by"] == created["created_by"]


# ------------------------------------------------------------ soft delete ---
async def test_deactivate_hides_from_the_default_list_but_keeps_the_record(auth_client):
    """Soft delete: no DELETE route, the row and its history survive."""
    registrar = await _registrar(auth_client)
    created = await _create(registrar)
    url = f"{STUDENTS_URL}/{created['id']}"

    deactivated = await registrar.patch(url, json={"is_active": False})
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["is_active"] is False

    default = await registrar.get(STUDENTS_URL)
    inactive = await registrar.get(STUDENTS_URL, params={"is_active": "false"})
    detail = await registrar.get(url)

    assert default.json()["total"] == 0
    assert [item["id"] for item in inactive.json()["items"]] == [created["id"]]
    assert detail.status_code == 200 and detail.json()["is_active"] is False
    assert (await registrar.delete(url)).status_code == 405


async def test_a_deactivated_students_number_is_never_reused(auth_client, freeze_time):
    """Deactivation does not free the number: the third create must be ``0003``."""
    registrar = await _registrar(auth_client)
    with freeze_time("2026-05-01 09:00:00"):
        first = await _create(registrar, first_name="Ana", last_name="Reyes")
        second = await _create(registrar, first_name="Ben", last_name="Reyes")
        await registrar.patch(f"{STUDENTS_URL}/{first['id']}", json={"is_active": False})
        third = await _create(registrar, first_name="Cara", last_name="Reyes")
        active = await registrar.get(STUDENTS_URL)

    assert [first["student_no"], second["student_no"], third["student_no"]] == [
        "2026-0001",
        "2026-0002",
        "2026-0003",
    ]
    assert active.json()["total"] == 2


# ------------------------------------------------------------------ audit ---
async def test_create_update_and_deactivate_all_write_audit_rows(auth_client, audit_rows):
    """Every mutation is audited in the same transaction, with before/after."""
    registrar = await _registrar(auth_client)
    created = await _create(registrar)
    url = f"{STUDENTS_URL}/{created['id']}"
    await registrar.patch(url, json={"first_name": "Juana"})
    await registrar.patch(url, json={"is_active": False})

    rows = await audit_rows()

    assert [row.action for row in rows] == [
        "student.created",
        "student.updated",
        "student.deactivated",
    ]
    assert {row.entity_type for row in rows} == {"student"}
    assert {row.entity_id for row in rows} == {created["id"]}
    assert rows[1].before_json is not None and rows[1].after_json is not None
    assert '"is_active": false' in rows[2].after_json or '"is_active": 0' in rows[2].after_json


# ------------------------------------------------------------------- RBAC ---
async def test_accounting_cannot_create_but_reads(auth_client):
    """``students:write`` is registrar-only; accounting holds read."""
    registrar = await _registrar(auth_client)
    created = await _create(registrar)
    accounting = await auth_client("accounting")

    denied = await accounting.post(STUDENTS_URL, json=student_payload())
    listing = await accounting.get(STUDENTS_URL)
    detail = await accounting.get(f"{STUDENTS_URL}/{created['id']}")

    assert denied.status_code == 403, denied.text
    assert problem(denied)["code"] == "capability_not_allowed"
    assert listing.status_code == 200 and listing.json()["total"] == 1
    assert detail.status_code == 200


async def test_administrator_is_read_only_for_students(auth_client):
    """The MVP gives administrator reads only — writes stay with the registrar."""
    registrar = await _registrar(auth_client)
    await _create(registrar)
    admin = await auth_client("administrator")

    denied = await admin.post(STUDENTS_URL, json=student_payload())
    listing = await admin.get(STUDENTS_URL)

    assert denied.status_code == 403, denied.text
    assert listing.status_code == 200 and listing.json()["total"] == 1


async def test_anonymous_is_401(auth_client, anon_client):
    registrar = await _registrar(auth_client)
    created = await _create(registrar)

    listing = await anon_client.get(STUDENTS_URL)
    detail = await anon_client.get(f"{STUDENTS_URL}/{created['id']}")

    assert listing.status_code == 401 and problem(listing)["code"]
    assert detail.status_code == 401


async def test_unicode_names_still_warn_about_duplicates(auth_client):
    """SQLite's ``lower`` folds ASCII only; the comparison must fold in Python.

    ``"JOSÉ"``/``"José"`` and ``"MUÑOZ"``/``"Muñoz"`` differ only in case, so a
    ``func.lower`` comparison would silently create the duplicate.
    """
    registrar = await _registrar(auth_client)
    first = await _create(registrar, first_name="José", middle_name="Peña", last_name="Muñoz")

    duplicate = await registrar.post(
        STUDENTS_URL,
        json=student_payload(first_name="JOSÉ", last_name="MUÑOZ"),
    )

    assert duplicate.status_code == 409, duplicate.text
    body = problem(duplicate)
    assert body["code"] == "possible_duplicate"
    assert body["errors"][0]["id"] == first["id"]


async def test_creating_a_student_never_creates_a_login(auth_client, session):
    """A student is a record, not a user: the ``users`` table does not grow."""
    registrar = await _registrar(auth_client)
    before = (await session.execute(text("SELECT COUNT(*) FROM users"))).scalar_one()

    await _create(registrar)

    after = (await session.execute(text("SELECT COUNT(*) FROM users"))).scalar_one()
    assert after == before


async def test_accounting_cannot_patch_either(auth_client):
    """Both writes share the ``students:write`` capability gate."""
    registrar = await _registrar(auth_client)
    created = await _create(registrar)
    accounting = await auth_client("accounting")

    denied = await accounting.patch(f"{STUDENTS_URL}/{created['id']}", json={"first_name": "Nope"})

    assert denied.status_code == 403, denied.text
    assert problem(denied)["code"] == "capability_not_allowed"
