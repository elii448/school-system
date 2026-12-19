# S13 · Grades

- Status: done
- Branch: `feat/grades/f13`, created from `feat/enrollment-charges/f12` (guard verified before any
  edit: `.claude/sessions/S12-enrollment-charges.md` says `- Status: done`,
  `git rev-parse --verify feat/enrollment-charges/f12` succeeds, and
  `git merge-base --is-ancestor feat/enrollment-charges/f12 HEAD` exited 0 on the new branch).
  No active amendment targets F13.
- Size tier: **standard** (`orch-add-feature`: 5 owned backend paths, one internal module, one real
  design choice — where the derived `remarks` lives). Phases run: 0 → 1 → 2 → 4 → 5 → 6;
  Gate 1 pre-approved by the user, Gate 2 presented before committing.
- Commands run:
  - `uv run pytest tests/test_grades.py -q` → **28 failed** first (RED: every test a behavioural
    failure against the F01 stub router — 404 `not_found` and a missing `grades` table, no
    `ImportError` at collection), then **28 passed**, then **34 passed** after the review fixes.
  - `uv run pytest -q` (whole backend suite, for regression confidence) → **557 passed**.
  - `uv run ruff check app tests` / `uv run ruff format --check app tests` → clean.
  - `uv run pyright` (with the nvm bin dir on `PATH`, trap #11) → 0 errors, 0 warnings.
  - `python3 scripts/check_features.py` → PASS, 26 features, 255 owned paths, 0 warnings.
  - Mutation proof of the level-threshold rule: replacing
    `passing_grade = await _passing_grade(db, enrollment)` with the constant `75.00` made
    `test_derived_remarks_sit_on_each_side_of_the_threshold` fail (`79.99` reported `passed`);
    restoring the line passed it again. The test therefore proves the threshold is read, not assumed.
- Shipped:
  - `backend/app/models/grade.py` — `Grade` + `REMARK_VALUES`: the contract's table, a real
    `UniqueConstraint("enrollment_id","subject_id")`, two CHECKs and `ix_grades_student_year`.
  - `backend/app/schemas/grade.py` — `GradeEntry` (0–100, `multiple_of=0.01` plus an exact
    two-place validator), `GradeBatchRequest` (1–100 entries), `GradeOut`, `GradeBatchResult`, and
    `as_decimal` — the single `Decimal(str(x)).quantize(0.01)` conversion every threshold
    comparison goes through.
  - `backend/app/services/grade_service.py` — `put_enrollment_grades` (validate-then-write batch
    upsert, derived `remarks`, change detection, one audit row per changing batch, one commit),
    `list_grades`, `list_student_grades`, `_derive_remarks`, `_passing_grade`, `_subjects_by_id`.
  - `backend/app/routers/grades.py` — `GET ""`, `GET "/students/{student_id}"`,
    `PUT "/enrollments/{enrollment_id}"`; `grades:read` / `grades:write` capability guards; both
    integer bounds of SQLite's signed 64-bit range on every id.
  - `backend/tests/test_grades.py` — 34 tests: table shape (columns, unique constraint, index,
    CHECKs proved through SQLite), batch upsert, threshold on both sides, copied `school_year_id`,
    range/scale/unknown-subject/empty-batch/duplicate-subject 422s, explicit `remarks` (including
    `incomplete`, a compassionate pass and an explicit `null`), idempotent repeat, omitted-subject
    preservation, correction, per-enrollment independence, audit payload (create has no `before`; a
    correction carries the old grade), both reads with year filtering and paging, RBAC for all three
    roles, and the out-of-range-id 422s.
- Deviations from the command file:
  - **`grade` is `NUMERIC(5, 2)`, not the contract's `NUMERIC(4, 2)`.** `(4, 2)` cannot hold
    `100.00`, which the contract's own 0–100 validation allows; `levels.passing_grade` was widened
    for the same reason in S04 and the two columns are compared with each other. SQLite ignores the
    precision, the migrated schema would not.
  - **`GET /grades?enrollment_id=<unknown>` is `200` with an empty page, not a 404.** The id is a
    *filter*, and every sibling list endpoint (`GET /enrollments?student_id=…`) treats an unknown
    filter id as empty. The `PUT` on the same key is an address and stays a 404
    (`enrollment_not_found`); `GET /grades/students/{id}` keeps `student_not_found` for the same
    reason.
  - **An identical repeat writes nothing at all.** The contract says a repeat "changes nothing but
    `updated_at`"; leaving `updated_at` alone as well satisfies "nothing" and keeps the row (and its
    `recorded_at`/`recorded_by`) untouched. No test asserts that `updated_at` advances.
  - **Audit shape.** One row per batch that changes something, `action="grades.upserted"`,
    `entity_type="enrollment"`, `entity_id=<enrollment>`; `before_json` is `NULL` for a pure
    creation (the repo-wide create discriminator) and a `{subject_id: {grade, remarks}}` map for an
    edit. The contract names no action, so the name is F13's.
  - **Two 422s the contract implies but does not name.** An empty `entries` list is `422`
    (`validation_failed`, a no-op save has no meaning), and a subject repeated inside one batch is
    `422 duplicate_subject_id` with the index of the second occurrence — `saved` would otherwise be
    ambiguous for two conflicting values of one key.
  - **`remarks: null` derives exactly like an omitted `remarks`.** The contract says "when
    `remarks` is omitted"; `null` is treated as the same intent rather than a third state.
  - **No `expected_updated_at` on this `PUT`.** PROTOCOL offers optimistic concurrency on mutating
    payloads, but the contract defines this route as an idempotent full batch and lists no such
    field; adding one would change the contract.
  - **Both integer bounds.** The planner proposed the upper bound only (the repo's usual
    "a merely absent id is a 404"); the security review showed `-(2**63)-1` reaches `sqlite3` and
    raises `OverflowError` → 500. `ge=-(2**63)` is added to all four parameters, so an out-of-range
    id is a 422 like `tests/test_school_years.py` already pins.
  - **Contract artefacts not regenerated** (`openapi/openapi.json`,
    `web/src/api/generated/schema.d.ts`): both are shared files and the wave integrator's step.
    `make check` therefore shows the expected contract drift, not a defect.
- Contract drift: **yes, deliberate and documented** — the `(5,2)` grade column, the `GradeOut`
  field set exactly as specified, and the two extra 422 codes. No endpoint was added, removed or
  renamed; no shared file was touched.
- Review: `code-reviewer` and `security-reviewer` both ran (the diff touches authorization, user
  input, database writes and academic records).
  - security → **PASS**, no bypass, injection, mass-assignment or unaudited write. Its one F13-owned
    LOW is fixed: the missing lower integer bound (above). Its other LOW — unbounded `?page=`
    overflowing the SQLite offset — lives in `app/pagination.py`, a shared F01 file, and is
    reported below rather than edited.
  - code → **FAIL on the first pass**, every finding fixed before Gate 2:
    (a) HIGH — the threshold test used the default `75.00`, so a hard-coded 75 passed it; it now
    uses `80.00` with `79.99`/`80.00`, and the mutation proof above confirms it bites.
    (b) MEDIUM — a creation batch wrote `before_json` full of nulls instead of `NULL`; fixed.
    (c) MEDIUM — the audit payload was asserted only by row count; the correction test now pins
    `before`/`after` exactly. (d) LOW — a blanket `IntegrityError` became a `409 grade_conflict`;
    only a `UNIQUE` violation does now, anything else re-raises. (e) LOW — `saved` could disagree
    with `items`; `saved=len(items)`. (f) LOW — the unknown-filter 404 (above).
    Its remaining gaps are closed by the added tests: grades on a `completed` enrollment, the
    correcting registrar replacing `recorded_by`, `page=2`, `grade: 0`, `remarks: null`, and
    `99.999` as a scale-only rejection.
- Downstream impact:
  - **F16** — `grades.remarks = 'incomplete'` must be listed but excluded from the transcript
    average; the row already carries `school_year_id`, so a multi-year transcript needs no join
    through `enrollments` for the year column.
  - **F21** — the grade grid reads `GET /grades?enrollment_id=` and writes the whole batch; the
    response `items` is in request order so it can be zipped with the submitted rows.
  - **F14** — grade entry is *not* blocked by a non-`enrolled` status (tested on `completed`); if
    progression wants a lock after `graduated`, that is a new rule, not something F13 hid.
  - **F23** — add `?enrollment_id=` and `?school_year_id=` to the input tests; the two
    capability guards are the new boundary to review.
- Amendments created: none.
- Open questions for the user:
  1. **`remarks` is derived once, at write time.** Lowering a level's `passing_grade` afterwards
     does not re-derive historic rows — the stored `remarks` is the record as recorded. Is that the
     intent (an immutable result), or should a report re-derive from the current threshold?
  2. **The shared-file follow-up from the security review:** `?page=` is unbounded on every list
     endpoint (`offset=(page-1)*page_size` overflows SQLite for a 19-digit page). It needs a fix in
     `app/pagination.py`, which F13 may not edit — the wave integrator should do it once, for all
     features.
- Next session ready: yes — S14 `/f14-progression`.
