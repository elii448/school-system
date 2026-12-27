# S16 · Transcripts

- Status: done
- Branch: `feat/transcripts/f16`, created from `feat/reports/f15` (guard verified before any edit:
  `.claude/sessions/S15-reports.md` says `- Status: done`, `git rev-parse --verify feat/reports/f15`
  succeeds, `git merge-base --is-ancestor feat/reports/f15 HEAD` exited 0 on the new branch, and no
  active amendment targets F16 — the five present are `A01-F03`, `A01-F23`, `A01-F25`, `A02-F23`,
  `A11-F12`). PR base is `feat/reports/f15`, stacked.
- Size tier: **standard** (`orch-add-feature`: 4 owned paths, one new internal service module, one
  real design choice — what a year row means when a student holds two enrollments in it, and what an
  event-only year renders). Phases run: 0 → 1 → 2 → 4 → 5 → 6; Gate 1 pre-approved by the user ("let
  the planner finish, I am pre approving it"), Gate 2 presented before committing.
- Commands run:
  - `uv run pytest tests/test_transcript.py -q` → **42 failed, 2 passed** first (RED). Every failure is
    the F01 stub's `404 {"code": "not_found"}`, not an `ImportError` — the red state is behavioural.
    The two passes are vacuous by construction (no `transcripts` table exists yet; a 404 body contains
    no forbidden key).
  - … then **42 passed, 2 failed**: two bugs in *my tests*, not the implementation —
    `Decimal(str(None))` on a correctly-null average, and a variable mix-up in the statement counter.
    Both fixed, then **44 passed**.
  - `uv run pytest tests/test_transcript.py tests/test_rbac_matrix.py tests/test_reports.py
    tests/test_progression.py tests/test_grades.py -q` → **143 passed** (the new protected route is
    swept by the RBAC matrix; the three neighbour suites are unchanged).
  - `uv run pytest -q` (whole backend suite, regression confidence) → **681 passed**.
  - `uv run ruff check app tests` → clean; `uv run ruff format --check app tests` → 108 files already
    formatted.
  - `uv run pyright` (nvm bin dir on `PATH`, trap #11) → **0 errors, 0 warnings**.
  - Mutation checks (§Review) → 3/3 killed, service restored byte-identical.
  - `python3 scripts/check_features.py` → PASS.
- Shipped:
  - `backend/app/schemas/transcript.py` — `TranscriptStudent`, `TranscriptSubject`, `TranscriptYear`,
    `Transcript`, the `OverallStatus` literal and a local `SQLITE_INT_MAX`. Derived models on plain
    `BaseModel` (the `schemas/reports.py` pattern); `average` and `grade` are JSON **numbers** with
    before-validators (`float(as_decimal(...))` for a grade, a convert-only validator for the
    average), and `generated_at` carries the repo's naive→UTC validator.
  - `backend/app/services/transcript_service.py` — `build_transcript` plus `_average`,
    `_overall_status`, `_decision_fields`. Five statements: student lookup (the 404 gate), active year,
    year spine (`Enrollment ⋈ SchoolYear ⋈ Level ⟕ Section`), decisions (`StatusEvent ⋈ SchoolYear`),
    and grades (`Grade ⋈ Subject` keyed on `enrollment_id IN (...)`). Everything else is Python:
    grouping, the decision-only year, the sort and the ladder. No per-year query, no lazy load.
  - `backend/app/routers/transcripts.py` — one `GET /students/{student_id}`, `response_model=Transcript`,
    problem+json `responses`, the path id bounded at both SQLite ends, gated by
    `require_role("administrator", "registrar", "accounting")`.
  - `backend/tests/test_transcript.py` — 44 tests across 11 students; the seed opposes the required
    orders (years inserted newest-first, subjects with ids opposite to code order, grades in
    `PE, MATH, ENG` order) so an id-ordering implementation cannot pass.
- Deviations from the command file:
  - **`average` is a JSON number computed from `Decimal`.** The contract says both
    "`average: number | null`" and "computed in Python from `Decimal` values, never float". Resolved
    the way `schemas/grade.py` already resolved the same tension for `grade`: Decimal arithmetic with
    `quantize(..., rounding=ROUND_HALF_UP)`, and exactly one `float()` at the serialisation boundary.
    "Never float" is read as a rule about the *computation*, "number" as the wire type; "two decimal
    places" is precision, not formatting.
  - **The guard is a role enumeration, not a capability.** `grades:read` cannot express the contract
    (accounting does not hold it) and adding `transcripts:read` would be a shared-file edit.
    `students:read` and `enrollment:read` are held by all three roles today, but neither *means*
    "read academic history": borrowing one would make transcript access move silently with a
    capability another feature owns. PROTOCOL's conventions name `require_role(...)` for exactly this
    case, and the allow-list fails closed. Raised by `security-reviewer` as LOW (consistency, not
    exposure); the router docstring now states the real reason rather than the weaker one.
  - **An event-only year renders `level_id`/`level_name` null as well.**
    The contract names `enrollment_status: null`; there is no placement to name, so the level is null
    too rather than being derived from the decision's `from_level_id`/`to_level_id` — that would be
    filling a gap the records do not have.
  - **An unplaced section renders `section_name: null`, not `"Unplaced"`.** F10's per-row contract
    uses null; F15's `"Unplaced"` is an aggregate grouping label (and a CSV cell), not a record line.
  - **A deactivated (soft-deleted) student is readable.** The row exists and its history is exactly
    what a transcript is for; `is_active` is not exposed in the payload. Both sibling reads
    (`grade_service.list_student_grades`, `progression_service.student_history`) gate on existence
    alone too.
  - **`no_record` is "no enrollment rows", not "no data".** The ladder is applied literally and in
    order, so a student whose only record is a status event can still be `no_record` — and a
    `graduated`/`transferred_out` event outranks that, as rules 1–2 say.
  - **Two enrollment rows in one year render as two rows with the same decision.** The contract's
    "order years by `start_date` and render both rows rather than merging them" is followed exactly;
    F15's per-student collapse is deliberately *not* reused.
  - **Contract artefacts not regenerated** (`openapi/openapi.json`, `web/src/api/generated/schema.d.ts`)
    and no alembic revision: both are the wave integrator's step (PROTOCOL "Migrations" and
    "Contract"). `make check`'s drift stage therefore reports the expected drift, not a defect; its
    backend stages were run individually and all pass. No shared file was touched.
  - **No TDD checkpoint commits.** The `tdd-workflow` skill suggests a RED commit and a GREEN commit;
    PROTOCOL's "Git" section forbids a feature session from committing, so the whole slice lands as
    one conventional commit after Gate 2, with the RED/GREEN evidence in this record instead.
- Contract drift: **no endpoint, field, status code or ordering was added, removed or renamed.** The
  deliberate readings are the four above (`average` type, event-only level nulls, unplaced section
  null, deactivated student readable). The response key sets are asserted exactly: 4 / 5 / 12 / 5.
- Review: `code-reviewer` → **APPROVE**; `security-reviewer` → **0 CRITICAL / 0 HIGH / 0 MEDIUM, 1
  LOW**. Every finding is fixed except the two that belong to shared files:
  - code MEDIUM (fixed): `test_subjects_are_ordered_by_code` could not fail — the seed's subject ids,
    grade ids and code order all coincided. The subjects now get ids in reverse code order and ana's
    grades are written `PE, MATH, ENG`; mutation-checked (ordering by `Grade.id` now fails the test).
  - code LOW (fixed): the "no password/ledger field" test never asserted 200, so it passed on a 4xx
    problem body. It now does.
  - code LOW (fixed): year ordering was proven against enrollment-id order but not against
    `school_year_id`. The years are now inserted newest-first, so ordering by id fails
    `test_a_three_year_student_renders_three_years_ascending` (mutation-checked at both sites).
  - code LOW (fixed): the module docstring claimed fay's row is unplaced; only kai's is.
  - security LOW (documented, not "fixed"): the route is gated by role rather than by the capability
    matrix. Kept deliberately — see the deviation above.
  - Both reviewers confirmed: all five statements parameterised (no `text()`, no f-string SQL, no
    input-built `ORDER BY`), the guard resolves before the lookup so a denied role always gets 403
    regardless of the id, the payload carries only the five contract identity fields (no address,
    guardian contact, `is_active`, ledger or audit data), error bodies carry only an integer, and the
    read writes nothing.
  - Reviewer's forward note, not actionable here: `cast("Remark", …)` is a static no-op, so if F13
    ever narrows the `Remark` literal a stored value would reach Pydantic and raise a 500 on a
    historical transcript. The permanent fix is moving `Sex`/`Remark`/`EnrollmentStatus`/`Decision`
    into `schemas/common.py` — a shared file, so integrator work.
- Downstream impact:
  - **F21** (grades, progression and transcript UI) consumes this endpoint. `average` is a JSON
    number, so the printable transcript must format with `toFixed(2)` rather than parsing a string
    (the `levels.passing_grade` convention is the opposite, deliberately).
  - **F23** (hardening) should add `/transcripts` to its RBAC sweep, asserting 200 for all three staff
    roles; the route is `require_role`-gated, so the sweep must not expect a
    `capability_not_allowed` code. Whether reading a PII document should be audited is a product
    decision (PROTOCOL mandates audit on mutations only).
  - `?page=` is still unbounded (`app/pagination.py`, shared) — restated from S13/S14/S15, not F16's
    to fix; this route takes no page parameter.
- Amendments created: none. Nothing learned here invalidates a later feature's contract.
- Open questions for the user:
  1. Should `schemas/common.py` host the shared `Sex`/`Remark`/`EnrollmentStatus`/`Decision` aliases?
     It removes the drift risk the reviewer named, but it is a shared-file edit for the integrator.
  2. Should `GET /transcripts/students/{id}` write an audit row? A transcript is PII read on demand;
     PROTOCOL only mandates audit on mutations.
  3. Should F23 gate the transcript on a capability (requiring a `permissions.py` change) rather than
     on the role list? The access set is identical today; the difference is only which artefact owns
     the rule.
- Next session ready: yes — S17 `/f17-web-shell-auth`.
