---
id: F07
wave: 2
session: 7
depends: [F02]
unblocks: [F10, F11, F23]
exclusive: true
branch: feat/students/f07
branched_from: feat/school-years/f06
description: "F07 · S07 Students"
argument-hint: "[optional scope note]"
---

# F07 · Students

## Branch

- **Branch:** `feat/students/f07`
- **Branched from:** `feat/school-years/f06` — the S06 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/school-years/f06` (stacked PR). Retarget to `main` only after S06's
  PR merges.

```bash
git switch feat/school-years/f06
git switch -c feat/students/f07
```

> **Guardrail — stop if S06 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S06-school-years.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/school-years/f06` succeeds.
> 3. On `feat/students/f07`, this exits 0:
>    `git merge-base --is-ancestor feat/school-years/f06 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S06 record. The sequence is strictly serial: S07's contract assumes the state
> S06 left behind.
>
> This feature is done only when `.claude/sessions/S07-students.md` says `- Status: done`;
> that record is what lets S08 begin.

## Session

Session **S07 of 26**. Run `/f07-students` alone and stop when the acceptance command is green.
Predecessor: S06 `/f06-school-years`. Next: S08 `/f08-fee-schedules`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F07, then this
file.

## Prompt

You are implementing **F07 · Students**.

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
`app/audit.py`, `app/pagination.py`, `app/models/user.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 3. The registrar enters a student once; everything else — enrollment, grades, ledger —
hangs off this single record. Search must be fast on enrollment day, and a student with history must
never be deleted.

## Depends on / unblocks

Depends: F02 (the registrar is a named actor). Unblocks: F10, F11, F15, F19, F23.

## Owned files

- edit `backend/app/models/student.py` (stub created by F01)
- edit `backend/app/routers/students.py` (stub created by F01)
- create `backend/app/schemas/student.py`
- create `backend/app/services/student_service.py`
- create `backend/tests/test_students.py`

## Contract slice

### Table

```
students(
  id INTEGER PK,
  student_no TEXT NOT NULL UNIQUE,          -- registrar may supply; otherwise generated
  first_name TEXT NOT NULL,
  middle_name TEXT NULL,
  last_name TEXT NOT NULL,
  suffix TEXT NULL,
  sex TEXT NOT NULL CHECK (sex IN ('male','female')),
  birth_date DATE NOT NULL,
  address TEXT NULL,
  guardian_name TEXT NULL,
  guardian_contact TEXT NULL,
  is_active BOOLEAN NOT NULL DEFAULT 1,
  created_by INTEGER NULL REFERENCES users(id),
  created_at, updated_at
)
CREATE INDEX ix_students_last_first ON students(last_name, first_name);
CREATE INDEX ix_students_birth ON students(birth_date);
```

### Endpoints (prefix `/students`)

```
GET   /students?q=&is_active=true&page=&page_size=
  200  envelope of StudentSummary
  `q` matches: exact `student_no` prefix, or a case-insensitive substring of
  any name part; results ordered by (last_name, first_name, id)

GET   /students/{id}                      → 200 | 404
POST  /students                           → 201 | 409 | 422
PATCH /students/{id}                      → 200 | 404 | 409 stale_write | 422
```

`POST` and `PATCH` require the `students:write` capability (registrar; administrator reads only in
the MVP). Reads are open to all three roles.

### Duplicate handling

`POST /students` body: `{first_name, last_name, middle_name?, suffix?, sex, birth_date, address?,
guardian_name?, guardian_contact?, student_no?, allow_duplicate?: bool = false}`.

Before insert, look for an active student with the same normalised `(last_name, first_name,
birth_date)`.

- Match found and `allow_duplicate` is false → **409**, `code:"possible_duplicate"`, and the problem
  body carries `errors: [{student_no, full_name, id}]` so the registrar sees who the candidate is.
- Match found and `allow_duplicate` is true → create anyway (twins exist), audit
  `student.created_duplicate`.
- Explicit duplicate `student_no` → 409 `code:"student_no_taken"` regardless of `allow_duplicate`.

### `student_no` generation

If omitted: `f"{current_year}-{next:04d}"` where `current_year` is the calendar year of creation
(UTC) and `next` is one more than the number of students created in that year. Retry once on a
uniqueness race, then 409. Never reuse a number, including for inactive students.

### Validation

Names trimmed, 1–80 chars, not empty after trim; `birth_date` not in the future and not before 1900;
`guardian_contact` up to 40 chars and free-form (no email assumption); `address` up to 300 chars.
`middle_name` and `suffix` empty strings are normalised to `null`.

## Feature rules

- Soft delete only: `is_active=false` via `PATCH`. There is no `DELETE` route.
- Deactivating a student does not touch enrollments, grades, or the ledger — later features rely on
  that history surviving.
- No student login, ever. Nothing here creates a `users` row.
- **Out of scope for this feature:** the profile aggregate. `FEATURES.md` mentions one; it is composed
  in the UI (F19) from `/students/{id}`, `/enrollments?student_id=`, and `/students/{id}/balance`.
  Building it here would force later features to edit this router. Record this in the session report.

## Tests to write

`tests/test_students.py`:

- create with generated `student_no`, format `YYYY-NNNN`, next one increments;
- create with an explicit `student_no`; duplicate → 409 `student_no_taken`;
- duplicate name+birthdate → 409 `possible_duplicate` with the candidate in `errors`;
- the same request with `allow_duplicate: true` → 201 and an audit row;
- twins (same name, same birthdate, different `allow_duplicate` sequence) both exist afterwards;
- search matches `student_no` prefix and a name substring; results ordered by last name then first;
- pagination is deterministic across pages with many identical last names;
- patch normalises empty `middle_name` to null and rejects a 400-char address → 422;
- birth date in the future → 422;
- deactivate sets `is_active=false`, the student disappears from the default list but is returned with
  `is_active=false`;
- accounting cannot create (403); accounting and administrator can read;
- audit rows for create, update, deactivate and duplicate-create.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_students.py -q"
```

Expected: all tests pass.

## Traps

- `student_no` generation must happen inside the same transaction as the insert, or two registrars at
  two desks can mint the same number.
- Name search on SQLite is case-insensitive only for ASCII with `COLLATE NOCASE`; store a normalised
  lowercase copy in the query (`func.lower(Student.last_name).like(...)`) rather than relying on
  collation, and keep the index on the raw columns for ordering.
- `errors` inside a problem+json body is a list; do not reuse Pydantic's validation-error shape for
  the duplicate candidates — use the documented `{student_no, full_name, id}` objects.
- Never return the guardian contact in list responses if a narrower summary is declared — keep
  `StudentSummary` and `StudentDetail` distinct.
