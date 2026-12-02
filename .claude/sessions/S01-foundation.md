# S01 · Foundation and contract pipeline

- Status: done
- **Commands run:**
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make install && make check"` → **PASS** (exit 0)
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make contract && git diff --exit-code openapi/openapi.json web/src/api/generated/schema.d.ts"` → **PASS** (no diff)
  - `python3 scripts/check_features.py` → **PASS** (26 features, 255 owned paths, 0 warnings)
- **Shipped:** commit `3dfbcee` — 103 files. Backend kernel (`config`, `database`, `errors`, `money`,
  `pagination`, `security`, `permissions`, `audit`, `dependencies`, `routing`), 3 kernel models + 14
  docstring stubs, `health` + 16 router stubs, `create_app`, Alembic baseline (3 tables), pytest
  harness (`conftest` fixture union, `test_health`, `test_kernel` — 17 tests), `pyproject.toml`,
  `alembic.ini`, `.env.example`; web scaffold (Next 15.5.29 / React 19.3.1 / TS 5.9.3 / Tailwind
  3.4.19 / vitest 5 / MSW 3), `api-client`, `format`, `query-keys`, `components/ui/*`, 16 web tests;
  `Makefile`, `scripts/check.sh`, `scripts/generate-contract.sh`, `openapi/openapi.json`,
  `web/src/api/generated/schema.d.ts`, `docker-compose.yml`, `Caddyfile`, Dockerfiles, ADR 0001;
  `README.md`, `CLAUDE.md`, `CONTRIBUTING.md`.
- **Deviations from the command file:**
  1. **Problem body carries `code`** (plus `errors: list[dict]`, arbitrary `extra` members) and the
     error hierarchy adds `BadRequest` 400, `Locked` 423, `TooManyRequests` 429, `InternalError` 500.
     `PROTOCOL.md:106` lists only `{type,title,status,detail,errors?}`; F02/F03/F06/F09/F10/F11 and
     every UI feature branch on `code`. Approved by the user before implementation.
  2. **`CAPABILITIES` matrix corrected**, not the literal f01:188-192 table: accounting gains
     `ledger:read`, registrar gains `students:read`/`enrollment:read`/`grades:read`, administrator
     gains `config:read`/`users:read`/`system:read`. The literal table would 403 F11's
     "accounting reads its own ledger" case. Approved by the user.
  3. **`paginate(db, stmt, page, page_size, *, id_column=None)`** — f01:179's three-argument form has
     no session to execute against and no id column for joined queries.
  4. **`TimestampMixin` gains `onupdate`** (and Python-side aware defaults) so `expected_updated_at`
     mismatch → 409 is detectable; f01:156 says server defaults only.
  5. **`users.email` is `UNIQUE COLLATE NOCASE`** — F03:94 requires case-insensitive uniqueness.
  6. **`conftest.py` ships the full fixture union**, not only the seven named fixtures: `db_path`,
     `engine`, `session_factory`, `session`, `app`, `client`, `anon_client`, `client_factory(ip=…)`,
     `settings_override`, `user_factory` (known password, flags), `auth_client` (role *or* user, plus
     `auth_client.create_user`), `audit_rows`, `freeze_time`. Approved by the user.
  7. **Model stubs are docstring-only**, so `models/__init__.py` imports modules and the baseline
     contains three tables. A placeholder mapped class would have baked a placeholder table into an
     immutable revision (PROTOCOL:75).
  8. **`web/src/components/ui/*` created** (Button, Input, Select, Dialog, Badge, Toast) plus
     `lib/utils.ts` (`cn`) — F18:37 claims this path as "(F01 scaffold)" but F01's Owned files omit it.
  9. **`web/src/api/generated/schema.d.ts` is committed** — required by the drift check and imported
     by every later UI feature, yet absent from every Owned-files list.
  10. **`app/routing.py` with `iter_api_routes(app)`** added. FastAPI 0.165 / Starlette 1.10 no longer
      flatten `include_router` into `app.routes`, so the route sweeps F03 and F23 describe cannot see
      included routes. See amendments A01-F03 and A01-F23.
  11. **`make seed` prints a notice and exits 0** — the real seed command is `python -m app.cli seed`,
      which F09 creates; a working target would edit a later feature's file.
  12. **Dockerfiles added** (`backend/Dockerfile`, `web/Dockerfile`, both `.dockerignore`s). No
      feature owns them, and F24:124 runs `docker compose up -d`, so compose needs buildable services.
  13. **`docker compose config` was not run** — docker is not installed on this host. The YAML was
      validated structurally (services, volumes, 8080 port, single worker) with PyYAML instead.
  14. **`backend/.env.example` + `web/.env.example`**, not PROTOCOL:56's root `.env.example`.
  15. Extra unowned-but-needed files: `web/eslint.config.mjs`, `web/tests/msw/{handlers,server}.ts`,
      `web/tests/format.test.ts`.
  16. **`README.md` created at S01 instead of S25** (user request) — it already carries F25's required
      shape, so F25 extends it rather than creating it; recorded in amendment A01-F25.
      `CLAUDE.md` and `CONTRIBUTING.md` are owned by no feature.
  17. **mypy replaced by pyright** (owner request, after the session was first reported). `mypy` is
      removed from `backend/pyproject.toml`; `[tool.pyright]` sets `typeCheckingMode = "standard"`,
      `pythonVersion = "3.12"`, `include = ["app"]` and the uv-managed `.venv`; `make typecheck`,
      `scripts/check.sh`, `README.md`, `CLAUDE.md` and `CONTRIBUTING.md` now name pyright.
      `f01-foundation.md:232` still says mypy and is deliberately left as history — `make check` is
      the authoritative gate. Verified: 51 files checked, 0 errors, and an injected type error is
      caught (`reportAssignmentType`).
- **Contract drift:** yes, one deliberate change — the problem+json body now includes `code` (and
  passes extra members such as `retry_after_seconds`). Every request/response shape other than that
  matches the command file. `/health` and `/api/v1/health` both exist; `openapi/openapi.json` has two
  paths because every feature router is still an empty stub.
- **Downstream impact:**
  - **F02** — `auth_client`, `user_factory` (known password), `settings_override` and `freeze_time`
    exist for login/lockout/rate-limit tests; `Locked`/`TooManyRequests` are available.
  - **F03** — `user_factory`, `auth_client(user=…)` and `audit_rows` exist; the route-guard sweep must
    use `iter_api_routes` (amendment A01-F03).
  - **F04–F16** — each edits its own model/router stub and adds its own schemas/services; the shared
    `ROUTERS` registry means no `main.py` edit is needed for a new sub-path.
  - **F11** — `app/routing.py`, the `Idempotency-Key` dependency (`app.schemas.common.idempotency_key`),
    `begin_immediate`, and `paginate` with `id_column` are all in place.
  - **F23** — route sweeps must use `iter_api_routes` (amendment A01-F23); `get_db` is the single
    overridable session dependency.
  - **F26** — `pytest-cov`, `email-validator` and `freezegun` are declared in `backend/pyproject.toml`.
- **Amendments created:** A01-F03, A01-F23, A01-F25.
- **Open questions for the user:**
  1. `PROTOCOL.md:106` still documents the error body without `code`, and `f01-foundation.md:188-192`
     still shows the uncorrected capability matrix. Both documents now disagree with shipped code;
     updating them is the user's call (PROTOCOL is the shared source of truth, not a feature file).
  2. `PROTOCOL.md:49-61` still omits `web/src/app/providers.tsx`, `web/src/app/page.tsx`,
     `web/tests/setup.ts` and `web/src/api/generated/schema.d.ts` from the shared-file list, although
     later features read them. Should they be added?
  3. The host has no docker. `docker compose up -d` (F24) and `docker compose config` must run
     somewhere with docker before F24 can be honest about its acceptance command.
- **Next session ready:** yes — `/f02-auth-sessions`.
