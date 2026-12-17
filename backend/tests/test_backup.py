"""F09 · backup, restore and exports — the feature that makes the MVP safe to run.

Two layers are proved here:

* **Service/CLI layer** — real files in ``tmp_path``, real gzip archives, real
  SQLite files. The CLI is driven in-process through ``app.cli.main`` so a
  failure shows the assertion that broke rather than a bare exit code.
* **HTTP layer** — ``/api/v1/system`` over the existing fixtures, with
  ``settings.database_url``/``settings.backup_dir`` redirected into ``tmp_path``
  so no test can ever touch ``./data/school.db``.

Where the tests can avoid trusting the implementation they do: row counts are
computed with an independent SQL query, CSV headers are parsed with ``csv``, and
the archive is opened with ``gzip`` and checked for the SQLite magic header.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import json
import sqlite3
from pathlib import Path

import app.models  # noqa: F401 - importing completes Base.metadata
import pytest
from app.cli import main
from app.database import Base
from app.models.backup_run import BackupRun
from app.security import verify_password
from app.services import backup_service
from sqlalchemy import create_engine

SYSTEM_URL = "/api/v1/system"
UTC = dt.UTC


# --------------------------------------------------------------------------- #
# Fixtures and helpers
# --------------------------------------------------------------------------- #
@pytest.fixture
def sync_db(tmp_path: Path) -> Path:
    """A schema-complete SQLite file the synchronous CLI can open directly."""
    path = tmp_path / "school.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    return connection


def _insert_level(
    path: Path,
    *,
    name: str = "Grade 1",
    code: str = "G1",
    ordinal: int = 1,
    stage: str = "primary",
) -> int:
    connection = _connect(path)
    try:
        cursor = connection.execute(
            "INSERT INTO levels "
            "(name, code, stage, ordinal, passing_grade, is_active, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 75.00, 1, '2026-01-01 00:00:00.000000', "
            "'2026-01-01 00:00:00.000000')",
            (name, code, stage, ordinal),
        )
        connection.commit()
        return int(cursor.lastrowid or 0)
    finally:
        connection.close()


def _insert_year(path: Path, *, name: str = "2026-2027", active: int = 1) -> int:
    connection = _connect(path)
    try:
        cursor = connection.execute(
            "INSERT INTO school_years "
            "(name, start_date, end_date, is_active, created_at, updated_at) "
            "VALUES (?, '2026-06-01', '2027-03-31', ?, "
            "'2026-01-01 00:00:00.000000', '2026-01-01 00:00:00.000000')",
            (name, active),
        )
        connection.commit()
        return int(cursor.lastrowid or 0)
    finally:
        connection.close()


def _insert_schedule(path: Path, school_year_id: int, level_id: int) -> int:
    connection = _connect(path)
    try:
        cursor = connection.execute(
            "INSERT INTO fee_schedules "
            "(school_year_id, level_id, notes, created_at, updated_at) "
            "VALUES (?, ?, NULL, '2026-01-01 00:00:00.000000', '2026-01-01 00:00:00.000000')",
            (school_year_id, level_id),
        )
        connection.commit()
        return int(cursor.lastrowid or 0)
    finally:
        connection.close()


def _counts(path: Path) -> dict[str, int]:
    """Independent row counts (not the implementation's own helper)."""
    connection = sqlite3.connect(str(path))
    try:
        names = [
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        return {
            name: int(connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
            for name in names
            if name in Base.metadata.tables
        }
    finally:
        connection.close()


def _runs(path: Path) -> list[sqlite3.Row]:
    connection = _connect(path)
    try:
        return list(connection.execute("SELECT * FROM backup_runs ORDER BY id").fetchall())
    finally:
        connection.close()


def _read_csv(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.reader(handle))


def _archive_path(dest: Path, moment: dt.datetime) -> Path:
    return (
        dest / f"{moment:%Y}" / f"{moment:%m}" / f"backup-{moment.strftime('%Y%m%dT%H%M%SZ')}.db.gz"
    )


def _seed_archive(dest: Path, moment: dt.datetime) -> Path:
    path = _archive_path(dest, moment)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"seeded-for-retention")
    return path


# --------------------------------------------------------------------------- #
# Contract shapes
# --------------------------------------------------------------------------- #
def test_backup_runs_columns_match_the_contract() -> None:
    columns = {column.name for column in BackupRun.__table__.columns}
    assert columns == {
        "id",
        "started_at",
        "finished_at",
        "status",
        "archive_path",
        "size_bytes",
        "sha256",
        "table_counts_json",
        "error",
        "triggered_by",
        "created_at",
    }
    assert BackupRun.__table__.c.started_at.nullable is False
    assert BackupRun.__table__.c.status.nullable is False
    assert BackupRun.__table__.c.triggered_by.nullable is False


def test_backup_runs_check_constraints_reject_unknown_values(sync_db: Path) -> None:
    connection = _connect(sync_db)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO backup_runs "
                "(started_at, status, triggered_by, created_at) "
                "VALUES ('2026-01-01 00:00:00.000000', 'exploded', 'cli', "
                "'2026-01-01 00:00:00.000000')"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO backup_runs "
                "(started_at, status, triggered_by, created_at) "
                "VALUES ('2026-01-01 00:00:00.000000', 'success', 'cron', "
                "'2026-01-01 00:00:00.000000')"
            )
    finally:
        connection.close()


def test_system_schemas_expose_exactly_the_contract_keys() -> None:
    from app.schemas.system import BackupRunSummary, SystemStatus

    assert set(BackupRunSummary.model_fields) == {
        "id",
        "started_at",
        "finished_at",
        "status",
        "archive_path",
        "size_bytes",
        "sha256",
        "triggered_by",
        "error",
    }
    assert set(SystemStatus.model_fields) == {
        "app_version",
        "database_path",
        "last_backup_at",
        "last_backup_age_hours",
        "is_stale",
        "backup_count",
        "currency",
    }


# --------------------------------------------------------------------------- #
# CLI surface
# --------------------------------------------------------------------------- #
def test_cli_usage_errors_return_exit_two(capsys) -> None:
    assert main([]) == 2
    assert main(["no-such-command"]) == 2
    assert main(["backup", "--help"]) == 0
    capsys.readouterr()


def test_backup_of_a_missing_database_returns_exit_one(tmp_path: Path, capsys) -> None:
    code = main(
        [
            "backup",
            "--database",
            str(tmp_path / "absent.db"),
            "--dest",
            str(tmp_path / "backups"),
        ]
    )
    assert code == 1
    assert "does not exist" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Backup
# --------------------------------------------------------------------------- #
def test_backup_writes_archive_manifest_and_success_run(
    sync_db: Path, tmp_path: Path, capsys
) -> None:
    level_id = _insert_level(sync_db)
    _insert_year(sync_db)
    dest = tmp_path / "backups"

    code = main(["backup", "--database", str(sync_db), "--dest", str(dest)])
    assert code == 0

    payload = json.loads(capsys.readouterr().out)
    assert set(payload) == {"archive", "sha256", "size_bytes", "table_counts"}

    archive = Path(payload["archive"])
    assert archive.is_file()
    assert archive.parent.parent.name.isdigit()  # <dest>/<YYYY>/<MM>/
    assert archive.name.endswith(".db.gz")

    manifest_path = archive.with_name(archive.name + ".manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert manifest["sha256_scope"] == "gzip"
    assert manifest["size_bytes"] == payload["size_bytes"] == archive.stat().st_size
    assert manifest["table_counts"] == payload["table_counts"]

    with gzip.open(archive, "rb") as handle:
        assert handle.read(16) == b"SQLite format 3\x00"

    rows = _runs(sync_db)
    assert len(rows) == 1
    assert rows[0]["status"] == "success"
    assert rows[0]["triggered_by"] == "cli"
    assert rows[0]["archive_path"] == str(archive)
    assert json.loads(rows[0]["table_counts_json"]) == payload["table_counts"]
    assert rows[0]["finished_at"] is not None
    assert level_id >= 1


def test_backup_table_counts_describe_the_archive(sync_db: Path, tmp_path: Path) -> None:
    _insert_level(sync_db)
    _insert_level(sync_db, name="Grade 2", code="G2", ordinal=2)
    result = backup_service.create_backup(sync_db, tmp_path / "backups")

    live = _counts(sync_db)
    assert result.table_counts == live
    # The archive carries the running row, the live database the success row:
    # both have exactly one backup_runs row, which is what makes a restore
    # reproduce the same counts.
    assert result.table_counts["backup_runs"] == 1
    assert result.table_counts["levels"] == 2


def test_failed_backup_leaves_a_failed_run_row(sync_db: Path, tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("occupied", encoding="utf-8")

    with pytest.raises(backup_service.BackupError):
        backup_service.create_backup(sync_db, blocker)

    rows = _runs(sync_db)
    assert len(rows) == 1
    assert rows[0]["status"] == "failed"
    assert rows[0]["error"]
    assert rows[0]["sha256"] is None
    assert not list(tmp_path.rglob("*.db.gz"))


# --------------------------------------------------------------------------- #
# Retention
# --------------------------------------------------------------------------- #
def test_retention_keeps_30_daily_and_12_monthly(sync_db: Path, tmp_path: Path) -> None:
    dest = tmp_path / "backups"
    daily = [
        dt.datetime(2025, 3, 2, 3, 0, tzinfo=UTC) + dt.timedelta(days=index) for index in range(30)
    ] + [
        dt.datetime(2025, 4, 2, 3, 0, tzinfo=UTC) + dt.timedelta(days=index) for index in range(10)
    ]
    monthly = [
        dt.datetime(2023 + index // 12, index % 12 + 1, 1, 3, 0, tzinfo=UTC) for index in range(20)
    ]
    assert len(daily) == 40 and len(monthly) == 20
    for moment in daily + monthly:
        _seed_archive(dest, moment)

    backup_service.create_backup(sync_db, dest, now=dt.datetime(2026, 12, 11, 12, 0, tzinfo=UTC))

    remaining = sorted(dest.rglob("*.db.gz"))
    assert len(remaining) == 42  # 30 daily (newest included) + 12 first-of-month
    assert _archive_path(dest, daily[0]) not in remaining  # 2025-03-02 oldest daily
    assert _archive_path(dest, daily[10]) not in remaining  # 2025-03-12 boundary
    assert _archive_path(dest, daily[11]) in remaining  # 2025-03-13 kept
    assert _archive_path(dest, monthly[0]) not in remaining  # 2023-01-01 deleted
    assert _archive_path(dest, monthly[7]) not in remaining  # 2023-08-01 deleted
    assert _archive_path(dest, monthly[8]) in remaining  # 2023-09-01 kept
    assert _archive_path(dest, monthly[-1]) in remaining  # 2024-08-01 kept
    assert any(path.name.startswith("backup-20261211T120000Z") for path in remaining)


def test_retention_never_deletes_the_archive_it_was_told_to_keep(tmp_path: Path) -> None:
    dest = tmp_path / "backups"
    protected = _seed_archive(dest, dt.datetime(2024, 1, 1, 3, 0, tzinfo=UTC))
    for index in range(40):
        _seed_archive(dest, dt.datetime(2026, 5, 2, 3, 0, tzinfo=UTC) + dt.timedelta(hours=index))
    for index in range(20):
        _seed_archive(
            dest, dt.datetime(2023, 1, 1, 3, 0, tzinfo=UTC) + dt.timedelta(days=32 * index)
        )

    deleted = backup_service.apply_retention(dest, keep=protected)

    assert protected.is_file()
    assert protected not in deleted
    assert deleted


# --------------------------------------------------------------------------- #
# Restore
# --------------------------------------------------------------------------- #
def test_restore_reproduces_counts_and_writes_pre_restore_copy(
    sync_db: Path, tmp_path: Path, capsys
) -> None:
    _insert_level(sync_db)
    _insert_level(sync_db, name="Grade 2", code="G2", ordinal=2)
    _insert_year(sync_db)
    result = backup_service.create_backup(sync_db, tmp_path / "backups")
    archived_counts = _counts(sync_db)

    _insert_level(sync_db, name="Grade 3", code="G3", ordinal=3)
    _insert_year(sync_db, name="2027-2028", active=0)
    assert _counts(sync_db)["levels"] == 3

    code = main(
        [
            "restore",
            "--archive",
            str(result.archive),
            "--database",
            str(sync_db),
            "--yes",
        ]
    )
    assert code == 0
    capsys.readouterr()

    assert _counts(sync_db) == archived_counts
    snapshots = list(sync_db.parent.glob("school.db.pre-restore-*"))
    assert len(snapshots) == 1
    # The snapshot is the mutated pre-restore state, not the restored one.
    assert _counts(snapshots[0])["levels"] == 3
    assert not Path(f"{sync_db}-wal").exists()
    assert not Path(f"{sync_db}-shm").exists()


def test_restore_without_yes_is_refused(sync_db: Path, tmp_path: Path, capsys) -> None:
    _insert_level(sync_db)
    result = backup_service.create_backup(sync_db, tmp_path / "backups")
    before = _counts(sync_db)

    code = main(["restore", "--archive", str(result.archive), "--database", str(sync_db)])
    assert code == 2
    assert "requires --yes" in capsys.readouterr().err
    assert _counts(sync_db) == before


def test_corrupt_archive_exits_two_and_leaves_the_database_untouched(
    sync_db: Path, tmp_path: Path, capsys
) -> None:
    _insert_level(sync_db)
    result = backup_service.create_backup(sync_db, tmp_path / "backups")
    raw = result.archive.read_bytes()
    result.archive.write_bytes(raw[: len(raw) // 2])
    before = _counts(sync_db)
    runs_before = [row["status"] for row in _runs(sync_db)]

    code = main(["restore", "--archive", str(result.archive), "--database", str(sync_db), "--yes"])
    assert code == 2
    capsys.readouterr()
    assert _counts(sync_db) == before
    assert [row["status"] for row in _runs(sync_db)] == runs_before
    assert not list(sync_db.parent.glob("school.db.pre-restore-*"))


def test_restore_rejects_a_digest_mismatch(sync_db: Path, tmp_path: Path, capsys) -> None:
    _insert_level(sync_db)
    result = backup_service.create_backup(sync_db, tmp_path / "backups")
    before = _counts(sync_db)

    code = main(
        [
            "restore",
            "--archive",
            str(result.archive),
            "--database",
            str(sync_db),
            "--sha256",
            "0" * 64,
            "--yes",
        ]
    )
    assert code == 2
    assert "sha256 mismatch" in capsys.readouterr().err
    assert _counts(sync_db) == before


def test_restore_rejects_a_non_database_gzip(sync_db: Path, tmp_path: Path, capsys) -> None:
    _insert_level(sync_db)
    archive = tmp_path / "not-a-database.db.gz"
    payload = gzip.compress(b"this is not a sqlite database")
    archive.write_bytes(payload)
    manifest = {"sha256": hashlib.sha256(payload).hexdigest(), "sha256_scope": "gzip"}
    archive.with_name(archive.name + ".manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    before = _counts(sync_db)

    code = main(["restore", "--archive", str(archive), "--database", str(sync_db), "--yes"])
    assert code == 2
    capsys.readouterr()
    assert _counts(sync_db) == before


def test_restore_refuses_an_archive_with_no_digest(sync_db: Path, tmp_path: Path, capsys) -> None:
    _insert_level(sync_db)
    result = backup_service.create_backup(sync_db, tmp_path / "backups")
    result.manifest.unlink()
    before = _counts(sync_db)

    code = main(["restore", "--archive", str(result.archive), "--database", str(sync_db), "--yes"])
    assert code == 2
    assert "no manifest" in capsys.readouterr().err
    assert _counts(sync_db) == before


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #
def test_export_writes_one_csv_per_metadata_table_with_headers(
    sync_db: Path, tmp_path: Path
) -> None:
    _insert_level(sync_db)
    _insert_year(sync_db)
    out = tmp_path / "export"

    assert main(["export", "--database", str(sync_db), "--out", str(out)]) == 0

    csv_files = {path.stem for path in out.glob("*.csv")}
    assert csv_files == set(Base.metadata.tables)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert {entry["table"] for entry in manifest["files"]} == set(Base.metadata.tables)

    for entry in manifest["files"]:
        path = out / entry["file"]
        rows = _read_csv(path)
        columns = [column.name for column in Base.metadata.tables[entry["table"]].columns]
        assert rows[0] == columns
        assert len(rows) - 1 == entry["rows"]
        assert entry["filtered"] is False
        assert entry["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert (out / "levels.csv").read_text(encoding="utf-8").count("\n") == 2


def test_export_school_year_filters_only_tables_with_the_column(
    sync_db: Path, tmp_path: Path
) -> None:
    first_year = _insert_year(sync_db, name="2026-2027", active=1)
    second_year = _insert_year(sync_db, name="2027-2028", active=0)
    level_id = _insert_level(sync_db)
    _insert_schedule(sync_db, first_year, level_id)
    _insert_schedule(sync_db, second_year, level_id)
    out = tmp_path / "export"

    code = main(
        [
            "export",
            "--database",
            str(sync_db),
            "--out",
            str(out),
            "--school-year",
            str(first_year),
        ]
    )
    assert code == 0

    assert len(_read_csv(out / "fee_schedules.csv")) - 1 == 1
    assert len(_read_csv(out / "school_years.csv")) - 1 == 2
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["school_year_id"] == first_year
    entries = {entry["table"]: entry for entry in manifest["files"]}
    assert entries["fee_schedules"]["filtered"] is True
    assert entries["fee_schedules"]["rows"] == 1
    assert entries["school_years"]["filtered"] is False
    assert entries["school_years"]["rows"] == 2


def test_export_neutralises_spreadsheet_formulas(sync_db: Path, tmp_path: Path) -> None:
    _insert_level(sync_db, name='=HYPERLINK("http://evil","x")', code="G1")
    out = tmp_path / "export"

    assert main(["export", "--database", str(sync_db), "--out", str(out)]) == 0

    rows = _read_csv(out / "levels.csv")
    assert rows[1][1] == '\'=HYPERLINK("http://evil","x")'


# --------------------------------------------------------------------------- #
# create-admin and seed
# --------------------------------------------------------------------------- #
def test_create_admin_inserts_active_administrator(sync_db: Path, capsys) -> None:
    code = main(
        [
            "create-admin",
            "--database",
            str(sync_db),
            "--email",
            "Principal@Example.com",
            "--full-name",
            "The Principal",
        ]
    )
    assert code == 0

    payload = json.loads(capsys.readouterr().out)
    password = payload["temporary_password"]
    assert password

    connection = _connect(sync_db)
    try:
        user = connection.execute(
            "SELECT role, is_active, must_change_password, password_hash "
            "FROM users WHERE email = 'principal@example.com'"
        ).fetchone()
        audit = connection.execute(
            "SELECT action, entity_type FROM audit_log ORDER BY id"
        ).fetchall()
    finally:
        connection.close()

    assert user is not None
    assert user["role"] == "administrator"
    assert user["is_active"] == 1
    assert user["must_change_password"] == 1
    assert verify_password(password, user["password_hash"])
    assert [(row["action"], row["entity_type"]) for row in audit] == [("user.created", "user")]


def test_create_admin_rejects_a_duplicate_email(sync_db: Path, capsys) -> None:
    for _ in range(2):
        code = main(
            [
                "create-admin",
                "--database",
                str(sync_db),
                "--email",
                "boss@example.com",
                "--full-name",
                "Boss",
            ]
        )
    assert code == 2
    assert "already exists" in capsys.readouterr().err

    connection = _connect(sync_db)
    try:
        count = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    finally:
        connection.close()
    assert count == 1


def test_seed_levels_is_idempotent(sync_db: Path, capsys) -> None:
    assert main(["seed", "--database", str(sync_db), "--levels"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["levels_inserted"] == len(backup_service.STARTER_LEVELS) == 17

    assert main(["seed", "--database", str(sync_db), "--levels"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["levels_inserted"] == 0

    connection = _connect(sync_db)
    try:
        count = connection.execute("SELECT COUNT(*) FROM levels").fetchone()[0]
        names = {row[0] for row in connection.execute("SELECT name FROM levels").fetchall()}
    finally:
        connection.close()
    assert count == 17
    assert {"Kinder", "Grade 12", "4th Year College"} <= names


def test_backup_script_wraps_the_cli() -> None:
    script = Path(__file__).resolve().parent.parent / "scripts" / "backup.sh"
    assert script.is_file()
    text = script.read_text(encoding="utf-8")
    assert "set -euo pipefail" in text
    assert "-m app.cli backup" in text


# --------------------------------------------------------------------------- #
# HTTP: /api/v1/system
# --------------------------------------------------------------------------- #
async def test_status_is_stale_then_fresh_after_a_run(
    auth_client, engine, db_path, settings_override, tmp_path, audit_rows
) -> None:
    settings_override(
        database_url=f"sqlite+aiosqlite:///{db_path}",
        backup_dir=str(tmp_path / "backups"),
    )
    admin = await auth_client("administrator")

    before = await admin.get(f"{SYSTEM_URL}/status")
    assert before.status_code == 200
    body = before.json()
    assert body["is_stale"] is True
    assert body["last_backup_at"] is None
    assert body["last_backup_age_hours"] is None
    assert body["backup_count"] == 0
    assert body["database_path"].endswith("school.db")
    assert body["currency"] == "PHP"
    assert body["app_version"]

    started = await admin.post(f"{SYSTEM_URL}/backups/run")
    assert started.status_code == 200, started.text
    run = started.json()
    assert run["status"] == "success"
    assert run["triggered_by"] == "api"
    assert run["sha256"] and run["size_bytes"] > 0
    assert run["finished_at"] is not None

    after = await admin.get(f"{SYSTEM_URL}/status")
    assert after.status_code == 200
    fresh = after.json()
    assert fresh["is_stale"] is False
    assert fresh["last_backup_at"] is not None
    assert fresh["last_backup_age_hours"] is not None
    assert fresh["backup_count"] == 1

    assert list((tmp_path / "backups").rglob("*.db.gz"))
    actions = [row.action for row in await audit_rows()]
    assert "system.backup_run" in actions


async def test_backups_list_returns_the_page_envelope(
    auth_client, engine, db_path, settings_override, tmp_path, capsys
) -> None:
    settings_override(
        database_url=f"sqlite+aiosqlite:///{db_path}",
        backup_dir=str(tmp_path / "backups"),
    )
    admin = await auth_client("administrator")
    first = await admin.post(f"{SYSTEM_URL}/backups/run")
    second = await admin.post(f"{SYSTEM_URL}/backups/run")
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] != second.json()["id"]

    response = await admin.get(f"{SYSTEM_URL}/backups", params={"page": 1, "page_size": 1})
    assert response.status_code == 200
    page = response.json()
    assert set(page) == {"items", "total", "page", "page_size"}
    assert page["total"] == 2
    assert page["page"] == 1
    assert page["page_size"] == 1
    assert len(page["items"]) == 1
    assert page["items"][0]["id"] == second.json()["id"]
    started_at = dt.datetime.fromisoformat(page["items"][0]["started_at"])
    finished_at = dt.datetime.fromisoformat(page["items"][0]["finished_at"])
    assert started_at.tzinfo is not None
    assert finished_at.tzinfo is not None
    assert set(page["items"][0]) == {
        "id",
        "started_at",
        "finished_at",
        "status",
        "archive_path",
        "size_bytes",
        "sha256",
        "triggered_by",
        "error",
    }
    capsys.readouterr()


async def test_run_backup_failure_returns_500_backup_failed(
    auth_client, engine, settings_override, tmp_path
) -> None:
    settings_override(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'missing.db'}",
        backup_dir=str(tmp_path / "backups"),
    )
    admin = await auth_client("administrator")

    response = await admin.post(f"{SYSTEM_URL}/backups/run")
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "backup_failed"
    assert body["detail"]


async def test_system_endpoints_are_administrator_only(
    auth_client, anon_client, engine, db_path, settings_override, tmp_path
) -> None:
    settings_override(
        database_url=f"sqlite+aiosqlite:///{db_path}",
        backup_dir=str(tmp_path / "backups"),
    )
    registrar = await auth_client("registrar")
    accounting = await auth_client("accounting")

    assert (await registrar.get(f"{SYSTEM_URL}/status")).status_code == 403
    assert (await registrar.get(f"{SYSTEM_URL}/backups")).status_code == 403
    assert (await registrar.post(f"{SYSTEM_URL}/backups/run")).status_code == 403
    assert (await accounting.get(f"{SYSTEM_URL}/status")).status_code == 403
    assert (await accounting.post(f"{SYSTEM_URL}/backups/run")).status_code == 403
    assert (await anon_client.get(f"{SYSTEM_URL}/status")).status_code == 401
    assert (await anon_client.post(f"{SYSTEM_URL}/backups/run")).status_code == 401
    assert not list((tmp_path / "backups").rglob("*.db.gz"))
