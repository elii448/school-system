# S11 · Ledger posting engine

- Status: done
- Branch: `feat/ledger-engine/f11`, branched from `feat/enrollment-core/f10` (guard verified before
  any edit: `S10-enrollment-core.md` says `- Status: done`, `git rev-parse --verify
  feat/enrollment-core/f10` succeeds, and on the new branch `git merge-base --is-ancestor
  feat/enrollment-core/f10 HEAD` exits 0). No active amendment targeted F11 at session start.
- Commands run:
  - `uv run pytest tests/test_ledger.py tests/test_ledger_property.py -q` → **51 failed, 0 passed**
    first (RED: clean collection, every HTTP test a behavioural 404 from the F01 stub, the raw-session
    proofs failing on the missing tables), then **51 passed**, then **58 passed** after the
    review-driven additions.
  - `uv run ruff check` / `uv run ruff format --check` on the 8 owned paths → clean.
  - `uv run pyright` on the 4 app modules → 0 errors, 0 warnings.
  - `uv run pytest tests/test_rbac_matrix.py tests/test_fee_schedules.py -q` → 87 passed (the generic
    guard sweep covers the 4 new routes unchanged; F08's `item_in_use` guard now activates because
    `ledger_entries.fee_schedule_item_id` exists, with no F08 edit).
  - `PYTHONPATH=. uv run python` route probe → exactly four operations under `/api/v1/ledger`:
    `POST /entries`, `POST /entries/{id}/void`, `GET /students/{id}/ledger`,
    `GET /students/{id}/balance`.
  - `python3 scripts/check_features.py` → PASS, 26 features, 255 owned paths, 0 warnings.
  - `git status --short` → exactly the 8 owned paths before the record/amendment were added; no
    shared file touched.
- Shipped:
  - `backend/app/models/ledger_entry.py` — `LedgerEntry` (append-only, `created_at` only), the four
    contract CHECKs, `ix_ledger_entries_student_year`, the partial unique receipt index and the
    partial unique `ux_ledger_charge_item`. `fee_schedule_item_id`/`enrollment_id` are bare integers,
    not FKs, exactly as the DDL says.
  - `backend/app/models/document_sequence.py` — `DocumentSequence`, PK `(kind, school_year_id)`.
  - `backend/app/models/idempotency_key.py` — `IdempotencyKey` (key PK, stored response).
  - `backend/app/schemas/ledger.py` — `LedgerEntryCreateRequest` (extra="forbid", float/bool
    rejection, per-type sign rules), `LedgerVoidRequest`, `LedgerEntryResponse`, `BalanceResponse`,
    `MAX_AMOUNT_MINOR`.
  - `backend/app/services/ledger_service.py` — `post_entry` (idempotency lookup → validation →
    receipt allocation → append → audit → stored response, one `BEGIN IMMEDIATE` transaction),
    `void_entry`, `list_entries`, `get_balance`, `Replay`, the effective predicate and the SQL
    aggregates.
  - `backend/app/routers/ledger.py` — the four endpoints, reads on `ledger:read`, writes on
    `ledger:write`, every id bounded by `SQLITE_INT_MAX`, `Idempotency-Key` from the shared
    dependency.
  - `backend/tests/test_ledger.py` — 56 tests (DDL/index/constraint proofs, posting, receipts,
    idempotency, void, reads, balance, RBAC, audit, concurrency).
  - `backend/tests/test_ledger_property.py` — 2 seeded property tests (200 entries, 5 students,
    20 voids each).
  - `.claude/amendments/A11-F12.md` — retargets F12 to the posting seam F11 actually shipped.
- Deviations from the command file:
  - **Effective = "not a reversal and not itself reversed".** The contract's prose ("rows with no row
    pointing at them") is self-contradictory: a voided charge's own mirror has nothing pointing at
    it, so it stays effective and contributes `-amount`, and the required test "a voided charge
    disappears from the balance" can never pass. The implementation excludes reversals as well, so a
    voided pair contributes exactly zero and nothing is deleted. This must be reworded upstream.
  - **The void mirror clears `enrollment_id`/`fee_schedule_item_id`.** Copying them would collide
    with `ux_ledger_charge_item` (the mirror keeps `entry_type='charge'`) and make every F12 charge
    un-voidable. Consequence: the original keeps the pair, so the same fee item cannot be re-charged
    on that enrollment even after a void — recorded in A11-F12.
  - **Routing** is the command's own "Chosen resolution": the student-scoped reads live at
    `/api/v1/ledger/students/{student_id}/ledger` and `/balance`, inside the `/ledger` prefix already
    wired by F01. No shared file changed. This still deviates from the `FEATURES.md` prose, as the
    command file required this record to note.
  - **`LedgerEntryResponse` carries `currency`.** The contract does not enumerate the entry shape;
    PROTOCOL invariant 1 requires a money-bearing response to say which currency its minor units
    belong to. No column was added.
  - **`BalanceResponse.school_year_id` is nullable** when the caller omits the optional query
    parameter (the balance is then across all years). The contract lists an optional query parameter
    but a non-null response field; a null is the honest representation of "all years".
  - **Status codes for body references:** a missing student is 404 `student_not_found` (the subject
    of the journal, S10 precedent); an inactive student, a missing year, enrollment or fee item is a
    422 field failure. The POST line lists 201|409|422 and 404 for the resource, so the router
    documents the 404.
  - **Invented codes:** `ledger_entry_not_found` (404), `inactive_student`,
    `school_year_not_found`, `enrollment_not_found`, `fee_schedule_item_not_found`,
    `idempotency_key_too_long` (400), `duplicate_charge_item` and `receipt_conflict` (409). The
    contract names only `idempotency_conflict` and `already_reversed`.
  - **Idempotency lookup is by key alone**, as the contract says; `endpoint` is stored for
    provenance but not compared, and the table has no actor column to scope by. Noted for F20.
  - **Voiding a reversal is allowed** (201, net-zero). The contract names only 404 and
    `already_reversed`; rejecting it would invent a rule. A test pins the net-zero behaviour.
  - **Amounts are capped at ±`MAX_AMOUNT_MINOR`** (PHP 1,000,000,000.00) instead of the full int64
    range: two near-int64 postings overflow SQLite's `SUM` and permanently 500 the balance, and the
    int64 minimum cannot be negated by a void. Review-driven, tested at both bounds.
  - **`Idempotency-Key` is capped at 255 characters** in the service (the shared dependency only
    rejects blank keys and is a shared file).
  - **No F08 edit.** `fee_schedule_service.delete_item`/`copy_items` still own their check-then-write
    race; F11 adds no FK on `fee_schedule_item_id`, so their `item_in_use` 409 path is the guard that
    now starts working.
- Contract drift: **yes, deliberate and documented** — the effective predicate (above), the entry
  response's `currency`, the nullable balance year, and the extra error codes. No endpoint was added,
  removed or renamed; the DDL, indexes, receipts format, sign convention and status codes match the
  contract where it is unambiguous.
- Review: `code-reviewer` and `security-reviewer` both ran (the diff touches authorisation, user
  input, database writes and an idempotency/replay surface).
  - security → PASS WITH NOTES. Fixed before Gate 2: the int64 `SUM` overflow and the un-negatable
    int64 minimum (symmetric amount cap with tests), and the unbounded `Idempotency-Key` (255-char
    cap, 400 `idempotency_key_too_long`). Left as documented notes: key not actor-scoped (contract
    allows key-only lookup; no column for it), the shared `pagination.py` `page` upper bound (F01
    file — integrator), and voiding a reversal (contract permits).
  - code → WARNING. Its HIGH is the same int64 void overflow, fixed by the cap. Addressed the two
    MEDIUMs: added real concurrency tests (two concurrent payments get distinct receipts; two
    concurrent voids yield one 201 + one `already_reversed`) and a payment-replay test that proves no
    second receipt is allocated; the F12 seam conflict is captured in `A11-F12`. Addressed the LOW
    false-green by adding the void-chain case that distinguishes the effective predicate from "all
    rows" at the balance endpoint.
- Downstream impact:
  - **F12** — `A11-F12` retargets it: post through `ledger_service.post_entry` after the enrollment
    commits, with deterministic keys; a correction is a void plus an adjustment, not a re-charge.
    `duplicate_charge_item` is the 409 to catch.
  - **F15** — every report must use the same effective predicate (`reversal_of_id IS NULL` **and**
    no child), or a voided charge will reappear with the wrong sign.
  - **F20** — consumes the two `/ledger/students/{id}/…` paths, the `Page[LedgerEntryResponse]`
    envelope and `BalanceResponse`; the entry response carries `currency`.
  - **F23** — add the four `/ledger` routes to the RBAC matrix rows (the generic guard sweep already
    covers them).
  - **F08** — `item_in_use` now returns true for referenced items; its 409 branch becomes testable
    without an F08 edit.
- Amendments created: `A11-F12`.
- Open questions for the user:
  1. The contract's effective-entry prose needs the "and not itself reversed" clause; otherwise F15
     inherits the contradiction.
  2. Should re-billing a voided fee item be possible? The contract's partial index makes the pair a
     permanent tombstone; A11-F12 routes corrections through an adjustment instead. If a true re-bill
     is wanted, it needs a new feature that changes the dedupe strategy.
  3. Is a balance across all years (nullable `school_year_id`) wanted, or should
     `school_year_id` be required?
  4. `Idempotency-Key` is global, not per actor. Should a later feature scope it to
     `(actor, endpoint, key)`? That needs a column the current DDL does not have.
  5. Shared `pagination.py` accepts an unbounded `page` and overflows the SQL offset with a huge
     value (plain-text 500). The root fix is an F01-owned file — integrator.
- Next session ready: yes — S12 `/f12-enrollment-charges`; read `A11-F12` first.
