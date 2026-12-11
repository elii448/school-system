"""F14 · progression and status events — the registrar's manual decisions.

The school decides promotion, retention, graduation and transfers *by hand*, so
this table is an append-only log of decisions, not an algorithm: one row per
student per school year, never edited, never deleted. Two consequences shape the
tests:

* the decision is proved **transactional**: the event, the enrollment status
  change and the ``progression.decided`` audit row either all land or none do;
* the unique key ``(student_id, school_year_id)`` is proved against SQLite
  itself (a raw second insert must raise ``IntegrityError``), because the
  application check that produces the friendly 409 is only a courtesy.

Like the F10 and F13 suites, this module imports no F14 model, schema, service or
router. Every behavioural test drives ``/api/v1/status-events`` over HTTP, so the
RED step fails *behaviourally* against the F01 stub router (404s) and the missing
table (``no such table: status_events``) instead of failing at collection with
``ImportError``.

School-year windows are derived from ``settings.today()`` and are non-overlapping
by construction, so "the previous year" and "the next year" stay unambiguous
after a real calendar rollover.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json

import pytest
from app.config import settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

STATUS_EVENTS_URL = "/api/v1/status-events"
STUDENTS_URL = "/api/v1/students"
ENROLLMENTS_URL = "/api/v1/enrollments"
SCHOOL_YEARS_URL = "/api/v1/school-years"
LEVELS_URL = "/api/v1/levels"

TODAY = settings.today()
# Three windows, pairwise disjoint: one running now, one finished ~14 months ago,
# one starting ~10 months from now.
CURRENT_WINDOW = (TODAY - dt.timedelta(days=60), TODAY + dt.timedelta(days=300))
PREVIOUS_WINDOW = (TODAY - dt.timedelta(days=500), TODAY - dt.timedelta(days=61))
NEXT_WINDOW = (TODAY + dt.timedelta(days=301), TODAY + dt.timedelta(days=660))

EVENT_KEYS = {
    "id",
    "student_id",
    "school_year_id",
    "decision",
    "from_level_id",
    "from_level_name",
    "to_level_id",
    "to_level_name",
    "effective_date",
    "notes",
    "decided_by",
    "decided_by_name",
}

ENVELOPE_KEYS = {"items", "total", "page", "page_size"}

# The contract names this action; both rows of a decision carry it out.
AUDIT_ACTION = "progression.decided"
ENROLLMENT_AUDIT_ACTION = "enrollment.status_changed"

_counter = itertools.count(1)


def _suffix() -> str:
    return str(next(_counter))


def problem(response) -> dict:
    """Assert the RFC 7807 content type and return the parsed body."""
    assert response.headers["content-type"].startswith("application/problem+json"), response.text
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], body
    return body


def _year_name(window: tuple[dt.date, dt.date]) -> str:
    start = window[0]
    return f"{start.year}-{start.year + 1}"


def _inside(window: tuple[dt.date, dt.date]) -> dt.date:
    """A date inside ``window``: today when it fits, otherwise ten days in."""
    return TODAY if window[0] <= TODAY <= window[1] else window[0] + dt.timedelta(days=10)


# ----------------------------------------------------------------- helpers ---
class Placement:
    """A year + a two-rung ladder + a student enrolled on the bottom rung."""

    __slots__ = ("year", "first", "second", "student", "enrollment")

    def __init__(self, year: dict, first: dict, second: dict, student: dict, enrollment: dict):
        self.year = year
        self.first = first
        self.second = second
        self.student = student
        self.enrollment = enrollment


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


async def _level(admin, *, ordinal: int | None = None, **overrides: object) -> dict:
    sequence = _suffix()
    payload: dict[str, object] = {
        "name": f"Grade {sequence}",
        "code": f"G{sequence}",
        "stage": "primary",
        "ordinal": int(sequence) if ordinal is None else ordinal,
    }
    payload.update(overrides)
    response = await admin.post(LEVELS_URL, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _ladder(admin) -> tuple[dict, dict]:
    """Two levels whose ordinals are **consecutive**, which is what "next" means."""
    base = 1000 + 10 * int(_suffix())
    return await _level(admin, ordinal=base), await _level(admin, ordinal=base + 1)


async def _student(registrar, **overrides: object) -> dict:
    payload: dict[str, object] = {
        "first_name": "Ana",
        "last_name": f"Reyes {_suffix()}",
        "sex": "female",
        "birth_date": "2014-05-20",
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


async def _place(admin, registrar, *, window=CURRENT_WINDOW) -> Placement:
    year = await _year(admin, window)
    first, second = await _ladder(admin)
    student = await _student(registrar)
    enrollment = await _enroll(
        registrar,
        student=student,
        year=year,
        level=first,
        enrollment_date=_inside(window),
    )
    return Placement(year, first, second, student, enrollment)


async def _decide(registrar, **fields: object) -> dict:
    response = await registrar.post(STATUS_EVENTS_URL, json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _rejected(registrar, status: int, **fields: object) -> dict:
    response = await registrar.post(STATUS_EVENTS_URL, json=fields)
    assert response.status_code == status, response.text
    return problem(response)


async def _raw_event(
    session,
    *,
    student: dict,
    year: dict,
    decision: str = "retained",
    from_level: dict | None = None,
    to_level: dict | None = None,
    effective_date: dt.date | None = None,
) -> None:
    """Insert an event directly, bypassing every application check."""
    await session.execute(
        text(
            "INSERT INTO status_events (student_id, school_year_id, decision, from_level_id,"
            " to_level_id, effective_date, notes, decided_by, created_at)"
            " VALUES (:student_id, :school_year_id, :decision, :from_level_id, :to_level_id,"
            " :effective_date, NULL, NULL, '2026-01-01 00:00:00')"
        ),
        {
            "student_id": student["id"],
            "school_year_id": year["id"],
            "decision": decision,
            "from_level_id": None if from_level is None else from_level["id"],
            "to_level_id": None if to_level is None else to_level["id"],
            "effective_date": (effective_date or TODAY).isoformat(),
        },
    )


async def _enrollment_status(registrar, enrollment: dict) -> str:
    response = await registrar.get(f"{ENROLLMENTS_URL}/{enrollment['id']}")
    assert response.status_code == 200, response.text
    return response.json()["status"]


# ------------------------------------------------------------- table shape ---
async def test_the_status_events_table_has_the_contract_columns(session):
    result = await session.execute(text("PRAGMA table_info(status_events)"))
    columns = {row._mapping["name"]: row._mapping for row in result}

    assert set(columns) == {
        "id",
        "student_id",
        "school_year_id",
        "decision",
        "from_level_id",
        "to_level_id",
        "effective_date",
        "notes",
        "decided_by",
        "created_at",
    }
    for required in ("student_id", "school_year_id", "decision", "effective_date"):
        assert columns[required]["notnull"] == 1, required
    for nullable in ("from_level_id", "to_level_id", "notes", "decided_by"):
        assert columns[nullable]["notnull"] == 0, nullable
    # Append-only: no ``updated_at``, so no row can ever look edited.
    assert "updated_at" not in columns


async def test_status_events_has_a_real_unique_student_year_constraint(session, auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    indexes = await session.execute(text("PRAGMA index_list(status_events)"))
    unique_pairs = []
    for index in indexes:
        if not index._mapping["unique"]:
            continue
        info = await session.execute(text(f"PRAGMA index_info('{index._mapping['name']}')"))
        unique_pairs.append(tuple(row._mapping["name"] for row in info))
    assert ("student_id", "school_year_id") in unique_pairs

    await _raw_event(session, student=placement.student, year=placement.year)
    await session.commit()
    with pytest.raises(IntegrityError):
        await _raw_event(session, student=placement.student, year=placement.year)
        await session.commit()
    await session.rollback()


async def test_status_events_has_the_student_year_index(session):
    result = await session.execute(text("PRAGMA index_list(status_events)"))
    names = {row._mapping["name"] for row in result}
    assert "ix_status_events_student" in names

    info = await session.execute(text("PRAGMA index_info('ix_status_events_student')"))
    assert tuple(row._mapping["name"] for row in info) == ("student_id", "school_year_id")


async def test_the_decision_check_constraint_rejects_an_unknown_decision(session, auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    with pytest.raises(IntegrityError):
        await _raw_event(
            session, student=placement.student, year=placement.year, decision="expelled"
        )
    await session.rollback()


# ---------------------------------------------------------------- decisions ---
async def test_promote_moves_to_the_next_ordinal_and_completes_the_enrollment(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="promoted",
    )

    assert set(body) == EVENT_KEYS
    assert body["student_id"] == placement.student["id"]
    assert body["school_year_id"] == placement.year["id"]
    assert body["decision"] == "promoted"
    assert body["from_level_id"] == placement.first["id"]
    assert body["from_level_name"] == placement.first["name"]
    # ``ordinal + 1``, never "the next id".
    assert body["to_level_id"] == placement.second["id"]
    assert body["to_level_name"] == placement.second["name"]
    assert body["effective_date"] == TODAY.isoformat()
    assert body["notes"] is None
    assert await _enrollment_status(registrar, placement.enrollment) == "completed"


async def test_promote_from_the_top_level_is_422_no_next_level(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    top = await _enroll(
        registrar,
        student=await _student(registrar),
        year=placement.year,
        level=placement.second,
    )

    response = await registrar.post(
        STATUS_EVENTS_URL,
        json={
            "student_id": top["student_id"],
            "school_year_id": placement.year["id"],
            "decision": "promoted",
        },
    )

    assert response.status_code == 422, response.text
    assert problem(response)["code"] == "no_next_level"
    assert await _enrollment_status(registrar, top) == "enrolled"


async def test_retain_repeats_the_level_and_completes_the_enrollment(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
    )

    assert body["from_level_id"] == placement.first["id"]
    assert body["to_level_id"] == placement.first["id"]
    assert body["to_level_name"] == placement.first["name"]
    assert await _enrollment_status(registrar, placement.enrollment) == "completed"

    # Retention is not graduation: the same level is available the following year.
    next_year = await _year(admin, NEXT_WINDOW)
    again = await _enroll(
        registrar,
        student=placement.student,
        year=next_year,
        level=placement.first,
        enrollment_date=_inside(NEXT_WINDOW),
    )
    assert again["status"] == "enrolled"
    assert again["level_id"] == placement.first["id"]


async def test_graduate_leaves_no_to_level_and_completes_the_enrollment(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="graduated",
    )

    assert body["from_level_id"] == placement.first["id"]
    assert body["to_level_id"] is None
    assert body["to_level_name"] is None
    assert await _enrollment_status(registrar, placement.enrollment) == "completed"


async def test_a_graduated_student_cannot_enroll_again(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="graduated",
    )
    next_year = await _year(admin, NEXT_WINDOW)

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": placement.student["id"],
            "school_year_id": next_year["id"],
            "level_id": placement.first["id"],
            "enrollment_date": _inside(NEXT_WINDOW).isoformat(),
        },
    )

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "student_graduated"
    # Nothing was created: no enrollment row for the later year.
    listed = await registrar.get(ENROLLMENTS_URL, params={"school_year_id": next_year["id"]})
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 0


async def test_allow_graduated_bypasses_the_guard_and_is_audited(auth_client, audit_rows):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="graduated",
    )
    next_year = await _year(admin, NEXT_WINDOW)

    response = await registrar.post(
        ENROLLMENTS_URL,
        json={
            "student_id": placement.student["id"],
            "school_year_id": next_year["id"],
            "level_id": placement.first["id"],
            "enrollment_date": _inside(NEXT_WINDOW).isoformat(),
            "allow_graduated": True,
        },
    )

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["status"] == "enrolled"

    rows = [
        row
        for row in await audit_rows()
        if row.action == "enrollment.created" and row.entity_id == created["id"]
    ]
    assert len(rows) == 1
    assert json.loads(rows[0].after_json)["graduated_override"] is True


async def test_a_normal_enrollment_is_not_marked_as_a_graduation_override(auth_client, audit_rows):
    """The flag only leaves a trace when it actually suppressed the guard."""
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    rows = [
        row
        for row in await audit_rows()
        if row.action == "enrollment.created" and row.entity_id == placement.enrollment["id"]
    ]
    assert len(rows) == 1
    assert "graduated_override" not in json.loads(rows[0].after_json)


async def test_transfer_out_marks_the_enrollment_transferred_out(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="transferred_out",
        notes="moved to another school",
    )

    assert body["from_level_id"] == placement.first["id"]
    assert body["to_level_id"] is None
    assert body["notes"] == "moved to another school"
    assert await _enrollment_status(registrar, placement.enrollment) == "transferred_out"


async def test_transfer_in_records_the_level_without_changing_the_enrollment(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="transferred_in",
    )

    assert body["from_level_id"] is None
    assert body["from_level_name"] is None
    # Taken from the year's enrollment, because the body cannot supply it.
    assert body["to_level_id"] == placement.first["id"]
    assert body["to_level_name"] == placement.first["name"]
    assert await _enrollment_status(registrar, placement.enrollment) == "enrolled"


async def test_a_decision_for_a_year_without_an_enrollment_is_422_no_enrollment(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin, CURRENT_WINDOW)
    student = await _student(registrar)

    body = await _rejected(
        registrar,
        422,
        student_id=student["id"],
        school_year_id=year["id"],
        decision="promoted",
    )

    assert body["code"] == "no_enrollment"


async def test_a_second_decision_in_the_same_year_is_409_already_decided(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    payload = {
        "student_id": placement.student["id"],
        "school_year_id": placement.year["id"],
        "decision": "retained",
    }
    await _decide(registrar, **payload)

    body = await _rejected(registrar, 409, **payload)

    assert body["code"] == "already_decided"
    listed = await registrar.get(STATUS_EVENTS_URL, params={"student_id": placement.student["id"]})
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1


async def test_a_decision_on_a_dropped_enrollment_is_409_and_writes_no_event(auth_client):
    """The state machine governs the side effect; it is never forced."""
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{placement.enrollment['id']}/status", json={"status": "dropped"}
    )
    assert dropped.status_code == 200, dropped.text

    response = await registrar.post(
        STATUS_EVENTS_URL,
        json={
            "student_id": placement.student["id"],
            "school_year_id": placement.year["id"],
            "decision": "promoted",
        },
    )

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "invalid_transition"
    listed = await registrar.get(STATUS_EVENTS_URL, params={"student_id": placement.student["id"]})
    assert listed.json()["total"] == 0


async def test_effective_date_defaults_to_today(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
    )

    assert body["effective_date"] == settings.today().isoformat()


@pytest.mark.parametrize("offset", [-1, 1])
async def test_an_effective_date_outside_the_school_year_is_422(auth_client, offset: int):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    edge = CURRENT_WINDOW[0] if offset < 0 else CURRENT_WINDOW[1]
    outside = edge + dt.timedelta(days=offset)

    body = await _rejected(
        registrar,
        422,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
        effective_date=outside.isoformat(),
    )

    assert body["code"] == "date_outside_year"


async def test_supplied_from_and_to_levels_are_ignored(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="promoted",
        from_level_id=placement.second["id"],
        to_level_id=placement.first["id"],
    )

    # Derived from the enrollment and the level ladder, not from the request.
    assert body["from_level_id"] == placement.first["id"]
    assert body["to_level_id"] == placement.second["id"]


async def test_decided_by_is_the_actor_and_never_client_supplied(auth_client):
    admin = await _admin(auth_client)
    registrar, actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    body = await _rejected(
        registrar,
        422,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
        decided_by=999999,
    )
    assert any(entry["loc"] == ["body", "decided_by"] for entry in body["errors"]), body

    created = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
    )
    assert created["decided_by"] == actor.id
    assert created["decided_by_name"] == actor.full_name


async def test_an_unknown_student_is_404_student_not_found(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    year = await _year(admin, CURRENT_WINDOW)

    response = await registrar.post(
        STATUS_EVENTS_URL,
        json={"student_id": 987654, "school_year_id": year["id"], "decision": "retained"},
    )

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "student_not_found"


async def test_an_unknown_school_year_is_422_school_year_not_found(auth_client):
    registrar, _actor = await _registrar(auth_client)
    student = await _student(registrar)

    body = await _rejected(
        registrar,
        422,
        student_id=student["id"],
        school_year_id=987654,
        decision="retained",
    )

    assert body["code"] == "school_year_not_found"


@pytest.mark.parametrize("decision", ["expelled", "promote", ""])
async def test_an_unknown_decision_value_is_422(auth_client, decision: str):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    response = await registrar.post(
        STATUS_EVENTS_URL,
        json={
            "student_id": placement.student["id"],
            "school_year_id": placement.year["id"],
            "decision": decision,
        },
    )

    assert response.status_code == 422, response.text
    problem(response)


# -------------------------------------------------------------------- reads ---
async def test_list_filters_return_the_page_envelope(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    created = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
    )

    everything = await registrar.get(STATUS_EVENTS_URL)
    assert everything.status_code == 200, everything.text
    body = everything.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 1
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["items"][0] == created

    for filters, expected in (
        ({"student_id": placement.student["id"]}, 1),
        ({"school_year_id": placement.year["id"]}, 1),
        ({"decision": "retained"}, 1),
        ({"decision": "graduated"}, 0),
        ({"student_id": 999999}, 0),
    ):
        response = await registrar.get(STATUS_EVENTS_URL, params=filters)
        assert response.status_code == 200, response.text
        assert response.json()["total"] == expected, filters


async def test_history_is_ordered_by_year_ascending(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar, window=PREVIOUS_WINDOW)
    current_year = await _year(admin, CURRENT_WINDOW)
    await _enroll(registrar, student=placement.student, year=current_year, level=placement.second)
    # Recorded out of order on purpose: the later year first, so ``id`` order and
    # year order disagree and an ``ORDER BY id`` regression cannot pass.
    current_event = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=current_year["id"],
        decision="retained",
    )
    previous_event = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
        effective_date=placement.year["start_date"],
    )

    response = await registrar.get(
        f"{STATUS_EVENTS_URL}/students/{placement.student['id']}/history"
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["total"] == 2
    assert [item["id"] for item in body["items"]] == [previous_event["id"], current_event["id"]]
    assert [item["school_year_id"] for item in body["items"]] == [
        placement.year["id"],
        current_year["id"],
    ]


async def test_history_of_an_unknown_student_is_404(auth_client):
    registrar, _actor = await _registrar(auth_client)

    response = await registrar.get(f"{STATUS_EVENTS_URL}/students/999999/history")

    assert response.status_code == 404, response.text
    assert problem(response)["code"] == "student_not_found"


async def test_reads_are_gated_and_accounting_is_forbidden(auth_client):
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)
    event = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="retained",
    )
    accounting = await auth_client("accounting")
    urls = (
        (STATUS_EVENTS_URL, {"student_id": placement.student["id"]}),
        (f"{STATUS_EVENTS_URL}/students/{placement.student['id']}/history", None),
    )

    for url, params in urls:
        denied = await accounting.get(url, params=params)
        assert denied.status_code == 403, denied.text
        allowed = await admin.get(url, params=params)
        assert allowed.status_code == 200, allowed.text

    # Reads are shared; the write is the registrar's, as in F13.
    admin_write = await admin.post(
        STATUS_EVENTS_URL,
        json={
            "student_id": placement.student["id"],
            "school_year_id": placement.year["id"],
            "decision": "retained",
        },
    )
    assert admin_write.status_code == 403, admin_write.text
    accounting_write = await accounting.post(
        STATUS_EVENTS_URL,
        json={
            "student_id": placement.student["id"],
            "school_year_id": placement.year["id"],
            "decision": "retained",
        },
    )
    assert accounting_write.status_code == 403, accounting_write.text
    assert event["id"]


async def test_an_anonymous_read_is_401(anon_client):
    response = await anon_client.get(STATUS_EVENTS_URL)

    assert response.status_code == 401, response.text
    problem(response)


async def test_an_id_outside_the_sqlite_range_is_422(auth_client):
    registrar, _actor = await _registrar(auth_client)
    too_big = 2**63
    too_small = -(2**63) - 1

    listing = await registrar.get(STATUS_EVENTS_URL, params={"student_id": too_big})
    assert listing.status_code == 422, listing.text

    history = await registrar.get(f"{STATUS_EVENTS_URL}/students/{too_small}/history")
    assert history.status_code == 422, history.text

    write = await registrar.post(
        STATUS_EVENTS_URL,
        json={"student_id": too_big, "school_year_id": 1, "decision": "retained"},
    )
    assert write.status_code == 422, write.text


async def test_promote_maps_by_ordinal_not_by_level_id(auth_client):
    """The next rung is ``ordinal + 1`` even when the ids point somewhere else."""
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    base = 1000 + 10 * int(_suffix())
    # Created in reverse rung order, so ``second`` carries the *lower* id.
    second = await _level(admin, ordinal=base + 1)
    first = await _level(admin, ordinal=base)
    # Occupies ``first.id + 1``: an id-based derivation lands here instead.
    decoy = await _level(admin, ordinal=base + 7)
    year = await _year(admin, CURRENT_WINDOW)
    student = await _student(registrar)
    await _enroll(registrar, student=student, year=year, level=first)

    body = await _decide(
        registrar,
        student_id=student["id"],
        school_year_id=year["id"],
        decision="promoted",
    )

    assert body["to_level_id"] == second["id"]
    assert body["to_level_id"] != decoy["id"]


async def test_a_graduated_student_cannot_be_reactivated_by_a_status_change(auth_client):
    """The guard is not only on create: the status route is the same door."""
    admin = await _admin(auth_client)
    registrar, _actor = await _registrar(auth_client)
    placement = await _place(admin, registrar, window=PREVIOUS_WINDOW)
    dropped = await registrar.post(
        f"{ENROLLMENTS_URL}/{placement.enrollment['id']}/status", json={"status": "dropped"}
    )
    assert dropped.status_code == 200, dropped.text
    current_year = await _year(admin, CURRENT_WINDOW)
    await _enroll(registrar, student=placement.student, year=current_year, level=placement.second)
    await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=current_year["id"],
        decision="graduated",
    )

    response = await registrar.post(
        f"{ENROLLMENTS_URL}/{placement.enrollment['id']}/status", json={"status": "enrolled"}
    )

    assert response.status_code == 409, response.text
    assert problem(response)["code"] == "student_graduated"


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
async def test_the_collection_rejects_every_mutating_verb(auth_client, method: str):
    """Append-only is enforced by the absence of any edit or delete route."""
    registrar, _actor = await _registrar(auth_client)

    response = await getattr(registrar, method)(STATUS_EVENTS_URL)

    assert response.status_code == 405, response.text


# -------------------------------------------------------------------- audit ---
async def test_a_decision_writes_one_progression_audit_row_naming_actor_and_decision(
    auth_client, audit_rows
):
    admin = await _admin(auth_client)
    registrar, actor = await _registrar(auth_client)
    placement = await _place(admin, registrar)

    event = await _decide(
        registrar,
        student_id=placement.student["id"],
        school_year_id=placement.year["id"],
        decision="promoted",
        notes="passed all subjects",
    )

    rows = [row for row in await audit_rows() if row.action == AUDIT_ACTION]
    assert len(rows) == 1
    assert rows[0].actor_user_id == actor.id
    assert rows[0].entity_type == "status_event"
    assert rows[0].entity_id == event["id"]
    assert rows[0].before_json is None
    payload = json.loads(rows[0].after_json)
    assert payload["decision"] == "promoted"
    assert payload["student_id"] == placement.student["id"]
    assert payload["school_year_id"] == placement.year["id"]
    assert payload["to_level_id"] == placement.second["id"]

    # The enrollment change is audited too, by F10's own action, in the same
    # transaction: one decision never moves a status silently.
    status_rows = [row for row in await audit_rows() if row.action == ENROLLMENT_AUDIT_ACTION]
    assert len(status_rows) == 1
    assert status_rows[0].entity_id == placement.enrollment["id"]
