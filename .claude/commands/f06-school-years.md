---
id: F06
wave: 1
depends: [F01]
unblocks: [F08, F10, F11, F14, F18, F23]
exclusive: true
branch: feat/school-years/f06
branched_from: feat/subjects-teachers/f05
description: "F06 · W1 School years and activation"
argument-hint: "[optional scope note]"
---

# F06 · School years and activation

## Branch

- **Branch:** `feat/school-years/f06`
- **Branched from:** `feat/subjects-teachers/f05` — the S05 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/subjects-teachers/f05` (stacked PR). Retarget to `main` only after S05's
  PR merges.

```bash
git switch feat/subjects-teachers/f05
git switch -c feat/school-years/f06
```

> **Guardrail — stop if S05 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S05-subjects-teachers.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/subjects-teachers/f05` succeeds.
> 3. On `feat/school-years/f06`, this exits 0:
>    `git merge-base --is-ancestor feat/subjects-teachers/f05 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S05 record. The sequence is strictly serial: S06's contract assumes the state
> S05 left behind.
>
> This feature is done only when `.claude/sessions/S06-school-years.md` says `- Status: done`;
> that record is what lets S07 begin.

## Session

Session **S06 of 26**. Run `/f06-school-years` alone and stop when the acceptance command is green.
Predecessor: S05 `/f05-subjects-teachers`. Next: S07 `/f07-students`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F06, then this file.

## Prompt

You are implementing **F06 · School years and activation**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   kernel modules named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Kernel modules you may read: `app/dependencies.py`, `app/permissions.py`, `app/errors.py`,
`app/audit.py`, `app/pagination.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 2 and the "one shape now, extensibility later" constraint: the MVP models a school year
as a single annual period. Exactly one year is active at a time, so the enrollment desk never asks
which year it is working in, and every charge, payment, grade, and enrollment is scoped to one year.

## Depends on / unblocks

Depends: F01. Unblocks: F08, F10, F11, F14, F18, F23.

## Owned files

- edit `backend/app/models/school_year.py` (stub created by F01)
- edit `backend/app/routers/school_years.py` (stub created by F01)
- create `backend/app/schemas/school_year.py`
- create `backend/app/services/school_year_service.py`
- create `backend/tests/test_school_years.py`

## Contract slice

### Table

```
school_years(
  id INTEGER PK,
  name TEXT NOT NULL UNIQUE,              -- "2026-2027"
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT 0,
  created_at, updated_at
)
CREATE UNIQUE INDEX ux_school_years_active ON school_years(is_active) WHERE is_active = 1;
```

The partial unique index is the invariant: the database itself can hold at most one active year.

### Endpoints (prefix `/school-years`)

```
GET   /school-years?include_inactive=true    → envelope, ordered by start_date DESC
GET   /school-years/active                   → 200 the single active year, or 404 code:"no_active_year"
GET   /school-years/{id}                     → 200 | 404
POST  /school-years                          → 201 | 409 duplicate name | 422 invalid range
PATCH /school-years/{id}                     → 200 | 404 | 409 | 422
POST  /school-years/{id}/activate            → 200 | 404
```

Writes: administrator. Reads: all three roles.

### Activation

Inside one transaction (`session.begin()` with `BEGIN IMMEDIATE` semantics):

1. Load the target year; 404 if missing.
2. `UPDATE school_years SET is_active = 0 WHERE is_active = 1 AND id != :target`.
3. `UPDATE school_years SET is_active = 1 WHERE id = :target`.
4. Audit `school_year.activated` with the previous active id in `before_json`.

Activation is idempotent: activating the already-active year returns 200 and changes nothing.
There is no "deactivate" endpoint — deactivating the only active year would leave the school in a
state the PRD never describes, so the way to change the active year is to activate another one.

### Validation

- `name` trimmed, non-empty, matches `^\d{4}[-\u2013]\d{4}$` (a hyphen or en dash between two years).
- `end_date > start_date`; both are `DATE`, not datetime.
- Two years may not overlap: a new or patched range must not intersect any other year's range → 409
  `code:"overlapping_year"`.
- `PATCH` accepts `expected_updated_at`; a mismatch → 409 `code:"stale_write"`.

## Feature rules

- Year is the only calendar dimension. **Do not add `term`, `semester`, or `period` columns.** The
  PRD requires terms to be addable later without redefining a year, a level, or a tuition rate; that
  will be a nullable `term_id` added in a future migration, not a column here.
- The active year is the default for the enrollment desk and for every list endpoint in later
  features.
- Deleting a year is not possible; a year referenced by any record must never disappear.

## Tests to write

`tests/test_school_years.py`:

- create, read, list ordered by `start_date` descending;
- duplicate name → 409; invalid name format → 422; `end_date <= start_date` → 422;
- overlapping ranges → 409 `overlapping_year`;
- activate sets the target active and clears the previous one in a single call;
- **a second active year is impossible**: attempt a raw `UPDATE ... SET is_active = 1` on a
  different row inside the test session and assert `IntegrityError` from the partial unique index;
- activating the already-active year is a no-op 200;
- `GET /school-years/active` returns 404 `no_active_year` before any activation and the row after;
- stale `expected_updated_at` → 409;
- registrar/accounting read but cannot write (403);
- activation writes an audit row naming the previously active year.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_school_years.py -q"
```

Expected: all tests pass, including the raw-`UPDATE` proof that the partial index holds.

## Traps

- The partial unique index must be declared exactly as
  `Index("ux_school_years_active", "is_active", unique=True, sqlite_where=text("is_active = 1"))`.
  A plain `unique=True` on the column allows only one inactive year too, and the school needs several.
- SQLite has no native boolean; `sqlite_where=text("is_active = 1")` is required — `WHERE is_active`
  alone also works but be consistent within the file.
- Two concurrent activations must not both succeed: open the transaction with `BEGIN IMMEDIATE`
  (`async with session.begin()` on the engine configured for SQLite is not enough — issue
  `await session.execute(text("BEGIN IMMEDIATE"))` at the start, or serialise through a single
  `UPDATE` statement and rely on the unique index to reject the loser).
- `PATCH` must not be able to change `is_active` directly; toggling the year goes through
  `/activate`, otherwise the "no deactivation" rule is bypassable.
- The service returns the previous active id for the audit row — capture it before the update.
