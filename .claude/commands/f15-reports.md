---
id: F15
wave: 4
session: 15
depends: [F10, F11]
unblocks: [F20, F23]
exclusive: true
branch: feat/reports/f15
branched_from: feat/progression/f14
description: "F15 · S15 Reports and reconciliation exports"
argument-hint: "[optional scope note]"
---

# F15 · Reports and reconciliation exports

## Branch

- **Branch:** `feat/reports/f15`
- **Branched from:** `feat/progression/f14` — the S14 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/progression/f14` (stacked PR). Retarget to `main` only after S14's
  PR merges.

```bash
git switch feat/progression/f14
git switch -c feat/reports/f15
```

> **Guardrail — stop if S14 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S14-progression.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/progression/f14` succeeds.
> 3. On `feat/reports/f15`, this exits 0:
>    `git merge-base --is-ancestor feat/progression/f14 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S14 record. The sequence is strictly serial: S15's contract assumes the state
> S14 left behind.
>
> This feature is done only when `.claude/sessions/S15-reports.md` says `- Status: done`;
> that record is what lets S16 begin.

## Session

Session **S15 of 26**. Run `/f15-reports` alone and stop when the acceptance command is green.
Predecessor: S14 `/f14-progression`. Next: S16 `/f16-transcripts`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F15, then this
file.

## Prompt

You are implementing **F15 · Reports and reconciliation exports**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `app/models/{enrollment,ledger_entry,school_year,level,section,student}.py`,
`app/dependencies.py`, `app/money.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD's success metric is exact: "enrolled students whose tuition balance is computed from the
system alone — 100%, measured by comparing a system report against the existing spreadsheet for the
same cohort". That comparison needs a report and a CSV a human can open beside the old spreadsheet —
otherwise the hypothesis cannot be tested at all.

## Depends on / unblocks

Depends: F10, F11. Unblocks: F20, F23.

## Owned files

- edit `backend/app/routers/reports.py` (stub created by F01)
- create `backend/app/schemas/reports.py`
- create `backend/app/services/report_service.py`
- create `backend/tests/test_reports.py`

## Contract slice

### Endpoints (prefix `/reports`, all roles may read — capability `reports:read`)

```
GET /reports/enrollment-summary?school_year_id=
  200 {school_year_id, school_year_name,
       rows: [{level_id, level_name, section_id, section_name, status, count}],
       totals: {by_level: [{level_id, level_name, count}], all: int}}

GET /reports/ledger-summary?school_year_id=&page=&page_size=
  200 {school_year_id, currency,
       rows: [LedgerRow], totals: {charges_minor, payments_minor, adjustments_minor,
                                  balance_minor, students: int, unbilled: int},
       page, page_size, total}
  LedgerRow {student_id, student_no, student_name, level_name, section_name,
             charges_minor, payments_minor, adjustments_minor, balance_minor, unbilled}

GET /reports/adjustments?school_year_id=&reason=
  200 {rows: [{id, posted_at, student_id, student_no, student_name, amount_minor,
               adjustment_reason, description, posted_by_name}], total, total_minor}

GET /reports/reconciliation.csv?school_year_id=
  200 text/csv; charset=utf-8, Content-Disposition: attachment;
      filename="reconciliation-<school_year_name>.csv"
```

`school_year_id` defaults to the active year when omitted. Every endpoint 404s with
`code:"no_school_year"` when there is no active year and none was passed.

### Aggregation rules

- **Effective entries only**: exclude any row that has a reversal pointing at it
  (`NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE r.reversal_of_id = e.id)`).
- Charges are positive, payments negative, adjustments signed — the sums are used as stored. Do not
  re-sign anything in the report, or the totals will contradict `/ledger/students/{id}/balance`.
- A row's `balance_minor` must equal `charges + payments + adjustments` for that row, and the totals
  must equal the sum of the rows. Write the test that proves both.
- `unbilled` is true when `charges_minor == 0` for the year.
- Rows are ordered by `student_no`. Pagination is applied to the ledger summary only.

### CSV (`reconciliation.csv`)

Header exactly:

```
student_no,last_name,first_name,level,section,charges,payments,adjustments,balance,currency
```

- One row per enrolled-or-completed student for that year.
- Amounts in **major units** with two decimals, no thousands separators, no currency symbol
  (`5000.00`), because the accounting officer will paste them into a spreadsheet next to the legacy
  figures. `currency` is the ISO code (`PHP`).
- UTF-8 with a BOM (`\ufeff`) so Excel opens names with accents correctly.
- `\r\n` line endings.
- No pagination; the whole year in one file.

### Adjustment log

This is the instrument for the PRD metric "manual balance corrections at period close = 0": the
count of `adjustment` entries in a period is the number the accounting officer must explain. The
endpoint reports both the row count and the signed total.

## Feature rules

- Reports are read-only and computed on demand. No materialised totals, no cached columns.
- Every figure uses SQL `SUM` over integer columns; no Python-side float accumulation.
- The report must agree with the ledger endpoints exactly; a discrepancy is a bug in one of them, and
  the test suite must catch it.
- No PDF, no print layout, no charts — CSV and JSON only.

## Tests to write

`tests/test_reports.py`:

- seed two levels, three sections, five students, a mix of charges/payments/adjustments and one voided
  charge → enrollment summary counts by level and section match the seed;
- ledger summary per-student values match `/api/v1/ledger/students/{id}/balance` for every student;
- each row satisfies `charges + payments + adjustments == balance`; totals equal the sum of rows;
- a voided charge is excluded from every figure;
- an unbilled student appears with `unbilled: true` and `charges_minor == 0`;
- the adjustments report lists only adjustment entries, filters by reason, and its `total_minor`
  matches the sum;
- CSV: exact header line, one row per student, amounts formatted `5000.00`, BOM present, `\r\n`
  endings, filename header correct;
- unknown `school_year_id` → 404; no active year → 404 `no_school_year`;
- registrar, accounting and administrator can all read;
- a ledger summary page 2 is consistent with page 1 (no overlap, stable ordering).

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_reports.py -q"
```

Expected: all tests pass; the CSV test asserts the BOM and CRLF bytes explicitly.

## Traps

- `SUM` over an empty set returns `NULL`, and Pydantic will reject it for an `int` field — coalesce
  with `func.coalesce(..., 0)`.
- Do not divide by 100 in SQL with `amount / 100.0` — float. Format with integer arithmetic:
  `f"{amount_minor // 100}.{abs(amount_minor) % 100:02d}"` handles negatives correctly; write a test
  for `-250` → `-2.50`.
- `text/csv` responses must bypass the JSON response model; use a plain `Response` with headers.
- The enrollment summary groups by section including `NULL` sections — SQLite `GROUP BY` treats NULLs
  together, which is what "unplaced students" needs; label them `"Unplaced"`.
- Ordering must include `student_id` as a tiebreaker, or two students with the same number would
  paginate inconsistently.
