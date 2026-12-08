# S04 · Levels and sections

- Status: done
- **Commands run:**
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_health.py -q"` → **PASS** (4 passed), environment baseline before any edit.
  - **RED:** `uv run pytest tests/test_levels.py tests/test_sections.py -q` (the feature file's acceptance command) → **51 failed, 1 passed, 0 errors**. Every failure was behavioural: the F01 stub routers have no routes, so each URL answered 404/405. The single pass was `test_patch_of_an_unknown_level_is_a_404`, which the stub's own 404 satisfies vacuously (it is re-proved after GREEN by the 404 problem+json body).
  - **GREEN, first pass:** same command → 51 passed, 1 `TypeError` in the untested helper (a `level_id` keyword collision in `section_payload`), fixed in the test helper only → **52 passed**.
  - **After the review fixes:** same command → **65 passed**; with the wave-1 RBAC sweep `pytest tests/test_levels.py tests/test_sections.py tests/test_rbac_matrix.py -q` → **94 passed**.
  - Concurrency regression tests (`test_concurrent_patches_*`, `test_concurrent_duplicate_create_*`) run 10× → **10/10 stable** (the PATCH pair settles as `[200, 409]`).
  - `uv run ruff check app tests` → **PASS**; `uv run ruff format app tests` reformatted the new files, `--check` now clean.
  - `uv run pyright` → **0 errors** (with the nvm Node bin on `PATH`). Two `Result.rowcount` typing errors were found first and fixed with `getattr(result, "rowcount", 0)`, the F03 precedent.
  - `python3 scripts/check_features.py` → **PASS** (26 features, 255 owned paths, 0 warnings).
  - NOT run: `make check` / `make contract` (the integrator regenerates `openapi/openapi.json` + `schema.d.ts`), `alembic` (the integrator generates the revision), the whole pytest suite (PROTOCOL: run only your own files), `docker compose` (docker is absent), `git` (not on this host — phase 6 ends at the proposed messages).
- **Shipped:** `backend/app/models/level.py` (stub → `Level`), `backend/app/models/section.py` (stub → `Section`),
  `backend/app/schemas/level.py` (new), `backend/app/schemas/section.py` (new),
  `backend/app/services/level_service.py` (new), `backend/app/services/section_service.py` (new),
  `backend/app/routers/levels.py` (stub → 4 routes), `backend/app/routers/sections.py` (stub → 4 routes),
  `backend/tests/test_levels.py` (new, 33 tests), `backend/tests/test_sections.py` (new, 32 tests).
  No shared file, no migration, no conftest/dependency/config change; `models/__init__.py` and
  `routers/__init__.py` already imported the stubs, so the registry was not touched.
- **Deviations from the command file:**
  1. **`passing_grade` is a two-decimal JSON string (`"75.00"`), not a JSON number.** Approved at
     Gate 1. JSON has no fixed-scale numeric literal: a bare number loses the trailing zero, and a
     float serializer is exactly the silent conversion the Traps section forbids. Pydantic emits
     `Decimal` as a string by default, which is the lossless choice; F18 must render it verbatim.
  2. **`Numeric(5, 2)`, not the contract's `NUMERIC(4, 2)`.** `(4, 2)` cannot hold `100.00`, which the
     0–100 validation allows. SQLite does not enforce precision, so no test can catch it here, but the
     migrated schema would; the CHECK and the validator keep the range.
  3. **Both PATCH bodies accept `expected_updated_at` → 409 `stale_write`.** PROTOCOL's concurrency
     convention applies and F04 never enumerates the PATCH body; F03 omitted it only because its body
     was fixed explicitly. The stale check is a Python comparison **plus** a conditional `UPDATE …
     WHERE id = ? AND updated_at = ?`, because `BEGIN IMMEDIATE` is unusable on an authenticated route
     (`get_current_user` has already opened a transaction) and a read-check alone loses concurrent
     updates. A regression test asserts two PATCHes with one token settle as `[200, 409]`.
  4. **Duplicate `ordinal` is a 409**, like duplicate name and code. The Tests bullet requires it and
     all three uniques are real; the POST line names only name/code. Distinct codes:
     `level_name_taken` / `level_code_taken` / `level_ordinal_taken`, with `level_conflict` as the
     `IntegrityError` fallback so a create race is never a 500.
  5. **Path parameters are `{level_id}` / `{section_id}`, not `{id}`.** Same URLs and status codes;
     only the generated OpenAPI placeholder name differs (the same deviation S03 recorded).
  6. **Integer fields are bounded by `2**63 - 1`** (`ordinal`, `school_year_id`, `level_id`,
     `capacity`). Without the bound an unbounded Python int reaches SQLite and raises
     `OverflowError`, i.e. a 500 instead of the contract's 422 (found by the security review, fixed).
  7. **`GET /sections` orders by `(level_id, name, school_year_id, id)`.** `(level_id, name)` alone is
     not a total order when a name repeats across years, so pagination could skip or duplicate a row;
     the contract's order is preserved and the tie-breaks satisfy PROTOCOL's determinism rule.
  8. **A dangling `level_id` on a section is a 422 with `code="level_not_found"`**, with `errors[]`
     members in the kernel's `{loc, message, type}` shape (not `{field, message}`), so clients that
     render `loc` work unchanged.
  9. **A section is created with `is_active=true`; `is_active` is not accepted on create**, only on
     PATCH. The contract defines no DELETE endpoint, so soft delete has to be reachable through PATCH.
  10. **`?page=` beyond 64 bits still answers 500 on every list endpoint in the application** (owned by
      `app/pagination.py`, a shared file, and already true for F03's `/users`). Not patched here: it is
      a kernel change, i.e. a PROTOCOL stop condition. The wave integrator should clamp `page` (or bound
      its `Query`) in `app/pagination.py` for all features at once.
- **Contract drift:** no request/response field, status-code or endpoint drift beyond deviation 1.
  Errors carry the protocol-required `code`/problem+json members. `openapi/openapi.json` and
  `web/src/api/generated/schema.d.ts` are **not** regenerated (integrator's job) — expect 8 new paths
  and the level/section schemas in that diff at the wave boundary.
- **Downstream impact:**
  - **F08** reads `levels.id` for fee schedules per year+level; `passing_grade` is not money and is not
    a `*_minor` field.
  - **F18** consumes these 8 endpoints for the admin screens; `passing_grade` is a string and must be
    displayed verbatim (never `parseFloat`), and `capacity: null` means unbounded.
  - **F23** completes the RBAC matrix for these routes (read = `config:read` for all three roles,
    write = `require_role("administrator")`) and adds the CSRF/origin guard.
  - **F06** must, when it lands, validate `sections.school_year_id` and add the deferred foreign key in
    a new migration; today the column accepts any positive 64-bit integer, which is exactly what the
    feature file's "no same-wave FK" rule asks for.
  - **F10/F12** scope enrollments and tuition through `(school_year_id, level_id)` sections.
- **Amendments created:** none. No amendment targets F04; none is needed by a later feature today.
- **Open questions for the user:**
  1. Should `?page=` be bounded application-wide (a one-line change in `app/pagination.py`, the shared
     file)? It is the only remaining 500-on-hostile-input path in these endpoints.
  2. Should level `name`/`code` and section `name` uniqueness be case-insensitive? The contract is
     silent, so `CASE1` and `case1` are distinct levels today; F03's `NOCASE` was explicit in its own
     contract, and changing this needs a model/index decision plus a migration.
  3. Should `PATCH` reject an explicit `null` for a non-nullable field (currently a 200 no-op, no audit
     row) instead of ignoring it?
  4. Should F03's `PATCH /users/{id}` also gain `expected_updated_at`, for consistency with F04?
- **Next session ready:** yes — S05 `/f05-subjects-teachers` depends only on F01 and owns disjoint paths.
  `scripts/check_features.py` exits 0.
