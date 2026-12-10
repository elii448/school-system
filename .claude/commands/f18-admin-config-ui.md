---
id: F18
wave: 3
session: 18
depends: [F03, F04, F05, F06, F08]
unblocks: [F24]
exclusive: true
branch: feat/admin-config-ui/f18
branched_from: feat/web-shell-auth/f17
description: "F18 · S18 Admin configuration UI"
argument-hint: "[optional scope note]"
---

# F18 · Admin configuration UI

## Branch

- **Branch:** `feat/admin-config-ui/f18`
- **Branched from:** `feat/web-shell-auth/f17` — the S17 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/web-shell-auth/f17` (stacked PR). Retarget to `main` only after S17's
  PR merges.

```bash
git switch feat/web-shell-auth/f17
git switch -c feat/admin-config-ui/f18
```

> **Guardrail — stop if S17 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S17-web-shell-auth.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/web-shell-auth/f17` succeeds.
> 3. On `feat/admin-config-ui/f18`, this exits 0:
>    `git merge-base --is-ancestor feat/web-shell-auth/f17 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S17 record. The sequence is strictly serial: S18's contract assumes the state
> S17 left behind.
>
> This feature is done only when `.claude/sessions/S18-admin-config-ui.md` says `- Status: done`;
> that record is what lets S19 begin.

## Session

Session **S18 of 26**. Run `/f18-admin-config-ui` alone and stop when the acceptance command is
green. Predecessor: S17 `/f17-web-shell-auth`. Next: S19 `/f19-enrollment-desk-ui`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F18, then this
file.

## Prompt

You are implementing **F18 · Admin configuration UI**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `web/src/lib/{api-client,session,nav,query-keys,format}.ts`,
`web/src/api/generated/schema.d.ts`, `web/src/components/layout/AppShell.tsx` (F17),
`web/src/components/ui/*` (F01 scaffold), and the backend schema modules for F03–F08.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD's administrator is "an occasional operator, not a daily one". Occasional operators need
screens that explain themselves: this is where the school year is opened, the levels of a
primary-to-tertiary school are listed, and next year's tuition is typed in once.

## Depends on / unblocks

Depends: F03, F04, F05, F06, F08. Unblocks: F24.

## Owned files

- create `web/src/app/(app)/admin/users/page.tsx`
- create `web/src/app/(app)/admin/school-years/page.tsx`
- create `web/src/app/(app)/admin/school-years/[id]/fees/page.tsx`
- create `web/src/app/(app)/admin/levels/page.tsx`
- create `web/src/app/(app)/admin/sections/page.tsx`
- create `web/src/app/(app)/admin/subjects/page.tsx`
- create `web/src/app/(app)/admin/teachers/page.tsx`
- create `web/src/components/admin/DataTable.tsx`
- create `web/src/components/admin/UserForm.tsx`
- create `web/src/components/admin/SchoolYearForm.tsx`
- create `web/src/components/admin/FeeScheduleEditor.tsx`
- create `web/src/components/admin/LevelForm.tsx`
- create `web/src/components/admin/SectionForm.tsx`
- create `web/src/components/admin/SubjectForm.tsx`
- create `web/src/components/admin/TeacherForm.tsx`
- create `web/tests/admin.test.tsx`

## Contract slice

Six screens, each a client component using TanStack Query against the generated types. No page invents
a field the API does not have.

### `/admin/users`

Table: name, email, role, active, last login. "New user" opens `UserForm` (full name, email, role).
On create, the **temporary password is shown once** in a dismissible panel with a copy button and the
sentence "Give this to the person; it will not be shown again." Row actions: edit, reset password
(shows a fresh temporary password once, with the same warning), deactivate/reactivate. The current
user's own row disables deactivate/role-change with a tooltip explaining why.

### `/admin/school-years`

Table: name, start, end, active badge. "New year" (name, start, end). "Activate" asks for confirmation
naming the year that will be deactivated. Activation refetches the list and the header's active-year
indicator. A row links to `/admin/school-years/[id]/fees`.

### `/admin/school-years/[id]/fees`

`FeeScheduleEditor`: a level picker (from `GET /levels`), the schedule for that (year, level), the item
table (category, description, amount) and a footer showing per-category subtotals plus the grand
total, updating live as amounts change. Amounts are entered in **major units** and converted to
`amount_minor` on submit (`Math.round(value * 100)`) — display always via `formatMoney`. Actions: add
item, edit item, delete item (with the `item_in_use` 409 surfaced as "this fee is already posted on a
student's ledger"), and "copy from another level" with a source picker and a `mode=replace`
confirmation. The screen shows a warning banner when the schedule has no `tuition` item
(`is_complete: false`) because that is exactly the state that leaves students unbilled.

### `/admin/levels`, `/admin/sections`, `/admin/subjects`, `/admin/teachers`

Consistent table + side-panel form pattern: create, edit, deactivate. Sections need a school-year
selector and a level selector. Levels need ordinal, stage, passing grade. Empty states name the next
action ("No levels yet — add the first one to start setting tuition.").

### Shared `DataTable`

Column config, client-side sort, loading skeleton, empty state, error state, pagination for endpoints
that paginate. Keyboard accessible, `aria-sort` on sortable headers.

## Feature rules

- Only the administrator sees these pages; the route guard plus the API's 403 both apply. Never rely on
  the nav being hidden.
- No optimistic mutations here — an occasional operator needs confirmation, not speed. Show the
  server's response, then invalidate the query.
- Money is displayed with `formatMoney` and entered in major units; nothing else in the UI deals in
  `*_minor`.
- No bulk import, no CSV upload, no user invitations by email (there is no mail server).

## Tests to write

`web/tests/admin.test.tsx` (MSW, one describe per screen):

- users: create shows the temporary password exactly once and it disappears after dismiss; reset shows
  a new one; own row disables deactivate;
- school years: activate asks for confirmation naming the current year and refetches;
- fee editor: adding items updates subtotals and the grand total live; an item without a tuition
  category shows the "no tuition item" warning; delete returning 409 `item_in_use` shows the specific
  message; copy-from with `mode=replace` requires confirmation;
- levels: passing grade above 100 is blocked client-side with the server's message;
- sections: the level list is scoped to the selected year;
- every screen renders an empty state and an error state;
- a 403 from the API renders "You do not have access to this page." rather than a blank screen.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/web && pnpm typecheck && pnpm vitest run tests/admin.test.tsx"
```

Expected: typecheck clean; all admin tests pass.

## Traps

- The generated types are the contract: if a field is missing, the backend did not ship it — stop and
  report rather than casting.
- `Math.round(value * 100)` on `"5000.10"` can misbehave with binary floats; parse the string to a
  decimal (split on `.`, pad to two digits) instead of multiplying a float.
- React 19: use `useActionState` for the create forms so pending state and server errors are handled by
  the framework rather than hand-rolled `useState`.
- A `[id]` route param is a Promise in Next.js 15 — `await params` in a server component or accept the
  prop as `Promise<{id: string}>` in the client and unwrap with `React.use()`.
- Do not create `/admin/page.tsx`; the nav's Administration entry is a group, not a page.
