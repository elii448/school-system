---
id: F12
wave: 4
session: 12
depends: [F10, F11]
unblocks: [F19, F23]
exclusive: true
description: "F12 · S12 Enrollment to tuition auto-posting"
argument-hint: "[optional scope note]"
---

# F12 · Enrollment → tuition auto-posting

## Session

Session **S12 of 26**. Run `/f12-enrollment-charges` alone and stop when the acceptance command is
green. Predecessor: S11 `/f11-ledger-engine`. Next: S13 `/f13-grades`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F12, then this
file.

## Prompt

You are implementing **F12 · Enrollment → tuition auto-posting** — the moment the PRD's hypothesis
either holds or does not.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files". This is the **only** feature permitted to edit
   F10's files, and only in the ways listed.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `services/enrollment_service.py` and `routers/enrollments.py` (F10),
`services/ledger_service.py` (F11), `models/{fee_schedule,enrollment,ledger_entry}.py`,
`tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD hypothesis: "the registrar enrolls a student once and the accounting officer immediately sees
and updates that student's tuition balance". Until enrollment writes the charge, accounting is still
re-keying. This feature closes the loop: the charge exists before accounting ever opens the screen.

## Depends on / unblocks

Depends: F10, F11. Unblocks: F19, F23.

## Owned files

- create `backend/app/services/enrollment_charge_service.py`
- edit `backend/app/services/enrollment_service.py` (created by F10)
- edit `backend/app/routers/enrollments.py` (created by F10)
- edit `backend/app/schemas/enrollment.py` (created by F10)
- create `backend/tests/test_enrollment_charges.py`

## Contract slice

### Service

```python
async def post_enrollment_charges(db, enrollment, actor) -> ChargeResult
```

- Loads the fee schedule for `(enrollment.school_year_id, enrollment.level_id)`.
- **No schedule** → posts nothing, returns `ChargeResult(posted=0, unbilled=True)`, audits
  `enrollment.unbilled`.
- **Schedule present** → for every item, insert a `charge` ledger entry with
  `amount_minor = item.amount_minor`, `description = f"{item.category.title()} - {item.description}"`,
  `enrollment_id = enrollment.id`, `fee_schedule_item_id = item.id`,
  `school_year_id = enrollment.school_year_id`, `student_id = enrollment.student_id`.
- Idempotent: rely on `ux_ledger_charge_item`; on `IntegrityError` skip that item (it is already
  charged). Never update an existing charge — a changed fee schedule does **not** silently alter
  posted charges; a correction is a void plus a new charge (F11).
- Returns `ChargeResult(posted=<new rows>, skipped=<existing rows>, unbilled=<bool>,
  balance_minor=<computed>)`.
- Runs inside the caller's transaction; it must not commit.

### Wire-up

- `create_enrollment` (F10) calls the service **after** the enrollment row is flushed, in the same
  transaction. If the charge post fails, the whole enrollment rolls back — no half-enrolled student.
- A status transition to `enrolled` (re-activation from `dropped`) calls it again; idempotency means
  nothing duplicates.
- No other call sites.

### Response shape (edit `schemas/enrollment.py`)

`EnrollmentDetail` gains exactly three fields:

```
charges_posted: int          -- rows created by this request (0 on read paths)
unbilled: bool               -- true when this enrollment has no charge rows for its year
balance_minor: int | null    -- the student's balance for that year after posting
```

`EnrollmentSummary` gains `unbilled: bool` and `balance_minor: int | null` so the list can flag an
unbilled student without a second call.

### Unbilled filter (edit `routers/enrollments.py`)

`GET /enrollments?unbilled=true&school_year_id=` returns only enrollments with **no** effective
charge. Implemented as `NOT EXISTS (SELECT 1 FROM ledger_entries e WHERE e.enrollment_id =
enrollments.id AND e.entry_type='charge' AND NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE
r.reversal_of_id = e.id))`.

## Feature rules

- Charges are posted from the fee schedule **as it exists at enrollment time**. Later schedule edits
  never retroactively change a posted charge.
- A missing schedule is not an error: the school may enroll before fees are finalized. It is a
  visible, queryable state (`unbilled`) and a report (F15).
- No payment, discount, or installment logic here.
- Do not touch `ledger_service.py`; post through its existing entry-creation path so receipt numbers,
  audit, and idempotency behave identically.

## Tests to write

`tests/test_enrollment_charges.py`:

- enroll a student whose level has 3 fee items → 3 charge rows with matching amounts and
  `charges_posted: 3`; `balance_minor` equals the schedule total;
- **the hypothesis test**: after `POST /enrollments`, `GET /api/v1/ledger/students/{id}/balance`
  returns exactly the same balance with no further writes;
- re-activating a dropped enrollment posts nothing new (`charges_posted: 0`, balance unchanged);
- enrolling with no fee schedule → 201, `unbilled: true`, zero charges, balance 0;
- `GET /enrollments?unbilled=true` lists exactly the unbilled enrollments;
- editing the fee schedule after enrollment does not change posted charges;
- a failed charge (e.g. patched to raise) rolls the enrollment back — no enrollment row remains;
- audit rows for `enrollment.unbilled` and for the posted charges;
- accounting sees the charge in its ledger list immediately.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_enrollment_charges.py tests/test_enrollments.py tests/test_ledger.py -q"
```

Expected: all three files pass — F10's and F11's tests must still pass after the edits.

## Traps

- The edit to `create_enrollment` is small; do not restructure F10's function. One call, after
  `flush()`, before `commit`.
- `ux_ledger_charge_item` only covers rows where both `enrollment_id` and `fee_schedule_item_id` are
  set — that is exactly why the service must set both.
- `balance_minor` in the response must be read after the flush, in the same transaction, or it will
  miss the rows just inserted.
- The unbilled `NOT EXISTS` must exclude reversed charges, otherwise a voided tuition charge makes a
  student look billed forever.
- If F10's `create_enrollment` name or signature differs from this contract, stop and report — do not
  guess a rename.
