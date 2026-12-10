---
id: F13
wave: 4
session: 13
depends: [F10]
unblocks: [F16, F21, F23]
exclusive: true
branch: feat/grades/f13
branched_from: feat/enrollment-charges/f12
description: "F13 · S13 Grades"
argument-hint: "[optional scope note]"
---

# F13 · Grades

## Branch

- **Branch:** `feat/grades/f13`
- **Branched from:** `feat/enrollment-charges/f12` — the S12 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/enrollment-charges/f12` (stacked PR). Retarget to `main` only after S12's
  PR merges.

```bash
git switch feat/enrollment-charges/f12
git switch -c feat/grades/f13
```

> **Guardrail — stop if S12 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S12-enrollment-charges.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/enrollment-charges/f12` succeeds.
> 3. On `feat/grades/f13`, this exits 0:
>    `git merge-base --is-ancestor feat/enrollment-charges/f12 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S12 record. The sequence is strictly serial: S13's contract assumes the state
> S12 left behind.
>
> This feature is done only when `.claude/sessions/S13-grades.md` says `- Status: done`;
> that record is what lets S14 begin.

## Session

Session **S13 of 26**. Run `/f13-grades` alone and stop when the acceptance command is green.
Predecessor: S12 `/f12-enrollment-charges`. Next: S14 `/f14-progression`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F13, then this
file.

## Prompt

You are implementing **F13 · Grades**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `app/models/{enrollment,subject,level}.py`, `app/dependencies.py`,
`app/pagination.py`, `app/audit.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 5. Grades are captured so a transcript can be derived later; the PRD explicitly defers
report cards, so this stores one number per subject per enrollment and nothing more. The working
assumption is that the **registrar** encodes grades — teachers have no accounts.

## Depends on / unblocks

Depends: F10. Unblocks: F16, F21, F23.

## Owned files

- edit `backend/app/models/grade.py` (stub created by F01)
- edit `backend/app/routers/grades.py` (stub created by F01)
- create `backend/app/schemas/grade.py`
- create `backend/app/services/grade_service.py`
- create `backend/tests/test_grades.py`

## Contract slice

### Table

```
grades(
  id INTEGER PK,
  enrollment_id INTEGER NOT NULL REFERENCES enrollments(id),
  subject_id INTEGER NOT NULL REFERENCES subjects(id),
  school_year_id INTEGER NOT NULL REFERENCES school_years(id),   -- denormalised for reporting
  grade NUMERIC(4,2) NOT NULL CHECK (grade >= 0 AND grade <= 100),
  remarks TEXT NULL CHECK (remarks IS NULL OR remarks IN ('passed','failed','incomplete')),
  recorded_by INTEGER NULL REFERENCES users(id),
  recorded_at DATETIME NOT NULL,
  created_at, updated_at,
  UNIQUE (enrollment_id, subject_id)
)
CREATE INDEX ix_grades_student_year ON grades(school_year_id, subject_id);
```

`school_year_id` is copied from the enrollment at write time and never updated — an enrollment's year
cannot change, so the copy cannot drift.

### Endpoints (prefix `/grades`)

```
GET  /grades?enrollment_id=                       → envelope of GradeOut
GET  /grades/students/{student_id}?school_year_id= → envelope of GradeOut (all years when omitted)
PUT  /grades/enrollments/{enrollment_id}
  body: {entries: [{subject_id, grade, remarks?}]}
  200  {saved: int, items: [GradeOut]}
  404  unknown enrollment | 422
```

Writes: registrar (`grades:write`). Reads: administrator and registrar; accounting has no grade
capability and gets 403.

```
GradeOut {id, enrollment_id, subject_id, subject_code, subject_name,
          school_year_id, grade, remarks, recorded_by, recorded_at}
```

`grade` is serialised as a number with two decimals.

### Upsert rules (`PUT` is a full batch write, idempotent)

- Each entry upserts on `(enrollment_id, subject_id)`; a second identical `PUT` changes nothing but
  the `updated_at`.
- `grade` between 0 and 100 inclusive, at most two decimals; `75.555` → 422.
- When `remarks` is omitted, derive it from the enrollment's level `passing_grade`:
  `grade >= passing_grade` → `passed`, else `failed`.
- `incomplete` may be set explicitly; `passed`/`failed` may override the derived value — the registrar
  can record a compassionate pass.
- An `incomplete` grade is excluded from the transcript average (F16) but still listed.
- Unknown `subject_id` → 422 naming the index of the offending entry; unknown enrollment → 404.
- The enrollment's `status` does not block grade entry — grades may be corrected after completion;
  the permission model, not the status, protects the data.

## Feature rules

- One grade per subject per enrollment. There is no history of edits beyond the audit log.
- No weighting, no components (quiz/assignment/exam), no units. Deferred with report cards.
- No teacher identity on a grade — `recorded_by` is the registrar's user id.
- `remarks` never stores free text; it is an enum.

## Tests to write

`tests/test_grades.py`:

- bulk upsert 3 subjects → 3 rows, `saved: 3`, derived `remarks` correct on each side of the threshold;
- repeating the same `PUT` → `saved: 3` again, no duplicates, values unchanged;
- `grade: 101` → 422; `grade: -1` → 422; three decimals → 422;
- `remarks: "incomplete"` persists; explicit `passed` overrides a failing numeric grade;
- a subject not in the catalogue → 422 identifying the entry;
- the same subject on a different enrollment is an independent row;
- `GET /grades/students/{id}` returns every year, and filters with `school_year_id`;
- `school_year_id` on the row matches the enrollment's year;
- accounting → 403 on both read and write; administrator reads, cannot write;
- audit rows for each upsert batch.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_grades.py -q"
```

Expected: all tests pass.

## Traps

- `NUMERIC(4,2)` on SQLite is stored as float by the driver; convert with `Decimal(str(value))` before
  persistence and compare with the level threshold using `Decimal`, not float, or `74.99 >= 75` edge
  cases flip.
- The unique constraint must be a real `UniqueConstraint("enrollment_id","subject_id")`; an
  application-only check lets concurrent batches duplicate.
- "Full batch write" must not delete grades for subjects omitted from `entries` — omitting a subject
  means "leave it alone", never "clear it".
- Rounding: reject three-decimal input at the schema level (`multiple_of=Decimal("0.01")`) rather than
  silently rounding, because a rounded grade is an incorrect legal record.
