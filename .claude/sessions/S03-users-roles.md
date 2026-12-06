# S03 · Users and role administration

- Status: done
- **Commands run:**
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_health.py -q"` → **PASS** (4 passed), environment baseline before any edit.
  - **RED (before implementation):** `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_users.py tests/test_rbac_matrix.py -q"` → **38 failed, 10 passed**. Every failure was behavioural: the four `/api/v1/users` routes returned the stub 404, and the service-level test failed on the absent `app.services.user_service`; collection of both files was clean (no import or fixture errors).
  - **GREEN (first implementation pass):** same command → **48 passed**.
  - `uv run ruff check app tests` → **PASS**; `uv run ruff format --check app tests` → 3 files needed reformatting → `uv run ruff format app tests` → **PASS** (62 files formatted).
  - `uv run pyright` → 1 error (`Select[User]` vs `Select[tuple[User]]` under SQLAlchemy 2.1 typing) → annotation removed → **0 errors**.
  - **Acceptance (the feature file's literal command):** `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_users.py tests/test_rbac_matrix.py -q"` → **PASS** (48 passed, exit 0).
  - **After the review fixes:** acceptance → **50 passed**; `ruff check`/`ruff format --check` → clean; `uv run pyright` → **0 errors, 0 warnings**.
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && python3 scripts/check_features.py"` → **PASS**.
  - NOT run: `make check` / `make contract` (they regenerate `openapi/openapi.json` + `schema.d.ts`, which the wave integrator owns), `alembic` (no model change), the whole pytest suite (PROTOCOL: run only your own files), `docker compose` (docker is absent on this host).
- **Shipped:** `backend/app/schemas/user.py` (new), `backend/app/services/user_service.py` (new),
  `backend/app/routers/users.py` (stub → four routes), `backend/tests/test_users.py` (18 tests, new),
  `backend/tests/test_rbac_matrix.py` (32 matrix cells + 4 sweep tests, new). No model, migration,
  config, conftest, dependency or shared-file change.
- **Deviations from the command file:**
  1. **`PATCH /users/{id}` has no `expected_updated_at`** (and therefore no `stale_write` 409). The
     contract slice fixes the body as `{full_name?, role?, is_active?}` and says "no extra fields";
     PROTOCOL's optimistic-concurrency convention is not applied here. Unknown body keys are ignored.
  2. **`409 last_administrator` is not reachable over HTTP.** PATCH's actor is always an *active
     administrator*, so deactivating or demoting another administrator always leaves the actor
     alive, and demoting the actor is refused earlier as `self_lockout`. The rule is still
     enforced — by the contract's single conditional `UPDATE … WHERE (SELECT count(*) …) > 0`
     (no read-then-write count, no `begin_immediate`, which is unusable on an authenticated route
     because `get_current_user` has already opened a transaction) — and it is proven at the service
     boundary in `test_the_last_administrator_guard_refuses_a_non_administrator_caller`. It is what
     protects the concurrent mutual deactivation the feature file's Traps section names.
  3. **Reset also clears `failed_attempts`/`locked_until`.** Nothing in F03's contract exposes the
     lockout, but without this an administrator reset cannot rescue a locked-out user (the login
     path checks the lock before verifying the password). Precedent: `auth_service.change_password`.
     This also answers S02's open question 2.
  4. **Services raise domain exceptions** (`UserNotFound`, `EmailAlreadyExists`, `SelfLockout`,
     `LastAdministrator`) which the router translates into `NotFound`/`Conflict`, per the feature
     file's "translate domain exceptions into HTTP errors". This differs from F02, whose service
     raises `AppError` subclasses directly; the F03 file is explicit, so it wins for F03.
  5. **Named error codes** `user_not_found` and `email_already_exists` (F03 fixes the codes
     `self_lockout` and `last_administrator` only; clients branch on `code`, per the S01 deviation).
  6. **RBAC sweep allowlist (A01-F03).** Path-based, per the amendment: `/api/v1/health`,
     `/api/v1/openapi.json`, `/api/v1/docs`, `/api/v1/auth/login`, `/api/v1/auth/change-password`
     (the last two legitimately carry no session dependency: login has no actor yet, and
     change-password resolves a ticket-or-cookie actor inside the service). `/api/v1/auth/me` and
     `/api/v1/auth/logout` are documented public paths but are deliberately *not* exempt — they
     already carry `get_current_user`, so exempting them would only weaken the sweep. The sweep also
     excludes `get_db` from counting as a guard (every DB route carries it, so accepting it would
     prove nothing) and asserts the four `/users` routes are present, so an empty route list cannot
     pass silently.
  7. **Path parameter is `{user_id}`, not the contract's `{id}`.** Same URLs and status codes; only
     the generated OpenAPI placeholder name differs. Named here so it is not read as drift.
  8. **Pagination and filtering use the kernel's shared pieces**: `page_params` + `paginate`, which
     orders by `id` deterministically; `q` escapes `%`, `_` and `\` before the LIKE, and matches
     email or full name case-insensitively.
  9. **A concurrent duplicate create is a 409, not a 500.** The unique index on `users.email` is the
     only real arbiter: the pre-check is separated from the insert by the Argon2 hash. `create_user`
     now catches `IntegrityError`, rolls back and raises `EmailAlreadyExists`; regression test
     `test_concurrent_duplicate_create_is_a_conflict_not_a_500` drives two identical POSTs through
     `asyncio.gather`. (Found by the code review, fixed before Gate 2.)
- **Contract drift:** none in request/response shape, status codes or error codes. The only body
  additions are protocol-required (`code`, problem+json members). `openapi/openapi.json` and
  `web/src/api/generated/schema.d.ts` are **not** regenerated (integrator's job) — expect a diff
  there at the wave boundary: four new paths, `UserSummary`, `UserCreatedResponse`,
  `TemporaryPasswordResponse`, `UserCreateRequest`, `UserUpdateRequest`.
- **Downstream impact:**
  - **F18** consumes these four endpoints for the users admin screen; `UserSummary` is the payload
    shape, and the create/reset responses are the only place `temporary_password` appears.
  - **F23** completes the RBAC matrix for all later routes, adds the CSRF/origin guard to these
    state-changing routes, and should extend `test_rbac_matrix.py` rather than replace it.
  - **Wave integrator** must regenerate the contract and keep the S02 `--proxy-headers` compose line.
  - No later feature needs an amendment for F03: the shipped contract matches the command file.
- **Amendments created:** none. `A01-F03` was applied (flattened route enumeration, path-based
  allowlist); see deviation 6 for the one place its wording was interpreted strictly in favour of a
  stronger test.
- **Open questions for the user:**
  1. Should `PATCH /users/{id}` gain `expected_updated_at` (PROTOCOL's concurrency convention)? That
     needs an amendment against F03 or a small follow-up feature; it is not in F03's body today.
  2. Should F03's contract expose the lockout state, since a reset now clears it silently?
- **Next session ready:** yes — S04 `/f04-levels-sections` depends only on F01 and touches disjoint
  paths. `scripts/check_features.py` exits 0.
