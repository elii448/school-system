---
id: F14
wave: 4
session: 14
depends: [F06, F10]
unblocks: [F16, F21, F23]
exclusive: true
branch: feat/progression/f14
branched_from: feat/grades/f13
description: "F14 · S14 Progression and status events"
argument-hint: "[optional scope note]"
---

# F14 · Progression and status events

## Branch

- **Branch:** `feat/progression/f14`
- **Branched from:** `feat/grades/f13` — the S13 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/grades/f13` (stacked PR). Retarget to `main` only after S13's
  PR merges.

```bash
git switch feat/grades/f13
git switch -c feat/progression/f14
```

> **Guardrail — stop if S13 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S13-grades.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/grades/f13` succeeds.
> 3. On `feat/progression/f14`, this exits 0:
>    `git merge-base --is-ancestor feat/grades/f13 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S13 record. The sequence is strictly serial: S14's contract assumes the state
> S13 left behind.
>
> This feature is done only when `.claude/sessions/S14-progression.md` says `- Status: done`;
> that record is what lets S15 begin.

## Session

Session **S14 of 26**. Run `/f14-progression` alone and stop when the acceptance command is green.
Predecessor: S13 `/f13-grades`. Next: S15 `/f15-reports`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F14, then this
file.

## Prompt

You are implementing **F14 · Progression and status events**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `app/models/{enrollment,level,school_year}.py`,
`app/services/enrollment_service.py` (F10, F12), `app/dependencies.py`, `app/audit.py`,
`tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 5 models progression and transfers as **manual status decisions** — promoted, retained,
graduated, transferred out, transferred in — because the school currently decides these by hand and
wants the record, not an algorithm. An append-only event per year is the smallest thing that
reproduces how the registrar thinks.

## Depends on / unblocks

Depends: F06, F10. Unblocks: F16, F21, F23.

## Owned files

- edit `backend/app/models/status_event.py` (stub created by F01)
- edit `backend/app/routers/status_events.py` (stub created by F01)
- create `backend/app/schemas/status_event.py`
- create `backend/app/services/progression_service.py`
- create `backend/tests/test_progression.py`
- edit `backend/app/services/enrollment_service.py` (created by F10, edited by F12)
- edit `backend/app/schemas/enrollment.py` (created by F10, edited by F12)

## Contract slice

### Table (append-only — no update, no delete endpoint)

```
status_events(
  id INTEGER PK,
  student_id INTEGER NOT NULL REFERENCES students(id),
  school_year_id INTEGER NOT NULL REFERENCES school_years(id),
  decision TEXT NOT NULL CHECK (decision IN
      ('promoted','retained','graduated','transferred_out','transferred_in')),
  from_level_id INTEGER NULL REFERENCES levels(id),
  to_level_id INTEGER NULL REFERENCES levels(id),
  effective_date DATE NOT NULL,
  notes TEXT NULL,
  decided_by INTEGER NULL REFERENCES users(id),
  created_at,
  UNIQUE (student_id, school_year_id)     -- one decision per student per school year
)
CREATE INDEX ix_status_events_student ON status_events(student_id, school_year_id);
```

### Endpoints (prefix `/status-events`)

```
GET  /status-events?student_id=&school_year_id=&decision=   → envelope of StatusEventOut
GET  /status-events/students/{student_id}/history           → ordered by year, ascending
POST /status-events                                         → 201 | 409 | 422
```

Writes: registrar (`grades:write` is the progression capability — reuse it; do not add a capability,
because `permissions.py` is shared). Reads: administrator and registrar; accounting 403.

```
StatusEventOut {id, student_id, school_year_id, decision, from_level_id, from_level_name,
                to_level_id, to_level_name, effective_date, notes, decided_by, decided_by_name}
```

### Decision semantics (all in one transaction, then audit `progression.decided`)

| decision | `from_level` | `to_level` | enrollment side effect |
|---|---|---|---|
| `promoted` | the year's enrollment level | the level with `ordinal = from.ordinal + 1` (map by ordinal; 422 `no_next_level` when absent) | enrollment → `completed` |
| `retained` | the year's enrollment level | same as `from_level` | enrollment → `completed` |
| `graduated` | the year's enrollment level | `NULL` | enrollment → `completed` |
| `transferred_out` | the year's enrollment level | `NULL` | enrollment → `transferred_out` |
| `transferred_in` | `NULL` | the year's enrollment level | no change |

Rules:

- The student must have an enrollment in that school year, else 422 `code:"no_enrollment"`.
- A second decision for the same (student, year) → 409 `code:"already_decided"`; the unique index is
  the final guard.
- `effective_date` defaults to today in `Asia/Manila` and must lie within the school year.
- `from_level`/`to_level` in the request body are ignored if supplied; they are derived. Accepting
  them would let the API record a progression that did not happen.
- Enrollment side effects use `enrollment_service`'s status transition helper, not a raw update.

### Graduation guard (edit `enrollment_service.py` + `schemas/enrollment.py`)

`create_enrollment` gains one check before insert: if the student has any `graduated` status event →
409 `code:"student_graduated"`. The create body gains `allow_graduated: bool = false`; when true the
enrollment proceeds and the audit row notes the override. "Graduated" is derived from the event table —
do **not** add a column to `students`, which this feature does not own.

## Feature rules

- Append-only. A wrong decision is corrected by a new decision for a **later** year, or by a manual
  database fix documented under "Open questions" — never by editing this table.
- The PRD's open question "who has authority to decide progression" is unresolved; `decided_by` plus
  the audit log records the actor so an approval step can be layered on later without a schema change.
- No automatic promotion, no ranking, no merit rules.

## Tests to write

`tests/test_progression.py`:

- promote a student → event with the next level by ordinal, enrollment becomes `completed`;
- promote the top level (no next ordinal) → 422 `no_next_level`;
- retain → `to_level == from_level`, enrollment `completed`, and next year's enrollment at the same
  level succeeds;
- graduate → `to_level` null, enrollment `completed`, and a later `POST /enrollments` → 409
  `student_graduated`, while `allow_graduated: true` succeeds and audits the override;
- transfer out → enrollment `transferred_out`; transfer in → no enrollment status change;
- a decision for a year with no enrollment → 422 `no_enrollment`;
- two decisions in the same year → 409 `already_decided` (and a raw second insert raises
  `IntegrityError`);
- `effective_date` outside the school year → 422;
- supplied `from_level_id`/`to_level_id` in the body are ignored;
- accounting → 403; audit row names the actor and the decision.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_progression.py tests/test_enrollments.py tests/test_enrollment_charges.py -q"
```

Expected: all three files pass — F10's and F12's tests must still pass after the edits.

## Traps

- "Next level" is by `ordinal`, not by id. Tertiary and secondary share one sequence in this MVP.
- The status helper may refuse `completed` from `dropped`; record the decision and raise the same way
  F10 does rather than forcing the update.
- The graduated guard must run inside the enrollment transaction, after student validation — a
  graduated student must not create a student row, a charge, or an enrollment.
- Editing `schemas/enrollment.py` twice across sessions (F12 then F14) is expected; add only the
  `allow_graduated` field and leave F12's additions intact.
- `decided_by` must be the authenticated user, never a client-supplied id.
