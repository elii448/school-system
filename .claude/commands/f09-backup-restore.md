---
id: F09
wave: 2
session: 9
depends: [F01]
unblocks: [F22, F23]
exclusive: true
branch: feat/backup-restore/f09
branched_from: feat/fee-schedules/f08
description: "F09 · S09 Backup, restore and exports"
argument-hint: "[optional scope note]"
---

# F09 · Backup, restore and exports

## Branch

- **Branch:** `feat/backup-restore/f09`
- **Branched from:** `feat/fee-schedules/f08` — the S08 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/fee-schedules/f08` (stacked PR). Retarget to `main` only after S08's
  PR merges.

```bash
git switch feat/fee-schedules/f08
git switch -c feat/backup-restore/f09
```

> **Guardrail — stop if S08 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S08-fee-schedules.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/fee-schedules/f08` succeeds.
> 3. On `feat/backup-restore/f09`, this exits 0:
>    `git merge-base --is-ancestor feat/fee-schedules/f08 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S08 record. The sequence is strictly serial: S09's contract assumes the state
> S08 left behind.
>
> This feature is done only when `.claude/sessions/S09-backup-restore.md` says `- Status: done`;
> that record is what lets S10 begin.

## Session

Session **S09 of 26**. Run `/f09-backup-restore` alone and stop when the acceptance command is green.
Predecessor: S08 `/f08-fee-schedules`. Next: S10 `/f10-enrollment-core`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F09, then this
file.

## Prompt

You are implementing **F09 · Backup, restore and exports**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   kernel modules named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Kernel modules you may read: `app/config.py`, `app/database.py`, `app/dependencies.py`,
`app/permissions.py`, `app/audit.py`, `app/models/__init__.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD's problem statement ends with the worst fact: **there is no backup, and the legacy data may
already be gone.** A system that replaces that legacy application but can itself be lost would repeat
the same failure. This feature is why the MVP is allowed to exist at all.

## Depends on / unblocks

Depends: F01. Unblocks: F22, F23.

## Owned files

- edit `backend/app/models/backup_run.py` (stub created by F01)
- edit `backend/app/routers/system.py` (stub created by F01)
- create `backend/app/cli.py`
- create `backend/app/services/backup_service.py`
- create `backend/app/schemas/system.py`
- create `backend/scripts/backup.sh`
- create `backend/tests/test_backup.py`

## Contract slice

### Table

```
backup_runs(
  id INTEGER PK,
  started_at DATETIME NOT NULL,
  finished_at DATETIME NULL,
  status TEXT NOT NULL CHECK (status IN ('running','success','failed')),
  archive_path TEXT NULL,
  size_bytes INTEGER NULL,
  sha256 TEXT NULL,
  table_counts_json TEXT NULL,
  error TEXT NULL,
  triggered_by TEXT NOT NULL CHECK (triggered_by IN ('cli','api')),
  created_at
)
```

### CLI (`python -m app.cli <command>`, exit codes: 0 ok, 2 refused/corrupt, 1 unexpected)

```
backup   [--database PATH] [--dest DIR]         → prints JSON {archive, sha256, size_bytes, table_counts}
restore  --archive PATH [--database PATH] [--yes]
                                                → verifies sha256; refuses corrupt (exit 2);
                                                  copies the current db to `<db>.pre-restore-<UTC ts>`;
                                                  prints per-table counts after restore
export   [--database PATH] --out DIR [--school-year ID]
                                                → one CSV per table in Base.metadata + manifest.json
create-admin --email EMAIL --full-name NAME
                                                → prints a one-time temporary password
seed     [--levels]
                                                → inserts a starter K-12 + tertiary level list
```

Behaviour:

- **backup** — open the source database read-only, use `sqlite3.Connection.backup()` to a temp file
  (online, WAL-safe), gzip it, compute `sha256`, write
  `<dest>/<YYYY>/<MM>/backup-<UTC yyyymmddThhmmssZ>.db.gz`, write a sibling `.manifest.json`, insert a
  `backup_runs` row with `status='success'` and `table_counts_json`. On any exception, update the row
  to `failed` with the error and re-raise.
- **restore** — refuse without `--yes`; verify the gzip decompresses and its `sha256` matches the
  manifest (or `--sha256` argument); if not, exit 2 and leave the database untouched; snapshot the
  current database first; then atomically replace it; print counts for every table.
- **export** — dump **every table present in `Base.metadata`** to CSV with a header row, plus
  `manifest.json` containing file name, row count, and sha256 per file. With `--school-year`, only
  tables that have a `school_year_id` column are filtered; the rest are dumped in full. This
  automatically covers tables added by later sessions — do not hardcode a table list.
- **retention** — after a successful backup, keep the newest 30 daily archives and the newest 12
  first-of-month archives; delete older ones. Never delete the newest archive. Log deletions.
- **seed** — idempotent; inserts the starter levels only when the table is empty.

### Endpoints (prefix `/system`, administrator only)

```
GET  /system/status
  200 {app_version, database_path, last_backup_at, last_backup_age_hours,
       is_stale: bool,          -- true when no backup in 24h or none exists
       backup_count, currency}

GET  /system/backups?page=&page_size=
  200 envelope of BackupRunSummary {id, started_at, finished_at, status,
       archive_path, size_bytes, sha256, triggered_by, error}

POST /system/backups/run
  200 BackupRunSummary (status success) | 500 code:"backup_failed"
  runs synchronously inside the request, `triggered_by='api'`
```

### Scheduling

`scripts/backup.sh` wraps `python -m app.cli backup` and exits with its status; the deployment docs
(F25) install it as a daily cron/timer. The API exposes staleness (`is_stale`) so a silent failure is
visible on the system page rather than discovered during an audit.

## Feature rules

- The backup file is the unit of truth for durability. Never back up by copying an open database file
  with `cp` — use the SQLite backup API.
- Restore never runs while the API is serving in production; the CLI documents "stop the service
  first" and the endpoint set contains **no restore route**.
- Exports are additive and generic; they must never need editing when later sessions add tables.
- No encryption and no cloud upload in the MVP — the off-machine copy is an operator step documented
  in F25.

## Tests to write

`tests/test_backup.py`:

- backup produces a gzip archive, a manifest, a `success` run row, and correct `table_counts_json`;
- restore of a backup taken after inserting rows reproduces the same per-table counts, after the
  database has been mutated in between;
- a pre-restore copy of the previous database exists after restore;
- a truncated/corrupted archive → exit code 2, database unchanged, no run row marked success;
- retention: given 40 daily archives and 20 monthly, after a new backup only 30 daily and 12 monthly
  remain, and the newest is never deleted;
- export writes one CSV per table in `Base.metadata`, every file has a header row, `manifest.json`
  row counts match the file line counts, and `--school-year` filters only tables that carry the
  column;
- `create-admin` inserts an active administrator with `must_change_password=true`;
- `GET /system/status` reports `is_stale=true` when there is no backup and false right after
  `POST /system/backups/run`;
- the system endpoints are administrator-only (registrar → 403).

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_backup.py -q"
```

Expected: all tests pass; a manual `uv run python -m app.cli backup --database ./data/school.db --dest /tmp/sms-backups`
prints a JSON summary and creates the archive.

## Traps

- `sqlite3.Connection.backup()` needs the source connection opened without a write transaction; use
  `sqlite3.connect(f"file:{path}?mode=ro", uri=True)` for the source.
- Restoring over a live WAL database leaves `-wal`/`-shm` files that resurrect old data — delete the
  `-wal` and `-shm` siblings after replacing the file, and say so in the restore printout.
- `Base.metadata` is only complete after every model module has been imported; import
  `app.models` explicitly in `cli.py` before iterating.
- Tests must pass an explicit `--database` in `tmp_path`; never touch `./data/school.db`.
- The `sha256` must be computed over the **uncompressed** contents or over the gzip file —
  pick the gzip file, and record exactly that in the manifest so verification is unambiguous.
- A failed backup must still leave a `failed` run row; wrap the insert/update so the row exists even
  when the archive step throws.
