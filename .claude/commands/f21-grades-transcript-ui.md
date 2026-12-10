---
id: F21
wave: 6
session: 21
depends: [F13, F14, F16]
unblocks: [F24, F25]
exclusive: true
branch: feat/grades-transcript-ui/f21
branched_from: feat/accounting-ui/f20
description: "F21 · S21 Grades, progression and transcript UI"
argument-hint: "[optional scope note]"
---

# F21 · Grades, progression and transcript UI

## Branch

- **Branch:** `feat/grades-transcript-ui/f21`
- **Branched from:** `feat/accounting-ui/f20` — the S20 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/accounting-ui/f20` (stacked PR). Retarget to `main` only after S20's
  PR merges.

```bash
git switch feat/accounting-ui/f20
git switch -c feat/grades-transcript-ui/f21
```

> **Guardrail — stop if S20 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S20-accounting-ui.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/accounting-ui/f20` succeeds.
> 3. On `feat/grades-transcript-ui/f21`, this exits 0:
>    `git merge-base --is-ancestor feat/accounting-ui/f20 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S20 record. The sequence is strictly serial: S21's contract assumes the state
> S20 left behind.
>
> This feature is done only when `.claude/sessions/S21-grades-transcript-ui.md` says `- Status: done`;
> that record is what lets S22 begin.

## Session

Session **S21 of 26**. Run `/f21-grades-transcript-ui` alone and stop when the acceptance command is
green. Predecessor: S20 `/f20-accounting-ui`. Next: S22 `/f22-system-backup-ui`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F21, then this
file.

## Prompt

You are implementing **F21 · Grades, progression and transcript UI**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files". F21 edits the three placeholders F19 created
   (Grades, Status, Transcript) and leaves `LedgerTab` to F20.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `web/src/lib/*`, `web/src/api/generated/schema.d.ts`,
`web/src/components/students/StudentHeader.tsx` (F19), the backend schemas for F13, F14, F16.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 5, and its working assumption: the registrar encodes grades. That makes speed and
legibility of entry the whole feature — one grid, one save, clear validation — so a term's grades go
in without a fight. Progression is a decision the registrar makes and records, not a calculation.

## Depends on / unblocks

Depends: F13, F14, F16. Unblocks: F24, F25.

## Owned files

- edit `web/src/components/students/tabs/GradesTab.tsx` (replaces the F19 placeholder)
- edit `web/src/components/students/tabs/StatusTab.tsx` (replaces the F19 placeholder)
- edit `web/src/components/students/tabs/TranscriptTab.tsx` (replaces the F19 placeholder)
- create `web/src/components/grades/GradeGrid.tsx`
- create `web/src/components/grades/ProgressionForm.tsx`
- create `web/src/components/transcript/TranscriptView.tsx`
- create `web/tests/grades.test.tsx`

## Contract slice

### `GradesTab`

Enrollment selector (the student's enrollments, newest year first), then `GradeGrid`: one row per
subject in the catalogue, a numeric input (0–100, two decimals) and a remarks select
(`auto`, `passed`, `failed`, `incomplete`; `auto` means omit the field). One "Save grades" button
calls `PUT /grades/enrollments/{id}` with only the rows that have a value. Inline validation blocks
values outside 0–100 or with more than two decimals before the request. On success, toast
"`n` grades saved" and refetch. Empty subjects are omitted, never sent as null — the API leaves
omitted subjects untouched.

### `StatusTab`

Timeline of past decisions (year, decision, from → to level, date, decided by). `ProgressionForm` for
the selected year: decision radio group (promoted / retained / graduated / transferred out /
transferred in), effective date, notes, and a confirmation dialog that spells out the side effect
("This will also mark the {year} enrollment as completed." / "transferred out."). Body sends **only**
`student_id`, `school_year_id`, `decision`, `effective_date`, `notes` — the derive-from-side fields are
server-side and must not be sent. A 409 `already_decided` renders the existing decision instead of an
error.

### `TranscriptTab`

`TranscriptView`: student header, one section per year (year, level, section, enrollment status,
subjects table with code/name/grade/remarks, year average, decision), then an overall status badge.
`average: null` renders as "—". An `incomplete` grade is shown with a distinct badge and excluded from
the average, with a footnote saying so. A print stylesheet (`@media print`) hides the app chrome so the
page prints as a record. No PDF generation.

## Feature rules

- Grade entry never silently rounds: an invalid value blocks the save and names the subject.
- Progression fields that the server derives are never editable in the UI.
- The transcript is read-only. No "generate transcript" button, no stored snapshot.
- No report-card styling, no logo, no seals — deferred by the PRD.

## Tests to write

`web/tests/grades.test.tsx` (MSW):

- the grid renders one row per catalogue subject and only filled rows are sent;
- `101` and `75.555` are blocked client-side with a message naming the subject;
- saving shows the saved count and refetches;
- switching the enrollment loads that year's grades;
- a graduation decision shows a confirmation naming `completed` and posts without the derived fields;
- a 409 `already_decided` shows the existing decision and disables the form;
- the transcript renders a year with `average: null` as "—", badges an incomplete grade, and excludes
  it from the average;
- the transcript shows years in order and the overall status badge matches the fixture;
- a 403 renders the no-access message.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/web && pnpm typecheck && pnpm vitest run tests/grades.test.tsx"
```

Expected: typecheck clean; all grade/progression/transcript tests pass.

## Traps

- A numeric `<input>` yields `""` for invalid text; distinguish "empty" from "invalid" before building
  the payload.
- Remarks `auto` must omit the key entirely — sending `null` is not the same as omitting it, and the
  server derives on omission.
- The confirmation dialog must be a real modal with focus trapping and `Escape`, or the "side effect"
  warning is missable.
- Do not compute the year average in the client for the transcript — display `average` from the API.
- Printing: `@media print` must not rely on a CSS framework build step that F01's Tailwind config
  lacks; keep the rules in the component's own stylesheet.
