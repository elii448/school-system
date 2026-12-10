---
id: F19
wave: 5
session: 19
depends: [F10, F12]
unblocks: [F24]
exclusive: true
branch: feat/enrollment-desk-ui/f19
branched_from: feat/admin-config-ui/f18
description: "F19 · S19 Students and enrollment desk UI"
argument-hint: "[optional scope note]"
---

# F19 · Students and enrollment desk UI

## Branch

- **Branch:** `feat/enrollment-desk-ui/f19`
- **Branched from:** `feat/admin-config-ui/f18` — the S18 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/admin-config-ui/f18` (stacked PR). Retarget to `main` only after S18's
  PR merges.

```bash
git switch feat/admin-config-ui/f18
git switch -c feat/enrollment-desk-ui/f19
```

> **Guardrail — stop if S18 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S18-admin-config-ui.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/admin-config-ui/f18` succeeds.
> 3. On `feat/enrollment-desk-ui/f19`, this exits 0:
>    `git merge-base --is-ancestor feat/admin-config-ui/f18 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S18 record. The sequence is strictly serial: S19's contract assumes the state
> S18 left behind.
>
> This feature is done only when `.claude/sessions/S19-enrollment-desk-ui.md` says `- Status: done`;
> that record is what lets S20 begin.

## Session

Session **S19 of 26**. Run `/f19-enrollment-desk-ui` alone and stop when the acceptance command is
green. Predecessor: S18 `/f18-admin-config-ui`. Next: S20 `/f20-accounting-ui`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F19, then this
file.

## Prompt

You are implementing **F19 · Students and enrollment desk UI**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files" — in particular, create the four tab
   placeholders exactly as named; later sessions replace their contents.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `web/src/lib/*`, `web/src/api/generated/schema.d.ts`,
`web/src/components/layout/AppShell.tsx` (F17), `web/src/components/admin/DataTable.tsx` (F18), and
the backend schemas for F07, F10, F12, F11 (ledger paths).

Optional user scope note (honour it if present): $ARGUMENTS

## Why

This screen *is* the hypothesis. On enrollment day the registrar finds the student, confirms the level
and section, and presses one button. If that takes two systems or a second data entry, the whole
project has failed regardless of what the database does. The confirm panel showing the posted charges
is the visible proof to accounting that nothing needs re-keying.

## Depends on / unblocks

Depends: F10, F12. Unblocks: F24.

## Owned files

- create `web/src/app/(app)/students/page.tsx`
- create `web/src/app/(app)/students/new/page.tsx`
- create `web/src/app/(app)/students/[id]/page.tsx`
- create `web/src/app/(app)/enrollment/page.tsx`
- create `web/src/components/students/StudentSearch.tsx`
- create `web/src/components/students/StudentForm.tsx`
- create `web/src/components/students/EnrollmentDesk.tsx`
- create `web/src/components/students/EnrollmentConfirm.tsx`
- create `web/src/components/students/StudentHeader.tsx`
- create `web/src/components/students/tabs/LedgerTab.tsx` (placeholder)
- create `web/src/components/students/tabs/GradesTab.tsx` (placeholder)
- create `web/src/components/students/tabs/StatusTab.tsx` (placeholder)
- create `web/src/components/students/tabs/TranscriptTab.tsx` (placeholder)
- create `web/tests/enrollment-desk.test.tsx`

## Contract slice

### `/students` — search and list

Debounced (300 ms) search box calling `GET /students?q=`; table of student number, name, age, active;
row click → `/students/{id}`; "New student" → `/students/new`. Empty state: "No students match — check
the spelling or add a new record."

### `/students/new`

`StudentForm`: first, middle, last, suffix, sex, birth date, address, guardian name, guardian contact.
Submits `POST /students`; on 409 `possible_duplicate` it renders the candidate list inline as
"Did you mean one of these?" with links to the existing records and a secondary button "Create anyway"
that resubmits with `allow_duplicate: true`. On 201 it navigates to `/students/{id}`.

### `/students/[id]` — header + tabs

`StudentHeader`: name, student number, active badge, level/section for the active year (from the
enrollment list), and the current balance from `GET /api/v1/ledger/students/{id}/balance` formatted
with `formatMoney`. Tabs: Overview, Enrollment, Ledger, Grades, Status, Transcript.

`LedgerTab`, `GradesTab`, `StatusTab`, `TranscriptTab` are created here as **one-line placeholders**
(`export function LedgerTab() { return <p>Coming soon.</p>; }`) — F20 and F21 replace them. Do not
implement their contents.

### `/enrollment` — the desk

`EnrollmentDesk`, a single page with three panels, no navigation between steps:

1. **Find** — `StudentSearch`; results inline; "Not on the list — add the student" opens `StudentForm`
   in a modal and, on success, selects the new student.
2. **Place** — school year (default: active), level (default: from
   `GET /enrollments/suggested-placement`), section (filtered by the chosen level and year), enrollment
   date (default today), notes.
3. **Confirm** — `EnrollmentConfirm` shows student, year, level, section and, after submitting,
   the API's `charges_posted`, `unbilled` and `balance_minor` with the sentence "Charges posted to the
   tuition ledger — accounting already sees this student."

Behaviour:

- The Place panel is disabled until a student is chosen.
- Submit calls `POST /enrollments`; on 409 `already_enrolled` it shows the existing placement with a
  link to it instead of an error toast.
- On success: success panel with `charges_posted` / `unbilled` / `balance_minor`, then a primary action
  "Enroll another student" that resets the desk — enrollment days are one sitting after another.
- If `unbilled` is true, show a warning that no fee schedule exists for that level and year, linking to
  `/admin/school-years`.

### Data access

All calls go through the generated types and `api-client`; query keys come from `query-keys.ts`.
After a successful enrollment, invalidate the student's enrollments, balance and the enrollment list.

## Feature rules

- No reload between steps; the whole flow lives in one route.
- The desk never asks for the school year when exactly one is active.
- Amounts are shown with `formatMoney`; the desk never computes a total of its own — it displays what
  the API returned.
- No ledger posting from this screen. Accounting owns money; the registrar only enrolls.
- Do not build grade, status, or transcript content.

## Tests to write

`web/tests/enrollment-desk.test.tsx` (MSW):

- search filters the list and selecting a student enables the Place panel;
- suggested level is preselected and sections are filtered to that level and year;
- submitting renders the confirm panel with the API's `charges_posted` and formatted balance;
- `unbilled: true` shows the warning and the admin link;
- 409 `already_enrolled` shows the existing placement link, not a generic error;
- "Enroll another student" resets to the Find step with no student selected;
- inline "Create anyway" on a duplicate warning calls the API with `allow_duplicate: true`;
- the student header shows the balance from the ledger endpoint, and a zero balance renders `₱0.00`;
- the four tab placeholders render without error.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/web && pnpm typecheck && pnpm vitest run tests/enrollment-desk.test.tsx"
```

Expected: typecheck clean; all desk tests pass.

## Traps

- `useDebounce` must cancel its timer on unmount or the search fires after navigation.
- The Next.js 15 `[id]` param is a promise — unwrap it once at the page boundary and pass a string
  down.
- The section select must clear when the level changes; a stale section id produces a 422
  `section_mismatch` that looks like a bug to the registrar.
- `charges_posted` may be `0` on a re-activation; do not treat it as a failure.
- Do not put the ledger balance in the enroll POST response lazily — it comes from the API; recomputing
  it client-side will drift from the server.
- MSW handlers for `/api/v1/enrollments/suggested-placement` must be registered before the generic
  `/api/v1/enrollments` handler, or MSW matches the wrong one.
