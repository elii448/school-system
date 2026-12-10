---
id: F08
wave: 2
session: 8
depends: [F04, F06]
unblocks: [F10, F18, F23]
exclusive: true
branch: feat/fee-schedules/f08
branched_from: feat/students/f07
description: "F08 · S08 Fee schedules and items"
argument-hint: "[optional scope note]"
---

# F08 · Fee schedules and items

## Branch

- **Branch:** `feat/fee-schedules/f08`
- **Branched from:** `feat/students/f07` — the S07 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/students/f07` (stacked PR). Retarget to `main` only after S07's
  PR merges.

```bash
git switch feat/students/f07
git switch -c feat/fee-schedules/f08
```

> **Guardrail — stop if S07 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S07-students.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/students/f07` succeeds.
> 3. On `feat/fee-schedules/f08`, this exits 0:
>    `git merge-base --is-ancestor feat/students/f07 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S07 record. The sequence is strictly serial: S08's contract assumes the state
> S07 left behind.
>
> This feature is done only when `.claude/sessions/S08-fee-schedules.md` says `- Status: done`;
> that record is what lets S09 begin.

## Session

Session **S08 of 26**. Run `/f08-fee-schedules` alone and stop when the acceptance command is green.
Predecessor: S07 `/f07-students`. Next: S09 `/f09-backup-restore`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F08, then this
file.

## Prompt

You are implementing **F08 · Fee schedules and items**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `app/models/level.py` (F04), `app/models/school_year.py` (F06),
`app/dependencies.py`, `app/pagination.py`, `app/money.py`, `app/audit.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 2 and its highest risk: "tuition rules are more complex than assumed (discounts,
installments, fees), under-scoping the ledger". The answer is a **line-item** schedule per level per
year, not a single rate column — so a tuition line, a miscellaneous line, and a lab line can coexist
now, and a finer structure can grow later without redefining what a rate means.

## Depends on / unblocks

Depends: F04 (levels), F06 (school years). Unblocks: F10, F12, F18, F23.

## Owned files

- edit `backend/app/models/fee_schedule.py` (stub created by F01)
- edit `backend/app/routers/fee_schedules.py` (stub created by F01)
- create `backend/app/schemas/fee_schedule.py`
- create `backend/app/services/fee_schedule_service.py`
- create `backend/tests/test_fee_schedules.py`

## Contract slice

### Tables

```
fee_schedules(
  id INTEGER PK,
  school_year_id INTEGER NOT NULL REFERENCES school_years(id),
  level_id INTEGER NOT NULL REFERENCES levels(id),
  notes TEXT NULL,
  created_at, updated_at,
  UNIQUE (school_year_id, level_id)
)

fee_schedule_items(
  id INTEGER PK,
  fee_schedule_id INTEGER NOT NULL REFERENCES fee_schedules(id) ON DELETE CASCADE,
  category TEXT NOT NULL CHECK (category IN ('tuition','misc','lab','other')),
  description TEXT NOT NULL,
  amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at, updated_at
)
CREATE INDEX ix_fee_items_schedule ON fee_schedule_items(fee_schedule_id, sort_order);
```

`amount_minor` is a non-negative integer in the currency's minor unit. There is no float anywhere.

### Endpoints (prefix `/fee-schedules`)

```
GET   /fee-schedules?school_year_id=&level_id=      → envelope of FeeScheduleSummary
GET   /fee-schedules/{id}                           → FeeScheduleDetail (items + totals) | 404
POST  /fee-schedules                                → 201 {school_year_id, level_id} | 409 | 422
PATCH /fee-schedules/{id}                           → 200 {notes} | 404
POST  /fee-schedules/{id}/items                     → 201 item | 404 | 422
PATCH /fee-schedules/{id}/items/{item_id}           → 200 item | 404 | 422
DELETE /fee-schedules/{id}/items/{item_id}          → 204 | 404 | 409 code:"item_in_use"
POST  /fee-schedules/{id}/copy-from/{source_id}     → 201 copies every item | 404 | 409
```

Writes: administrator (`config:write`). Reads: all roles.

### Shapes

```
FeeScheduleSummary {
  id, school_year_id, level_id, level_name, school_year_name,
  item_count, tuition_minor, misc_minor, lab_minor, other_minor, total_minor,
  is_complete: bool            -- true when at least one 'tuition' item exists
}

FeeScheduleItem { id, category, description, amount_minor, sort_order }

FeeScheduleDetail { ...FeeScheduleSummary, items: [FeeScheduleItem], notes }
```

All totals are computed from items on read; nothing is cached in a column.

### Rules

- One schedule per (school_year, level). Creating a second → 409 `code:"schedule_exists"`.
- `copy-from` copies items only (never the header), appends to the target's existing items, and
  skips nothing silently: a 409 is returned if the target already has items **unless** the query
  parameter `mode=replace` is given, which deletes the target's items first (allowed only because no
  ledger entry references them yet — F11 adds the reference and this branch is then restricted by the
  `item_in_use` check).
- `DELETE /items/{item_id}` returns 409 `code:"item_in_use"` when any `ledger_entries` row references
  the item (the check is a guard that returns false until F11 exists — implement it as a helper that
  tolerates the table being absent at this session and returns "not in use").
- Amounts are validated as integers between 0 and 100_000_000 (₱1,000,000.00); descriptions 1–120
  chars; `sort_order` defaults to the next value in the schedule.
- Deleting a whole schedule is not offered. If a level's fees were wrong, correct the items.

## Feature rules

- No per-subject, per-unit, or installment model here. Line items with a category are the extension
  point; the PRD's open question about per-unit fees is resolved before F11 hardens the ledger, not
  by guessing now.
- `amount_minor` is never negative. Discounts are adjustment entries on the ledger (F11), not negative
  fee items, so the schedule stays a price list.
- `is_complete` is a derived convenience flag; enrollment still works without a schedule (F12 flags
  the student unbilled).

## Tests to write

`tests/test_fee_schedules.py`:

- create a schedule for (year, level); a second one for the same pair → 409 `schedule_exists`;
- same level, different year → allowed;
- add tuition + misc + lab items; `GET /{id}` totals equal the sum of each category and the grand
  total;
- `is_complete` false with only misc items, true once a tuition item exists;
- negative amount → 422; amount above the cap → 422; unknown category → 422;
- `sort_order` defaults incrementally;
- `copy-from` duplicates every item into another level's schedule and totals match;
- `copy-from` into a schedule that already has items → 409, and with `mode=replace` the old items are
  replaced;
- patch an amount and see the totals change (they are computed, not stored);
- administrator writes; registrar and accounting read and cannot write (403);
- audit rows for schedule creation, item mutations and copy.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_fee_schedules.py -q"
```

Expected: all tests pass.

## Traps

- `ON DELETE CASCADE` on `fee_schedule_items` requires `PRAGMA foreign_keys=ON` on the connection
  (F01's listener does this — verify, do not assume).
- Totals must be computed with SQL `SUM` over integer columns, never in Python by summing floats.
- `UNIQUE (school_year_id, level_id)` must be a real `UniqueConstraint` so a concurrent duplicate
  create fails at the database, not just in the service.
- The `item_in_use` helper must not fail when `ledger_entries` has no rows yet; check table existence
  via `Base.metadata.tables` before querying.
- Do not store `total_minor` on the schedule header — it must not be possible for totals to drift.
