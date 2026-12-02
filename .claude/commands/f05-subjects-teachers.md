---
id: F05
wave: 1
depends: [F01]
unblocks: [F18, F23]
exclusive: true
description: "F05 · W1 Subjects and teachers"
argument-hint: "[optional scope note]"
---

# F05 · Subjects and teachers

## Session

Session **S05 of 26**. Run `/f05-subjects-teachers` alone and stop when the acceptance command is green.
Predecessor: S04 `/f04-levels-sections`. Next: S06 `/f06-school-years`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F05, then this file.

## Prompt

You are implementing **F05 · Subjects and teachers**.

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

Grades are captured per subject (PRD milestone 5), and the school keeps teacher records. Neither
needs a login in the MVP — teachers are data, not users — so both are plain master data the
administrator and registrar can read.

## Depends on / unblocks

Depends: F01. Unblocks: F18, F23.

## Owned files

- edit `backend/app/models/subject.py` (stub created by F01)
- edit `backend/app/models/teacher.py` (stub created by F01)
- edit `backend/app/routers/subjects.py` (stub created by F01)
- edit `backend/app/routers/teachers.py` (stub created by F01)
- create `backend/app/schemas/subject.py`
- create `backend/app/schemas/teacher.py`
- create `backend/app/services/subject_service.py`
- create `backend/app/services/teacher_service.py`
- create `backend/tests/test_subjects.py`
- create `backend/tests/test_teachers.py`

## Contract slice

### `subjects` — one global catalogue, **not** scoped to a level

```
subjects(
  id INTEGER PK,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NULL,
  is_active BOOLEAN NOT NULL DEFAULT 1,
  created_at, updated_at
)
```

```
GET   /subjects?q=&include_inactive=false   → envelope, ordered by code
GET   /subjects/{id}                        → 200 | 404
POST  /subjects                             → 201 | 409 duplicate code | 422
PATCH /subjects/{id}                        → 200 | 404 | 409 | 422
```

Writes: administrator. Reads: all three roles. `q` matches code or name, case-insensitive.

### `teachers` — records only, no credentials, no login

```
teachers(
  id INTEGER PK,
  employee_no TEXT NOT NULL UNIQUE,
  first_name TEXT NOT NULL,
  last_name TEXT NOT NULL,
  middle_name TEXT NULL,
  is_active BOOLEAN NOT NULL DEFAULT 1,
  created_at, updated_at
)
```

```
GET   /teachers?q=&include_inactive=false   → envelope, ordered by (last_name, first_name, id)
GET   /teachers/{id}                        → 200 | 404
POST  /teachers                             → 201 | 409 duplicate employee_no | 422
PATCH /teachers/{id}                        → 200 | 404 | 409 | 422
```

Writes: administrator. Reads: all three roles.

Validation: `code` and `employee_no` trimmed, non-empty, `<= 32` characters; names non-empty and
`<= 120` characters.

## Feature rules

- **Subjects carry no `level_id`.** A subject belongs to the school's catalogue, not to a level;
  curriculum mapping (which subject is taught in which level) is deliberately deferred. This keeps
  the feature self-contained in wave 1 and is recorded as an assumption in the operator guide (F25).
- **Teachers have no password, email, or role fields.** They must never be able to authenticate. Do
  not add `user_id`.
- Both entities are soft-deactivated, never deleted, because grades reference subjects.
- Neither entity is writable by the registrar in the MVP: the administrator owns master data.

## Tests to write

`tests/test_subjects.py`: create/list/search by code and name; duplicate code → 409 (case-insensitive
after trim); patch is audited; deactivated subjects are excluded unless `include_inactive`; registrar
and accounting read but cannot write (403).

`tests/test_teachers.py`: create/list ordered by last name; duplicate employee_no → 409; empty name →
422; patch is audited; **a teacher row can never authenticate** — assert there is no password or role
column on the model, and that `GET /teachers` works while `GET /auth/me` with a teacher-shaped
payload is meaningless (assert the users table has no matching row); non-admin write → 403.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_subjects.py tests/test_teachers.py -q"
```

Expected: all tests pass.

## Traps

- Code comparison must be case-insensitive for uniqueness but preserve the stored display value.
- `GET /teachers` ordering by last name must be deterministic; append `id` as a tiebreaker or
  pagination will skip rows.
- Do not reuse the `users` table for teachers "for convenience" — that would silently create a login.
- `middle_name` is nullable; an empty string from a form must be normalised to `NULL`.
