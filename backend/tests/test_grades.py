"""F13 · grades — one number per subject per enrollment, and nothing more.

The PRD defers report cards, so this table stores exactly a grade, an optional
enum ``remarks`` and who/when recorded it. The interesting failures are all
*storage* failures rather than HTTP ones: a rounded three-decimal grade is an
incorrect legal record, a float comparison flips ``74.99`` past a ``75``
threshold, and a full batch write that deletes omitted subjects silently loses a
term's grades. Those are proved against SQLite itself where they are
database facts (the ``test_enrollments`` precedent), and over HTTP everywhere
else.

``remarks`` is *derived* when the caller omits it — from the level's
``passing_grade`` — so the tests build a real level rather than pinning ``75``:
changing the level's threshold must change the derived remark, and comparing that
with a binary float would flip the ``74.99``/``75.00`` boundary.

This module deliberately imports no F13 model, schema, service or router. Against
the F01 stub every behavioural test then fails on a 404 or a missing table
instead of failing at collection with ``ImportError``, which is what makes the
RED step evidence of missing behaviour rather than evidence of a missing import.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json

import pytest
from app.config import settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

GRADES_URL = "/api/v1/grades"
STUDENTS_URL = "/api/v1/students"
SUBJECTS_URL = "/api/v1/subjects"
ENROLLMENTS_URL = "/api/v1/enrollments"
SCHOOL_YEARS_URL = "/api/v1/school-years"
LEVELS_URL = "/api/v1/levels"

TODAY = settings.today()
# A year running right now, and a finished one ~14 months earlier. Non-overlapping
# by construction, so "the previous year" is unambiguous.
CURRENT_WINDOW = (TODAY - dt.timedelta(days=60), TODAY + dt.timedelta(days=300))
PREVIOUS_WINDOW = (TODAY - dt.timedelta(days=500), TODAY - dt.timedelta(days=61))

GRADE_KEYS = {
    "id",
    "enrollment_id",
    "subject_id",
    "subject_code",
    "subject_name",
    "school_year_id",
    "grade",
    "remarks",
    "recorded_by",
    "recorded_at",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}

# The contract names no audit action; the batch is scoped to an enrollment.
AUDIT_ACTION = "grades.upserted"

_counter = itertools.count(1)


def _suffix() -> str:
    return str(next(_counter))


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
    start = window[0]
    response = await admin.post(
        SCHOOL_YEARS_URL,
        json={
            "name": f"{start.year}-{start.year + 1}",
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


async def _subject(admin, **overrides: object) -> dict:
    sequence = _suffix()
    payload: dict[str, object] = {
        "code": f"SUB{sequence}",
        "name": f"Subject {sequence}",
    }
    payload.update(overrides)
    response = await admin.post(SUBJECTS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _student(registrar, **overrides: object) -> dict:
    payload: dict[str, object] = {
        "first_name": "Maria",
        "last_name": f"Santos {_suffix()}",
        "sex": "female",
        "birth_date": "2015-06-01",
    }
    payload.update(overrides)
    response = await registrar.post(STUDENTS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _enroll(
    registrar,
    *,
    student: dict,
    year: dict,
    level: dict,
    enrollment_date: dt.date | None = None,
) -> dict:
    payload: dict[str, object] = {
        "student_id": student["id"],
        "school_year_id": year["id"],
        "level_id": level["id"],
    }
    if enrollment_date is not None:
        payload["enrollment_date"] = enrollment_date.isoformat()
    response = await registrar.post(ENROLLMENTS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _gradable(admin, registrar, *, window=CURRENT_WINDOW, **level_overrides: object):
    """A year + a level + a student + an enrolled row, all real."""
    year = await _year(admin, window)
    level = await _level(admin, **level_overrides)
    student = await _student(registrar)
    date = None if window is CURRENT_WINDOW else window[0] + dt.timedelta(days=10)
    enrollment = await _enroll(
        registrar, student=student, year=year, level=level, enrollment_date=date
    )
    return year, level, student, enrollment


async def _subjects(admin, count: int) -> list[dict]:
    return [await _subject(admin) for _ in range(count)]


async def _saved(registrar, enrollment: dict, entries: list[dict]) -> dict:
    response = await registrar.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}", json={"entries": entries}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _rows(registrar, enrollment: dict) -> dict:
    response = await registrar.get(GRADES_URL, params={"enrollment_id": enrollment["id"]})
    assert response.status_code == 200, response.text
    return response.json()


async def _raw_grade(
    session, *, enrollment: dict, subject: dict, grade: str, remarks: str | None = "passed"
) -> None:
    """Insert a grade row directly, bypassing every application check."""
    await session.execute(
        text(
            "INSERT INTO grades (enrollment_id, subject_id, school_year_id, grade, remarks,"
            " recorded_by, recorded_at, created_at, updated_at)"
            " VALUES (:enrollment_id, :subject_id, :school_year_id, :grade, :remarks,"
            " NULL, '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        ),
        {
            "enrollment_id": enrollment["id"],
            "subject_id": subject["id"],
            "school_year_id": enrollment["school_year_id"],
            "grade": grade,
            "remarks": remarks,
        },
    )


# ------------------------------------------------------------- table shape ---
async def test_the_grades_table_has_the_contract_columns(session):
    result = await session.execute(text("PRAGMA table_info(grades)"))
    columns = {row._mapping["name"]: row._mapping for row in result}

    assert set(columns) == {
        "id",
        "enrollment_id",
        "subject_id",
        "school_year_id",
        "grade",
        "remarks",
        "recorded_by",
        "recorded_at",
        "created_at",
        "updated_at",
    }
    for required in ("enrollment_id", "subject_id", "school_year_id", "grade", "recorded_at"):
        assert columns[required]["notnull"] == 1, required
    for nullable in ("remarks", "recorded_by"):
        assert columns[nullable]["notnull"] == 0, nullable


async def test_grades_has_a_real_unique_constraint(session, auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    indexes = await session.execute(text("PRAGMA index_list(grades)"))
    unique_pairs = []
    for index in indexes:
        if not index._mapping["unique"]:
            continue
        info = await session.execute(text(f"PRAGMA index_info('{index._mapping['name']}')"))
        unique_pairs.append(tuple(row._mapping["name"] for row in info))
    assert ("enrollment_id", "subject_id") in unique_pairs

    await _raw_grade(session, enrollment=enrollment, subject=subject, grade="88.00")
    with pytest.raises(IntegrityError):
        await _raw_grade(session, enrollment=enrollment, subject=subject, grade="89.00")
    await session.rollback()


async def test_grades_has_the_student_year_index(session):
    result = await session.execute(text("PRAGMA index_list(grades)"))
    names = {row._mapping["name"] for row in result}
    assert "ix_grades_student_year" in names

    info = await session.execute(text("PRAGMA index_info('ix_grades_student_year')"))
    assert tuple(row._mapping["name"] for row in info) == ("school_year_id", "subject_id")


async def test_grades_check_constraints_reject_bad_rows(session, auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    first = await _subject(admin)
    second = await _subject(admin)

    with pytest.raises(IntegrityError):
        await _raw_grade(session, enrollment=enrollment, subject=first, grade="101.00")
    await session.rollback()
    with pytest.raises(IntegrityError):
        await _raw_grade(
            session, enrollment=enrollment, subject=second, grade="90.00", remarks="excellent"
        )
    await session.rollback()


# ------------------------------------------------------------------ upsert ---
async def test_bulk_upsert_of_three_subjects_saves_three_rows(auth_client):
    admin = await _admin(auth_client)
    registrar, actor = await _registrar(auth_client)
    year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    first, second, third = await _subjects(admin, 3)

    body = await _saved(
        registrar,
        enrollment,
        [
            {"subject_id": first["id"], "grade": 88.5},
            {"subject_id": second["id"], "grade": 76},
            {"subject_id": third["id"], "grade": 91.25},
        ],
    )

    assert body["saved"] == 3
    assert len(body["items"]) == 3
    for item, subject, grade in zip(
        body["items"], (first, second, third), (88.5, 76.0, 91.25), strict=True
    ):
        assert set(item) == GRADE_KEYS
        assert item["enrollment_id"] == enrollment["id"]
        assert item["subject_id"] == subject["id"]
        assert item["subject_code"] == subject["code"]
        assert item["subject_name"] == subject["name"]
        assert item["school_year_id"] == year["id"]
        assert item["grade"] == grade
        assert item["recorded_by"] == actor.id
        assert item["recorded_at"].endswith(("Z", "+00:00"))

    page = await _rows(registrar, enrollment)
    assert page["total"] == 3


async def test_derived_remarks_sit_on_each_side_of_the_threshold(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    # A deliberately non-default threshold: hard-coding 75 would pass a 75 test.
    _year, _level_row, _student_row, enrollment = await _gradable(
        admin, registrar, passing_grade="80.00"
    )
    just_below, exactly_on, top = await _subjects(admin, 3)

    body = await _saved(
        registrar,
        enrollment,
        [
            {"subject_id": just_below["id"], "grade": 79.99},
            {"subject_id": exactly_on["id"], "grade": 80.0},
            {"subject_id": top["id"], "grade": 100.0},
        ],
    )

    remarks = {item["subject_id"]: item["remarks"] for item in body["items"]}
    assert remarks[just_below["id"]] == "failed"
    assert remarks[exactly_on["id"]] == "passed"
    assert remarks[top["id"]] == "passed"


async def test_school_year_id_is_copied_from_the_enrollment(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    body = await _saved(registrar, enrollment, [{"subject_id": subject["id"], "grade": 80}])

    assert body["items"][0]["school_year_id"] == enrollment["school_year_id"] == year["id"]


async def test_write_needs_grades_write_and_administrator_is_forbidden(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)
    accounting = await auth_client("accounting")
    payload = {"entries": [{"subject_id": subject["id"], "grade": 80}]}

    denied_admin = await admin.put(f"{GRADES_URL}/enrollments/{enrollment['id']}", json=payload)
    assert denied_admin.status_code == 403, denied_admin.text
    denied_accounting = await accounting.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}", json=payload
    )
    assert denied_accounting.status_code == 403, denied_accounting.text

    allowed = await registrar.put(f"{GRADES_URL}/enrollments/{enrollment['id']}", json=payload)
    assert allowed.status_code == 200, allowed.text


async def test_an_unknown_enrollment_is_404(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    subject = await _subject(admin)

    response = await registrar.put(
        f"{GRADES_URL}/enrollments/999999",
        json={"entries": [{"subject_id": subject["id"], "grade": 80}]},
    )

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "enrollment_not_found"


# -------------------------------------------------------------- validation ---
@pytest.mark.parametrize("grade", [101, -1])
async def test_out_of_range_grade_is_422(auth_client, grade):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    response = await registrar.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}",
        json={"entries": [{"subject_id": subject["id"], "grade": grade}]},
    )

    assert response.status_code == 422, response.text
    problem(response)


@pytest.mark.parametrize("grade", [75.555, 99.999])
async def test_three_decimal_grade_is_422(auth_client, grade):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    response = await registrar.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}",
        json={"entries": [{"subject_id": subject["id"], "grade": grade}]},
    )

    assert response.status_code == 422, response.text
    problem(response)
    page = await _rows(registrar, enrollment)
    assert page["total"] == 0


async def test_unknown_subject_is_422_naming_the_entry_index(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    first, second = await _subjects(admin, 2)

    response = await registrar.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}",
        json={
            "entries": [
                {"subject_id": first["id"], "grade": 80},
                {"subject_id": second["id"], "grade": 81},
                {"subject_id": 999999, "grade": 82},
            ]
        },
    )

    assert response.status_code == 422, response.text
    body = problem(response)
    assert body["code"] == "unknown_subject"
    assert body["entry_index"] == 2
    assert body["errors"][0]["entry_index"] == 2
    page = await _rows(registrar, enrollment)
    assert page["total"] == 0


async def test_empty_entries_is_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)

    response = await registrar.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}", json={"entries": []}
    )

    assert response.status_code == 422, response.text
    problem(response)


async def test_duplicate_subject_in_one_batch_is_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    response = await registrar.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}",
        json={
            "entries": [
                {"subject_id": subject["id"], "grade": 80},
                {"subject_id": subject["id"], "grade": 90},
            ]
        },
    )

    assert response.status_code == 422, response.text
    body = problem(response)
    assert body["code"] == "duplicate_subject_id"
    assert body["entry_index"] == 1


async def test_explicit_remarks_persist_and_override_the_derived_value(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(
        admin, registrar, passing_grade="75.00"
    )
    incomplete, compassionate, failing = await _subjects(admin, 3)

    body = await _saved(
        registrar,
        enrollment,
        [
            {"subject_id": incomplete["id"], "grade": 90, "remarks": "incomplete"},
            {"subject_id": compassionate["id"], "grade": 70, "remarks": "passed"},
            {"subject_id": failing["id"], "grade": 80, "remarks": "failed"},
        ],
    )

    remarks = {item["subject_id"]: item["remarks"] for item in body["items"]}
    assert remarks[incomplete["id"]] == "incomplete"
    assert remarks[compassionate["id"]] == "passed"
    assert remarks[failing["id"]] == "failed"


async def test_an_unknown_remarks_value_is_422(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    response = await registrar.put(
        f"{GRADES_URL}/enrollments/{enrollment['id']}",
        json={
            "entries": [
                {"subject_id": subject["id"], "grade": 80, "remarks": "incomplete due to illness"}
            ]
        },
    )

    assert response.status_code == 422, response.text
    problem(response)


# -------------------------------------------------------------- idempotence ---
async def test_repeating_the_same_put_saves_three_without_duplicates_or_changes(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    first, second, third = await _subjects(admin, 3)
    entries = [
        {"subject_id": first["id"], "grade": 88.5},
        {"subject_id": second["id"], "grade": 76},
        {"subject_id": third["id"], "grade": 91.25},
    ]

    original = await _saved(registrar, enrollment, entries)
    repeated = await _saved(registrar, enrollment, entries)

    assert repeated["saved"] == 3
    assert [item["id"] for item in repeated["items"]] == [item["id"] for item in original["items"]]
    assert [(item["grade"], item["remarks"]) for item in repeated["items"]] == [
        (item["grade"], item["remarks"]) for item in original["items"]
    ]
    page = await _rows(registrar, enrollment)
    assert page["total"] == 3
    assert page["items"] == repeated["items"]


async def test_a_subject_omitted_from_a_later_batch_is_left_alone(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    first, second, third = await _subjects(admin, 3)
    await _saved(
        registrar,
        enrollment,
        [
            {"subject_id": first["id"], "grade": 60},
            {"subject_id": second["id"], "grade": 70},
            {"subject_id": third["id"], "grade": 80},
        ],
    )

    body = await _saved(registrar, enrollment, [{"subject_id": first["id"], "grade": 90}])

    assert body["saved"] == 1
    page = await _rows(registrar, enrollment)
    assert page["total"] == 3
    by_subject = {item["subject_id"]: item for item in page["items"]}
    assert by_subject[first["id"]]["grade"] == 90.0
    assert by_subject[second["id"]]["grade"] == 70.0
    assert by_subject[third["id"]]["grade"] == 80.0


async def test_a_grade_can_be_corrected(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(
        admin, registrar, passing_grade="75.00"
    )
    subject = await _subject(admin)

    failed = await _saved(registrar, enrollment, [{"subject_id": subject["id"], "grade": 60}])
    assert failed["items"][0]["remarks"] == "failed"

    corrected = await _saved(registrar, enrollment, [{"subject_id": subject["id"], "grade": 90}])
    assert corrected["items"][0]["id"] == failed["items"][0]["id"]
    assert corrected["items"][0]["grade"] == 90.0
    assert corrected["items"][0]["remarks"] == "passed"


# ------------------------------------------------------------- independence ---
async def test_the_same_subject_on_a_different_enrollment_is_an_independent_row(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year, level, first_student, first_enrollment = await _gradable(admin, registrar)
    second_student = await _student(registrar)
    second_enrollment = await _enroll(registrar, student=second_student, year=year, level=level)
    subject = await _subject(admin)

    first = await _saved(registrar, first_enrollment, [{"subject_id": subject["id"], "grade": 61}])
    second = await _saved(
        registrar, second_enrollment, [{"subject_id": subject["id"], "grade": 99}]
    )

    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert first["items"][0]["grade"] == 61.0
    assert second["items"][0]["grade"] == 99.0
    assert first["items"][0]["enrollment_id"] == first_enrollment["id"]
    assert second["items"][0]["enrollment_id"] == second_enrollment["id"]


# -------------------------------------------------------------------- audit ---
async def test_each_changing_batch_writes_one_audit_row(auth_client, audit_rows):
    admin = await _admin(auth_client)
    registrar, actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    first, second = await _subjects(admin, 2)

    await _saved(
        registrar,
        enrollment,
        [{"subject_id": first["id"], "grade": 80}, {"subject_id": second["id"], "grade": 81}],
    )
    rows = [row for row in await audit_rows() if row.action == AUDIT_ACTION]
    assert len(rows) == 1
    assert rows[0].actor_user_id == actor.id
    assert rows[0].entity_id == enrollment["id"]
    # A creation batch has no ``before``; NULL is the repo-wide "created".
    assert rows[0].before_json is None
    assert json.loads(rows[0].after_json)[str(first["id"])] == {
        "grade": "80.00",
        "remarks": "passed",
    }

    await _saved(registrar, enrollment, [{"subject_id": first["id"], "grade": 95}])
    rows = [row for row in await audit_rows() if row.action == AUDIT_ACTION]
    assert len(rows) == 2
    # The edit history lives here and nowhere else, so the payload is the proof.
    assert json.loads(rows[1].before_json) == {
        str(first["id"]): {"grade": "80.00", "remarks": "passed"}
    }
    assert json.loads(rows[1].after_json) == {
        str(first["id"]): {"grade": "95.00", "remarks": "passed"}
    }


async def test_an_identical_repeat_writes_no_second_audit_row(auth_client, audit_rows):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)
    entries = [{"subject_id": subject["id"], "grade": 80}]

    await _saved(registrar, enrollment, entries)
    await _saved(registrar, enrollment, entries)

    rows = [row for row in await audit_rows() if row.action == AUDIT_ACTION]
    assert len(rows) == 1


# -------------------------------------------------------------------- reads ---
async def test_list_by_enrollment_returns_the_page_envelope(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    first, second = await _subjects(admin, 2)
    await _saved(
        registrar,
        enrollment,
        [{"subject_id": first["id"], "grade": 80}, {"subject_id": second["id"], "grade": 81}],
    )

    page = await _rows(registrar, enrollment)

    assert set(page) == ENVELOPE_KEYS
    assert page["total"] == 2
    assert page["page"] == 1
    assert page["page_size"] == 20
    assert [item["id"] for item in page["items"]] == sorted(item["id"] for item in page["items"])
    for item in page["items"]:
        assert set(item) == GRADE_KEYS

    second_page = await registrar.get(
        GRADES_URL, params={"enrollment_id": enrollment["id"], "page_size": 1}
    )
    assert second_page.status_code == 200, second_page.text
    assert len(second_page.json()["items"]) == 1
    assert second_page.json()["total"] == 2

    page_two = await registrar.get(
        GRADES_URL,
        params={"enrollment_id": enrollment["id"], "page": 2, "page_size": 1},
    )
    assert page_two.status_code == 200, page_two.text
    assert page_two.json()["items"][0]["id"] != second_page.json()["items"][0]["id"]


async def test_student_grades_span_every_year_and_filter_by_school_year(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    current_year, level, student, current_enrollment = await _gradable(admin, registrar)
    previous_year = await _year(admin, PREVIOUS_WINDOW)
    previous_enrollment = await _enroll(
        registrar,
        student=student,
        year=previous_year,
        level=level,
        enrollment_date=PREVIOUS_WINDOW[0] + dt.timedelta(days=10),
    )
    subject = await _subject(admin)
    await _saved(registrar, current_enrollment, [{"subject_id": subject["id"], "grade": 90}])
    await _saved(registrar, previous_enrollment, [{"subject_id": subject["id"], "grade": 70}])

    every_year = await registrar.get(f"{GRADES_URL}/students/{student['id']}")
    assert every_year.status_code == 200, every_year.text
    body = every_year.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 2
    assert {item["school_year_id"] for item in body["items"]} == {
        current_year["id"],
        previous_year["id"],
    }

    filtered = await registrar.get(
        f"{GRADES_URL}/students/{student['id']}", params={"school_year_id": previous_year["id"]}
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["school_year_id"] == previous_year["id"]
    assert filtered.json()["items"][0]["grade"] == 70.0


async def test_an_unknown_student_is_404(auth_client):
    registrar, _actor = await _registrar(auth_client)

    response = await registrar.get(f"{GRADES_URL}/students/999999")

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "student_not_found"


async def test_reads_need_grades_read_and_accounting_is_forbidden(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, student, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)
    await _saved(registrar, enrollment, [{"subject_id": subject["id"], "grade": 80}])
    accounting = await auth_client("accounting")

    for url, params in (
        (GRADES_URL, {"enrollment_id": enrollment["id"]}),
        (f"{GRADES_URL}/students/{student['id']}", None),
    ):
        denied = await accounting.get(url, params=params)
        assert denied.status_code == 403, denied.text
        allowed = await admin.get(url, params=params)
        assert allowed.status_code == 200, allowed.text


async def test_an_explicit_null_remark_derives_like_an_omitted_one(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    body = await _saved(
        registrar,
        enrollment,
        [{"subject_id": subject["id"], "grade": 90, "remarks": None}],
    )

    assert body["items"][0]["remarks"] == "passed"


async def test_grade_zero_is_accepted_and_fails_the_threshold(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    body = await _saved(registrar, enrollment, [{"subject_id": subject["id"], "grade": 0}])

    assert body["items"][0]["grade"] == 0.0
    assert body["items"][0]["remarks"] == "failed"


async def test_grades_can_be_recorded_on_a_completed_enrollment(auth_client):
    """The permission model protects the data, not the enrollment's status."""
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    _year, _level_row, _student_row, enrollment = await _gradable(admin, registrar)
    subject = await _subject(admin)

    completed = await registrar.post(
        f"{ENROLLMENTS_URL}/{enrollment['id']}/status",
        json={"status": "completed", "reason": "year ended"},
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"

    body = await _saved(registrar, enrollment, [{"subject_id": subject["id"], "grade": 88}])

    assert body["saved"] == 1
    assert body["items"][0]["grade"] == 88.0


async def test_a_correction_records_the_correcting_registrar(auth_client):
    admin = await _admin(auth_client)
    first_registrar, _actor = await _registrar(auth_client)
    second_registrar = await auth_client("registrar")
    _year, _level_row, _student_row, enrollment = await _gradable(admin, first_registrar)
    subject = await _subject(admin)

    original = await _saved(
        first_registrar, enrollment, [{"subject_id": subject["id"], "grade": 60}]
    )
    corrected = await _saved(
        second_registrar, enrollment, [{"subject_id": subject["id"], "grade": 90}]
    )

    assert corrected["items"][0]["id"] == original["items"][0]["id"]
    assert original["items"][0]["recorded_by"] != corrected["items"][0]["recorded_by"]


async def test_a_list_filter_for_an_unknown_enrollment_is_an_empty_page(auth_client):
    registrar, _actor = await _registrar(auth_client)

    response = await registrar.get(GRADES_URL, params={"enrollment_id": 999999})

    assert response.status_code == 200, response.text
    assert response.json()["total"] == 0
    assert response.json()["items"] == []


async def test_an_integer_outside_sqlite_range_is_422_not_500(auth_client):
    """A value past signed 64 bits must be a body failure, never an OverflowError."""
    registrar, _actor = await _registrar(auth_client)
    too_small = -(2**63) - 1

    read = await registrar.get(GRADES_URL, params={"enrollment_id": too_small})
    assert read.status_code == 422, read.text
    by_student = await registrar.get(f"{GRADES_URL}/students/{too_small}")
    assert by_student.status_code == 422, by_student.text
    write = await registrar.put(
        f"{GRADES_URL}/enrollments/{too_small}", json={"entries": [{"subject_id": 1, "grade": 1}]}
    )
    assert write.status_code == 422, write.text
