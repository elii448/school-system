---
id: F10
wave: 3
session: 10
depends: [F06, F07, F08]
unblocks: [F12, F13, F14, F15, F16, F19, F23]
exclusive: true
branch: feat/enrollment-core/f10
branched_from: feat/backup-restore/f09
description: "F10 · S10 Enrollment core"
argument-hint: "[optional scope note]"
---

# F10 · Enrollment core

## Branch

- **Branch:** `feat/enrollment-core/f10`
- **Branched from:** `feat/backup-restore/f09` — the S09 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/backup-restore/f09` (stacked PR). Retarget to `main` only after S09's
  PR merges.

```bash
git switch feat/backup-restore/f09
git switch -c feat/enrollment-core/f10
```

> **Guardrail — stop if S09 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S09-backup-restore.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/backup-restore/f09` succeeds.
> 3. On `feat/enrollment-core/f10`, this exits 0:
>    `git merge-base --is-ancestor feat/backup-restore/f09 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S09 record. The sequence is strictly serial: S10's contract assumes the state
> S09 left behind.
>
> This feature is done only when `.claude/sessions/S10-enrollment-core.md` says `- Status: done`;
> that record is what lets S11 begin.

## Session

Session **S10 of 26**. Run `/f10-enrollment-core` alone and stop when the acceptance command is
green. Predecessor: S09 `/f09-backup-restore`. Next: S11 `/f11-ledger-engine`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F10, then this
file.

## Prompt

You are implementing **F10 · Enrollment core**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `app/models/{student,school_year,level,section}.py`, `app/dependencies.py`,
`app/pagination.py`, `app/audit.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 3 is the hypothesis: the registrar places a student into a level and section for a year,
once. Everything accounting later sees hangs off this row. Duplicate placement is the failure mode
that creates two balances, so the database — not the form — must forbid it.

## Depends on / unblocks

Depends: F06, F07, F08. Unblocks: F12, F13, F14, F15, F16, F19, F23.

## Owned files

- edit `backend/app/models/enrollment.py` (stub created by F01)
- edit `backend/app/routers/enrollments.py` (stub created by F01)
- create `backend/app/schemas/enrollment.py`
- create `backend/app/services/enrollment_service.py`
- create `backend/tests/test_enrollments.py`

> F12 will later edit `services/enrollment_service.py` and `routers/enrollments.py` to post tuition
> charges. Keep `create_enrollment` and the status transition functions small, named, and free of
> charge logic so that edit is additive.

## Contract slice

### Table

```
enrollments(
  id INTEGER PK,
  student_id INTEGER NOT NULL REFERENCES students(id),
  school_year_id INTEGER NOT NULL REFERENCES school_years(id),
  level_id INTEGER NOT NULL REFERENCES levels(id),
  section_id INTEGER NULL REFERENCES sections(id),
  status TEXT NOT NULL CHECK (status IN ('enrolled','dropped','transferred_out','completed')),
  enrollment_date DATE NOT NULL,
  notes TEXT NULL,
  enrolled_by INTEGER NULL REFERENCES users(id),
  created_at, updated_at
)
CREATE UNIQUE INDEX ux_enrollments_active
  ON enrollments(student_id, school_year_id) WHERE status = 'enrolled';
CREATE INDEX ix_enrollments_year ON enrollments(school_year_id, level_id);
CREATE INDEX ix_enrollments_student ON enrollments(student_id);
```

### Endpoints (prefix `/enrollments`)

```
GET   /enrollments?student_id=&school_year_id=&level_id=&section_id=&status=&page=&page_size=
  200  envelope of EnrollmentSummary
GET   /enrollments/{id}                                   → EnrollmentDetail | 404
POST  /enrollments                                        → 201 | 409 | 422
PATCH /enrollments/{id}                                   → 200 | 404 | 409 | 422
POST  /enrollments/{id}/status                            → 200 | 404 | 409 invalid_transition
GET   /enrollments/suggested-placement?student_id=&school_year_id=  → 200
```

Writes: registrar (`enrollment:write`). Reads: all roles.

```
EnrollmentSummary {
  id, student_id, student_no, student_name,
  school_year_id, school_year_name,
  level_id, level_name, section_id, section_name,
  status, enrollment_date, created_at, updated_at
}

EnrollmentDetail { ...EnrollmentSummary, notes, enrolled_by, enrolled_by_name }
```

### Create

Body: `{student_id, school_year_id, level_id, section_id?, enrollment_date?, notes?, allow_repeat?: bool}`.

Validation, in order:

1. Student exists and `is_active` → else 422 `code:"inactive_student"` / 404.
2. School year exists.
3. Level exists.
4. If `section_id` is given: the section exists, `section.school_year_id == school_year_id`, and
   `section.level_id == level_id` → else 422 `code:"section_mismatch"`.
5. `enrollment_date` defaults to today in `Asia/Manila`; it must fall inside the school year's
   `start_date..end_date` → else 422 `code:"date_outside_year"`.
6. An active enrollment for (student, year) already exists → **409**
   `code:"already_enrolled"` with `errors:[{enrollment_id, level_name, section_name}]`. The registrar
   must change the existing record instead of creating a second one. `allow_repeat` does nothing and
   is rejected as unknown input — deliberately, because a second active record is the defect.
7. Insert; the partial unique index is the final guard: catch `IntegrityError` and translate to the
   same 409.

### Status transitions

```
enrolled        → dropped | transferred_out | completed
dropped         → enrolled
transferred_out → (terminal)
completed       → (terminal)
```

Any other transition → 409 `code:"invalid_transition"` naming the current and requested status.
`POST /status` body `{status, reason?}`; the reason is stored in `notes` together with the change.
Changing to `enrolled` from `dropped` re-arms the partial unique index — a conflict there is also a
409 `already_enrolled`.

### Placement change

`PATCH` accepts `{level_id?, section_id?, notes?, expected_updated_at?}`. Changing the level requires
the section (if any) to match the new level, otherwise 422. `expected_updated_at` mismatch → 409
`code:"stale_write"`.

### Suggested placement

`GET /enrollments/suggested-placement?student_id=&school_year_id=` returns:

```
{suggested_level_id, suggested_section_id, reason}
```

using the student's most recent enrollment in an **earlier** year: same level, reason
`"previous_level"`. If there is no earlier enrollment: `{null, null, "no_history"}`. If the student's
earliest year is the requested year, also `"no_history"`. This is a convenience for the desk; F14's
progression decisions are recorded separately and do not rewrite this suggestion.

## Feature rules

- Never delete an enrollment. Statuses carry history.
- One active enrollment per student per year is the invariant; everything downstream assumes it.
- The registrar does **not** need the year to be active — enrollment for a future year is legitimate.
  Default the year to the active one on the client, not by rejecting others here.
- No ledger, no fee, no grade logic in this feature. F12 and F13 add it.

## Tests to write

`tests/test_enrollments.py`:

- create with a section; detail returns level, section, year names;
- create without a section (placement pending) succeeds;
- section from another year → 422 `section_mismatch`; section whose level differs → 422 `section_mismatch`;
- enrollment date outside the year → 422 `date_outside_year`;
- inactive student → 422 `inactive_student`;
- second active enrollment for the same student+year → 409 `already_enrolled` with the existing
  enrollment id in `errors`;
- **database-level proof**: insert a second active row through the raw session and assert
  `IntegrityError` from `ux_enrollments_active`;
- dropping the first and enrolling again succeeds (the partial index allows it);
- status transitions: enrolled→dropped→enrolled allowed; enrolled→transferred_out→enrolled →
  409 `invalid_transition`; unknown status → 422;
- placement patch changes the section and rejects a mismatched level;
- stale `expected_updated_at` → 409;
- suggested placement returns the previous year's level and `no_history` for a first-year student;
- accounting cannot write (403) but can read;
- audit rows for create, status change and placement change.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_enrollments.py -q"
```

Expected: all tests pass, including the raw-insert proof of the partial index.

## Traps

- The partial index predicate uses `status = 'enrolled'`; SQLite requires it verbatim in
  `sqlite_where=text("status = 'enrolled'")`.
- `IntegrityError` must be caught around the `flush`, not the whole request, or a later unrelated
  failure gets misreported as `already_enrolled`.
- The list endpoint must join level/section/year names in one query; N+1 queries on a 60-student
  section will be noticed during enrollment week.
- `enrollment_date` is a `DATE`; do not store a datetime and rely on string comparison.
- Do not add a `student_name` column; derive it in the query.
