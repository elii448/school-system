# S09 · Backup, restore and exports

- Status: done
- Branch: `feat/backup-restore/f09`, branched from `feat/fee-schedules/f08` (guard verified:
  `S08-fee-schedules.md` says `- Status: done`, `feat/fee-schedules/f08` resolves, and
  `git merge-base --is-ancestor feat/fee-schedules/f08 HEAD` exits 0).
- Commands run:
  - `uv run pytest tests/test_backup.py -q` → **27 passed** (RED first: full-stub run was a
    collection error `ModuleNotFoundError: app.cli`; router-stub run was **4 failed / 20 passed** —
    the four `/system` HTTP tests 404'd against the F01 stub router)
  - `uv run pytest tests/test_rbac_matrix.py -q` → 29 passed (the sweep now covers the 3 new routes)
  - `uv run pytest tests/test_kernel.py tests/test_health.py -q` → 17 passed
  - `uv run ruff check` / `ruff format --check` on the 6 owned backend files → clean
  - `uv run pyright` on the 5 app files → 0 errors
  - `python3 scripts/check_features.py` → PASS, 26 features, 255 owned paths, 0 warnings
  - manual CLI: `python -m app.cli backup|seed|create-admin|export|restore` against
    `/tmp/f09-smoke/school.db` → every command printed its JSON summary and exited 0; the
    restore printed the pre-restore snapshot and per-table counts
- Shipped:
  - `backend/app/models/backup_run.py` — `BackupRun`, two CHECKs (`status`, `triggered_by`),
    `created_at` only (no `updated_at`, per contract)
  - `backend/app/schemas/system.py` — `BackupRunSummary`, `SystemStatus`, UTC validators
  - `backend/app/services/backup_service.py` — online `backup()`-based archive, gzip + sha256
    over the gzip bytes, sibling manifest, retention, verified atomic restore, generic CSV export,
    `seed_levels`, `create_admin`
  - `backend/app/cli.py` — `main(argv) -> int` with `backup / restore / export / create-admin /
    seed`, exit codes 0 / 2 / 1
  - `backend/app/routers/system.py` — `GET /status`, `GET /backups`, `POST /backups/run`,
    administrator-only, no restore route
  - `backend/scripts/backup.sh` — `exec python -m app.cli backup "$@"` wrapper
  - `backend/tests/test_backup.py` — 27 tests
- Deviations from the command file:
  - **Run-row lifecycle.** The contract says "insert a `backup_runs` row with `status='success'`
    … on any exception, update the row to `failed`". An `UPDATE` requires a prior row, so the run is
    inserted as `running`, then updated to `success` or `failed`. That is also what makes the
    `running` status in the DDL meaningful.
  - **`table_counts_json` describes the archive.** Counts are taken from the snapshot *after* the
    run row exists but *before* the success update, so they describe the archived bytes and a restore
    reproduces them exactly (proved by `test_backup_table_counts_describe_the_archive`).
  - **Manifest location** is `<archive>.manifest.json` (`backup-….db.gz.manifest.json`); the contract
    only says "a sibling `.manifest.json`".
  - **`sha256` scope** is the gzip file, recorded as `"sha256_scope": "gzip"` in the manifest.
  - **Restore refuses an unverifiable archive.** If neither `--sha256` nor a sibling manifest digest
    exists, restore exits 2 rather than restoring on trust (review finding — the contract's
    "verify … matches the manifest (or `--sha256`)" had been optional by omission).
  - **`--sha256`** is accepted by `restore`; the contract's usage line omits it but its behaviour
    names it.
  - **Retention semantics.** "Newest 30 daily" = the newest archive for each of the 30 most recent
    UTC days; "newest 12 first-of-month" = the newest archive on the 1st for each of the 12 most
    recent months; the archive just written is always retained. Sibling manifests are deleted with
    their archive.
  - **`seed` without `--levels`** also seeds the starter level list: levels are the only seedable
    reference data this session owns, and the flag is accepted for forward compatibility.
  - **`create-admin` writes an audit row** (`user.created`, actor `NULL`, source `cli`). The contract
    does not mention it; PROTOCOL invariant 4 requires every mutation to be audited.
  - **API run audit action** is `system.backup_run`, recorded in the request transaction before the
    archive work. The success/failed update happens on a second connection (the archive work runs in
    a worker thread), so the audit row and that update are not literally one transaction — a
    deliberate, documented deviation.
  - **`POST /system/backups/run` 500 detail is constant** ("The backup could not be completed");
    the exception is logged and the admin-only run row keeps its `error`. The first draft leaked
    SQLite messages and absolute paths in `detail`.
  - **`backup_count`** counts every run row (running + success + failed), not only successes.
  - **`is_stale`** is `true` when no successful run exists or the newest successful one is older
    than 24 h (`backup_service.STALE_AFTER`, single source of truth for the threshold).
  - **Export columns** are the intersection of `Base.metadata` columns and `PRAGMA table_info`, so
    exporting a database older than the metadata dumps the columns that exist instead of failing.
  - **`FEATURES.md` status rows left untouched** (S01–S08 precedent; the integrator owns the wave
    status table). `Makefile`'s `seed` placeholder is a shared file and was not edited.
- Review: `code-reviewer` and `security-reviewer` both ran (the diff touches authorisation, database
  queries, filesystem paths, credentials and a full-database copy). Both returned **FAIL** with no
  CRITICAL, and every HIGH was fixed before Gate 2:
  - **API backup could strand a `running` row** when the database file was missing — the existence
    check moved inside the guarded block so `_mark_failed` always runs; `_mark_failed` also refuses
    to invent a database file.
  - **A valid gzip that is not SQLite exited 1, not 2** — `_check_integrity` now maps
    `sqlite3.Error` to `CorruptArchive`; regression test added.
  - **History timestamps shipped without a UTC offset** while `/status` shipped `+00:00` —
    `BackupRunSummary` and `SystemStatus` now normalise through one validator; asserted in the
    envelope test.
  - **Missing manifest silently skipped digest verification** — restore now refuses; regression test
    added.
  - **Predictable staging names without `O_EXCL`** (symlink target + two same-second runs writing one
    file) — every archive, manifest, CSV and restore staging file now comes from `mkstemp` (0600),
    and `destination_lock` (`flock` on `<dest>/.backup.lock`) serialises backup/retention.
  - **Backup artifacts were world-readable** — all files are 0600 and destination subdirectories
    0700; verified with `ls -l`.
  - **CSV formula injection** from registrar-writable text (`=`, `+`, `-`, `@`, tab, CR) — exported
    strings are prefixed with `'`; regression test added.
  - Also fixed from MEDIUM findings: `_update_run` column allowlist, constant 500 detail, duplicate
    stale-threshold constant, retention failure no longer rewrites a successful run as failed,
    orphan manifests removed with their archive, retention test made non-vacuous.
- Residual, documented rather than patched:
  - The pre-restore snapshot is never pruned by retention (only `*.db.gz` archives are); operators
    prune it. Snapshot files are 0600.
  - `_copy_database` creates its target with `O_EXCL`, but a hostile writer able to create a symlink
    at the timestamped snapshot path *in the database directory* could still race it; that directory
    is the operator's own data directory, not a shared one.
  - `apply_retention` scopes deletions to the `--dest` tree by filename pattern; pointing `--dest`
    at a directory holding unrelated `backup-*.db.gz` files would delete them too (the contract makes
    `--dest` the backup root).
  - Concurrent `POST /backups/run` calls serialise on the destination lock but are not rate-limited;
    each still copies the whole database.
  - `seed_levels`/`create_admin` hand-write their INSERT column lists instead of using the ORM, so a
    future NOT NULL column on `levels`/`users` would need this file updated. The CLI is deliberately
    ORM-free (no async engine in cron).
  - The `_connect` read-only fallback re-opens read-write with `PRAGMA query_only` when a WAL
    database cannot be opened read-only; the contract's `mode=ro` is the primary path and the
    fallback is logged by absence of an error, not by an explicit warning.
  - Nested `<dest>/<YYYY>` directories are created with the process umask; the leaf month directory
    and all files are 0700/0600.
- Contract drift: **additive only** — the three documented endpoints and the DDL match the contract
  exactly; no field, column or route was added or removed. The CLI gained `restore --sha256` (named by
  the contract's behaviour) and `seed --database` (shared with every command).
- Downstream impact:
  - **F22** consumes `SystemStatus` / `BackupRunSummary` and the page envelope; `is_stale` and
    `last_backup_age_hours` are the staleness banner.
  - **F23** should add `/system/*` to its RBAC matrix rows (the generic guard sweep already covers
    them).
  - **F25** installs `scripts/backup.sh` as a daily timer and documents that restore needs a stopped
    service and, for an archive copied off-machine alone, an explicit `--sha256`.
  - **F26**'s restore drill can use `app.cli restore --yes`; the pre-restore snapshot is the rollback.
- Amendments created: none.
- Open questions for the user:
  1. Should `GET /system/status` expose the absolute database path to the UI, or only a basename?
     The contract says `database_path`; an absolute path is useful for the operator but is an
     information-disclosure trade-off.
  2. Should retention also prune `*.pre-restore-*` snapshots (e.g. keep the newest 5)?
