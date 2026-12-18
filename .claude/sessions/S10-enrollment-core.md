# S10 · Enrollment core

- Status: done
- Branch: `feat/enrollment-core/f10`, branched from `feat/backup-restore/f09` (guard verified:
  `S09-backup-restore.md` says `- Status: done`, `git rev-parse --verify feat/backup-restore/f09`
  succeeds, and on the new branch `git merge-base --is-ancestor feat/backup-restore/f09 HEAD`
  exits 0). No active amendment targets F10.
- Commands run:
  - `uv run pytest tests/test_enrollments.py -q` → **29 failed** first (RED: every HTTP test a
    behavioural failure against the F01 stub router — 404s — and the two raw-session tests failed on
    the missing `enrollments` table; collection was clean, so no `ImportError`), then **29 passed**,
    then **33 passed** after the review-driven additions.
  - `uv run pytest tests/test_rbac_matrix.py tests/test_health.py -q` → 33 passed; the generic guard
    sweep covers the six new routes unchanged.
  - `uv run ruff check` / `uv run ruff format --check` on the 5 owned paths → clean.
  - `uv run pyright` on the 4 app modules → 0 errors.
  - `python3 scripts/check_features.py` → PASS, 26 features, 255 owned paths, 0 warnings.
  - `git status --short` → exactly the 5 owned paths (2 modified stubs, 3 created).
- Shipped:
  - `backend/app/models/enrollment.py` — `Enrollment` + `ck_enrollments_status`, the partial unique
    index `ux_enrollments_active` (`sqlite_where=text("status = 'enrolled'")`), `ix_enrollments_year`,
    `ix_enrollments_student`, `STATUS_VALUES`.
  - `backend/app/schemas/enrollment.py` — `EnrollmentSummary`, `EnrollmentDetail`,
    `EnrollmentCreateRequest` / `EnrollmentUpdateRequest` / `EnrollmentStatusRequest` (all
    `extra="forbid"`), `SuggestedPlacement`, `EnrollmentStatus`, `SQLITE_INT_MAX`.
  - `backend/app/services/enrollment_service.py` — `list_enrollments`, `get_enrollment`,
    `create_enrollment`, `change_status`, `update_placement`, `suggest_placement`, the
    `ALLOWED_TRANSITIONS` table, one joined-select shape for every read, and the audit vocabulary
    `enrollment.created` / `enrollment.status_changed` / `enrollment.updated`.
  - `backend/app/routers/enrollments.py` — the six endpoints under `/api/v1/enrollments`, reads
    gated on `enrollment:read`, writes on `enrollment:write`, every path/query id bounded by
    `SQLITE_INT_MAX`.
  - `backend/tests/test_enrollments.py` — 33 tests (HTTP contract + two raw-SQL proofs of the
    partial index).
- Deviations from the command file:
  - **POST/PATCH/status return `EnrollmentDetail`.** The contract fixes only the status codes for
    the writes; a write response that omitted the joined names would force an immediate second GET,
    and the `Tests to write` bullet ("create with a section; **detail returns** level, section, year
    names") is only satisfiable that way. No field or endpoint was added.
  - **A missing student is 404 `student_not_found`; a missing year or level is 422**
    (`school_year_not_found`, `level_not_found`). The contract's step 1 says "else 422
    `inactive_student` / 404", and the POST status line lists 201|409|422 without 404. The student
    is the resource the desk selected, so a dangling id is a 404; a year/level is body reference
    data, and the `section_service._level_error` precedent makes that a 422 body failure. The router
    documents 404 on POST accordingly.
  - **`GET /suggested-placement` validates the student and year** and answers 404 for an unknown
    one, although the endpoint line says only 200. A convenience read that silently returns
    `no_history` for a typo'd student id would be worse for the desk.
  - **`notes` semantics.** A status change *appends* one server-authored line
    (`YYYY-MM-DD: old -> new (reason)`), because the contract stores the reason "in `notes` together
    with the change" and F10's rule is that statuses carry history. A placement PATCH sets `notes`
    verbatim, which is what the PATCH body declares. The model and service docstrings state exactly
    that and no more.
  - **Same-status transition is 409 `invalid_transition`.** Not in the transition table, so
    `enrolled -> enrolled` is rejected rather than treated as a no-op — the literal reading of "any
    other transition".
  - **The list is 3 statements, not 1:** the page's `count`, its `id` page, and one bulk hydration of
    the whole page's names (`Enrollment.id.in_(ids)`). The contract's requirement is that the names
    are joined in one query rather than N+1; a single statement would have to fight `paginate`'s
    `.scalars()` (see the review note below).
  - **Extra tests** beyond the contract's list: a PATCH that accepts the current
    `expected_updated_at`, an explicit `section_id: null`, a notes-only PATCH that keeps the
    placement, `allow_repeat` rejected as unknown input with its `loc`, an unknown student 404, an
    anonymous 401, the route-shadowing proof, and oversized ids as 422.
  - **`allow_repeat` rejection carries the framework code** `validation_failed` with
    `errors[0].loc == ["body","allow_repeat"]`; the contract names no bespoke code for it.
- Contract drift: **none.** Six endpoints, the DDL and the index predicates match the contract
  verbatim; no column, field, route or filter was added or removed. `student_name` is derived by
  join, never stored.
- Review: `code-reviewer` and `security-reviewer` both ran (the diff touches authorisation, user
  input and database queries). Both returned APPROVE/PASS with no CRITICAL or HIGH. Findings fixed
  before Gate 2:
  - **Unbounded path/query ids** (security LOW): `int` params accept arbitrary precision, so
    `?student_id=2**63` reached SQLite and raised `OverflowError` → a plain-text 500 instead of
    problem+json. All three path params and all six query ids now carry
    `Path/Query(ge=-(2**63), le=SQLITE_INT_MAX)`, matching every sibling router, with a regression
    test.
  - **PATCH happy paths untested** (code MEDIUM): added a current-token PATCH (proves the
    conditional `WHERE updated_at = :expected` accepts a valid token rather than 409-ing always), an
    explicit-null section clear, and a notes-only PATCH that must not clear the placement.
  - **`notes` docstrings over-claimed append-only** (code LOW): narrowed to "a status change
    appends; a placement PATCH sets it", and the status note's date now comes from
    `settings.today()` (Asia/Manila) instead of `utcnow().date()`, so it cannot disagree with
    `enrollment_date` between 00:00 and 08:00 Manila.
- Downstream impact:
  - **F12** hooks tuition posting after `create_enrollment`; the function is charge-free and named
    for that seam, and `change_status` is where a drop/transfer reversal belongs.
  - **F13** reads `level_id`/`school_year_id` from the enrollment (via F12's charge), not from the
    student.
  - **F14** records progression decisions separately; `suggest_placement` is a convenience and never
    rewritten by a decision.
  - **F19** consumes `Page[EnrollmentSummary]`, the six filters, and the 409
    `already_enrolled` shape (`errors[0]` carries the existing `enrollment_id`, `level_name`,
    `section_name` for the "already enrolled" panel).
  - **F23** should add the six `/enrollments` routes to its RBAC matrix rows (the generic guard
    sweep already covers them).
- Amendments created: none.
- Open questions for the user:
  1. Should a second active enrollment ever be allowed with an explicit registrar override? F10
     rejects `allow_repeat` structurally; if the registrar genuinely needs it (e.g. a corrected
     year), that is a new feature, not a flag.
  2. `sections.capacity` is not enforced on enrollment (F10's contract says nothing about it). Is a
     full section a soft warning for the desk (F19) or a hard 409?
  3. Should `GET /enrollments` expose the level's `ordinal`/`stage` so the desk can sort by
     progression without a second call to `/levels`?
- Next session ready: yes — S11 `/f11-ledger-engine`; `feat/enrollment-core/f10` carries the
  enrollment table F11's charges will reference.
