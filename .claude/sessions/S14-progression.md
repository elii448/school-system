# S14 · Progression and status events

- Status: done
- Branch: `feat/progression/f14`, created from `feat/grades/f13` (guard verified before any edit:
  `.claude/sessions/S13-grades.md` says `- Status: done`,
  `git rev-parse --verify feat/grades/f13` succeeds, and
  `git merge-base --is-ancestor feat/grades/f13 HEAD` exited 0 on the new branch). No active
  amendment targets F14.
- Size tier: **standard** (`orch-add-feature`: 7 owned backend paths, one new internal module, one
  real design choice — where the decision→enrollment seam lives). Phases run: 0 → 1 → 2 → 4 → 5 → 6;
  Gate 1 pre-approved by the user ("let the planner finish, I am pre approving it"), Gate 2
  presented before committing.
- Commands run:
  - `uv run pytest tests/test_progression.py -q` → **32 failed, 1 passed** first (RED: every
    behavioural failure is a 404 against the F01 stub router or `no such table: status_events` — no
    `ImportError` at collection). The single green test is
    `test_a_normal_enrollment_is_not_marked_as_a_graduation_override`, a "must not" guard that is
    supposed to pass before the override exists; it would fail if every enrollment were stamped.
  - … then **33 passed** after the implementation, then **38 passed** after the two review passes.
  - `uv run pytest tests/test_progression.py tests/test_enrollments.py tests/test_enrollment_charges.py -q`
    (the acceptance command) → **86 passed**, then **91 passed** after the review fixes.
  - `uv run pytest -q` (whole backend suite, for regression confidence) → **590 passed**, then
    **595 passed** after the review fixes.
  - `uv run ruff check app tests` / `uv run ruff format --check app tests` → clean.
  - `uv run pyright` (with the nvm bin dir on `PATH`, trap #11) → 0 errors, 0 warnings.
  - `python3 scripts/check_features.py` → PASS, 26 features, 255 owned paths, 0 warnings.
- Shipped:
  - `backend/app/models/status_event.py` — `StatusEvent` + `DECISION_VALUES`: the contract's table, a
    real `UniqueConstraint("student_id","school_year_id")`, the five-value CHECK, and
    `ix_status_events_student`; `created_at` only (no `updated_at`), so no row can look edited.
  - `backend/app/schemas/status_event.py` — `Decision` literal, `StatusEventOut` (the contract's 12
    keys, with `from_level_name`/`to_level_name`/`decided_by_name` joined for display),
    `StatusEventCreateRequest` (`extra="forbid"`, `decided_by` rejected, `from_level_id`/`to_level_id`
    accepted and then ignored).
  - `backend/app/services/progression_service.py` — `create_decision` (validate → event → state-machine
    side effect → two audit rows → one commit), `list_status_events`, `student_history`,
    `_derive_levels` (`ordinal + 1`, never id), `_year_enrollment`, `_existing_event`, `_page`.
  - `backend/app/routers/status_events.py` — `GET ""`, `GET "/students/{student_id}/history"`,
    `POST ""`; `grades:read` / `grades:write`; both integer bounds of SQLite's signed 64-bit range;
    no `PATCH`/`DELETE` anywhere.
  - `backend/app/services/enrollment_service.py` — extracted `apply_status_transition` (the
    non-committing state-machine seam, now also refusing `→ enrolled` for a graduated student) and
    added the graduated guard + `allow_graduated` override to `create_enrollment`.
  - `backend/app/schemas/enrollment.py` — `allow_graduated: bool = False`; F12's additions untouched.
  - `backend/app/routers/enrollments.py` — one forwarded kwarg (see Deviations).
  - `backend/tests/test_progression.py` — 38 tests: table shape (columns, unique constraint, index,
    CHECK, and no `updated_at`, all proved through SQLite), all five decisions with their enrollment
    side effects, `no_next_level`, `no_enrollment`, `already_decided` (HTTP **and** a raw duplicate
    `IntegrityError`), `date_outside_year` on both sides of the window, ignored body levels, the
    actor never client-supplied, the top-rung refusal, the dropped-enrollment refusal writing nothing,
    a graduated student refused on **both** write paths, the ordinal-not-id mapping (a decoy level
    occupies `first.id + 1`), list filters and history ordering (inserted out of order so `id` order
    cannot pass), 405 for every mutating verb, RBAC for all three roles, 401 anonymous, out-of-range
    ids, and the audit payload.
- Deviations from the command file:
  - **`backend/app/routers/enrollments.py` was edited, and it is not on F14's owned-path list.** The
    contract requires "the create body gains `allow_graduated`", but the body only reaches
    `create_enrollment` through this router's explicit keyword arguments; without the one additive
    line the field is dead and the contract's own `allow_graduated: true` test cannot pass. The path
    is *not* a shared file (PROTOCOL invariant 6 is intact — F10 created it, F12 edited it), so this
    is an owned-path scoping deviation, recorded here for the integrator's `git diff --name-only`
    review. No existing F10/F12 test changed behaviour.
  - **Two 422 codes the contract does not name.** An unknown `school_year_id` is
    `422 school_year_not_found` (F10's field-error shape) and an out-of-window `effective_date` is
    `422 date_outside_year` (F10's own code, reused so the two date rules cannot drift).
  - **The graduation guard is extended from `create_enrollment` to `apply_status_transition`.** The
    contract scopes the guard to create; the security review showed the same student could be walked
    back in through `dropped → enrolled` on `POST /enrollments/{id}/status`, which would have defeated
    the feature's own invariant (and re-posted tuition). The guard is absolute on that path — no
    `allow_graduated` exists there — and is tested. Everything else about F10's status route is
    byte-identical.
  - **A decision on a `dropped` enrollment writes nothing and returns 409 `invalid_transition`.** The
    contract's trap ("record the decision and raise the same way F10 does rather than forcing the
    update") is read as: run the state machine, fail the whole request with F10's error, never force
    the `UPDATE`. A persisted event whose described status change never happened would also poison the
    one-decision-per-year key for a request that never took effect. Pinned by
    `test_a_decision_on_a_dropped_enrollment_is_409_and_writes_no_event`.
  - **A decision writes two audit rows.** `progression.decided` (the contract's action) plus F10's
    `enrollment.status_changed`, both in the same transaction, because the side effect is a mutation
    of the enrollment in its own right.
  - **`no_next_level` is resolved by `ordinal + 1` without filtering `levels.is_active`.** The
    contract's rule is "the level with `ordinal = from.ordinal + 1` … 422 when absent"; see open
    question 1.
  - **Contract artefacts not regenerated** (`openapi/openapi.json`, `web/src/api/generated/schema.d.ts`)
    and no alembic revision: both are the wave integrator's step (PROTOCOL "Migrations" and
    "Contract"). `make check` therefore shows the expected contract drift, not a defect; its backend
    stages were run individually and all pass.
- Contract drift: **yes, deliberate and documented** — the two extra 422 codes, the reactivation guard,
  and the `allow_graduated` forwarding line. No endpoint was added, removed or renamed; `StatusEventOut`
  carries exactly the contract's fields; no shared file was touched.
- Review: `code-reviewer` and `security-reviewer` both ran (the diff touches authorization, user
  input, database writes and academic records).
  - security → **PASS**, no CRITICAL/HIGH. Its MEDIUM is fixed: the graduated guard was bypassable via
    the status route (above), now closed and tested. Its LOWs: promotion into a soft-retired level
    (open question 1, unchanged by choice), the seam's capability precondition (documented in its
    docstring), append-only having no trigger backstop (repo-wide; no triggers exist anywhere), and the
    pre-existing unbounded `?page=` in `app/pagination.py` (shared file — the integrator's, already
    raised by S13).
  - code → **PASS**, every finding fixed before Gate 2: (a) MEDIUM — the "next level is by `ordinal`,
    not id" trap was not actually falsifiable, because `_ladder` made id order and ordinal order
    coincide; added `test_promote_maps_by_ordinal_not_by_level_id` with a decoy level at `first.id + 1`
    and a rung created in reverse order. (b) MEDIUM — the history test could not tell
    `ORDER BY start_date` from `ORDER BY id`; it now records the later year first. (c) MEDIUM —
    the ownership deviation above. (d) LOW — `_inside()` was annotated `date | None` and dereferenced;
    made total. (e) LOW — append-only was untested; added the 405 proof. (f) LOW —
    `apply_status_transition` returned a snapshot nobody used; it now returns the previous status and
    `create_decision` audits that value, so the audited "before" is exactly what the state machine saw.
- Downstream impact:
  - **F16** (transcripts) — read `status_events` per year for "status at year end"; `decision` is the
    five-value enum, and `GET /status-events/students/{id}/history` is already year-ascending.
  - **F21** (grades/progression UI) — the progression panel reads the history endpoint and POSTs one
    decision; `from_level_name`/`to_level_name`/`decided_by_name` arrive joined, so no fan-out.
  - **F23** (hardening) — add `/status-events` to the RBAC and input tests; the graduated guard and
    the reactivation guard are the new rules to review.
  - **F12/F19** — `create_enrollment` now performs one extra select and can return
    `409 student_graduated` **before** any charge is posted, so a graduated student never creates a
    ledger entry.
  - Any later feature that needs `backend/app/routers/enrollments.py` must claim it in its own command
    file; F14's list omits it even though its contract needed it.
- Amendments created: none. The ownership gap is documentation-only (no later feature's contract
  references that path) and is recorded above rather than as an amendment to a finished feature.
- Open questions for the user:
  1. **Promotion into a soft-retired level.** `_derive_levels` matches `ordinal + 1` regardless of
     `levels.is_active`, per the contract's literal rule. Should a retired next rung be
     `422 no_next_level`, or does the school need to promote into it while it is being wound down?
  2. **The `allow_graduated` override exists only on create.** The status route's guard is absolute.
     Is that the intent, or should a registrar be able to override there too?
  3. **The PRD's open question on authority is still open.** `decided_by` plus the audit log records the
     actor, so an approval step can be added later without a schema change — but there is no approval
     step today.
  4. **Shared-file follow-up from S13 is still open:** `?page=` is unbounded on every list endpoint and
     a 19-digit page is a plain-text 500 (`app/pagination.py`). The new list endpoint inherits it.
- Next session ready: yes — S15 `/f15-reports`.
