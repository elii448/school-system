# S12 · Enrollment → tuition auto-posting

- Status: done
- Branch: `feat/enrollment-charges/f12`, created from `feat/ledger-engine/f11` (guard verified
  before any edit: `.claude/sessions/S11-ledger-engine.md` says `- Status: done`,
  `git rev-parse --verify feat/ledger-engine/f11` succeeds, and
  `git merge-base --is-ancestor feat/ledger-engine/f11 HEAD` exited 0 on the new branch).
  One active amendment targeted F12 at session start: `A11-F12` (read first).
- Size tier: **standard** (5 owned backend paths, a cross-feature seam, one real design choice).
  Phases run: 1 → 2 → 4 → 5 → 6.
- Commands run:
  - `uv run pytest tests/test_enrollment_charges.py -q` → **13 failed, 2 passed** first (RED: every
    test a behavioural failure against the F01 stub — missing `charges_posted`/`unbilled`/
    `balance_minor`, an unfiltered list, no charges in the ledger), then green.
  - `uv run pytest tests/test_enrollment_charges.py tests/test_enrollments.py tests/test_ledger.py -q`
    (the acceptance command) → **109 passed**.
  - `uv run pytest -q` (whole backend suite, for regression confidence) → **521 passed**.
  - `uv run ruff check` / `uv run ruff format --check` on the 6 touched paths → clean.
  - `uv run pyright` on the 4 app modules → 0 errors, 0 warnings.
  - `uv run pytest tests/test_rbac_matrix.py tests/test_fee_schedules.py tests/test_ledger_property.py`
    → 89 passed (the generic guard sweep covers the new query parameter; F08's `item_in_use` guard
    now has real charge rows to see).
  - Two regression proofs, each by temporarily restoring the buggy line and re-running only the new
    test: the cross-join `unbilled` read (`assert False is True`) and the current-level re-bill
    (`assert 1 == 0`). Both fail without the fix, pass with it.
  - `python3 scripts/check_features.py` → PASS, 26 features, 255 owned paths, 0 warnings.
- Shipped:
  - `backend/app/services/enrollment_charge_service.py` — the seam: `ChargeResult`,
    `post_enrollment_charges`, the shared `unbilled_condition()`/`_effective`-based predicates,
    `charge_state`/`decorate_summaries`/`decorate_detail`/`apply_result`, `_billed_level_id`,
    `_charged_item_ids`, `_record_unbilled`, `_record_failure`, `_record_level_change`.
  - `backend/app/schemas/enrollment.py` — `EnrollmentSummary += unbilled, balance_minor`;
    `EnrollmentDetail += charges_posted`.
  - `backend/app/services/enrollment_service.py` — `list_enrollments` gains the `unbilled` filter and
    decorates its page; `_load_detail` decorates the detail. `create_enrollment` stays charge-free.
  - `backend/app/routers/enrollments.py` — `?unbilled=` query parameter; `POST /enrollments` and
    `POST /{id}/status` (to `enrolled`) call the charge service after the mutation commits.
  - `backend/tests/test_enrollment_charges.py` — 20 tests: posting, the hypothesis test, zero-amount
    items, re-activation replay, outage survival + retry-once, tombstone 409, the unbilled filter and
    its reversal case, billing-level freeze, schedule-edit immutability, read shapes, audit, RBAC.
- Deviations from the command file:
  - **`A11-F12` is applied throughout** (it overrides the command file): charges post through
    `ledger_service.post_entry` **after** the enrollment commits, with the deterministic key
    `enrollment:{id}:fee:{item.id}`; `create_enrollment` is not edited; a charge failure leaves the
    enrollment created and `unbilled`; a correction is a void plus an adjustment.
  - **Two edits to F10's test file** (`tests/test_enrollments.py`), which is outside the owned paths.
    They are forced by the contract: `EnrollmentDetail`/`EnrollmentSummary` gain five response
    fields, so `SUMMARY_KEYS`/`DETAIL_KEYS` must include them, and `test_create_status_and_placement
    _changes_are_audited` enumerates every enrollment audit action, which now includes
    `enrollment.unbilled` (the test's `_place` helper builds no fee schedule, so every create is
    legitimately unbilled). The audit test filters the F12 action rather than re-indexing F10's three
    assertions, and `test_enrollment_charges.py` asserts that action directly. Nothing else in F10's
    suite changed; all 109 acceptance tests pass.
  - **A zero-amount fee item is not posted.** `fee_schedule_items.amount_minor` allows `0`, but
    `ck_ledger_entries_amount_minor` forbids a zero posting. Such an item is counted as `skipped`;
    `unbilled` reflects whether a real charge exists.
  - **The billing level is frozen after the first posting.** F10's `PATCH /enrollments/{id}` allows a
    level change after charges exist. Re-posting from the new level would bill a second price list for
    the same year with no `unbilled` signal, so the service re-posts from the level the charges came
    from (`_billed_level_id`, which still sees a voided charge's pinned pair) and audits
    `enrollment.level_changed_after_billing`. Before anything is billed there is nothing to freeze, so
    the new level's schedule applies. A re-price is F11's void plus an adjustment.
  - **Failure policy.** Only a `SQLAlchemyError` (a database outage) is survivable per item: it is
    audited as `enrollment.charge_failed` and skipped. `Forbidden`/`Unauthorized`/`InternalError` are
    re-raised so an authorization failure or a bug can never be reported as a successful 201, and any
    other error (a bad reference, a schema violation) propagates. This replaces the command file's
    "the whole enrollment rolls back" test.
  - **An explicit authorization guard on the seam**: `post_enrollment_charges` requires
    `enrollment:write` **or** `ledger:write`. The router already gates, but this function writes
    ledger rows while `POST /ledger/entries` is accounting-only; the guard makes that boundary
    deliberate instead of an implicit bypass, and leaves room for a future ledger-side caller.
  - **Invented audit actions**: `enrollment.charge_failed` and `enrollment.level_changed_after_billing`
    (the contract names only `enrollment.unbilled` and F11's `ledger.posted`/`ledger.voided`).
  - **`?unbilled=false`** returns only the billed enrollments (the symmetric reading); the contract
    specifies only `true`.
  - **The unbilled predicate is `ledger_service._effective()`**, imported from F11 rather than
    restated, so the flag, the balance and F15's reports cannot drift. It is a private name; the
    alternative was a second copy of the rule, which is exactly what S11's record warned against.
  - **`balance_minor` is `0`, not `null`, whenever the balance is computable** (including a
    no-schedule enrollment). The field is nullable only so a future path that genuinely cannot compute
    it has a representation.
  - **Contract artefacts not regenerated** (`openapi/openapi.json`,
    `web/src/api/generated/schema.d.ts`): both are shared files and the wave integrator's step.
    `make check` therefore shows the expected contract drift, not a defect.
  - **A partial posting is not visible in `?unbilled=`.** If two of three items post and one fails,
    `unbilled` is correctly `false` (the contract defines it as "no effective charge"), and the only
    trace is one `enrollment.charge_failed` audit row per failed item. Making the worklist see a
    partial posting changes the predicate, so it is escalated below rather than invented here.
- Contract drift: **yes, deliberate and documented** — the three new response fields and the two new
  list/detail values are the contract's own; the deviations above (billing-level freeze, zero-amount
  skip, failure policy, invented audit actions, `?unbilled=false`) are additions inside F12's stated
  scope. No endpoint was added, removed or renamed; the ledger's own response, receipt numbering,
  sign convention and idempotency store are untouched (`ledger_service.py` was not edited).
- Review: `code-reviewer` and `security-reviewer` both ran (the diff touches authorization, user
  input, money and database writes).
  - security → **FAIL on the first pass**, both findings fixed before Gate 2:
    (a) **HIGH, fixed** — `_is_unbilled` called `select(_has_effective_charge())` with no outer
    `FROM`, so `Enrollment` was pulled into the subquery and the predicate degraded into "does *any*
    enrollment have a charge?"; with one student billed, a second student's failed posting returned
    `unbilled: false`, dropped the `enrollment.unbilled` audit row, and disagreed with the worklist.
    The id is now bound explicitly and `test_a_failed_posting_is_unbilled_even_when_another
    _enrollment_is_billed` proves it (verified to fail against the old expression).
    (b) **HIGH, fixed** — the blanket `except Exception` swallowed `Forbidden`/`Unauthorized`/
    `InternalError`; only `SQLAlchemyError` is survivable now and `test_an_authorization_failure
    _while_posting_is_not_swallowed` pins the 403.
    (c) MEDIUM partly addressed — the seam now has its own capability guard; the `posted_by`-is-a-
    registrar asymmetry is documented. (d) LOWs addressed: the failure audit stores the error type and
    code, never the SQL text, and a vanished actor no longer deletes the row.
  - code → **FAIL on the first pass**, its HIGH fixed before Gate 2: **a level correction followed by
    a re-activation billed the student twice** (a second, effective charge for the new level, invisible
    to `unbilled`). The billing level is now frozen and the correction audited;
    `test_a_level_change_after_billing_does_not_bill_the_new_level` proves it (verified to fail when
    the current level is billed) and `test_a_level_change_before_any_posting_bills_the_new_level`
    covers the unbilled case. Its MEDIUM on the exception policy is the same fix as security's (b);
    its MEDIUM on partial-posting visibility and its LOWs on the schema defaults and the service's
    unconditional `commit()` are documented above rather than implemented.
- Downstream impact:
  - **F15** — every report must use the same effective predicate (`reversal_of_id IS NULL` **and**
    nothing reverses it); the service exposes it through `ledger_service._effective()`. A partial
    posting is currently only visible through `enrollment.charge_failed` audit rows — see the open
    question.
  - **F19** — the desk's confirm panel can read `charges_posted`/`unbilled`/`balance_minor` straight
    off `POST /enrollments` and every read; the unbilled worklist is `GET /enrollments?unbilled=true`.
  - **F20** — the accounting screen's ledger list already shows auto-posted charges; `posted_by` on
    those rows is the registrar who enrolled, not an accounting officer.
  - **F23** — the security sweep should add `?unbilled=` to its input tests; the auto-post seam's
    capability guard is the new boundary to review.
- Amendments created: none.
- Open questions for the user:
  1. **Partial postings are invisible to the worklist.** Should a later feature expose "some billable
     items are missing" (a fifth response field, or a `?incomplete=true` predicate), or is the
     `enrollment.charge_failed` audit trail enough? This changes F12's stated `unbilled` predicate, so
     it needs a decision rather than a silent implementation.
  2. Should a placement correction after billing be allowed to *void and re-bill* automatically
     (level A → level B), or is the manual void + adjustment path (current behaviour) the intended
     workflow?
  3. A fee item **added** to a schedule after enrollment is posted on the next re-activation (a new
     pair, so nothing collides). Is that wanted, or should the schedule be fully frozen at first
     posting (current behaviour for edited amounts)?
- Next session ready: yes — S13 `/f13-grades`.
