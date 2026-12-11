"""Backup, restore and export — the durability plane for the SQLite database.

Everything here is **synchronous on purpose**. The CLI is the primary caller and
has no event loop; the API wraps the same functions in ``asyncio.to_thread`` so a
backup never blocks request handling. Nothing in this module imports the FastAPI
app, an async engine or a session.

Four rules shape the implementation:

* The archive is the unit of truth. ``sqlite3.Connection.backup()`` is used for
  the source and for the pre-restore snapshot — never ``cp`` — so a live WAL
  database is copied consistently instead of torn.
* ``sha256`` is computed over the **gzip file**, and the manifest records
  ``"sha256_scope": "gzip"`` so verification is unambiguous. Restore refuses an
  archive whose digest cannot be established (missing manifest and no
  ``--sha256``) rather than accepting an unverified replacement.
* The run row is written **before** the archive (``running``) and updated after,
  so a crash mid-backup still leaves evidence. ``table_counts_json`` is counted
  from the snapshot, so it describes the archive rather than the live database.
* Table discovery is ``Base.metadata`` ∩ ``sqlite_master``, with no hardcoded
  list: tables added by later sessions are backed up and exported automatically.
  ``import app.models`` is what completes ``Base.metadata``; without it the walk
  would silently see nothing.

Backup artifacts are whole copies of the database (password hashes, student PII,
the ledger), so every file this module creates is mode ``0600`` inside a
``0700`` directory, written through an exclusive ``mkstemp`` file and moved into
place with ``os.replace``. Predictable staging names would be both a symlink
target and, when two runs collide on the same second, a source of interleaved
gzip streams that each record ``success``.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import app.models  # noqa: F401 - importing completes Base.metadata before any table walk
from app.config import settings, utcnow
from app.database import Base, sqlite_path_from_url
from app.security import hash_password

logger = logging.getLogger("app.backup")

TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"
ARCHIVE_SUFFIX = ".db.gz"
MANIFEST_SUFFIX = ".manifest.json"
RETENTION_DAILY = 30
RETENTION_MONTHLY = 12
STALE_AFTER = dt.timedelta(hours=24)
GZIP_BLOCK = 1 << 20
PRIVATE_FILE_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
LOCK_NAME = ".backup.lock"

_ARCHIVE_NAME = re.compile(r"^backup-(\d{8}T\d{6}Z)\.db\.gz$")
_RUN_COLUMNS = frozenset(
    {
        "status",
        "finished_at",
        "archive_path",
        "size_bytes",
        "sha256",
        "table_counts_json",
        "error",
    }
)
# A spreadsheet treats a leading one of these as a formula, even inside CSV.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Starter progression: Kinder to Grade 12 plus a four-year tertiary track.
STARTER_LEVELS: tuple[tuple[str, str, str, int], ...] = (
    ("Kinder", "K", "primary", 0),
    ("Grade 1", "G1", "primary", 1),
    ("Grade 2", "G2", "primary", 2),
    ("Grade 3", "G3", "primary", 3),
    ("Grade 4", "G4", "primary", 4),
    ("Grade 5", "G5", "primary", 5),
    ("Grade 6", "G6", "primary", 6),
    ("Grade 7", "G7", "secondary", 7),
    ("Grade 8", "G8", "secondary", 8),
    ("Grade 9", "G9", "secondary", 9),
    ("Grade 10", "G10", "secondary", 10),
    ("Grade 11", "G11", "secondary", 11),
    ("Grade 12", "G12", "secondary", 12),
    ("1st Year College", "C1", "tertiary", 13),
    ("2nd Year College", "C2", "tertiary", 14),
    ("3rd Year College", "C3", "tertiary", 15),
    ("4th Year College", "C4", "tertiary", 16),
)


class BackupError(RuntimeError):
    """An expected backup/restore/export failure; exit code 1 by default."""

    exit_code = 1


class BackupRefused(BackupError):
    """The operation was refused (missing ``--yes``, duplicate email): exit 2."""

    exit_code = 2


class CorruptArchive(BackupError):
    """The archive is truncated, unreadable or its digest does not match: exit 2."""

    exit_code = 2


@dataclass(frozen=True)
class BackupResult:
    run_id: int
    archive: Path
    sha256: str
    size_bytes: int
    table_counts: dict[str, int]
    manifest: Path


@dataclass(frozen=True)
class RestoreResult:
    database_path: Path
    snapshot_path: Path | None
    table_counts: dict[str, int]


@dataclass(frozen=True)
class ExportResult:
    out_dir: Path
    manifest: dict[str, Any]
    files: list[Path] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def default_database_path() -> Path:
    """The configured database file, resolved from ``settings.database_url``."""
    return Path(sqlite_path_from_url(settings.database_url))


def default_backup_dir() -> Path:
    return Path(settings.backup_dir)


def _sqlite_datetime(value: dt.datetime) -> str:
    """Render a datetime in the format SQLAlchemy's SQLite DATETIME expects."""
    if value.tzinfo is not None:
        value = value.astimezone(dt.UTC).replace(tzinfo=None)
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")


def as_utc(value: dt.datetime | None) -> dt.datetime | None:
    """Attach UTC to a naive SQLite value; normalise an aware one to UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC)


def _iso(moment: dt.datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.astimezone(dt.UTC).isoformat()


def _private_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)


def _private_temp(directory: Path, *, prefix: str, suffix: str) -> tuple[int, Path]:
    """An exclusive 0600 staging file; ``mkstemp`` cannot follow a planted symlink."""
    _private_directory(directory)
    descriptor, name = tempfile.mkstemp(dir=str(directory), prefix=prefix, suffix=suffix)
    return descriptor, Path(name)


def _private_empty_file(path: Path) -> None:
    """Create ``path`` exclusively with mode 0600, or leave the existing file alone."""
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, PRIVATE_FILE_MODE)
    except FileExistsError:
        return
    os.close(descriptor)


@contextlib.contextmanager
def destination_lock(dest: Path) -> Iterator[None]:
    """Serialise backup/retention runs over one destination directory."""
    _private_directory(dest)
    descriptor = os.open(dest / LOCK_NAME, os.O_CREAT | os.O_RDWR, PRIVATE_FILE_MODE)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def table_names(database_path: str | Path) -> list[str]:
    """Every table in ``Base.metadata`` that actually exists in the database."""
    path = Path(database_path)
    if not path.is_file():
        raise BackupError(f"database does not exist: {path}")
    connection = _connect(path, readonly=True)
    try:
        return _present_tables(connection)
    finally:
        connection.close()


def table_counts(database_path: str | Path) -> dict[str, int]:
    """Row counts for every metadata table present in the database."""
    path = Path(database_path)
    connection = _connect(path, readonly=True)
    try:
        return _count_rows(connection)
    finally:
        connection.close()


def _present_tables(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    present = {str(row[0]) for row in rows}
    return sorted(name for name in Base.metadata.tables if name in present)


def _count_rows(connection: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name in _present_tables(connection):
        row = connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()
        counts[name] = int(row[0]) if row is not None else 0
    return counts


def _connect(path: Path, *, readonly: bool) -> sqlite3.Connection:
    """Open SQLite read-only (WAL-safe) or read-write.

    ``mode=ro`` is the contract's requirement for a backup source: it cannot
    start a write transaction, so ``backup()`` copies a consistent snapshot.
    The open is probed with a real query because SQLite defers some WAL errors
    until first use; if the read-only open cannot read the database, the
    fallback re-opens read-write with ``PRAGMA query_only`` rather than fail a
    backup on a checkpointed file.
    """
    if readonly:
        connection: sqlite3.Connection | None = None
        try:
            uri = f"file:{quote(str(path.resolve()))}?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=5.0)
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            return connection
        except sqlite3.Error:
            if connection is not None:
                with contextlib.suppress(sqlite3.Error):
                    connection.close()
            fallback = sqlite3.connect(str(path), timeout=5.0)
            fallback.execute("PRAGMA query_only=ON")
            fallback.execute("PRAGMA busy_timeout=5000")
            return fallback
    connection = sqlite3.connect(str(path), timeout=5.0)
    connection.execute("PRAGMA busy_timeout=5000")
    return connection


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(GZIP_BLOCK):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    descriptor, staging = _private_temp(path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CorruptArchive(f"cannot read manifest {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise CorruptArchive(f"malformed manifest {path}")
    return raw


def _copy_database(source: Path, target: Path) -> None:
    """Copy one SQLite database to another through the backup API (WAL-safe)."""
    origin = _connect(source, readonly=True)
    try:
        _private_empty_file(target)
        destination = sqlite3.connect(str(target))
        try:
            origin.backup(destination)
            destination.commit()
        finally:
            destination.close()
    finally:
        origin.close()


def _decompress(archive: Path, target: Path) -> None:
    try:
        with gzip.open(archive, "rb") as source, target.open("wb") as destination:
            shutil.copyfileobj(source, destination, GZIP_BLOCK)
    except (OSError, EOFError) as exc:
        raise CorruptArchive(f"archive is not a readable gzip file: {exc}") from exc


def _check_integrity(database_path: Path) -> None:
    try:
        connection = sqlite3.connect(str(database_path))
        try:
            row = connection.execute("PRAGMA integrity_check").fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise CorruptArchive(f"archive is not a SQLite database: {exc}") from exc
    verdict = str(row[0]) if row is not None else "not ok"
    if verdict.lower() != "ok":
        raise CorruptArchive(f"restored database failed integrity_check: {verdict}")


# --------------------------------------------------------------------------- #
# Run rows
# --------------------------------------------------------------------------- #
def _insert_run(database_path: Path, triggered_by: str, started_at: dt.datetime) -> int:
    connection = _connect(database_path, readonly=False)
    try:
        cursor = connection.execute(
            "INSERT INTO backup_runs "
            "(started_at, status, triggered_by, created_at) VALUES (?, ?, ?, ?)",
            (
                _sqlite_datetime(started_at),
                "running",
                triggered_by,
                _sqlite_datetime(utcnow()),
            ),
        )
        connection.commit()
        if cursor.lastrowid is None:  # pragma: no cover - SQLite always reports it
            raise BackupError("could not record the backup run")
        return int(cursor.lastrowid)
    finally:
        connection.close()


def _update_run(database_path: Path, run_id: int, **fields: Any) -> None:
    unknown = set(fields) - _RUN_COLUMNS
    if unknown:
        raise ValueError(f"unknown backup_runs columns: {sorted(unknown)}")
    if not fields:
        return
    assignments = ", ".join(f"{name} = ?" for name in fields)
    values = list(fields.values())
    connection = _connect(database_path, readonly=False)
    try:
        connection.execute(f"UPDATE backup_runs SET {assignments} WHERE id = ?", (*values, run_id))
        connection.commit()
    finally:
        connection.close()


def _mark_failed(database_path: Path, run_id: int, error: str) -> None:
    """Best effort: a failed run row matters more than a secondary exception."""
    if not database_path.is_file():
        return
    try:
        _update_run(
            database_path,
            run_id,
            status="failed",
            finished_at=_sqlite_datetime(utcnow()),
            error=error[:2000],
        )
    except sqlite3.Error:  # pragma: no cover - only if the database itself is gone
        logger.exception("could not mark backup run %s as failed", run_id)


# --------------------------------------------------------------------------- #
# Backup
# --------------------------------------------------------------------------- #
def _archive_paths(dest: Path, moment: dt.datetime) -> tuple[Path, Path, dt.datetime]:
    """Pick a free ``<dest>/<YYYY>/<MM>/backup-<stamp>.db.gz`` path."""
    candidate = moment.astimezone(dt.UTC) if moment.tzinfo else moment
    while True:
        archive = (
            dest
            / f"{candidate:%Y}"
            / f"{candidate:%m}"
            / f"backup-{candidate.strftime(TIMESTAMP_FORMAT)}{ARCHIVE_SUFFIX}"
        )
        if not archive.exists():
            return archive, archive.with_name(archive.name + MANIFEST_SUFFIX), candidate
        candidate += dt.timedelta(seconds=1)


def create_backup(
    database_path: str | Path,
    dest: str | Path,
    *,
    triggered_by: str = "cli",
    run_id: int | None = None,
    now: dt.datetime | None = None,
    apply_retention_policy: bool = True,
) -> BackupResult:
    """Take one online, compressed, checksummed backup of ``database_path``.

    ``run_id`` lets the API own the run row (created in the request transaction)
    while the archive work happens off the event loop. Every failure after the
    row exists updates it to ``failed`` — including a missing database file — so
    a run can never be stranded in ``running``.
    """
    if triggered_by not in ("cli", "api"):
        raise ValueError(f"triggered_by must be 'cli' or 'api', not {triggered_by!r}")
    source = Path(database_path)
    destination = Path(dest)
    started_at = now or utcnow()

    if run_id is None:
        # The CLI cannot record a run before proving it has a database to record it in.
        if not source.is_file():
            raise BackupError(f"database does not exist: {source}")
        run_id = _insert_run(source, triggered_by, started_at)

    archive: Path | None = None
    manifest_path: Path | None = None
    sha256 = ""
    size_bytes = 0
    counts: dict[str, int] = {}
    try:
        if not source.is_file():
            raise BackupError(f"database does not exist: {source}")
        with (
            destination_lock(destination),
            tempfile.TemporaryDirectory(prefix="sms-backup-") as workdir,
        ):
            snapshot = Path(workdir) / "snapshot.db"
            _copy_database(source, snapshot)
            counts = table_counts(snapshot)

            archive, manifest_path, moment = _archive_paths(destination, started_at)
            _private_directory(archive.parent)
            descriptor, staging = _private_temp(archive.parent, prefix=".tmp-", suffix=".gz")
            try:
                with (
                    os.fdopen(descriptor, "wb") as compressed,
                    gzip.GzipFile(fileobj=compressed, mode="wb", mtime=0) as gz,
                    snapshot.open("rb") as raw,
                ):
                    shutil.copyfileobj(raw, gz, GZIP_BLOCK)
                size_bytes = staging.stat().st_size
                os.replace(staging, archive)
            finally:
                staging.unlink(missing_ok=True)
            sha256 = _sha256_file(archive)

            manifest = {
                "archive": str(archive),
                "created_at": _iso(moment),
                "sha256": sha256,
                "sha256_scope": "gzip",
                "size_bytes": size_bytes,
                "table_counts": counts,
                "triggered_by": triggered_by,
            }
            _write_json(manifest_path, manifest)
            _update_run(
                source,
                run_id,
                status="success",
                finished_at=_sqlite_datetime(utcnow()),
                archive_path=str(archive),
                size_bytes=size_bytes,
                sha256=sha256,
                table_counts_json=json.dumps(counts, sort_keys=True),
                error=None,
            )
            if apply_retention_policy and archive is not None:
                # Retention is housekeeping: a failure here must not rewrite a
                # genuinely successful backup as `failed`.
                try:
                    apply_retention(destination, keep=archive)
                except OSError:
                    logger.warning("retention failed after a successful backup", exc_info=True)

        if archive is None or manifest_path is None:  # pragma: no cover - defensive
            raise BackupError("backup produced no archive")
        return BackupResult(
            run_id=run_id,
            archive=archive,
            sha256=sha256,
            size_bytes=size_bytes,
            table_counts=counts,
            manifest=manifest_path,
        )
    except Exception as exc:
        _mark_failed(source, run_id, str(exc))
        if isinstance(exc, BackupError):
            raise
        raise BackupError(str(exc)) from exc


# --------------------------------------------------------------------------- #
# Retention
# --------------------------------------------------------------------------- #
def _archive_timestamp(path: Path) -> dt.datetime | None:
    match = _ARCHIVE_NAME.match(path.name)
    if match is None:
        return None
    try:
        return dt.datetime.strptime(match.group(1), TIMESTAMP_FORMAT).replace(tzinfo=dt.UTC)
    except ValueError:  # pragma: no cover - the regex already fixes the shape
        return None


def apply_retention(dest: str | Path, *, keep: str | Path | None = None) -> list[Path]:
    """Keep the newest 30 daily and newest 12 first-of-month archives.

    "Daily" means the newest archive per UTC calendar day; "first-of-month"
    means the newest archive taken on the 1st. The archive passed as ``keep`` —
    normally the one just written — is never deleted, even if both windows
    would drop it. The sibling manifest is removed with its archive. Returns the
    deleted archive paths.
    """
    destination = Path(dest)
    if not destination.exists():
        return []
    archives: list[tuple[dt.datetime, Path]] = []
    for path in destination.rglob(f"*{ARCHIVE_SUFFIX}"):
        stamp = _archive_timestamp(path)
        if stamp is not None:
            archives.append((stamp, path))
    if not archives:
        return []
    archives.sort(key=lambda item: (item[0], str(item[1])), reverse=True)

    daily: set[Path] = set()
    seen_days: set[dt.date] = set()
    for stamp, path in archives:
        day = stamp.date()
        if day in seen_days:
            continue
        seen_days.add(day)
        daily.add(path)
        if len(daily) >= RETENTION_DAILY:
            break

    monthly: set[Path] = set()
    seen_months: set[tuple[int, int]] = set()
    for stamp, path in archives:
        if stamp.day != 1:
            continue
        month = (stamp.year, stamp.month)
        if month in seen_months:
            continue
        seen_months.add(month)
        monthly.add(path)
        if len(monthly) >= RETENTION_MONTHLY:
            break

    newest = archives[0][1] if keep is None else Path(keep)
    retained = daily | monthly | {newest}

    deleted: list[Path] = []
    for _stamp, path in archives:
        if path in retained:
            continue
        try:
            path.unlink()
            path.with_name(path.name + MANIFEST_SUFFIX).unlink(missing_ok=True)
        except OSError:  # pragma: no cover - permissions / concurrent removal
            logger.warning("retention could not delete %s", path)
            continue
        deleted.append(path)
        logger.info("retention deleted %s", path)
    return deleted


# --------------------------------------------------------------------------- #
# Restore
# --------------------------------------------------------------------------- #
def verify_archive(archive: str | Path, *, expected_sha256: str | None = None) -> str:
    """Prove the archive is readable gzip and matches a digest; return the digest.

    A digest is required: ``--sha256`` wins, otherwise the sibling manifest must
    exist and carry one. An archive with no way to verify its integrity is
    refused rather than restored on trust.
    """
    path = Path(archive)
    if not path.is_file():
        raise CorruptArchive(f"archive does not exist: {path}")
    expected = expected_sha256
    if not expected:
        manifest_path = path.with_name(path.name + MANIFEST_SUFFIX)
        if not manifest_path.is_file():
            raise CorruptArchive(
                f"no manifest beside {path.name}; pass --sha256 to verify the archive"
            )
        expected = str(_read_json(manifest_path).get("sha256") or "")
        if not expected:
            raise CorruptArchive(f"manifest beside {path.name} carries no sha256")
    actual = _sha256_file(path)
    if expected != actual:
        raise CorruptArchive(f"sha256 mismatch: archive is {actual}, expected {expected}")
    try:
        with gzip.open(path, "rb") as handle:
            while handle.read(GZIP_BLOCK):
                pass
    except (OSError, EOFError) as exc:
        raise CorruptArchive(f"archive is not a readable gzip file: {exc}") from exc
    return actual


def _snapshot_path(database_path: Path, moment: dt.datetime) -> Path:
    candidate = moment.astimezone(dt.UTC) if moment.tzinfo else moment
    while True:
        snapshot = database_path.with_name(
            f"{database_path.name}.pre-restore-{candidate.strftime(TIMESTAMP_FORMAT)}"
        )
        if not snapshot.exists():
            return snapshot
        candidate += dt.timedelta(seconds=1)


def restore_archive(
    archive: str | Path,
    database_path: str | Path,
    *,
    sha256: str | None = None,
    yes: bool = False,
    now: dt.datetime | None = None,
) -> RestoreResult:
    """Verify, snapshot and atomically replace the live database from an archive.

    Order matters: verification and decompression happen before the current
    database is touched, so a corrupt archive leaves the system exactly as it
    was. The pre-restore snapshot is taken through ``backup()`` rather than a
    file copy, because the live database may have a WAL to fold in.
    """
    if not yes:
        raise BackupRefused("restore requires --yes and a stopped service")
    source = Path(archive)
    verify_archive(source, expected_sha256=sha256)

    target = Path(database_path)
    _private_directory(target.parent)
    moment = now or utcnow()
    descriptor, staging = _private_temp(target.parent, prefix=".restore-", suffix=".tmp")
    os.close(descriptor)
    snapshot: Path | None = None
    try:
        _decompress(source, staging)
        _check_integrity(staging)
        if target.exists():
            snapshot = _snapshot_path(target, moment)
            _copy_database(target, snapshot)
        os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)

    # A stale WAL/SHM pair would resurrect pre-restore pages over the new file.
    for suffix in ("-wal", "-shm"):
        Path(f"{target}{suffix}").unlink(missing_ok=True)

    return RestoreResult(
        database_path=target,
        snapshot_path=snapshot,
        table_counts=table_counts(target),
    )


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #
def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        # Neutralise spreadsheet formula injection from user-controlled text.
        return "'" + value
    return value


def export_tables(
    database_path: str | Path,
    out_dir: str | Path,
    *,
    school_year_id: int | None = None,
    now: dt.datetime | None = None,
) -> ExportResult:
    """Dump every ``Base.metadata`` table to CSV plus a checksummed manifest.

    With ``school_year_id``, only tables that actually carry that column are
    filtered; the others are dumped in full. The table list is discovered, never
    written down, so a later session's table needs no change here.
    """
    source = Path(database_path)
    if not source.is_file():
        raise BackupError(f"database does not exist: {source}")
    destination = Path(out_dir)
    _private_directory(destination)
    generated_at = now or utcnow()

    connection = _connect(source, readonly=True)
    files: list[dict[str, Any]] = []
    written: list[Path] = []
    try:
        for name in _present_tables(connection):
            present = {
                str(row[1]) for row in connection.execute(f'PRAGMA table_info("{name}")').fetchall()
            }
            columns = [
                column.name
                for column in Base.metadata.tables[name].columns
                if column.name in present
            ]
            if not columns:
                logger.warning("export skipped %s: no overlapping columns", name)
                continue
            column_list = ", ".join(f'"{column}"' for column in columns)
            query = f'SELECT {column_list} FROM "{name}"'
            parameters: tuple[Any, ...] = ()
            filtered = school_year_id is not None and "school_year_id" in columns
            if filtered:
                query += ' WHERE "school_year_id" = ?'
                parameters = (school_year_id,)
            query += ' ORDER BY "id"' if "id" in columns else " ORDER BY rowid"

            csv_path = destination / f"{name}.csv"
            rows = 0
            descriptor, staging = _private_temp(destination, prefix=f".{name}-", suffix=".csv")
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(columns)
                    for row in connection.execute(query, parameters):
                        writer.writerow([_csv_value(value) for value in row])
                        rows += 1
                os.replace(staging, csv_path)
            finally:
                staging.unlink(missing_ok=True)
            written.append(csv_path)
            files.append(
                {
                    "file": csv_path.name,
                    "table": name,
                    "rows": rows,
                    "sha256": _sha256_file(csv_path),
                    "filtered": filtered,
                }
            )
    finally:
        connection.close()

    manifest: dict[str, Any] = {
        "database": str(source),
        "generated_at": _iso(generated_at),
        "school_year_id": school_year_id,
        "files": files,
    }
    _write_json(destination / "manifest.json", manifest)
    return ExportResult(out_dir=destination, manifest=manifest, files=written)


# --------------------------------------------------------------------------- #
# Seed and bootstrap
# --------------------------------------------------------------------------- #
def seed_levels(database_path: str | Path) -> int:
    """Insert the starter progression, but only into an empty ``levels`` table."""
    path = Path(database_path)
    if not path.is_file():
        raise BackupError(f"database does not exist: {path}")
    connection = _connect(path, readonly=False)
    try:
        existing = connection.execute("SELECT COUNT(*) FROM levels").fetchone()
        if existing is not None and int(existing[0]) > 0:
            return 0
        stamp = _sqlite_datetime(utcnow())
        connection.executemany(
            "INSERT INTO levels "
            "(name, code, stage, ordinal, passing_grade, is_active, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            [
                (name, code, stage, ordinal, 75.00, stamp, stamp)
                for name, code, stage, ordinal in STARTER_LEVELS
            ],
        )
        connection.commit()
        return len(STARTER_LEVELS)
    finally:
        connection.close()


def create_admin(database_path: str | Path, email: str, full_name: str) -> str:
    """Insert an active administrator and return the one-time temporary password."""
    address = email.strip()
    if "@" not in address or address.startswith("@") or address.endswith("@"):
        raise BackupError(f"not a valid email address: {email!r}")
    if len(address) > 255:
        raise BackupError("email address is too long")
    name = full_name.strip()
    if not name:
        raise BackupError("full name is required")

    password = secrets.token_urlsafe(12)
    path = Path(database_path)
    if not path.is_file():
        raise BackupError(f"database does not exist: {path}")
    stamp = _sqlite_datetime(utcnow())
    connection = _connect(path, readonly=False)
    try:
        cursor = connection.execute(
            "INSERT INTO users "
            "(email, full_name, role, password_hash, is_active, must_change_password, "
            "failed_attempts, created_at, updated_at) "
            "VALUES (?, ?, 'administrator', ?, 1, 1, 0, ?, ?)",
            (address, name, hash_password(password), stamp, stamp),
        )
        user_id = int(cursor.lastrowid or 0)
        connection.execute(
            "INSERT INTO audit_log "
            "(actor_user_id, action, entity_type, entity_id, before_json, after_json, ip, "
            "created_at) VALUES (NULL, ?, 'user', ?, NULL, ?, NULL, ?)",
            (
                "user.created",
                user_id,
                json.dumps({"email": address, "role": "administrator", "source": "cli"}),
                stamp,
            ),
        )
        connection.commit()
    except sqlite3.IntegrityError as exc:
        connection.rollback()
        raise BackupRefused(f"a user with email {address!r} already exists") from exc
    finally:
        connection.close()
    return password
