---
id: F11
wave: 3
session: 11
depends: [F06, F07]
unblocks: [F12, F15, F20, F23]
exclusive: true
branch: feat/ledger-engine/f11
branched_from: feat/enrollment-core/f10
description: "F11 · S11 Ledger posting engine"
argument-hint: "[optional scope note]"
---

# F11 · Ledger posting engine

## Branch

- **Branch:** `feat/ledger-engine/f11`
- **Branched from:** `feat/enrollment-core/f10` — the S10 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/enrollment-core/f10` (stacked PR). Retarget to `main` only after S10's
  PR merges.

```bash
git switch feat/enrollment-core/f10
git switch -c feat/ledger-engine/f11
```

> **Guardrail — stop if S10 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S10-enrollment-core.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/enrollment-core/f10` succeeds.
> 3. On `feat/ledger-engine/f11`, this exits 0:
>    `git merge-base --is-ancestor feat/enrollment-core/f10 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S10 record. The sequence is strictly serial: S11's contract assumes the state
> S10 left behind.
>
> This feature is done only when `.claude/sessions/S11-ledger-engine.md` says `- Status: done`;
> that record is what lets S12 begin.

## Session

Session **S11 of 26**. Run `/f11-ledger-engine` alone and stop when the acceptance command is green.
Predecessor: S10 `/f10-enrollment-core`. Next: S12 `/f12-enrollment-charges`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F11, then this
file.

## Prompt

You are implementing **F11 · Ledger posting engine**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `app/models/{student,school_year}.py`, `app/dependencies.py`,
`app/pagination.py`, `app/money.py`, `app/audit.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestones 3 and 4: accounting sees the student immediately and the balance is computable from
the system alone. `manual balance corrections at period close = 0` is only believable if the ledger
cannot be edited — a wrong entry is voided by a reversing entry, never rewritten.

## Depends on / unblocks

Depends: F06, F07. Unblocks: F12, F15, F20, F23.

## Owned files

- edit `backend/app/models/ledger_entry.py` (stub created by F01)
- edit `backend/app/models/document_sequence.py` (stub created by F01)
- edit `backend/app/models/idempotency_key.py` (stub created by F01)
- edit `backend/app/routers/ledger.py` (stub created by F01)
- create `backend/app/schemas/ledger.py`
- create `backend/app/services/ledger_service.py`
- create `backend/tests/test_ledger.py`
- create `backend/tests/test_ledger_property.py`

## Contract slice

### Tables

```
ledger_entries(
  id INTEGER PK,
  student_id INTEGER NOT NULL REFERENCES students(id),
  school_year_id INTEGER NOT NULL REFERENCES school_years(id),
  entry_type TEXT NOT NULL CHECK (entry_type IN ('charge','payment','adjustment')),
  amount_minor INTEGER NOT NULL CHECK (amount_minor != 0),
  description TEXT NOT NULL,
  fee_schedule_item_id INTEGER NULL,
  enrollment_id INTEGER NULL,
  receipt_no TEXT NULL,
  payment_method TEXT NULL CHECK (payment_method IS NULL OR
       payment_method IN ('cash','check','bank_transfer','online')),
  reference_no TEXT NULL,
  paid_at DATE NULL,
  adjustment_reason TEXT NULL CHECK (adjustment_reason IS NULL OR
       adjustment_reason IN ('correction','discount','scholarship','penalty','writeoff','refund')),
  reversal_of_id INTEGER NULL REFERENCES ledger_entries(id),
  posted_by INTEGER NULL REFERENCES users(id),
  posted_at DATETIME NOT NULL,
  created_at
)

document_sequences(
  kind TEXT NOT NULL,
  school_year_id INTEGER NOT NULL REFERENCES school_years(id),
  next_value INTEGER NOT NULL,
  PRIMARY KEY (kind, school_year_id)
)

idempotency_keys(
  key TEXT PRIMARY KEY,
  endpoint TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  status_code INTEGER NOT NULL,
  response_json TEXT NOT NULL,
  created_at DATETIME NOT NULL
)
```

Indexes: `(student_id, school_year_id)` on entries; unique `receipt_no` where not null; and the
charge dedupe index F12 will rely on:

```
CREATE UNIQUE INDEX ux_ledger_charge_item ON ledger_entries(enrollment_id, fee_schedule_item_id)
  WHERE entry_type = 'charge' AND enrollment_id IS NOT NULL AND fee_schedule_item_id IS NOT NULL;
```

### Sign convention (immutable)

| type | stored `amount_minor` | example |
|---|---|---|
| charge | positive | tuition ₱5,000.00 → `500000` |
| payment | **negative** | ₱2,000.00 paid → `-200000` |
| adjustment | signed, non-zero | discount → `-50000`; penalty → `+25000` |

**Balance = `SUM(amount_minor)` over effective entries.** Positive balance = the student owes.

### Endpoints (prefix `/ledger`)

```
POST /ledger/entries                 (header: Idempotency-Key, required)
  201 LedgerEntry | 409 idempotency_conflict | 422 | 400 missing header

POST /ledger/entries/{id}/void       body {reason}
  201 LedgerEntry (the reversing entry) | 404 | 409 already_reversed | 422

GET  /students/{student_id}/ledger?school_year_id=&include_voided=false
  200 envelope of LedgerEntry  (mounted under the students router? NO — see below)
GET  /students/{student_id}/balance?school_year_id=
  200 {student_id, school_year_id, charges_minor, payments_minor, adjustments_minor,
       balance_minor, currency, unbilled, as_of}
```

Routing note: those two `/students/...` paths are registered by **this** router with
`APIRouter(prefix="/students")` included under `/api/v1` — do not edit F07's students router. One
router module may expose a second, differently-prefixed router object; register it inside
`ledger.py` as `student_ledger_router` and include it from `routers/__init__.py`… which is shared.
Instead: expose both paths **inside the ledger router** as `/ledger/students/{student_id}/...` is
wrong per the contract. Resolve it this way: put the two student-scoped routes on the **same**
`router` object with full paths `/students/...`, and register that router in `main.py` at
`/api/v1` with no prefix. F01 registered the ledger router under prefix `/ledger`; therefore define
`parent_router = APIRouter()` in `ledger.py` holding the `/ledger/...` routes **and** the
`/students/...` routes, and register `parent_router`… this still needs a shared-file change.

**Chosen resolution (implement exactly this):** both student-scoped endpoints live in the ledger
router under the prefix already wired by F01, i.e.

```
GET /api/v1/ledger/students/{student_id}/ledger
GET /api/v1/ledger/students/{student_id}/balance
```

and F19/F20 call these paths. The session report must note the deviation from the prose contract in
`FEATURES.md`. Any later request for `/students/{id}/balance` becomes a one-line alias added by a new
feature, not an edit here.

### Posting rules

`POST /ledger/entries`:
`Idempotency-Key` header required (400 if absent).

Body: `{student_id, school_year_id, entry_type, amount_minor, description, fee_schedule_item_id?,
enrollment_id?, payment_method?, reference_no?, paid_at?, adjustment_reason?}`

1. Compute `request_hash = sha256(canonical_json(body))`. Look up the key:
   - same key, same hash → return the stored response, replayed verbatim, **no new entry**;
   - same key, different hash → 409 `code:"idempotency_conflict"`;
   - no key → continue.
2. Validate: student exists and is active; year exists; sign rules per the table above
   (charge must be `> 0` on input, payment must be `> 0` on input and is stored negated, adjustment
   must be non-zero and signed); `payment` requires `payment_method` and `paid_at` (defaults to today);
   `adjustment` requires `adjustment_reason`; `enrollment_id`/`fee_schedule_item_id` optional but when
   present must exist.
3. Payments: allocate the next receipt number inside the same transaction:
   `INSERT INTO document_sequences(kind, school_year_id, next_value) VALUES ('receipt', ?, 1)
    ON CONFLICT(kind, school_year_id) DO UPDATE SET next_value = next_value + 1`
   then read it back; format `AR-{YYYY}-{seq:06d}` using the school year's start year. The update and
   the insert of the ledger row happen in one transaction opened with `BEGIN IMMEDIATE`.
4. Insert the entry with `posted_by` = current user, `posted_at` = now (UTC).
5. Store the response under the idempotency key (201 + body), audit `ledger.posted`.

**Void**: loads the original; 404 if missing; 409 `already_reversed` if a child row already has
`reversal_of_id = original.id`; posts a mirror with the same `entry_type`, `description`
prefixed `"VOID: "`, `amount_minor = -original.amount_minor`, `reversal_of_id = original.id`,
`receipt_no = NULL` (the original keeps its number, which is never reused). Audit `ledger.voided` with
the reason.

**Effective entries** = rows with no row pointing at them via `reversal_of_id`. Every read, balance
and report uses this definition. Because the ledger is append-only, "voiding" never mutates a row.

### Balance

`balance_minor = SUM(amount_minor)` over effective entries for the student (optionally per year).
`charges_minor`, `payments_minor`, `adjustments_minor` are the per-type sums (payments and discount
adjustments are negative). `unbilled = charges_minor == 0`. `as_of` = now. A negative balance is a
credit and is returned as-is — never clamped to zero.

## Feature rules

- Append-only: no `UPDATE`/`DELETE` on `ledger_entries` anywhere in the codebase.
- Receipt numbers are gapless per year in normal operation (rolled-back transactions may skip a value;
  never reuse one).
- Amounts are integers. Any float in a request body → 422.
- The engine is generic: it knows nothing about enrollment or fee schedules beyond the optional foreign
  keys. F12 supplies those.

## Tests to write

`tests/test_ledger.py`:

- post a charge, a payment and a discount adjustment; balance equals the signed sum;
- posting a payment allocates `AR-2026-000001`, the next payment `…000002`, independent per year;
- replayed `Idempotency-Key` returns the identical body and creates no second row;
- same key with a different body → 409 `idempotency_conflict`;
- missing header → 400;
- negative charge input → 422; zero adjustment → 422; payment without method → 422; adjustment without
  reason → 422;
- void posts a mirror with the opposite amount, the original row is untouched, the original receipt
  number is not reused;
- double void → 409 `already_reversed`;
- a voided charge disappears from the balance and the ledger list, but reappears with
  `include_voided=true`;
- overpayment produces a negative balance (credit), not zero;
- accounting writes; registrar and administrator read; registrar write → 403;
- audit rows for post and void, containing no secrets.

`tests/test_ledger_property.py`: generate a random journal of 200 entries across 5 students
(charges summed, payments, adjustments, some voided), apply them through the API; assert for every
student that `balance_minor` equals `sum(amount_minor)` of effective rows and that
`charges + payments + adjustments == balance`. Run it with two fixed seeds so failures reproduce.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_ledger.py tests/test_ledger_property.py -q"
```

Expected: all tests pass; the property test covers at least 5 students and a voided entry.

## Traps

- The sign flip for payments happens **once**, at the boundary. Storing `-abs(amount)` and then
  subtracting payments in a report double-counts.
- Receipt allocation must be in the same `BEGIN IMMEDIATE` transaction as the insert, or two
  concurrent payments can read the same `next_value`.
- `ON CONFLICT` upserts need SQLite 3.24+; the stdlib in Ubuntu 24.04 is fine, but assert the
  behaviour in a test rather than assuming.
- Do not compute balances in Python by summing 10 000 rows in a list — use `SUM(amount_minor)` with
  the anti-reversal predicate in SQL.
- `include_voided` must still show the reversal chain in a way a user can follow: return the original
  and the reversal, each with `reversal_of_id`.
- The `ux_ledger_charge_item` partial index must be created in this session's model, not by F12 —
  F12 depends on it and cannot add an index to a table it does not own.
