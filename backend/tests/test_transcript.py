"""F16 · Transcripts — the contract's tests.

The transcript is a **derived** read model: nothing is stored, so every test
starts from rows the seed wrote directly and ends at the HTTP response. Nothing
here imports ``app.schemas.transcript`` or ``app.services.transcript_service``,
which is deliberate: with the implementation absent the suite must fail
*behaviourally* (a 404 from the F01 stub router) rather than as an
``ImportError`` at collection.

The seed is built to break the three implementations that look right and are
not:

* one student (``fay``) holds two enrollment rows in the same year — a dropped
  one that carries the grade and a later enrolled one that does not — so an
  implementation that keys grades by school year instead of by enrollment leaks
  one row's results into the other's;
* one enrollment row (``kai``'s) has no section, so an implementation that
  invents a placeholder label is caught;
* one student (``lea``) has a status event with no enrollment, so dropping the
  year or reading its level from the decision is caught.

``ivan``'s grades are 80.00 and 80.01: the mean is 80.005, which is 80.01 half-up
and 80.00 half-even, so the rounding rule is falsifiable rather than incidental.

Three insert orders oppose the order the contract requires, so an implementation
that sorts by a surrogate id cannot pass: the school years are inserted
newest-first (their ids run opposite to ``start_date``), the subjects are
inserted with the lowest id on the last code (``PE`` < ``MATH`` < ``ENG`` while
the required order is ``ENG``, ``MATH``, ``PE``), and ``ana``'s grades are
written in ``PE``, ``MATH``, ``ENG`` order.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

import pytest
from app.models.enrollment import Enrollment
from app.models.grade import Grade
from app.models.level import Level
from app.models.school_year import SchoolYear
from app.models.section import Section
from app.models.status_event import StatusEvent
from app.models.student import Student
from app.models.subject import Subject
from sqlalchemy import event, text

BASE = "/api/v1"

TRANSCRIPT_KEYS = {"student", "years", "overall_status", "generated_at"}
STUDENT_KEYS = {"id", "student_no", "full_name", "sex", "birth_date"}
YEAR_KEYS = {
    "school_year_id",
    "school_year_name",
    "level_id",
    "level_name",
    "section_id",
    "section_name",
    "enrollment_status",
    "subjects",
    "average",
    "decision",
    "decision_date",
    "decision_notes",
}
SUBJECT_KEYS = {"subject_id", "code", "name", "grade", "remarks"}

# Each year's window, used for enrollment and decision dates inside it.
Y1_START = dt.date(2019, 6, 3)
Y2_START = dt.date(2020, 6, 1)
Y3_START = dt.date(2021, 6, 1)


def problem(response) -> dict:
    """Assert the RFC 7807 content type and return the parsed body."""
    assert response.headers["content-type"].startswith("application/problem+json"), response.text
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], body
    return body


def years_by_name(body: dict) -> dict[str, dict]:
    """Index the years by school-year name, so a test names a year not an index."""
    return {year["school_year_name"]: year for year in body["years"]}


# ------------------------------------------------------------------- seed ---
@dataclass(slots=True)
class Seed:
    """The fixture's rows, so a test can name one instead of re-deriving an id."""

    y1: SchoolYear
    y2: SchoolYear
    y3: SchoolYear
    kinder: Level
    grade1: Level
    eng: Subject
    math: Subject
    pe: Subject
    ana: Student
    ben: Student
    cara: Student
    dan: Student
    eva: Student
    fay: Student
    gus: Student
    hana: Student
    ivan: Student
    jade: Student
    kai: Student
    lea: Student
    liam: Student


@pytest.fixture
async def seed(session_factory) -> Seed:
    y1 = SchoolYear(
        name="2019-2020",
        start_date=Y1_START,
        end_date=dt.date(2020, 3, 31),
        is_active=False,
    )
    y2 = SchoolYear(
        name="2020-2021",
        start_date=Y2_START,
        end_date=dt.date(2021, 3, 31),
        is_active=False,
    )
    y3 = SchoolYear(
        name="2021-2022",
        start_date=Y3_START,
        end_date=dt.date(2022, 3, 31),
        is_active=True,
    )

    kinder = Level(name="Kinder", code="K", stage="primary", ordinal=0)
    grade1 = Level(name="Grade 1", code="G1", stage="primary", ordinal=1)

    # Inserted PE, MATH, ENG: ids run PE < MATH < ENG while subject-code order
    # is ENG < MATH < PE, so an implementation ordering by id cannot pass.
    pe = Subject(code="PE", name="Physical Education")
    math = Subject(code="MATH", name="Mathematics")
    eng = Subject(code="ENG", name="English")

    ana = Student(
        student_no="2019-0001",
        first_name="Ana",
        last_name="Abad",
        sex="female",
        birth_date=dt.date(2012, 3, 4),
    )
    ben = Student(
        student_no="2019-0002",
        first_name="Ben",
        last_name="Bautista",
        sex="male",
        birth_date=dt.date(2012, 5, 6),
    )
    cara = Student(
        student_no="2019-0003",
        first_name="Cara",
        last_name="Cruz",
        sex="female",
        birth_date=dt.date(2011, 7, 8),
    )
    dan = Student(
        student_no="2019-0004",
        first_name="Dan",
        last_name="Diaz",
        sex="male",
        birth_date=dt.date(2011, 9, 10),
    )
    eva = Student(
        student_no="2019-0005",
        first_name="Eva",
        last_name="Enriquez",
        sex="female",
        birth_date=dt.date(2011, 11, 12),
    )
    fay = Student(
        student_no="2019-0006",
        first_name="Fay",
        last_name="Flores",
        sex="female",
        birth_date=dt.date(2012, 1, 14),
    )
    gus = Student(
        student_no="2019-0007",
        first_name="Gus",
        last_name="Garcia",
        sex="male",
        birth_date=dt.date(2012, 2, 16),
    )
    hana = Student(
        student_no="2019-0008",
        first_name="Hana",
        last_name="Hernandez",
        sex="female",
        birth_date=dt.date(2010, 4, 18),
        is_active=False,
    )
    ivan = Student(
        student_no="2019-0009",
        first_name="Ivan",
        last_name="Iglesias",
        sex="male",
        birth_date=dt.date(2012, 6, 20),
    )
    jade = Student(
        student_no="2019-0010",
        first_name="Jade",
        last_name="Jimenez",
        sex="female",
        birth_date=dt.date(2012, 8, 22),
    )
    kai = Student(
        student_no="2019-0011",
        first_name="Kai",
        last_name="Kang",
        sex="male",
        birth_date=dt.date(2012, 10, 24),
    )
    lea = Student(
        student_no="2019-0012",
        first_name="Lea",
        last_name="Lopez",
        sex="female",
        birth_date=dt.date(2012, 12, 26),
    )
    liam = Student(
        student_no="2019-0013",
        first_name="Liam",
        last_name="Lim",
        sex="male",
        birth_date=dt.date(2011, 2, 28),
    )

    async with session_factory() as db:
        # Newest year first on purpose: the ids run opposite to start_date.
        db.add_all([y3, y1, y2, kinder, grade1, pe, math, eng])
        await db.flush()

        k_a = Section(school_year_id=y1.id, level_id=kinder.id, name="K-A")
        g1_y1 = Section(school_year_id=y1.id, level_id=grade1.id, name="G1-A")
        g1_y2 = Section(school_year_id=y2.id, level_id=grade1.id, name="G1-A")
        g1_y3 = Section(school_year_id=y3.id, level_id=grade1.id, name="G1-A")
        db.add_all([k_a, g1_y1, g1_y2, g1_y3])
        db.add_all(
            [
                ana,
                ben,
                cara,
                dan,
                eva,
                fay,
                gus,
                hana,
                ivan,
                jade,
                kai,
                lea,
                liam,
            ]
        )
        await db.flush()

        ana_y1 = Enrollment(
            student_id=ana.id,
            school_year_id=y1.id,
            level_id=kinder.id,
            section_id=k_a.id,
            status="completed",
            enrollment_date=Y1_START,
        )
        ana_y2 = Enrollment(
            student_id=ana.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="completed",
            enrollment_date=Y2_START,
        )
        ana_y3 = Enrollment(
            student_id=ana.id,
            school_year_id=y3.id,
            level_id=grade1.id,
            section_id=g1_y3.id,
            status="enrolled",
            enrollment_date=Y3_START,
        )
        # Ben was retained: the same level twice. The later year's row is
        # inserted first, so only a start_date ordering can pass.
        ben_y2 = Enrollment(
            student_id=ben.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="completed",
            enrollment_date=Y2_START,
        )
        ben_y1 = Enrollment(
            student_id=ben.id,
            school_year_id=y1.id,
            level_id=grade1.id,
            section_id=g1_y1.id,
            status="completed",
            enrollment_date=Y1_START,
        )
        cara_y2 = Enrollment(
            student_id=cara.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="enrolled",
            enrollment_date=Y2_START,
        )
        dan_y1 = Enrollment(
            student_id=dan.id,
            school_year_id=y1.id,
            level_id=kinder.id,
            section_id=k_a.id,
            status="completed",
            enrollment_date=Y1_START,
        )
        dan_y2 = Enrollment(
            student_id=dan.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="completed",
            enrollment_date=Y2_START,
        )
        eva_y1 = Enrollment(
            student_id=eva.id,
            school_year_id=y1.id,
            level_id=kinder.id,
            section_id=k_a.id,
            status="completed",
            enrollment_date=Y1_START,
        )
        eva_y2 = Enrollment(
            student_id=eva.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="transferred_out",
            enrollment_date=Y2_START,
        )
        # Fay dropped, then re-enrolled in the same year. The dropped row holds
        # the only grade, so a year-keyed grade query leaks it into the other.
        fay_dropped = Enrollment(
            student_id=fay.id,
            school_year_id=y1.id,
            level_id=grade1.id,
            section_id=g1_y1.id,
            status="dropped",
            enrollment_date=Y1_START,
        )
        fay_enrolled = Enrollment(
            student_id=fay.id,
            school_year_id=y1.id,
            level_id=grade1.id,
            section_id=g1_y1.id,
            status="enrolled",
            enrollment_date=Y1_START + dt.timedelta(days=90),
        )
        hana_y2 = Enrollment(
            student_id=hana.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="enrolled",
            enrollment_date=Y2_START,
        )
        ivan_y1 = Enrollment(
            student_id=ivan.id,
            school_year_id=y1.id,
            level_id=grade1.id,
            section_id=g1_y1.id,
            status="completed",
            enrollment_date=Y1_START,
        )
        jade_y1 = Enrollment(
            student_id=jade.id,
            school_year_id=y1.id,
            level_id=grade1.id,
            section_id=g1_y1.id,
            status="completed",
            enrollment_date=Y1_START,
        )
        jade_y2 = Enrollment(
            student_id=jade.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="completed",
            enrollment_date=Y2_START,
        )
        # Unplaced: an enrollment with no section yet.
        kai_y1 = Enrollment(
            student_id=kai.id,
            school_year_id=y1.id,
            level_id=grade1.id,
            section_id=None,
            status="enrolled",
            enrollment_date=Y1_START,
        )
        # Graduated in Y1, then a transfer record in Y2: rule 1 must win.
        liam_y1 = Enrollment(
            student_id=liam.id,
            school_year_id=y1.id,
            level_id=kinder.id,
            section_id=k_a.id,
            status="completed",
            enrollment_date=Y1_START,
        )
        liam_y2 = Enrollment(
            student_id=liam.id,
            school_year_id=y2.id,
            level_id=grade1.id,
            section_id=g1_y2.id,
            status="transferred_out",
            enrollment_date=Y2_START,
        )
        db.add_all(
            [
                ana_y1,
                ana_y2,
                ana_y3,
                ben_y2,
                ben_y1,
                cara_y2,
                dan_y1,
                dan_y2,
                eva_y1,
                eva_y2,
                fay_dropped,
                fay_enrolled,
                hana_y2,
                ivan_y1,
                jade_y1,
                jade_y2,
                kai_y1,
                liam_y1,
                liam_y2,
            ]
        )
        await db.flush()

        db.add_all(
            [
                Grade(
                    enrollment_id=ana_y1.id,
                    subject_id=pe.id,
                    school_year_id=y1.id,
                    grade=Decimal("100.00"),
                    remarks="passed",
                ),
                Grade(
                    enrollment_id=ana_y1.id,
                    subject_id=math.id,
                    school_year_id=y1.id,
                    grade=Decimal("90.00"),
                    remarks="passed",
                ),
                Grade(
                    enrollment_id=ana_y1.id,
                    subject_id=eng.id,
                    school_year_id=y1.id,
                    grade=Decimal("80.00"),
                    remarks="passed",
                ),
                Grade(
                    enrollment_id=fay_dropped.id,
                    subject_id=math.id,
                    school_year_id=y1.id,
                    grade=Decimal("85.00"),
                    remarks="passed",
                ),
                Grade(
                    enrollment_id=ivan_y1.id,
                    subject_id=eng.id,
                    school_year_id=y1.id,
                    grade=Decimal("80.00"),
                    remarks="passed",
                ),
                Grade(
                    enrollment_id=ivan_y1.id,
                    subject_id=math.id,
                    school_year_id=y1.id,
                    grade=Decimal("80.01"),
                    remarks="passed",
                ),
                Grade(
                    enrollment_id=jade_y1.id,
                    subject_id=math.id,
                    school_year_id=y1.id,
                    grade=Decimal("70.00"),
                    remarks="incomplete",
                ),
                Grade(
                    enrollment_id=jade_y2.id,
                    subject_id=math.id,
                    school_year_id=y2.id,
                    grade=Decimal("70.00"),
                    remarks="incomplete",
                ),
                Grade(
                    enrollment_id=jade_y2.id,
                    subject_id=eng.id,
                    school_year_id=y2.id,
                    grade=Decimal("88.50"),
                    remarks="passed",
                ),
            ]
        )
        db.add_all(
            [
                StatusEvent(
                    student_id=ana.id,
                    school_year_id=y1.id,
                    decision="promoted",
                    from_level_id=kinder.id,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2020, 3, 20),
                    notes="Promoted to Grade 1",
                ),
                StatusEvent(
                    student_id=ana.id,
                    school_year_id=y2.id,
                    decision="promoted",
                    from_level_id=grade1.id,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2021, 3, 20),
                ),
                StatusEvent(
                    student_id=ben.id,
                    school_year_id=y1.id,
                    decision="retained",
                    from_level_id=grade1.id,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2020, 3, 20),
                ),
                StatusEvent(
                    student_id=ben.id,
                    school_year_id=y2.id,
                    decision="retained",
                    from_level_id=grade1.id,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2021, 3, 20),
                ),
                StatusEvent(
                    student_id=cara.id,
                    school_year_id=y2.id,
                    decision="transferred_in",
                    from_level_id=None,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2020, 6, 5),
                ),
                StatusEvent(
                    student_id=dan.id,
                    school_year_id=y1.id,
                    decision="promoted",
                    from_level_id=kinder.id,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2020, 3, 20),
                ),
                StatusEvent(
                    student_id=dan.id,
                    school_year_id=y2.id,
                    decision="graduated",
                    from_level_id=grade1.id,
                    to_level_id=None,
                    effective_date=dt.date(2021, 3, 20),
                    notes="Completed the programme",
                ),
                StatusEvent(
                    student_id=eva.id,
                    school_year_id=y1.id,
                    decision="promoted",
                    from_level_id=kinder.id,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2020, 3, 20),
                ),
                StatusEvent(
                    student_id=eva.id,
                    school_year_id=y2.id,
                    decision="transferred_out",
                    from_level_id=grade1.id,
                    to_level_id=None,
                    effective_date=dt.date(2020, 8, 3),
                ),
                StatusEvent(
                    student_id=lea.id,
                    school_year_id=y3.id,
                    decision="transferred_in",
                    from_level_id=None,
                    to_level_id=grade1.id,
                    effective_date=dt.date(2021, 6, 4),
                ),
                StatusEvent(
                    student_id=liam.id,
                    school_year_id=y1.id,
                    decision="graduated",
                    from_level_id=kinder.id,
                    to_level_id=None,
                    effective_date=dt.date(2020, 3, 20),
                ),
                StatusEvent(
                    student_id=liam.id,
                    school_year_id=y2.id,
                    decision="transferred_out",
                    from_level_id=grade1.id,
                    to_level_id=None,
                    effective_date=dt.date(2020, 7, 1),
                ),
            ]
        )
        await db.commit()

    return Seed(
        y1=y1,
        y2=y2,
        y3=y3,
        kinder=kinder,
        grade1=grade1,
        eng=eng,
        math=math,
        pe=pe,
        ana=ana,
        ben=ben,
        cara=cara,
        dan=dan,
        eva=eva,
        fay=fay,
        gus=gus,
        hana=hana,
        ivan=ivan,
        jade=jade,
        kai=kai,
        lea=lea,
        liam=liam,
    )


# --------------------------------------------------------------- statement ---
class StatementLog:
    """Every SQL statement the sync engine executes inside the context."""

    def __init__(self, engine) -> None:
        self._engine = engine
        self.statements: list[str] = []

    def _before(self, conn, cursor, statement, parameters, context, executemany) -> None:
        self.statements.append(statement)

    def __enter__(self) -> StatementLog:
        # PRAGMA/statement listeners must attach to the sync engine (trap #1).
        event.listen(self._engine.sync_engine, "before_cursor_execute", self._before)
        return self

    def __exit__(self, *exc_info: object) -> None:
        event.remove(self._engine.sync_engine, "before_cursor_execute", self._before)

    def reset(self) -> None:
        self.statements.clear()

    @property
    def selects(self) -> list[str]:
        return [s for s in self.statements if s.lstrip().upper().startswith("SELECT")]


# ------------------------------------------------------------------ shape ---
async def test_the_response_has_exactly_the_contract_keys(seed, auth_client):
    client = await auth_client("registrar")
    response = await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == TRANSCRIPT_KEYS
    assert len(body["years"]) == 3
    for year in body["years"]:
        assert set(year) == YEAR_KEYS
        for subject in year["subjects"]:
            assert set(subject) == SUBJECT_KEYS


async def test_the_student_block_is_exactly_the_contract_fields(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()

    student = body["student"]
    assert set(student) == STUDENT_KEYS
    assert student["id"] == seed.ana.id
    assert student["student_no"] == "2019-0001"
    assert student["full_name"] == "Ana Abad"
    assert student["sex"] == "female"
    assert student["birth_date"] == "2012-03-04"
    # The contract's student block is the five fields; nothing else leaks.
    assert "address" not in student
    assert "guardian_contact" not in student
    assert "is_active" not in student


async def test_an_unknown_student_is_404_student_not_found(seed, auth_client):
    client = await auth_client("registrar")
    response = await client.get(f"{BASE}/transcripts/students/999999")

    assert response.status_code == 404
    assert problem(response)["code"] == "student_not_found"


async def test_an_anonymous_read_is_401(seed, anon_client):
    response = await anon_client.get(f"{BASE}/transcripts/students/{seed.ana.id}")

    assert response.status_code == 401
    assert problem(response)["code"] == "not_authenticated"


@pytest.mark.parametrize("student_id", [2**63, -(2**63) - 1])
async def test_an_id_outside_the_sqlite_range_is_422(seed, auth_client, student_id):
    client = await auth_client("registrar")
    response = await client.get(f"{BASE}/transcripts/students/{student_id}")

    assert response.status_code == 422, response.text
    problem(response)


async def test_a_transcript_read_writes_no_audit_row(seed, auth_client, audit_rows):
    client = await auth_client("registrar")
    before = await audit_rows()

    response = await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")

    assert response.status_code == 200
    assert len(await audit_rows()) == len(before)


async def test_the_payload_carries_no_password_or_ledger_field(seed, auth_client):
    client = await auth_client("registrar")
    response = await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")

    assert response.status_code == 200, response.text
    text_body = str(response.json()).lower()
    for forbidden in ("password", "ledger", "balance", "amount_minor", "currency", "token"):
        assert forbidden not in text_body, forbidden


async def test_generated_at_is_the_moment_of_the_read(seed, auth_client, freeze_time):
    client = await auth_client("registrar")

    with freeze_time("2026-01-02 03:04:05"):
        response = await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")

    assert response.status_code == 200
    stamp = response.json()["generated_at"]
    parsed = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    assert parsed.utcoffset() == dt.timedelta(0)
    assert parsed == dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC)


@pytest.mark.parametrize("role", ["administrator", "registrar", "accounting"])
async def test_all_three_staff_roles_can_read(seed, auth_client, role):
    client = await auth_client(role)
    response = await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")

    assert response.status_code == 200, response.text
    assert response.json()["student"]["id"] == seed.ana.id


async def test_a_student_with_no_enrollments_is_200_no_record(seed, auth_client):
    client = await auth_client("registrar")
    response = await client.get(f"{BASE}/transcripts/students/{seed.gus.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["years"] == []
    assert body["overall_status"] == "no_record"
    assert body["student"]["student_no"] == "2019-0007"


async def test_no_transcripts_table_exists(seed, session):
    names = {
        row[0]
        for row in (
            await session.execute(text("select name from sqlite_master where type='table'"))
        ).all()
    }
    assert "transcripts" not in names


async def test_two_reads_agree_except_for_generated_at(seed, auth_client):
    client = await auth_client("registrar")
    first = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()
    second = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()

    for body in (first, second):
        body.pop("generated_at")
    assert first == second


# ------------------------------------------------------------------ years ---
async def test_a_three_year_student_renders_three_years_ascending(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()

    names = [year["school_year_name"] for year in body["years"]]
    assert names == ["2019-2020", "2020-2021", "2021-2022"]
    assert [year["level_name"] for year in body["years"]] == ["Kinder", "Grade 1", "Grade 1"]
    assert [year["decision"] for year in body["years"]] == ["promoted", "promoted", None]


async def test_a_year_carries_its_level_section_and_enrollment_status(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()
    year = years_by_name(body)["2019-2020"]

    assert year["school_year_id"] == seed.y1.id
    assert year["level_id"] == seed.kinder.id
    assert year["level_name"] == "Kinder"
    assert year["section_name"] == "K-A"
    assert year["enrollment_status"] == "completed"


async def test_a_retained_student_repeats_the_level_in_consecutive_years(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ben.id}")).json()

    years = years_by_name(body)
    assert list(years) == ["2019-2020", "2020-2021"]
    assert years["2019-2020"]["level_id"] == years["2020-2021"]["level_id"] == seed.grade1.id
    assert [year["decision"] for year in body["years"]] == ["retained", "retained"]


async def test_a_transferred_in_student_shows_only_the_year_recorded(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.cara.id}")).json()

    assert len(body["years"]) == 1
    assert body["years"][0]["school_year_name"] == "2020-2021"
    assert body["years"][0]["decision"] == "transferred_in"


async def test_two_enrollments_in_one_year_render_two_years_not_one(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.fay.id}")).json()

    assert len(body["years"]) == 2
    assert [year["school_year_name"] for year in body["years"]] == ["2019-2020", "2019-2020"]
    assert [year["enrollment_status"] for year in body["years"]] == ["dropped", "enrolled"]


async def test_a_dropped_enrollment_is_history_and_still_rendered(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.fay.id}")).json()

    dropped = body["years"][0]
    assert dropped["enrollment_status"] == "dropped"
    assert dropped["subjects"][0]["code"] == "MATH"


async def test_an_unplaced_section_is_null_not_a_label(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.kai.id}")).json()
    year = body["years"][0]

    assert year["section_id"] is None
    assert year["section_name"] is None


async def test_a_year_with_an_enrollment_and_no_grades_still_appears(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()
    year = years_by_name(body)["2021-2022"]

    assert year["enrollment_status"] == "enrolled"
    assert year["subjects"] == []
    assert year["average"] is None


async def test_a_deactivated_student_is_still_readable(seed, auth_client):
    client = await auth_client("registrar")
    response = await client.get(f"{BASE}/transcripts/students/{seed.hana.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["student"]["id"] == seed.hana.id
    assert "is_active" not in body["student"]
    assert len(body["years"]) == 1


# ----------------------------------------------------------------- grades ---
async def test_subjects_come_only_from_the_grades_of_that_enrollment(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.fay.id}")).json()

    dropped, enrolled = body["years"]
    assert [subject["code"] for subject in dropped["subjects"]] == ["MATH"]
    # The re-enrolled row has no grades of its own; the dropped row's must not leak.
    assert enrolled["subjects"] == []
    assert enrolled["average"] is None


async def test_subjects_are_ordered_by_code(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()

    codes = [subject["code"] for subject in years_by_name(body)["2019-2020"]["subjects"]]
    assert codes == ["ENG", "MATH", "PE"]


async def test_the_average_is_the_mean_rounded_to_two_decimals(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()

    average = years_by_name(body)["2019-2020"]["average"]
    assert average == 90.0
    assert Decimal(str(average)) == Decimal("90.00")


async def test_an_incomplete_grade_is_listed_but_excluded_from_the_average(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.jade.id}")).json()
    year = years_by_name(body)["2020-2021"]

    remarks = {subject["code"]: subject["remarks"] for subject in year["subjects"]}
    assert remarks == {"ENG": "passed", "MATH": "incomplete"}
    assert Decimal(str(year["average"])) == Decimal("88.50")


async def test_a_year_whose_only_grade_is_incomplete_has_no_average(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.jade.id}")).json()
    year = years_by_name(body)["2019-2020"]

    assert year["average"] is None
    assert [subject["remarks"] for subject in year["subjects"]] == ["incomplete"]


async def test_the_average_rounds_half_up_not_half_even(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ivan.id}")).json()

    # (80.00 + 80.01) / 2 == 80.005; half-even would give 80.00.
    assert Decimal(str(body["years"][0]["average"])) == Decimal("80.01")


async def test_the_average_and_grades_are_json_numbers(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()
    year = years_by_name(body)["2019-2020"]

    assert isinstance(year["average"], (int, float))
    assert not isinstance(year["average"], str)
    for subject in year["subjects"]:
        assert isinstance(subject["grade"], (int, float))
        assert not isinstance(subject["grade"], str)


async def test_grades_attach_to_the_enrollment_that_carries_them_not_the_year(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.fay.id}")).json()

    dropped, enrolled = body["years"]
    assert Decimal(str(dropped["average"])) == Decimal("85.00")
    assert enrolled["average"] is None


async def test_the_average_is_computed_in_python_not_by_sql_avg(seed, auth_client, engine):
    client = await auth_client("registrar")
    statements: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        response = await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)

    assert response.status_code == 200
    assert not any("avg(" in statement.lower() for statement in statements)


# ------------------------------------------------------------- decisions ---
async def test_each_year_carries_its_decision_date_and_notes(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()
    year = years_by_name(body)["2019-2020"]

    assert year["decision"] == "promoted"
    assert year["decision_date"] == "2020-03-20"
    assert year["decision_notes"] == "Promoted to Grade 1"


async def test_a_year_without_a_decision_has_a_null_decision(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()
    year = years_by_name(body)["2021-2022"]

    assert year["decision"] is None
    assert year["decision_date"] is None
    assert year["decision_notes"] is None


async def test_a_graduated_event_sets_graduated_even_though_the_enrollment_is_completed(
    seed, auth_client
):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.dan.id}")).json()

    assert body["overall_status"] == "graduated"
    # F14 writes both facts: the event says graduated, the enrollment says completed.
    assert years_by_name(body)["2020-2021"]["enrollment_status"] == "completed"


async def test_graduated_outranks_a_later_transferred_out(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.liam.id}")).json()

    assert body["overall_status"] == "graduated"


async def test_the_latest_transferred_out_event_sets_transferred_out(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.eva.id}")).json()

    assert [year["decision"] for year in body["years"]] == ["promoted", "transferred_out"]
    assert body["overall_status"] == "transferred_out"


async def test_an_enrolled_row_in_the_active_year_sets_enrolled(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")).json()

    assert body["overall_status"] == "enrolled"


async def test_an_enrolled_row_in_an_inactive_year_is_not_enrolled(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.hana.id}")).json()

    assert body["overall_status"] == "inactive"


async def test_a_completed_enrollment_alone_is_not_graduated(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.ben.id}")).json()

    assert body["overall_status"] == "inactive"


async def test_an_event_without_an_enrollment_renders_a_null_enrollment_status(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.lea.id}")).json()

    assert len(body["years"]) == 1
    year = body["years"][0]
    assert year["school_year_name"] == "2021-2022"
    assert year["enrollment_status"] is None
    assert year["level_id"] is None
    assert year["level_name"] is None
    assert year["section_id"] is None
    assert year["section_name"] is None
    assert year["decision"] == "transferred_in"


async def test_a_student_with_only_an_event_and_no_enrollment_is_no_record(seed, auth_client):
    client = await auth_client("registrar")
    body = (await client.get(f"{BASE}/transcripts/students/{seed.lea.id}")).json()

    assert body["overall_status"] == "no_record"


# --------------------------------------------------------------- querying ---
async def test_the_number_of_queries_does_not_grow_with_years(seed, auth_client, engine):
    client = await auth_client("registrar")
    log = StatementLog(engine)

    with log:
        three = await client.get(f"{BASE}/transcripts/students/{seed.ana.id}")
        three_statements = list(log.statements)
        log.reset()
        one = await client.get(f"{BASE}/transcripts/students/{seed.cara.id}")
        one_statements = list(log.statements)

    assert three.status_code == 200 and one.status_code == 200
    three_selects = [s for s in three_statements if s.lstrip().upper().startswith("SELECT")]
    one_selects = [s for s in one_statements if s.lstrip().upper().startswith("SELECT")]
    assert len(one_selects) == len(three_selects)
    assert len(three_selects) <= 8, three_selects
    assert not any("avg(" in statement.lower() for statement in one_statements)
