---
id: F16
wave: 5
session: 16
depends: [F10, F13, F14]
unblocks: [F21, F23]
exclusive: true
branch: feat/transcripts/f16
branched_from: feat/reports/f15
description: "F16 · S16 Transcripts"
argument-hint: "[optional scope note]"
---

# F16 · Transcripts

## Branch

- **Branch:** `feat/transcripts/f16`
- **Branched from:** `feat/reports/f15` — the S15 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/reports/f15` (stacked PR). Retarget to `main` only after S15's
  PR merges.

```bash
git switch feat/reports/f15
git switch -c feat/transcripts/f16
```

> **Guardrail — stop if S15 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S15-reports.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/reports/f15` succeeds.
> 3. On `feat/transcripts/f16`, this exits 0:
>    `git merge-base --is-ancestor feat/reports/f15 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S15 record. The sequence is strictly serial: S16's contract assumes the state
> S15 left behind.
>
> This feature is done only when `.claude/sessions/S16-transcripts.md` says `- Status: done`;
> that record is what lets S17 begin.

## Session

Session **S16 of 26**. Run `/f16-transcripts` alone and stop when the acceptance command is green.
Predecessor: S15 `/f15-reports`. Next: S17 `/f17-web-shell-auth`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F16, then this
file.

## Prompt

You are implementing **F16 · Transcripts**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `app/models/{student,enrollment,grade,status_event,level,section,subject,
school_year}.py`, `app/dependencies.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 5: "a transcript of records derived from enrollment, grades, and status". Derived — not
stored — because the PRD also says report-card generation and formatting come later; the transcript is
a read model over records that already exist.

## Depends on / unblocks

Depends: F10, F13, F14. Unblocks: F21, F23.

## Owned files

- edit `backend/app/routers/transcripts.py` (stub created by F01)
- create `backend/app/schemas/transcript.py`
- create `backend/app/services/transcript_service.py`
- create `backend/tests/test_transcript.py`

## Contract slice

### Endpoint (prefix `/transcripts`)

```
GET /transcripts/students/{student_id}   → 200 Transcript | 404 student_not_found
```

Reads: administrator, registrar, accounting (a balance question often needs the academic history).

### Shape

```
Transcript {
  student: {id, student_no, full_name, sex, birth_date},
  years: [TranscriptYear],          -- ascending by school year start_date
  overall_status: 'graduated' | 'transferred_out' | 'enrolled' | 'inactive' | 'no_record',
  generated_at
}

TranscriptYear {
  school_year_id, school_year_name,
  level_id, level_name, section_id, section_name,
  enrollment_status: 'enrolled'|'dropped'|'transferred_out'|'completed'|null,
  subjects: [{subject_id, code, name, grade, remarks}],   -- ordered by subject code
  average: number | null,
  decision: 'promoted'|'retained'|'graduated'|'transferred_out'|'transferred_in'|null,
  decision_date, decision_notes
}
```

### Derivation rules

- One `TranscriptYear` per enrollment the student has ever had, plus any year that has a status event
  without an enrollment (should not happen; render it with `enrollment_status: null` rather than
  dropping it).
- `subjects` come from the grades of that enrollment; a subject with no grade does not appear. A year
  with an enrollment but no grades still appears with `subjects: []` and `average: null`.
- `average` = arithmetic mean of grades whose `remarks != 'incomplete'`, rounded half-up to two
  decimals; `null` when there are none. Computed in Python from `Decimal` values, never float.
- `decision` is the status event for that (student, year), or `null`.
- `overall_status`, first match wins:
  1. any `graduated` event → `'graduated'`;
  2. the latest event is `transferred_out` → `'transferred_out'`;
  3. an active enrollment in the currently active school year → `'enrolled'`;
  4. no enrollments at all → `'no_record'`;
  5. otherwise → `'inactive'`.
- No `average` across years, no GPA, no ranking, no credit units. Those are report-card concerns and
  are deferred.

## Feature rules

- Nothing is stored. No `transcripts` table, no snapshot column.
- The transcript is a faithful read of the records; it never fills gaps, never invents a grade for a
  subject with none, and never hides a failed or incomplete grade.
- A transferred-in student shows only the years actually recorded; the transcript must not claim
  history the system does not have (the PRD's legacy data is unrecoverable).

## Tests to write

`tests/test_transcript.py`:

- three-year fixture (enrolled → promoted → enrolled → promoted → enrolled → graduating) renders three
  years in ascending order with the right levels and decisions;
- averages: grades 80/90/100 → `90.00`; one grade `incomplete` excluded from the average but still
  listed with `remarks: 'incomplete'`;
- a year with an enrollment but no grades → `subjects: []`, `average: null`, year still present;
- a transferred-in student with one year of grades shows exactly one year;
- a retained student shows the same level in consecutive years;
- `overall_status` cases: graduated wins; latest `transferred_out`; active enrollment → `enrolled`;
  no enrollments → `no_record`;
- subjects ordered by code within a year;
- unknown student → 404;
- accounting can read; audit is not written by a read;
- the response contains no `password` or ledger field.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_transcript.py -q"
```

Expected: all tests pass.

## Traps

- `Numeric(4,2)` reads back as `Decimal`; averaging with `sum(...)/len(...)` on `Decimal` is fine, but
  `round()` uses banker's rounding — use `quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)`.
- Two enrollments in one year cannot exist while both are `enrolled`, but a dropped one plus a later
  active one can; order years by `start_date` and render both rows rather than merging them.
- Do not `JOIN` grades without the enrollment id — a student's grades in another year must not leak
  into this year's list.
- `overall_status` needs one query for events, one for enrollments, one for the active year; do not
  walk years in Python and then re-query per year.
