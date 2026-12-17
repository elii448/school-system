"""``python -m app.cli`` — the operator's entry point.

Five commands, one exit-code contract: ``0`` ok, ``2`` refused or corrupt, ``1``
unexpected. ``main(argv) -> int`` never raises for an expected failure and never
calls ``sys.exit``, so tests drive the real parser in-process; ``python -m
app.cli`` uses the same function and exits with its result.

The CLI is deliberately free of FastAPI, request state and the async engine. It
opens the SQLite file directly, which is also what lets it run from cron while
the API is stopped — the only safe setting for a restore.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from app.services import backup_service


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Backup, restore, export and bootstrap the school database.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="command")

    backup = subparsers.add_parser("backup", help="take a compressed, checksummed backup")
    backup.add_argument("--database", help="SQLite file (default: settings.database_url)")
    backup.add_argument("--dest", help="backup root directory (default: settings.backup_dir)")
    backup.set_defaults(handler=_backup)

    restore = subparsers.add_parser("restore", help="restore a backup archive")
    restore.add_argument("--archive", required=True, help="the .db.gz archive to restore")
    restore.add_argument("--database", help="SQLite file (default: settings.database_url)")
    restore.add_argument("--sha256", help="expected sha256 of the gzip archive")
    restore.add_argument(
        "--yes",
        action="store_true",
        help="confirm replacing the database (stop the API first)",
    )
    restore.set_defaults(handler=_restore)

    export = subparsers.add_parser("export", help="dump every table to CSV plus a manifest")
    export.add_argument("--database", help="SQLite file (default: settings.database_url)")
    export.add_argument("--out", required=True, help="directory to write the CSVs into")
    export.add_argument(
        "--school-year",
        type=int,
        dest="school_year",
        help="only filter tables that carry a school_year_id column",
    )
    export.set_defaults(handler=_export)

    admin = subparsers.add_parser("create-admin", help="create an administrator account")
    admin.add_argument("--email", required=True)
    admin.add_argument("--full-name", required=True)
    admin.add_argument("--database", help="SQLite file (default: settings.database_url)")
    admin.set_defaults(handler=_create_admin)

    seed = subparsers.add_parser("seed", help="seed starter reference data")
    seed.add_argument("--levels", action="store_true", help="seed the starter level list")
    seed.add_argument("--database", help="SQLite file (default: settings.database_url)")
    seed.set_defaults(handler=_seed)

    return parser


def _database(args: argparse.Namespace) -> Path:
    return Path(args.database) if args.database else backup_service.default_database_path()


def _destination(args: argparse.Namespace) -> Path:
    return Path(args.dest) if args.dest else backup_service.default_backup_dir()


def _print(payload: object) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _backup(args: argparse.Namespace) -> int:
    result = backup_service.create_backup(_database(args), _destination(args))
    _print(
        {
            "archive": str(result.archive),
            "sha256": result.sha256,
            "size_bytes": result.size_bytes,
            "table_counts": result.table_counts,
        }
    )
    return 0


def _restore(args: argparse.Namespace) -> int:
    result = backup_service.restore_archive(
        args.archive,
        _database(args),
        sha256=args.sha256,
        yes=bool(args.yes),
    )
    print(
        "restore complete; the service was assumed stopped. "
        "If it is running, restart it before accepting traffic.",
        file=sys.stderr,
    )
    if result.snapshot_path is not None:
        print(f"pre-restore copy: {result.snapshot_path}", file=sys.stderr)
    _print(
        {
            "database": str(result.database_path),
            "snapshot": str(result.snapshot_path) if result.snapshot_path else None,
            "table_counts": result.table_counts,
        }
    )
    return 0


def _export(args: argparse.Namespace) -> int:
    result = backup_service.export_tables(
        _database(args),
        Path(args.out),
        school_year_id=args.school_year,
    )
    _print(
        {
            "out_dir": str(result.out_dir),
            "manifest": str(result.out_dir / "manifest.json"),
            "files": len(result.manifest["files"]),
            "total_rows": sum(int(entry["rows"]) for entry in result.manifest["files"]),
        }
    )
    return 0


def _create_admin(args: argparse.Namespace) -> int:
    password = backup_service.create_admin(
        _database(args), email=args.email, full_name=args.full_name
    )
    print("one-time temporary password; it will not be shown again:", file=sys.stderr)
    _print({"email": args.email.strip(), "temporary_password": password})
    return 0


def _seed(args: argparse.Namespace) -> int:
    inserted = backup_service.seed_levels(_database(args))
    _print({"levels_inserted": inserted})
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse exits 2 on a usage error, 0 on --help
        return int(exc.code) if isinstance(exc.code, int) else 2

    handler = getattr(args, "handler", None)
    if handler is None:  # pragma: no cover - required=True already rejects this
        parser.print_usage(sys.stderr)
        return 2
    try:
        return int(handler(args))
    except backup_service.BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001 - the CLI boundary is the one catch-all
        print(f"unexpected error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover - exercised through subprocess only
    sys.exit(main())
