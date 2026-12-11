"""F15 · Reports and reconciliation exports — the contract's tests.

Every test drives the real app over HTTP and nothing imports the service module,
so a missing implementation shows up as a 404 from the F01 stub router rather
than as an ``ImportError`` at collection: the red state must be behavioural.

The seed is deliberately awkward in the three places a plausible implementation
breaks: one student holds two enrollment rows in the year (dropped, then
re-enrolled), one charge is voided by a reversal, and one adjustment is reversed
too — so a report that forgets the effective-entries rule, or joins enrollments
without collapsing them per student, produces a different number.
"""

from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass

import pytest
from app.models.enrollment import Enrollment
from app.models.ledger_entry import LedgerEntry
from app.models.level import Level
from app.models.school_year import SchoolYear
from app.models.section import Section
from app.models.student import Student
from app.models.user import User
from app.permissions import CAPABILITIES
from sqlalchemy import select, update

BASE = "/api/v1"

CSV_HEADER = (
    b"student_no,last_name,first_name,level,section,charges,payments,adjustments,balance,currency"
)


# ------------------------------------------------------------------- seed ---
@dataclass(slots=True)
class Seed:
    """The fixture's rows, so a test can name one instead of re-deriving an id."""

    year: SchoolYear
    empty_year: SchoolYear
    kinder: Level
    grade1: Level
    k_a: Section
    g1_a: Section
    g1_b: Section
    ana: Student
    ben: Student
    cara: Student
    dan: Student
    eva: Student
    accountant: User
    voided_charge_id: int


@pytest.fixture
async def seed(session_factory, user_factory) -> Seed:
    accountant = await user_factory("accounting", full_name="Rita Reyes")

    year = SchoolYear(
        name="2026-2027",
        start_date=dt.date(2026, 6, 1),
        end_date=dt.date(2027, 3, 31),
        is_active=True,
    )
    empty_year = SchoolYear(
        name="2027-2028",
        start_date=dt.date(2027, 6, 1),
        end_date=dt.date(2028, 3, 31),
        is_active=False,
    )
    kinder = Level(name="Kinder", code="K", stage="primary", ordinal=0)
    grade1 = Level(name="Grade 1", code="G1", stage="primary", ordinal=1)

    async with session_factory() as db:
        db.add_all([year, empty_year, kinder, grade1])
        await db.flush()

        k_a = Section(school_year_id=year.id, level_id=kinder.id, name="K-A")
        g1_a = Section(school_year_id=year.id, level_id=grade1.id, name="G1-A")
        g1_b = Section(school_year_id=year.id, level_id=grade1.id, name="G1-B")
        db.add_all([k_a, g1_a, g1_b])

        ana = Student(
            student_no="2026-0001",
            first_name="Ana",
            last_name="Abad",
            sex="female",
            birth_date=dt.date(2019, 3, 4),
        )
        ben = Student(
            student_no="2026-0002",
            first_name="Ben",
            last_name="Bautista",
            sex="male",
            birth_date=dt.date(2019, 5, 6),
        )
        cara = Student(
            student_no="2026-0003",
            first_name="Cara",
            last_name="Cruz",
            sex="female",
            birth_date=dt.date(2018, 7, 8),
        )
        dan = Student(
            student_no="2026-0004",
            first_name="Dan",
            last_name="Diaz",
            sex="male",
            birth_date=dt.date(2018, 9, 10),
        )
        eva = Student(
            student_no="2026-0005",
            first_name="Eva",
            last_name="Enriquez",
            sex="female",
            birth_date=dt.date(2018, 11, 12),
        )
        # Insertion order is deliberately *not* student_no order, so an
        # implementation ordering by id cannot pass the ordering tests.
        db.add_all([cara, eva, ana, dan, ben])
        await db.flush()

        db.add_all(
            [
                Enrollment(
                    student_id=ana.id,
                    school_year_id=year.id,
                    level_id=kinder.id,
                    section_id=k_a.id,
                    status="enrolled",
                    enrollment_date=dt.date(2026, 6, 2),
                ),
                Enrollment(
                    student_id=ben.id,
                    school_year_id=year.id,
                    level_id=kinder.id,
                    section_id=k_a.id,
                    status="enrolled",
                    enrollment_date=dt.date(2026, 6, 2),
                ),
                Enrollment(
                    student_id=cara.id,
                    school_year_id=year.id,
                    level_id=grade1.id,
                    section_id=g1_a.id,
                    status="enrolled",
                    enrollment_date=dt.date(2026, 6, 3),
                ),
                Enrollment(
                    student_id=dan.id,
                    school_year_id=year.id,
                    level_id=grade1.id,
                    section_id=g1_b.id,
                    status="completed",
                    enrollment_date=dt.date(2026, 6, 3),
                ),
                # Eva holds two rows for the year: the dropped placement first,
                # then the enrolled one with no section yet.
                Enrollment(
                    student_id=eva.id,
                    school_year_id=year.id,
                    level_id=grade1.id,
                    section_id=g1_b.id,
                    status="dropped",
                    enrollment_date=dt.date(2026, 6, 4),
                ),
                Enrollment(
                    student_id=eva.id,
                    school_year_id=year.id,
                    level_id=grade1.id,
                    section_id=None,
                    status="enrolled",
                    enrollment_date=dt.date(2026, 6, 20),
                ),
            ]
        )

        def entry(
            student: Student,
            entry_type: str,
            amount: int,
            description: str,
            posted_at: dt.datetime,
            **extra: object,
        ) -> LedgerEntry:
            return LedgerEntry(
                student_id=student.id,
                school_year_id=year.id,
                entry_type=entry_type,
                amount_minor=amount,
                description=description,
                posted_at=posted_at,
                **extra,
            )

        # Adjustment rows are inserted in an order that is *not* posted_at order
        # (correction first, penalty second, discount last) so an implementation
        # that sorts by id cannot pass the ordering test.
        correction = entry(
            ana,
            "adjustment",
            -250,
            "Rounding correction",
            dt.datetime(2026, 9, 1, 9, tzinfo=dt.UTC),
            adjustment_reason="correction",
        )
        penalty = entry(
            dan,
            "adjustment",
            25000,
            "Late payment penalty",
            dt.datetime(2026, 7, 1, 9, tzinfo=dt.UTC),
            adjustment_reason="penalty",
        )
        discount = entry(
            ana,
            "adjustment",
            -50000,
            "Sibling discount",
            dt.datetime(2026, 8, 1, 9, tzinfo=dt.UTC),
            adjustment_reason="discount",
            posted_by=accountant.id,
        )
        ana_tuition = entry(
            ana, "charge", 500000, "Tuition", dt.datetime(2026, 6, 2, 9, tzinfo=dt.UTC)
        )
        ana_payment = entry(
            ana, "payment", -200000, "Cash", dt.datetime(2026, 6, 10, 9, tzinfo=dt.UTC)
        )
        ben_tuition = entry(
            ben, "charge", 500000, "Tuition", dt.datetime(2026, 6, 2, 9, tzinfo=dt.UTC)
        )
        # Ben's second charge is voided: the original stays, the reversal points at it.
        ben_voided = entry(
            ben,
            "charge",
            700000,
            "Books (entered twice)",
            dt.datetime(2026, 6, 5, 9, tzinfo=dt.UTC),
        )
        cara_tuition = entry(
            cara, "charge", 450000, "Tuition", dt.datetime(2026, 6, 3, 9, tzinfo=dt.UTC)
        )
        cara_payment = entry(
            cara, "payment", -450000, "Bank transfer", dt.datetime(2026, 6, 11, 9, tzinfo=dt.UTC)
        )
        dan_tuition = entry(
            dan, "charge", 400000, "Tuition", dt.datetime(2026, 6, 3, 9, tzinfo=dt.UTC)
        )
        db.add_all(
            [
                correction,
                penalty,
                discount,
                ana_tuition,
                ana_payment,
                ben_tuition,
                ben_voided,
                cara_tuition,
                cara_payment,
                dan_tuition,
            ]
        )
        await db.flush()

        db.add_all(
            [
                entry(
                    ben,
                    "charge",
                    -700000,
                    "Reversal of the books charge",
                    dt.datetime(2026, 6, 6, 9, tzinfo=dt.UTC),
                    reversal_of_id=ben_voided.id,
                ),
                # The reversed adjustment pair must vanish from the log.
                entry(
                    cara,
                    "adjustment",
                    1000,
                    "Fee change (withdrawn)",
                    dt.datetime(2026, 6, 12, 9, tzinfo=dt.UTC),
                    adjustment_reason="correction",
                ),
            ]
        )
        await db.flush()
        cara_reversed = (
            await db.execute(
                select(LedgerEntry).where(
                    LedgerEntry.student_id == cara.id,
                    LedgerEntry.entry_type == "adjustment",
                    LedgerEntry.reversal_of_id.is_(None),
                )
            )
        ).scalar_one()
        db.add(
            entry(
                cara,
                "adjustment",
                -1000,
                "Reversal of the fee change",
                dt.datetime(2026, 6, 13, 9, tzinfo=dt.UTC),
                reversal_of_id=cara_reversed.id,
            )
        )
        await db.commit()

        return Seed(
            year=year,
            empty_year=empty_year,
            kinder=kinder,
            grade1=grade1,
            k_a=k_a,
            g1_a=g1_a,
            g1_b=g1_b,
            ana=ana,
            ben=ben,
            cara=cara,
            dan=dan,
            eva=eva,
            accountant=accountant,
            voided_charge_id=ben_voided.id,
        )


# ----------------------------------------------------------------- helpers ---
async def get_json(auth, path: str, **params: object) -> dict:
    response = await auth.get(f"{BASE}{path}", params=params or None)
    assert response.status_code == 200, f"{path}: {response.status_code} {response.text}"
    return response.json()


def by_student_no(page: dict) -> dict[str, dict]:
    return {row["student_no"]: row for row in page["rows"]}


# -------------------------------------------------------- enrollment summary ---
async def test_enrollment_summary_counts_match_the_seed(auth_client, seed) -> None:
    auth = await auth_client("registrar")
    body = await get_json(auth, "/reports/enrollment-summary", school_year_id=seed.year.id)

    assert body["school_year_id"] == seed.year.id
    assert body["school_year_name"] == "2026-2027"

    counts = {
        (row["level_name"], row["section_name"], row["status"]): row["count"]
        for row in body["rows"]
    }
    assert counts == {
        ("Kinder", "K-A", "enrolled"): 2,
        ("Grade 1", "G1-A", "enrolled"): 1,
        ("Grade 1", "G1-B", "completed"): 1,
        ("Grade 1", "G1-B", "dropped"): 1,
        ("Grade 1", "Unplaced", "enrolled"): 1,
    }
    assert all(row["level_id"] and row["level_name"] for row in body["rows"])


async def test_unplaced_students_are_grouped_under_unplaced(auth_client, seed) -> None:
    auth = await auth_client("registrar")
    body = await get_json(auth, "/reports/enrollment-summary", school_year_id=seed.year.id)

    unplaced = [row for row in body["rows"] if row["section_id"] is None]
    assert len(unplaced) == 1
    assert unplaced[0]["section_name"] == "Unplaced"
    assert unplaced[0]["level_id"] == seed.grade1.id
    assert unplaced[0]["count"] == 1


async def test_enrollment_summary_by_level_totals(auth_client, seed) -> None:
    auth = await auth_client("registrar")
    body = await get_json(auth, "/reports/enrollment-summary", school_year_id=seed.year.id)

    by_level = {row["level_name"]: row["count"] for row in body["totals"]["by_level"]}
    assert by_level == {"Kinder": 2, "Grade 1": 4}  # 4 rows; Eva's dropped one counts
    assert body["totals"]["all"] == 6
    assert body["totals"]["all"] == sum(row["count"] for row in body["rows"])
    assert [row["level_name"] for row in body["totals"]["by_level"]] == ["Kinder", "Grade 1"]


async def test_enrollment_summary_defaults_to_the_active_year(auth_client, seed) -> None:
    auth = await auth_client("registrar")
    body = await get_json(auth, "/reports/enrollment-summary")

    assert body["school_year_id"] == seed.year.id


async def test_an_empty_year_reports_no_rows(auth_client, seed) -> None:
    auth = await auth_client("registrar")
    body = await get_json(auth, "/reports/enrollment-summary", school_year_id=seed.empty_year.id)

    assert body["school_year_name"] == "2027-2028"
    assert body["rows"] == []
    assert body["totals"] == {"by_level": [], "all": 0}


async def test_an_empty_year_has_zero_totals_not_null(auth_client, seed) -> None:
    """``SUM`` over no rows is NULL; the coalesce is what keeps it an ``int``."""
    auth = await auth_client("accounting")
    page = await get_json(auth, "/reports/ledger-summary", school_year_id=seed.empty_year.id)

    assert page["rows"] == []
    assert page["total"] == 0
    assert page["totals"] == {
        "charges_minor": 0,
        "payments_minor": 0,
        "adjustments_minor": 0,
        "balance_minor": 0,
        "students": 0,
        "unbilled": 0,
    }


# ------------------------------------------------------------ ledger summary ---
async def test_ledger_summary_agrees_with_the_balance_endpoint(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    page = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page_size=100
    )
    assert page["total"] == 5 == page["totals"]["students"]

    for row in page["rows"]:
        response = await auth.get(
            f"{BASE}/ledger/students/{row['student_id']}/balance",
            params={"school_year_id": seed.year.id},
        )
        assert response.status_code == 200, response.text
        balance = response.json()
        assert row["charges_minor"] == balance["charges_minor"], row["student_no"]
        assert row["payments_minor"] == balance["payments_minor"], row["student_no"]
        assert row["adjustments_minor"] == balance["adjustments_minor"], row["student_no"]
        assert row["balance_minor"] == balance["balance_minor"], row["student_no"]
        assert row["unbilled"] == balance["unbilled"], row["student_no"]


async def test_each_row_balances_and_totals_are_the_sum_of_the_rows(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    page = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page_size=100
    )

    for row in page["rows"]:
        assert (
            row["charges_minor"] + row["payments_minor"] + row["adjustments_minor"]
            == row["balance_minor"]
        ), row["student_no"]

    totals = page["totals"]
    for key in ("charges_minor", "payments_minor", "adjustments_minor", "balance_minor"):
        assert totals[key] == sum(row[key] for row in page["rows"]), key

    assert totals["charges_minor"] == 1_850_000
    assert totals["payments_minor"] == -650_000
    assert totals["adjustments_minor"] == -25_250
    assert totals["balance_minor"] == 1_174_750


async def test_a_voided_charge_is_excluded_from_every_figure(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    page = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page_size=100
    )
    rows = by_student_no(page)

    # Ben's 700,000 charge was reversed: counting the original would report
    # 1,200,000; counting the reversal row too would report -200,000.
    assert rows["2026-0002"]["charges_minor"] == 500_000
    assert rows["2026-0002"]["balance_minor"] == 500_000
    assert page["totals"]["charges_minor"] == 1_850_000

    journal = await auth.get(
        f"{BASE}/ledger/students/{seed.ben.id}/ledger",
        params={"school_year_id": seed.year.id, "include_voided": True},
    )
    assert journal.status_code == 200
    assert journal.json()["total"] == 3  # charge, voided charge, reversal


async def test_an_unbilled_student_appears_with_zero_charges(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    page = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page_size=100
    )
    rows = by_student_no(page)

    eva = rows["2026-0005"]
    assert eva["charges_minor"] == 0
    assert eva["unbilled"] is True
    assert eva["balance_minor"] == 0
    assert page["totals"]["unbilled"] == 1
    assert sum(1 for row in page["rows"] if row["unbilled"]) == 1


async def test_one_row_per_student_even_with_two_enrollment_rows(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    page = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page_size=100
    )

    numbers = [row["student_no"] for row in page["rows"]]
    assert len(numbers) == len(set(numbers)) == 5
    eva = by_student_no(page)["2026-0005"]
    # The enrolled row wins over the dropped one: Grade 1, unplaced.
    assert eva["section_name"] == "Unplaced"
    assert eva["level_name"] == "Grade 1"


async def test_rows_carry_the_placement_and_name(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    page = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page_size=100
    )
    rows = by_student_no(page)

    assert rows["2026-0001"]["student_name"] == "Ana Abad"
    assert rows["2026-0001"]["level_name"] == "Kinder"
    assert rows["2026-0001"]["section_name"] == "K-A"
    assert rows["2026-0003"]["student_id"] == seed.cara.id


async def test_rows_are_ordered_by_student_no(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    page = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page_size=100
    )

    numbers = [row["student_no"] for row in page["rows"]]
    assert numbers == sorted(numbers)


async def test_page_two_is_consistent_with_page_one(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    first = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page=1, page_size=2
    )
    second = await get_json(
        auth, "/reports/ledger-summary", school_year_id=seed.year.id, page=2, page_size=2
    )

    assert (first["page"], first["page_size"], first["total"]) == (1, 2, 5)
    assert (second["page"], second["page_size"], second["total"]) == (2, 2, 5)
    assert len(first["rows"]) == len(second["rows"]) == 2

    first_ids = [row["student_id"] for row in first["rows"]]
    second_ids = [row["student_id"] for row in second["rows"]]
    assert set(first_ids).isdisjoint(second_ids)
    assert first_ids == [seed.ana.id, seed.ben.id]
    assert second_ids == [seed.cara.id, seed.dan.id]

    # Totals describe the year, not the page: identical on every page.
    assert first["totals"] == second["totals"]


# -------------------------------------------------------------- adjustments ---
async def test_adjustments_report_lists_only_effective_adjustments(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    body = await get_json(auth, "/reports/adjustments", school_year_id=seed.year.id)

    assert body["total"] == 3
    assert [row["amount_minor"] for row in body["rows"]] == [25000, -50000, -250]
    assert {row["adjustment_reason"] for row in body["rows"]} == {
        "penalty",
        "discount",
        "correction",
    }
    # Cara's reversed ±1,000 pair is not part of the log.
    assert all(row["student_id"] != seed.cara.id for row in body["rows"])


async def test_adjustments_report_filters_by_reason(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    body = await get_json(
        auth, "/reports/adjustments", school_year_id=seed.year.id, reason="discount"
    )

    assert body["total"] == 1
    assert len(body["rows"]) == 1
    assert body["rows"][0]["adjustment_reason"] == "discount"
    assert body["rows"][0]["amount_minor"] == -50000
    assert body["total_minor"] == -50000


async def test_adjustments_with_no_matching_reason_is_empty_not_null(auth_client, seed) -> None:
    """An unmatched reason sums over no rows: 0, never NULL."""
    auth = await auth_client("accounting")
    body = await get_json(
        auth, "/reports/adjustments", school_year_id=seed.year.id, reason="writeoff"
    )

    assert body == {"rows": [], "total": 0, "total_minor": 0}


async def test_adjustments_total_minor_is_the_sum_of_the_rows(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    body = await get_json(auth, "/reports/adjustments", school_year_id=seed.year.id)

    assert body["total"] == len(body["rows"])
    assert body["total_minor"] == sum(row["amount_minor"] for row in body["rows"])
    assert body["total_minor"] == -25_250


async def test_adjustments_are_ordered_by_posted_at_not_id(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    body = await get_json(auth, "/reports/adjustments", school_year_id=seed.year.id)

    posted = [row["posted_at"] for row in body["rows"]]
    assert posted == sorted(posted)
    ids = [row["id"] for row in body["rows"]]
    assert ids != sorted(ids)  # insertion order was deliberately different


async def test_adjustments_carry_the_posting_user_name(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    body = await get_json(auth, "/reports/adjustments", school_year_id=seed.year.id)
    rows = {row["adjustment_reason"]: row for row in body["rows"]}

    assert rows["discount"]["posted_by_name"] == "Rita Reyes"
    assert rows["discount"]["posted_at"].startswith("2026-08-01T09:00:00")
    # Naive on the wire would be read as local time by every browser → 8h off.
    assert rows["discount"]["posted_at"].endswith(("Z", "+00:00"))
    assert rows["discount"]["description"] == "Sibling discount"
    assert rows["penalty"]["posted_by_name"] is None
    assert rows["penalty"]["student_name"] == "Dan Diaz"
    assert rows["penalty"]["student_no"] == "2026-0004"


# -------------------------------------------------------------------- CSV ---
async def fetch_csv(auth, year_id: int):
    response = await auth.get(
        f"{BASE}/reports/reconciliation.csv", params={"school_year_id": year_id}
    )
    assert response.status_code == 200, response.text
    return response


def csv_rows(response) -> list[dict[str, str]]:
    text = response.content.decode("utf-8-sig")
    return list(csv.DictReader(text.splitlines()))


async def test_csv_header_is_exact(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, seed.year.id)

    lines = response.content.split(b"\r\n")
    assert lines[0] == b"\xef\xbb\xbf" + CSV_HEADER


async def test_csv_has_one_row_per_student(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, seed.year.id)

    lines = [line for line in response.content.decode("utf-8-sig").split("\r\n") if line]
    assert len(lines) == 6  # header + five students
    assert lines[1] == "2026-0001,Abad,Ana,Kinder,K-A,5000.00,-2000.00,-502.50,2497.50,PHP"
    assert lines[2] == "2026-0002,Bautista,Ben,Kinder,K-A,5000.00,0.00,0.00,5000.00,PHP"
    assert lines[5] == "2026-0005,Enriquez,Eva,Grade 1,Unplaced,0.00,0.00,0.00,0.00,PHP"


async def test_csv_amounts_are_major_units_with_two_decimals(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, seed.year.id)

    rows = csv_rows(response)
    assert rows[0]["charges"] == "5000.00"
    assert rows[0]["payments"] == "-2000.00"
    assert rows[0]["adjustments"] == "-502.50"
    assert rows[0]["balance"] == "2497.50"
    assert all(row["currency"] == "PHP" for row in rows)
    assert not any("₱" in row["charges"] for row in rows)
    assert not any("," in row["charges"] for row in rows)


async def test_csv_negative_formatting_for_two_minor_units(
    auth_client, session_factory, seed
) -> None:
    """A -250 adjustment formats as ``-2.50``, not ``-3.50`` and not ``2.50``."""
    other = await _tiny_year(session_factory, seed, amount_minor=-250)
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, other.id)

    lines = [line for line in response.content.decode("utf-8-sig").split("\r\n") if line]
    assert lines[1] == "2026-0009,Flores,Fay,Kinder,K-A,0.00,0.00,-2.50,-2.50,PHP"


async def test_csv_positive_formatting_for_odd_minor_units(
    auth_client, session_factory, seed
) -> None:
    other = await _tiny_year(session_factory, seed, amount_minor=105)
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, other.id)

    lines = [line for line in response.content.decode("utf-8-sig").split("\r\n") if line]
    assert lines[1].endswith(",0.00,0.00,1.05,1.05,PHP")


async def test_csv_neutralises_a_formula_in_a_name(auth_client, session_factory, seed) -> None:
    """Excel must not evaluate a surname that was entered as a formula."""
    other = await _tiny_year(
        session_factory, seed, amount_minor=250, last_name="=cmd|' /C calc'!A0"
    )
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, other.id)

    lines = [line for line in response.content.decode("utf-8-sig").split("\r\n") if line]
    assert lines[1].startswith("2026-0009,'=cmd")
    assert ",=cmd" not in lines[1]
    # Still one well-formed row with the contract's ten columns.
    assert len(csv_rows(response)) == 1


async def test_csv_starts_with_a_utf8_bom(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, seed.year.id)

    assert response.content.startswith(b"\xef\xbb\xbf")


async def test_csv_uses_crlf_line_endings(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, seed.year.id)

    body = response.content
    assert body.count(b"\r\n") == 6
    assert body.count(b"\n") == 6  # no bare LF anywhere


async def test_csv_filename_and_content_type(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, seed.year.id)

    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="reconciliation-2026-2027.csv"'
    )


async def test_csv_of_an_empty_year_is_header_only(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    response = await fetch_csv(auth, seed.empty_year.id)

    assert response.content == b"\xef\xbb\xbf" + CSV_HEADER + b"\r\n"


# ------------------------------------------------------------- resolution ---
async def test_unknown_school_year_is_404(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    for path in (
        "/reports/enrollment-summary",
        "/reports/ledger-summary",
        "/reports/adjustments",
        "/reports/reconciliation.csv",
    ):
        response = await auth.get(f"{BASE}{path}", params={"school_year_id": 999_999})
        assert response.status_code == 404, path
        assert response.json()["code"] == "school_year_not_found", path
        assert response.headers["content-type"].startswith("application/problem+json")


@pytest.mark.parametrize(
    "path",
    [
        "/reports/enrollment-summary",
        "/reports/ledger-summary",
        "/reports/adjustments",
        "/reports/reconciliation.csv",
    ],
)
async def test_no_active_year_is_404_no_school_year(auth_client, session, seed, path) -> None:
    await session.execute(update(SchoolYear).values(is_active=False))
    await session.commit()

    auth = await auth_client("accounting")
    response = await auth.get(f"{BASE}{path}")
    assert response.status_code == 404
    assert response.json()["code"] == "no_school_year"


async def test_an_explicit_inactive_year_is_still_readable(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    body = await get_json(auth, "/reports/enrollment-summary", school_year_id=seed.empty_year.id)

    assert body["school_year_id"] == seed.empty_year.id


# -------------------------------------------------------------------- RBAC ---
@pytest.mark.parametrize("role", ["registrar", "accounting", "administrator"])
async def test_every_staff_role_can_read(auth_client, seed, role) -> None:
    auth = await auth_client(role)
    for path in (
        "/reports/enrollment-summary",
        "/reports/ledger-summary",
        "/reports/adjustments",
    ):
        response = await auth.get(f"{BASE}{path}", params={"school_year_id": seed.year.id})
        assert response.status_code == 200, f"{role} {path}: {response.text}"
    csv_response = await auth.get(
        f"{BASE}/reports/reconciliation.csv", params={"school_year_id": seed.year.id}
    )
    assert csv_response.status_code == 200, f"{role} csv: {csv_response.text}"


async def test_the_routes_are_gated_on_reports_read(auth_client, seed, monkeypatch) -> None:
    """Removing only ``reports:read`` must 403 a role that keeps every other read.

    The positive test above cannot tell ``reports:read`` from any other read
    capability the role holds; this one can.
    """
    # ``CAPABILITIES`` maps a role to a *set*, so replace the module attribute
    # with a stripped copy; monkeypatch restores the original after the test.
    monkeypatch.setattr(
        "app.permissions.CAPABILITIES",
        {role: caps - {"reports:read"} for role, caps in CAPABILITIES.items()},
    )

    auth = await auth_client("registrar")
    response = await auth.get(
        f"{BASE}/reports/ledger-summary", params={"school_year_id": seed.year.id}
    )

    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "capability_not_allowed"
    assert body["required_capability"] == "reports:read"


async def test_anonymous_is_401(anon_client, seed) -> None:
    for path in (
        "/reports/enrollment-summary",
        "/reports/ledger-summary",
        "/reports/adjustments",
        "/reports/reconciliation.csv",
    ):
        response = await anon_client.get(f"{BASE}{path}", params={"school_year_id": seed.year.id})
        assert response.status_code == 401, path
        assert response.json()["code"] in {"not_authenticated", "invalid_session"}


async def test_out_of_range_inputs_are_422(auth_client, seed) -> None:
    auth = await auth_client("accounting")
    cases = [
        ("/reports/enrollment-summary", {"school_year_id": 0}),
        ("/reports/enrollment-summary", {"school_year_id": 2**63}),
        ("/reports/ledger-summary", {"school_year_id": seed.year.id, "page": 0}),
        ("/reports/ledger-summary", {"school_year_id": seed.year.id, "page_size": 101}),
    ]
    for path, params in cases:
        response = await auth.get(f"{BASE}{path}", params=params)
        assert response.status_code == 422, f"{path} {params}: {response.status_code}"


# --------------------------------------------------------------- test kit ---
async def _tiny_year(
    session_factory, seed: Seed, *, amount_minor: int, last_name: str = "Flores"
) -> SchoolYear:
    """A separate year with one student and one adjustment, for formatter proofs."""
    async with session_factory() as db:
        year = SchoolYear(
            name="2028-2029",
            start_date=dt.date(2028, 6, 1),
            end_date=dt.date(2029, 3, 31),
            is_active=False,
        )
        student = Student(
            student_no="2026-0009",
            first_name="Fay",
            last_name=last_name,
            sex="female",
            birth_date=dt.date(2018, 1, 2),
        )
        db.add_all([year, student])
        await db.flush()
        section = Section(school_year_id=year.id, level_id=seed.kinder.id, name="K-A")
        db.add(section)
        await db.flush()
        db.add_all(
            [
                Enrollment(
                    student_id=student.id,
                    school_year_id=year.id,
                    level_id=seed.kinder.id,
                    section_id=section.id,
                    status="enrolled",
                    enrollment_date=dt.date(2028, 6, 2),
                ),
                LedgerEntry(
                    student_id=student.id,
                    school_year_id=year.id,
                    entry_type="adjustment",
                    amount_minor=amount_minor,
                    description="Tiny adjustment",
                    adjustment_reason="correction",
                    posted_at=dt.datetime(2028, 7, 1, 9, tzinfo=dt.UTC),
                ),
            ]
        )
        await db.commit()
        return year
