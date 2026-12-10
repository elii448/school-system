# S07 · Students

- Status: done
- **Commands run:**
  - Guardrails, before any edit: S06 record `- Status: done`; `git rev-parse --verify feat/school-years/f06` → `8fafdeb`; tree clean on that branch; `git switch -c feat/students/f07`; `git merge-base --is-ancestor feat/school-years/f06 HEAD` → exit 0; `python3 scripts/check_features.py` → PASS (26 features, 255 owned paths, 0 warnings; 6 session records, next S07).
  - **RED, slice 1** (raw DDL proofs): `uv run pytest tests/test_students.py -q` → **5 failed** — `no such table: students`. GREEN after `models/student.py`: 5 passed.
  - **RED, slices 2–6** (the whole HTTP contract): **27 failed, 5 passed** — every failure behavioural (the F01 stub router answered 404/405 for all four URLs). GREEN after the schemas, service and router: **32 passed**.
  - **Review-fix round:** `code-reviewer` and `security-reviewer` ran (both APPROVE/WARNING, no CRITICAL or HIGH). One MEDIUM (Unicode case-fold bypassed the duplicate warning) and several LOWs were fixed: duplicate matching folded in Python, three test-strength gaps closed, plus new tests for the Unicode case, "creating a student creates no login", and accounting PATCH 403. **35 passed**.
  - `uv run pytest tests/test_rbac_matrix.py -q` → **29 passed** (the generic sweep asserts every protected route carries a guard from `app.dependencies`).
  - `uv run pytest -q` (integrator sanity) → **327 passed** (292 before F07 + 35).
  - `ruff check` → clean; `ruff format --check` → 5 files already formatted; `pyright` on the four app files → **0 errors, 0 warnings, 0 informations**.
  - OpenAPI inspection (read-only, `app.openapi()`): exactly the four contracted paths — `GET/POST /api/v1/students`, `GET/PATCH /api/v1/students/{student_id}`, no DELETE — and five schemas (`StudentSummary`, `StudentDetail`, `StudentCreateRequest`, `StudentUpdateRequest`, `Page_StudentSummary_`).
  - NOT run: `make check` / `make contract` (the integrator regenerates `openapi/openapi.json` + `schema.d.ts`), `alembic` (the integrator generates the revision), `git commit` (PROTOCOL: the wave integrator commits; this session ends at the Gate-2 proposal).
- **Shipped:**
  - `backend/app/models/student.py` (stub → `Student` + `ck_students_sex`, `ix_students_last_first`, `ix_students_birth`, unique `student_no`, `created_by` FK, `full_name` property).
  - `backend/app/schemas/student.py` (new: `StudentSummary`, `StudentDetail`, `StudentCreateRequest`, `StudentUpdateRequest`, request normalisers, `SQLITE_INT_MAX`).
  - `backend/app/services/student_service.py` (new: list/search, get, create, update, `_duplicate_matches`, `_fold_name`, `_next_student_no`, `MUTABLE_FIELDS`, `NULLABLE_FIELDS`).
  - `backend/app/routers/students.py` (stub → 4 routes, `students:read`/`students:write`, bounded path ids).
  - `backend/tests/test_students.py` (new, 35 tests).
  - No shared file, no migration, no conftest/config/dependency change; `models/__init__.py` and `routers/__init__.py` already imported the stub and mounted the router, so neither registry was touched. No `DELETE` route, no profile aggregate, no `users` row.
- **Deviations from the command file:**
  1. **The duplicate check folds names in Python (`str.casefold`), then filters.** SQLite's `lower()` folds ASCII only: a check written as `func.lower(col) == value.lower()` treats `José`/`JOSÉ` as different and silently creates the duplicate. The rows are narrowed by the indexed `birth_date` first, so the scan stays a birthday cohort, never the table. The contract says "normalised"; the trap prescribes `func.lower` for the *search* query only, and search still uses it (deviation 2).
  2. **Search stays ASCII-case-insensitive for non-ASCII names.** This is contract-literal (`func.lower(Student.last_name).like(...)` per the Trap) and cannot be fixed without a normalised key column, which would be an extra contract column. Recorded as an open question for the integrator.
  3. **`student_no` and `created_by` are immutable in PATCH** (approved at Gate 1). The number is minted once, including when the registrar supplies it; provenance is not reassignable. Both keys are silently ignored rather than 422 (Pydantic extra-ignore + the service whitelist, the F06 precedent).
  4. **A duplicate `student_no` pre-check runs before the duplicate-person check**, so a body that is both gets `student_no_taken`. The contract fixes neither precedence nor a combined code.
  5. **Generation starts at "students created in the UTC year + 1" and skips numbers already taken.** The count distinguishes active from inactive students (the contract's wording), and the skip means a pre-existing explicit number is never a 409 for an otherwise valid create. The generated path still gets exactly one recount/retry on a unique-index race, then 409 `student_no_taken`.
  6. **Duplicate matching ignores `middle_name` and `suffix`** — the contract fixes the triple `(last_name, first_name, birth_date)`.
  7. **PATCH does not re-run the duplicate check.** The contract lists `200 | 404 | 409 stale_write | 422`, so an edit that makes two active students look alike is allowed; only create warns. Recorded as an open question.
  8. **Reactivation through PATCH audits `student.reactivated`.** The contract names create/update/deactivate/duplicate-create; allowing `is_active=true` back is the natural inverse of the soft delete and needs an action name. A PATCH that changes nothing writes no audit row and does not bump `updated_at`.
  9. **An explicit `null` for a nullable text field clears it; for a NOT NULL field it means "not supplied".** `middle_name`/`suffix`/`address`/`guardian_*` are nullable; first/last/sex/birth_date are not. This is what makes `{"middle_name": ""}` and `{"middle_name": null}` both clear the field.
  10. **Path ids are bounded on both sides** (`Path(ge=-(2**63), le=SQLITE_INT_MAX)`), the F06 precedent: a value past either end is 422, not a client-triggerable 500.
  11. **`guardian_name` is capped at 200 characters** and `student_no` at 32; the contract gives limits only for address (300), guardian contact (40) and names (80).
  12. **`is_active` defaults to `1` at the database too** (`server_default=text("1")`), so a row inserted outside the API still behaves like an active student.
- **Contract drift:** no endpoint, status-code, field or error-code drift. Four routes, four-key `Page[T]` envelope, `StudentSummary` vs `StudentDetail` split (the guardian contact appears only in the detail), `possible_duplicate` errors as `{student_no, full_name, id}` objects. The observables a consumer could notice are deviations 1 (duplicate folding broader than ASCII), 2 (non-ASCII search is case-sensitive) and 8 (a new audit action name). `openapi/openapi.json` and `web/src/api/generated/schema.d.ts` are **not** regenerated — expect 4 new paths plus the five `Student*`/`Page_StudentSummary_` schemas at the wave boundary.
- **Downstream impact:**
  - **F10** (enrollment) and **F11** (ledger) point at `students.id`; a student is never deleted, so those rows keep resolving after `is_active=false`.
  - **F19** (enrollment desk UI) consumes `GET /students?q=`, `POST /students` and `GET /students/{id}`; the profile view is composed there from this detail plus enrollments and balance, exactly as the contract's "Out of scope" note requires. No `/students/{id}/profile` route exists.
  - **F15/F16/F23** read student names/birth dates; the list deliberately omits guardian contact, so a report that needs it must read the detail (or a later aggregate) — and F23's PII audit must not add it to the summary.
  - Inactive students disappear from the default list (`?is_active=false` shows them); any later screen that starts from "all students" must ask explicitly.
  - `students.student_no` is `UNIQUE` for the whole table, inactive rows included: imports must not reuse a number.
- **Amendments created:** none. No amendment targets F07, and nothing F07 shipped invalidates a later feature's file. F10's assumption (student rows persist through deactivation; `birth_date`/`student_no` present) holds.
- **Open questions for the user:**
  1. **Non-ASCII search is case-sensitive** (deviation 2). Fixing it needs a normalised lowercase column (or a registered `casefold` SQL function), which is a contract change — the wave integrator should decide once, in `pagination`/a shared helper, rather than per feature.
  2. **`?page=` beyond 64 bits still answers 500 on every list endpoint** (owned by `app/pagination.py`, a shared file) — the same kernel gap S04, S05 and S06 recorded. One clamp in the kernel fixes every list.
  3. **`q` has no length cap.** It is authenticated-registrar traffic and every name column is indexed only for ordering, so a long term is a full scan. A `max_length` on the query parameter would be a one-line hardening.
  4. **Should PATCH warn about a duplicate it creates?** Deviation 7 follows the contract's status list, but editing `Ana Reyes` into an existing `Ana Reyes` is exactly the case the create-time warning exists for.
  5. **Should `student_no` ever be corrected?** It is currently immutable; a typo can only be fixed by a new feature that owns the correction, not by PATCH.
  6. **Duplicate matching ignores middle name and suffix** (deviation 6): two different students with the same first/last/birth date but different middle names are both flagged. That is the contract's triple; confirm it is the intended warning width.
- **Next session ready:** yes — S08 `/f08-fee-schedules` depends on F04 and F06 (both done), does not depend on F07, and owns disjoint paths. `scripts/check_features.py` exits 0.
