---
id: F20
wave: 6
session: 20
depends: [F11, F15]
unblocks: [F24]
exclusive: true
branch: feat/accounting-ui/f20
branched_from: feat/enrollment-desk-ui/f19
description: "F20 · S20 Accounting and ledger UI"
argument-hint: "[optional scope note]"
---

# F20 · Accounting and ledger UI

## Branch

- **Branch:** `feat/accounting-ui/f20`
- **Branched from:** `feat/enrollment-desk-ui/f19` — the S19 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/enrollment-desk-ui/f19` (stacked PR). Retarget to `main` only after S19's
  PR merges.

```bash
git switch feat/enrollment-desk-ui/f19
git switch -c feat/accounting-ui/f20
```

> **Guardrail — stop if S19 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S19-enrollment-desk-ui.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/enrollment-desk-ui/f19` succeeds.
> 3. On `feat/accounting-ui/f20`, this exits 0:
>    `git merge-base --is-ancestor feat/enrollment-desk-ui/f19 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S19 record. The sequence is strictly serial: S20's contract assumes the state
> S19 left behind.
>
> This feature is done only when `.claude/sessions/S20-accounting-ui.md` says `- Status: done`;
> that record is what lets S21 begin.

## Session

Session **S20 of 26**. Run `/f20-accounting-ui` alone and stop when the acceptance command is green.
Predecessor: S19 `/f19-enrollment-desk-ui`. Next: S21 `/f21-grades-transcript-ui`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F20, then this
file.

## Prompt

You are implementing **F20 · Accounting and ledger UI**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files". F20 edits the `LedgerTab` placeholder that F19
   created; leave the other three placeholders alone.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `web/src/lib/{api-client,session,nav,query-keys,format}.ts`,
`web/src/api/generated/schema.d.ts`, `web/src/components/students/StudentHeader.tsx` (F19),
`web/src/components/admin/DataTable.tsx` (F18), and the backend schemas for F11 and F15.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The accounting officer's trigger is "a payment is received or a balance is questioned". Both must be
one screen away, and the receipt number must be trustworthy: a double-click during a queue must not
create two payments.

## Depends on / unblocks

Depends: F11, F15. Unblocks: F24.

## Owned files

- create `web/src/app/(app)/accounting/page.tsx`
- create `web/src/app/(app)/reports/page.tsx`
- create `web/src/components/ledger/PaymentForm.tsx`
- create `web/src/components/ledger/LedgerEntryForm.tsx`
- create `web/src/components/ledger/LedgerTable.tsx`
- create `web/src/components/ledger/BalanceCard.tsx`
- edit `web/src/components/students/tabs/LedgerTab.tsx` (replaces the F19 placeholder)
- create `web/tests/ledger.test.tsx`

## Contract slice

### `/accounting`

Two columns: a student search (reuse `StudentSearch` from F19) and, once selected, `BalanceCard` above
`PaymentForm`. Below, the student's `LedgerTable`.

- **`BalanceCard`** — balance, charges, payments, adjustments, `unbilled` warning; read from
  `GET /api/v1/ledger/students/{id}/balance`. A negative balance is labelled "Credit" and shown with
  its sign, never clamped to zero.
- **`PaymentForm`** — amount (major units), method (`cash|check|bank_transfer|online`), reference
  number (required for non-cash), paid date (default today), optional note. Submits
  `POST /api/v1/ledger/entries` with `entry_type: "payment"`, a positive `amount_minor`, and an
  `Idempotency-Key` header generated **once when the form mounts** (`crypto.randomUUID()`) and reused
  for retries of the same submission. A successful post shows the returned `receipt_no` prominently and
  resets the form with a fresh key.
- **`LedgerEntryForm`** — hidden behind a "More" disclosure: post a charge (amount, description) or an
  adjustment (signed amount, `adjustment_reason` **required**, description). The reason selector lists
  the six enum values with human labels; there is no free-text reason.
- **Void** — a row action with a required reason; posts `POST /ledger/entries/{id}/void`; the table
  then shows both the original and the reversal, marked "Voided" and "Reversal".

### `/reports`

Tabs: Enrollment summary, Ledger summary, Adjustments, Reconciliation.

- Enrollment summary: table by level and section with counts and totals.
- Ledger summary: the `LedgerRow` table with a totals footer and an "Unbilled only" filter; paginated.
- Adjustments: the adjustment log with count and signed total — labelled "Manual corrections this
  period" because that number is the PRD's success metric.
- Reconciliation: a year selector and a "Download CSV" button hitting
  `/api/v1/reports/reconciliation.csv` (a plain link with `download`, not a fetch).

### `LedgerTab` (student detail)

`LedgerTable` filtered to that student with the year selector, plus `BalanceCard`. Same void action.

## Feature rules

- The client never computes a balance. Every figure is displayed as received.
- Amounts are entered in major units and converted with an exact decimal parse (split on `.`, pad to
  two digits) — never `value * 100` on a float.
- The receipt number is server-issued and displayed verbatim; the form must not preview a guess.
- A void is never destructive: the UI explains "This posts a reversing entry. The original stays in
  the record." before confirming.
- No editing of a posted entry, anywhere.

## Tests to write

`web/tests/ledger.test.tsx` (MSW):

- a payment posts with an `Idempotency-Key` header and the receipt number is shown after success;
- a double submit (two clicks before the first resolves) sends the **same** key and results in one
  rendered entry;
- a failed post retried keeps the same key;
- an adjustment without a reason cannot be submitted;
- a non-cash payment without a reference number is blocked client-side;
- a voided entry renders as Voided plus Reversal and the balance updates from the refetched value;
- a negative balance renders as "Credit";
- reports: totals footer equals the sum of rows; the adjustments tab shows the count; the CSV control
  renders as a link with the year in the filename;
- a 403 renders the no-access message.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/web && pnpm typecheck && pnpm vitest run tests/ledger.test.tsx"
```

Expected: typecheck clean; all ledger tests pass.

## Traps

- Generate the idempotency key with `useRef(crypto.randomUUID())` (or `useState(() => ...)`), not
  inline in the render body, or every re-render mints a new key and the protection disappears.
- `crypto.randomUUID` needs a secure context; the test environment must allow it (Vitest jsdom does).
- The void action must invalidate the ledger query **and** the balance query for that student; the
  balance is a separate key.
- Amount parsing: `"1,000.5"` must be rejected with a clear message, not silently become `1` or `NaN`.
- The CSV link must not be intercepted by the API client — use a plain `<a href>` so the browser
  handles the attachment.
- Do not render the void action for a row that already has `reversal_of_id`.
