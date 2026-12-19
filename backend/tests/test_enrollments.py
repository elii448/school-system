"""F10 · enrollment core — the one row every later accounting feature hangs off.

The registrar places a student into a level and section for one year, exactly
once. Duplicate placement is the failure mode that creates two balances, so the
invariant is proved at the *database* level here, not just over HTTP: two tests
talk to SQLite through the raw ``session`` fixture and expect ``IntegrityError``
from the partial index ``ux_enrollments_active``.

Nothing in this module imports an F10 model, schema, service or router. Every
behavioural test drives ``/api/v1/enrollments`` over HTTP, so the RED step fails
*behaviourally* against the F01 stub router (404s and a missing table) instead of
failing at collection with ``ImportError``.

School-year windows are derived from ``settings.today()`` rather than hardcoded:
"outside the year" has to stay outside after a real calendar year rolls over, and
``school_years.name`` is constrained to ``YYYY-YYYY`` and unique per database.
The two windows are non-overlapping by construction (previous ends one day
before current starts), which is what makes "an earlier year" unambiguous.
"""

from __future__ import annotations

import datetime as dt
import itertools

import pytest
from app.config import settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

ENROLLMENTS_URL = "/api/v1/enrollments"
STUDENTS_URL = "/api/v1/students"
SCHOOL_YEARS_URL = "/api/v1/school-years"
LEVELS_URL = "/api/v1/levels"
SECTIONS_URL = "/api/v1/sections"

TODAY = settings.today()
# A year that is running right now, and a finished one ~14 months earlier.
CURRENT_WINDOW = (TODAY - dt.timedelta(days=60), TODAY + dt.timedelta(days=300))
PREVIOUS_WINDOW = (TODAY - dt.timedelta(days=500), TODAY - dt.timedelta(days=61))

SUMMARY_KEYS = {
    "id",
    "student_id",
    "student_no",
    "student_name",
    "school_year_id",
    "school_year_name",
    "level_id",
    "level_name",
    "section_id",
    "section_name",
    "status",
    "enrollment_date",
    "created_at",
    "updated_at",
    # F12: the charge state travels with every enrollment read.
    "unbilled",
    "balance_minor",
}

DETAIL_KEYS = SUMMARY_KEYS | {
    "notes",
    "enrolled_by",
    "enrolled_by_name",
    "charges_posted",  # F12: rows created by this request
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}

_counter = itertools.count(1)


def _suffix() -> str:
    return str(next(_counter))


def _year_name(window: tuple[dt.date, dt.date]) -> str:
    start = window[0]
    return f"{start.year}-{start.year + 1}"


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


async def _year(admin, window: tuple[dt.date, dt.date]) -> dict:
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


async def _section(admin, year_id: int, level_id: int, *, name: str | None = None) -> dict:
    response = await admin.post(
        SECTIONS_URL,
        json={
            "school_year_id": year_id,
            "level_id": level_id,
            "name": name or f"Section {_suffix()}",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _student(registrar, **overrides: object) -> dict:
    payload: dict[str, object] = {
        "first_name": "Juan",
        "last_name": f"Dela Cruz {_suffix()}",
        "sex": "male",
        "birth_date": "2015-06-01",
    }
    payload.update(overrides)
    response = await registrar.post(STUDENTS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _enrollment(registrar, **overrides: object) -> dict:
    payload = dict(overrides)
    response = await registrar.post(ENROLLMENTS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _place(admin, registrar, *, window=CURRENT_WINDOW, with_section: bool = True):
    """A year + a level (+ a section) + a student, all real rows."""
    year = await _year(admin, window)
    level = await _level(admin)
    section = await _section(admin, year["id"], level["id"]) if with_section else None
    student = await _student(registrar)
    return year, level, section, student


# ------------------------------------------------------------------ create ---
async def test_create_with_a_section_returns_the_detail_with_names(auth_client):
    admin = await _admin(auth_client)
    registrar, actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "level_id": level["id"],
            "section_id": section["id"],
            "notes": "walk-in",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert body["student_id"] == student["id"]
    assert body["student_no"] == student["student_no"]
    assert body["student_name"] == student["full_name"]
    assert body["school_year_id"] == year["id"]
    assert body["school_year_name"] == year["name"]
    assert body["level_id"] == level["id"]
    assert body["level_name"] == level["name"]
    assert body["section_id"] == section["id"]
    assert body["section_name"] == section["name"]
    assert body["status"] == "enrolled"
    assert body["enrollment_date"] == TODAY.isoformat()
    assert body["notes"] == "walk-in"
    assert body["enrolled_by"] == actor.id
    assert body["enrolled_by_name"] == actor.full_name
    assert body["created_at"].endswith(("Z", "+00:00"))
    assert body["updated_at"].endswith(("Z", "+00:00"))

    detail = await registrar.get(f"{ENROLLMENTS_URL}/{body['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json() == body


async def test_create_without_a_section_is_allowed(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)

    body = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    assert body["status"] == "enrolled"
    assert body["section_id"] is None
    assert body["section_name"] is None


async def test_the_enrollment_date_defaults_to_today_in_asia_manila(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)

    body = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    assert body["enrollment_date"] == settings.today().isoformat()


async def test_a_section_from_another_year_is_a_422_section_mismatch(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)
    other_year = await _year(admin, PREVIOUS_WINDOW)
    other_section = await _section(admin, other_year["id"], level["id"])

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "level_id": level["id"],
            "section_id": other_section["id"],
        },
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "section_mismatch"


async def test_a_section_whose_level_differs_is_a_422_section_mismatch(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin, CURRENT_WINDOW)
    level = await _level(admin)
    other_level = await _level(admin)
    section = await _section(admin, year["id"], other_level["id"])
    student = await _student(registrar)

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "level_id": level["id"],
            "section_id": section["id"],
        },
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "section_mismatch"


async def test_an_enrollment_date_outside_the_year_is_a_422_date_outside_year(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "level_id": level["id"],
            "enrollment_date": (CURRENT_WINDOW[0] - dt.timedelta(days=5)).isoformat(),
        },
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "date_outside_year"


async def test_an_inactive_student_is_a_422_inactive_student(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)

    deactivated = await registrar.patch(
        f"{STUDENTS_URL}/{student['id']}", json={"is_active": False}
    )
    assert deactivated.status_code == 200, deactivated.text

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "level_id": level["id"],
        },
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "inactive_student"


async def test_an_unknown_student_is_a_404(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin, CURRENT_WINDOW)
    level = await _level(admin)

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={"student_id": 987654, "school_year_id": year["id"], "level_id": level["id"]},
    )

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "student_not_found"


async def test_a_second_active_enrollment_is_a_409_already_enrolled_with_the_existing_id(
    auth_client,
):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)

    first = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "level_id": level["id"],
        },
    )

    assert response.status_code == 409, response.text
    body = problem(response)
    assert body["code"] == "already_enrolled"
    assert body["errors"][0]["enrollment_id"] == first["id"]
    assert body["errors"][0]["level_name"] == level["name"]
    assert body["errors"][0]["section_name"] == section["name"]


async def test_allow_repeat_is_rejected_as_unknown_input(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": student["id"],
            "school_year_id": year["id"],
            "level_id": level["id"],
            "allow_repeat": True,
        },
    )

    assert response.status_code == 422, response.text
    body = problem(response)
    assert any(entry["loc"] == ["body", "allow_repeat"] for entry in body["errors"]), body


# ------------------------------------------------- database-level invariant ---
async def test_the_active_index_is_partial(session):
    row = (
        await session.execute(
            text(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'index' AND name = 'ux_enrollments_active'"
            )
        )
    ).scalar_one_or_none()

    assert row is not None, "ux_enrollments_active is missing"
    assert "where" in row.lower()
    assert "status = 'enrolled'" in row.lower()


async def test_a_second_raw_enrolled_row_is_rejected_by_the_partial_index(session):
    await session.execute(
        text(
            "INSERT INTO students (student_no, first_name, last_name, sex, birth_date) "
            "VALUES ('RAW-1', 'Raw', 'Student', 'male', '2015-06-01')"
        )
    )
    await session.execute(
        text(
            "INSERT INTO school_years (name, start_date, end_date) "
            f"VALUES ('{_year_name(CURRENT_WINDOW)}', "
            f"'{CURRENT_WINDOW[0].isoformat()}', '{CURRENT_WINDOW[1].isoformat()}')"
        )
    )
    await session.execute(
        text(
            "INSERT INTO levels (name, code, stage, ordinal) "
            "VALUES ('Raw Level', 'RAW', 'primary', 0)"
        )
    )
    await session.commit()

    student_id = (await session.execute(text("SELECT id FROM students"))).scalar_one()
    year_id = (await session.execute(text("SELECT id FROM school_years"))).scalar_one()
    level_id = (await session.execute(text("SELECT id FROM levels"))).scalar_one()

    insert = text(
        "INSERT INTO enrollments (student_id, school_year_id, level_id, status, enrollment_date) "
        "VALUES (:student_id, :year_id, :level_id, 'enrolled', :date)"
    )
    params = {
        "student_id": student_id,
        "year_id": year_id,
        "level_id": level_id,
        "date": TODAY.isoformat(),
    }
    await session.execute(insert, params)
    await session.commit()

    with pytest.raises(IntegrityError):
        await session.execute(insert, params)
        await session.commit()
    await session.rollback()

    # The partial predicate: a *non*-active second row for the same pair is legal.
    await session.execute(
        text(
            "INSERT INTO enrollments "
            "(student_id, school_year_id, level_id, status, enrollment_date) "
            "VALUES (:student_id, :year_id, :level_id, 'dropped', :date)"
        ),
        params,
    )
    await session.commit()


# ---------------------------------------------------------------- statuses ---
async def test_dropping_the_first_enrollment_allows_enrolling_again(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    first = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{first['id']}/status", json={"status": "dropped"}
    )
    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["status"] == "dropped"

    second = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )
    assert second["id"] != first["id"]
    assert second["status"] == "enrolled"


async def test_enrolled_to_dropped_to_enrolled_records_the_reason(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{created['id']}/status",
        json={"status": "dropped", "reason": "family moved"},
    )
    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["status"] == "dropped"
    assert "family moved" in (dropped.json()["notes"] or "")

    reenrolled = await registrar.post(
        f"{ENROLLMENTS_URL}/{created['id']}/status", json={"status": "enrolled"}
    )
    assert reenrolled.status_code == 200, reenrolled.text
    body = reenrolled.json()
    assert body["status"] == "enrolled"
    assert "family moved" in (body["notes"] or "")


@pytest.mark.parametrize("terminal", ["transferred_out", "completed"])
async def test_a_transition_from_a_terminal_status_is_a_409_invalid_transition(
    auth_client, terminal: str
):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    reached = await registrar.post(
        f"{ENROLLMENTS_URL}/{created['id']}/status", json={"status": terminal}
    )
    assert reached.status_code == 200, reached.text

    response = await registrar.post(
        f"{ENROLLMENTS_URL}/{created['id']}/status", json={"status": "enrolled"}
    )

    assert response.status_code == 409, response.text
    body = problem(response)
    assert body["code"] == "invalid_transition"
    assert terminal in body["detail"]
    assert "enrolled" in body["detail"]


async def test_an_unknown_status_is_a_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    response = await registrar.post(
        f"{ENROLLMENTS_URL}/{created['id']}/status", json={"status": "graduated"}
    )

    assert response.status_code == 422, response.text
    problem(response)


# --------------------------------------------------------------- placement ---
async def test_patch_changes_the_section(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    second_section = await _section(admin, year["id"], level["id"])
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    response = await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}",
        json={"section_id": second_section["id"], "notes": "moved section"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["section_id"] == second_section["id"]
    assert body["section_name"] == second_section["name"]
    assert body["notes"] == "moved section"


async def test_a_patch_level_change_must_match_the_section(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    other_level = await _level(admin)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    response = await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}", json={"level_id": other_level["id"]}
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "section_mismatch"


async def test_a_patch_to_a_section_from_another_year_is_a_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)
    other_year = await _year(admin, PREVIOUS_WINDOW)
    other_section = await _section(admin, other_year["id"], level["id"])
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    response = await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}", json={"section_id": other_section["id"]}
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "section_mismatch"


async def test_a_stale_expected_updated_at_is_a_409_stale_write(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    response = await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}",
        json={"section_id": None, "expected_updated_at": "2000-01-01T00:00:00Z"},
    )

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "stale_write"


# ------------------------------------------------------- suggested placement ---
async def test_suggested_placement_returns_the_previous_level(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    previous_year = await _year(admin, PREVIOUS_WINDOW)
    previous_level = await _level(admin)
    previous_section = await _section(admin, previous_year["id"], previous_level["id"])
    student = await _student(registrar)
    await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=previous_year["id"],
        level_id=previous_level["id"],
        section_id=previous_section["id"],
        # A historical placement must carry a date inside that year's window.
        enrollment_date=previous_year["start_date"],
    )
    current_year = await _year(admin, CURRENT_WINDOW)

    response = await registrar.get(
        f"{ENROLLMENTS_URL}/suggested-placement",
        params={"student_id": student["id"], "school_year_id": current_year["id"]},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "suggested_level_id": previous_level["id"],
        "suggested_section_id": previous_section["id"],
        "reason": "previous_level",
    }


async def test_suggested_placement_without_history_is_no_history(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, _section_row, student = await _place(admin, registrar, with_section=False)
    await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    response = await registrar.get(
        f"{ENROLLMENTS_URL}/suggested-placement",
        params={"student_id": student["id"], "school_year_id": year["id"]},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "suggested_level_id": None,
        "suggested_section_id": None,
        "reason": "no_history",
    }


async def test_suggested_placement_is_not_shadowed_by_the_detail_route(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin, CURRENT_WINDOW)
    student = await _student(registrar)

    response = await registrar.get(
        f"{ENROLLMENTS_URL}/suggested-placement",
        params={"student_id": student["id"], "school_year_id": year["id"]},
    )

    # A 422 here would mean GET /{enrollment_id} consumed the literal segment.
    assert response.status_code == 200, response.text


# -------------------------------------------------------------------- reads ---
async def test_list_filters_and_returns_an_envelope(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    other_student = await _student(registrar)
    first = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )
    second = await _enrollment(
        registrar,
        student_id=other_student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    everything = await registrar.get(ENROLLMENTS_URL)
    assert everything.status_code == 200, everything.text
    assert set(everything.json()) == ENVELOPE_KEYS
    assert everything.json()["total"] == 2
    assert [row["id"] for row in everything.json()["items"]] == [first["id"], second["id"]]

    by_student = await registrar.get(ENROLLMENTS_URL, params={"student_id": student["id"]})
    assert by_student.json()["total"] == 1
    assert by_student.json()["items"][0]["id"] == first["id"]

    for filters, expected in (
        ({"school_year_id": year["id"]}, 2),
        ({"level_id": level["id"]}, 2),
        ({"section_id": section["id"]}, 1),
        ({"status": "enrolled"}, 2),
        ({"status": "dropped"}, 0),
    ):
        response = await registrar.get(ENROLLMENTS_URL, params=filters)
        assert response.status_code == 200, response.text
        assert response.json()["total"] == expected, filters


async def test_list_paginates_and_resolves_the_joined_names(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    first = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )
    second = await _enrollment(
        registrar,
        student_id=(await _student(registrar))["id"],
        school_year_id=year["id"],
        level_id=level["id"],
    )

    page_two = await registrar.get(ENROLLMENTS_URL, params={"page": 2, "page_size": 1})

    assert page_two.status_code == 200, page_two.text
    body = page_two.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 2
    assert body["page"] == 2
    assert body["page_size"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["id"] == second["id"]
    assert set(body["items"][0]) == SUMMARY_KEYS
    # One page, one query for the names: every row is fully resolved, never N+1.
    for row in (body["items"][0], first):
        assert row["student_name"]
        assert row["school_year_name"] == year["name"]
        assert row["level_name"] == level["name"]


async def test_accounting_can_read_but_cannot_write(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )
    accounting = await auth_client("accounting")

    listing = await accounting.get(ENROLLMENTS_URL)
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    detail = await accounting.get(f"{ENROLLMENTS_URL}/{created['id']}")
    assert detail.status_code == 200, detail.text

    create = await accounting.post(
        ENROLLMENTS_URL,
        json={"student_id": student["id"], "school_year_id": year["id"], "level_id": level["id"]},
    )
    assert create.status_code == 403, create.text
    problem(create)

    patch = await accounting.patch(f"{ENROLLMENTS_URL}/{created['id']}", json={"section_id": None})
    assert patch.status_code == 403, patch.text

    status_change = await accounting.post(
        f"{ENROLLMENTS_URL}/{created['id']}/status", json={"status": "dropped"}
    )
    assert status_change.status_code == 403, status_change.text


async def test_an_anonymous_read_is_a_401(anon_client):
    response = await anon_client.get(ENROLLMENTS_URL)

    assert response.status_code == 401, response.text
    problem(response)


# -------------------------------------------------------------------- audit ---
async def test_create_status_and_placement_changes_are_audited(auth_client, audit_rows):
    admin = await _admin(auth_client)
    registrar, actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    second_section = await _section(admin, year["id"], level["id"])
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )
    await registrar.post(
        f"{ENROLLMENTS_URL}/{created['id']}/status",
        json={"status": "dropped", "reason": "moved"},
    )
    await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}", json={"section_id": second_section["id"]}
    )

    # F12's ``enrollment.unbilled`` marker is asserted in test_enrollment_charges.py;
    # it fires on the charge-free path too, so it is filtered rather than re-indexed.
    rows = [
        row
        for row in await audit_rows()
        if row.entity_type == "enrollment" and row.action != "enrollment.unbilled"
    ]

    assert [row.action for row in rows] == [
        "enrollment.created",
        "enrollment.status_changed",
        "enrollment.updated",
    ]
    assert {row.entity_id for row in rows} == {created["id"]}
    assert {row.actor_user_id for row in rows} == {actor.id}
    assert '"enrolled"' in rows[0].after_json
    assert '"dropped"' in rows[1].after_json
    assert '"enrolled"' in rows[1].before_json
    assert str(section["id"]) in rows[2].before_json
    assert str(second_section["id"]) in rows[2].after_json


async def test_patch_accepts_the_current_expected_updated_at(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    second_section = await _section(admin, year["id"], level["id"])
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    response = await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}",
        json={
            "section_id": second_section["id"],
            "expected_updated_at": created["updated_at"],
        },
    )

    # The conditional UPDATE must accept the token the client just read; a
    # WHERE-clause bug would turn every token-bearing PATCH into a 409.
    assert response.status_code == 200, response.text
    assert response.json()["section_id"] == second_section["id"]


async def test_patch_can_clear_the_section_explicitly(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    response = await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}", json={"section_id": None}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["section_id"] is None
    assert body["section_name"] is None


async def test_a_notes_only_patch_keeps_the_placement(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, section, student = await _place(admin, registrar)
    created = await _enrollment(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        level_id=level["id"],
        section_id=section["id"],
    )

    response = await registrar.patch(
        f"{ENROLLMENTS_URL}/{created['id']}", json={"notes": "kept placement"}
    )

    # An omitted section_id must not be read as "clear the section".
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["notes"] == "kept placement"
    assert body["section_id"] == section["id"]
    assert body["section_name"] == section["name"]


async def test_an_id_beyond_the_sqlite_range_is_a_422(auth_client):
    registrar, _actor = await _registrar(auth_client)
    huge = 2**63

    for url, params in (
        (ENROLLMENTS_URL, {"student_id": huge}),
        (f"{ENROLLMENTS_URL}/{huge}", None),
        (f"{ENROLLMENTS_URL}/suggested-placement", {"student_id": huge, "school_year_id": 1}),
    ):
        response = await registrar.get(url, params=params)
        assert response.status_code == 422, (url, response.text)
        problem(response)
