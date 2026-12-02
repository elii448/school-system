# Plan — F01 · Foundation and contract pipeline

Session **S01/26**. Source of truth: `.claude/commands/f01-foundation.md`, constrained by
`.claude/PROTOCOL.md` and `.claude/ORDER.md`. Scope is the 26-feature sequence; this plan covers F01 only.

Status: **planned, not started.** No implementation file has been created by this planning session.
The only repository artifacts it produced are throwaway probes under `.tmp/probe*.sh`.

---

## 1 · Current behaviour (grounded, not assumed)

The repository contains no application code at all: no `backend/`, no `web/`, no `Makefile`, no
`openapi/`. It holds only the plan-of-record (`.claude/**`) and `scripts/check_features.py`, which
passes against them (`PASS 26 features, 255 owned paths, 0 warning(s)`), so F01 is a pure greenfield
build whose only executable prior art is the spec. The runtime that must execute it is WSL
Ubuntu 26.04 with `python3 3.14.4`, `uv 0.13.9`, `node v26.13.1` + `pnpm 12.23.0` behind nvm, `git`
on branch `main` with **zero commits**, and no `make` and no `docker`. The four analysis passes agree
on one point: the spec's *interfaces* are load-bearing for the next 25 features —
`tests/conftest.py`, the 14 model stubs and 16 router stubs, the error body and the capability
matrix are all frozen once S01 ends.

## 2 · What "done" means (observable)

Two commands from `f01-foundation.md:266-269`, plus the project's own consistency gate:

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make install && make check"
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make contract && git diff --exit-code openapi/openapi.json web/src/api/generated/schema.d.ts"
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && python3 scripts/check_features.py"
```

Observable pass conditions: `make check` exits 0 from a clean tree; the contract regenerates with no
diff against the committed snapshot; `openapi/openapi.json` contains `/api/v1/health`; all 17 model
stubs and 16 router stubs import; `test_health.py` + `test_kernel.py` green; `check_features.py`
exits 0; `.claude/sessions/S01-foundation.md` exists with `- Status: done`.

## 3 · Environment facts (verified this session)

| Fact | State | Consequence |
|---|---|---|
| `make` | **absent** (no gmake); `make_4.4.1-3_amd64.deb` already in `.tmp/apt/`; `dpkg-deb -x` runs without root and the extracted binary reports `GNU Make 4.4.1` | acceptance #1 cannot run until item 0 |
| `node`/`pnpm` under `bash -lc` | **absent** — nvm is wired into `.bashrc`/`.zshrc` only, and `bash -lc` reads neither; `node v26.13.1` + `pnpm 12.23.0` exist under `~/.nvm/versions/node/v26.13.1/bin` | `make` recipes must add that dir to PATH themselves |
| `uv` | `0.13.9` at `~/.local/bin/uv`, already on the login PATH | usable directly |
| `python3` | 3.14.4; venv+ensurepip OK; **whole F01 backend dep set installs and imports with no compiler** (fastapi 0.165, sqlalchemy 2.1.9, aiosqlite 0.22.1, alembic 1.20.1, pydantic-settings 2.16.3, pwdlib 0.4.2 + argon2 25.1.0, httpx 0.29, pytest 9.2, pytest-asyncio 1.5, ruff 0.17.6, mypy 2.4.1) | no `uv`↔3.14 risk; `pwdlib` hash/verify and `₱`-capable SQLite 3.46.1 confirmed |
| `docker` | **absent**, no `/var/run/docker.sock`, sudo requires a password | `docker compose config` cannot run — item 14 substitutes a YAML parse |
| git | repo exists, branch `main`, **0 commits**, no `.gitignore`; `.tmp/` has a 196 KB deb, a venv and a `node_modules` tree | item 1 must ignore them *before* the baseline commit |
| locale data | only `C.utf8` generated; no Babel wheel installed | `format_minor` must be integer-only, never `locale`/`babel` |
| Next 15 stack | `next 15.5.29` + `react 19.3.1` install and **`next build` succeeds under node 26 — but only with `typescript@5.9.3`**; `pnpm add -D typescript` now resolves to **7.0.2**, which makes `next build` die in the config loader | item 12 must pin TS 5.9; this trap is invisible in the spec |

## 4 · Decisions

### Answered by the user (2026-12-02)

- **Git** — repo is initialized; the plan owns `.gitignore`, the baseline commit and the
  commit-then-regenerate drift proof.
- **Problem body** — add `code`, `extra` passthrough, 423/429/500 classes and `errors: list[dict]`.
  Recorded as a PROTOCOL deviation in the S01 session record.
- **Capabilities** — ship the corrected matrix (below), not the literal f01:188-192 table.
- **conftest** — build the full fixture union F02–F23 need, not just the 7 named ones.
- **UI primitives** — create `web/src/components/ui/*` + `lib/utils.ts` in F01.
- **Docker** — substitute `yamllint` + a port assertion; record `docker compose config` as not
  runnable in this environment.

### Adopted as defaults (veto any and the item changes; no further question needed)

- **Model stubs are docstring-only modules.** No file in `.claude/` names a stub class, and a
  placeholder mapped class would bake a placeholder table into an immutable baseline
  (PROTOCOL:75). `models/__init__.py` imports the 17 *modules*, so a later feature adds its class
  inside its own module and needs no shared-file edit.
- **`paginate` needs a session.** `f01:179` says `paginate(select, page, page_size)`, which cannot
  execute. Ship `async def paginate(db, stmt, page, page_size, *, id_column=None)`.
- **`TimestampMixin` gets `onupdate`.** `expected_updated_at` → 409 (F06/F10) is impossible if
  `updated_at` never changes; the mixin is shared, so this is F01's only chance.
- **`users.email` is `UNIQUE COLLATE NOCASE`.** F03:94 wants case-insensitive uniqueness and F02
  lowercases on read; a binary-collated column makes the rule unenforceable.
- **Timezone-aware UTC** for `locked_until`/`expires_at` and `DateTime(timezone=True)` throughout;
  F02's own trap warns that naive/aware mixing fails silently on SQLite.
- **One auth dependency name**: `get_db` is the dependency, `DbSession` its alias, `get_session()`
  the generator. f01:154/194/214 name three variants and the conftest overrides `get_db`, so any
  indirection through `get_session` makes every override inert.
- **`routers/__init__.py` exports a `ROUTERS` registry** (module, prefix) that `main.py` iterates,
  because F11:139-148 needs new sub-routers without editing a shared file.
- **Time helpers live on `Settings`** (`today()` in `settings.timezone`, `utcnow()`) rather than a
  new shared module, to keep the owned-path surface as specified.
- **`make seed` prints a notice and exits 0** — `app/cli.py` is F09's file; a real seed target at
  wave 0 would edit a later feature's path.
- **Web pins**: `next@15.5.29`, `react@19.3.1`, `react-dom@19.3.1`, **`typescript@5.9.3`**,
  `tailwindcss@3.4.19`, `vitest@5.1.2`, `msw@3.0.8`, `@testing-library/react@16.3.3`,
  `@testing-library/jest-dom@8.0.0`, `jsdom@31.0.1`, `@vitejs/plugin-react@6.3.0`,
  `openapi-typescript`, `@playwright/test`, `pnpm@12.23.0` in `packageManager`.
- **`web/src/api/generated/schema.d.ts` is a committed artifact** — no feature's Owned files list it,
  yet the drift check and every later UI import it.

### Capability matrix to ship

```
administrator: users:read users:write config:read config:write students:read enrollment:read
               grades:read ledger:read reports:read system:read system:write
registrar:     students:read students:write config:read enrollment:read enrollment:write
               grades:read grades:write ledger:read reports:read
accounting:    ledger:read ledger:write students:read enrollment:read config:read reports:read
```

## 5 · Work items

Each item is independently verifiable. `depends` refers to item numbers. Items touching the same
file are merged or sequenced — no two live items share a path.

---

### 0 · Provision the verification toolchain
- **files:** none in the repository (host-level: `~/.local/opt/make`, `~/.local/bin/make`)
- **change:** extract the already-downloaded `make` deb without root and put it on the login PATH;
  record the nvm PATH shim as a Makefile concern (item 11), not a shell-profile edit.
- **check:** `wsl.exe -d Ubuntu-26.04 -- bash -lc "make --version && uv --version && node --version && pnpm --version"` → four versions, exit 0.
- **depends:** none
- **risk:** without it acceptance #1 is unexecutable and every `make`-gated check in this plan is
  unverifiable; if done as a system install it needs the sudo password we do not have.

### 1 · Repository hygiene and the baseline commit
- **files:** `.gitignore` (create); delete `.tmp/` scratch (probe scripts, `nextprobe/`, `venv/`, the deb)
- **change:** ignore `.venv/`, `node_modules/`, `.next/`, `data/`, `.tmp/`, `test-results/`,
  `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.mypy_cache/`, `*.db*` — while keeping
  `openapi/openapi.json` and `web/src/api/generated/schema.d.ts` tracked; then commit the
  pre-existing `.claude/` + `scripts/` as the baseline the drift check measures against.
- **check:** `git status --porcelain` clean; `git check-ignore -q backend/.venv && git check-ignore -q .tmp/apt/make_4.4.1-3_amd64.deb && git check-ignore -q web/node_modules` exits 0; `git ls-files | grep -c ''` reports only `.claude/`, `scripts/`, `.gitignore`.
- **depends:** 0
- **risk:** committing `.tmp/` (196 KB deb + a `node_modules` tree) or leaving the repo at zero
  commits makes acceptance #2 compare against nothing and silently pass.

### 2 · Backend project definition
- **files:** `backend/pyproject.toml`, `backend/.env.example`, `backend/alembic.ini`,
  `backend/app/__init__.py`, `backend/app/schemas/__init__.py`, `backend/app/services/__init__.py`
- **change:** declare the exact dependency set verified in §3 — including the three dev deps no
  command file lists but later sessions require: **`email-validator`** (F03:160), **`freezegun`**
  (F02:157) and **`pytest-cov`** (F26:127) — plus `asyncio_mode = "auto"` and
  `asyncio_default_fixture_loop_scope = "function"` (pytest-asyncio 1.5 defaults to strict, which
  would error every later `async def test_`), ruff + mypy settings; alembic `script_location`.
- **check:** `cd backend && uv sync && uv run python -c "import fastapi, sqlalchemy, aiosqlite, alembic, pydantic_settings, pwdlib, email_validator, freezegun, pytest_cov" && uv run ruff check . && uv run mypy app` → exit 0.
- **depends:** 0
- **risk:** a missing dev dependency here is a shared-file edit later, which PROTOCOL forbids — it
  blocks F03 (EmailStr 422s at import), F02 (lockout clock) and F26 (coverage gate).

### 3 · Settings, time and database kernel
- **files:** `backend/app/config.py`, `backend/app/database.py`
- **change:** `Settings` with the 15 named fields + `settings` singleton + `utcnow()`/`today()`;
  `Base`, `TimestampMixin` (server defaults **plus `onupdate`**), async engine, `sqlite_path_from_url`,
  PRAGMA listener attached to **`engine.sync_engine`** (`journal_mode=WAL`, `foreign_keys=ON`,
  `busy_timeout=5000` per connection), `get_session()` yielding a session with **no transaction
  already open** (F06/F11 issue `BEGIN IMMEDIATE` themselves), `async_session_factory`, `begin_immediate`.
- **check:** `uv run python -c` asserting: `settings.currency == "PHP"`, `settings.timezone == "Asia/Manila"`, `session_ttl_hours == 12`, `session_secure` true under `environment=production`; a live connection returns `('wal',)`, `1`, `5000`; `TimestampMixin.updated_at.onupdate is not None`; `sqlite_path_from_url("sqlite+aiosqlite:///./data/school.db")` ends `data/school.db`.
- **depends:** 2
- **risk:** a listener registered on `AsyncEngine` instead of `.sync_engine` never fires — F08's
  `ON DELETE CASCADE` and F09's WAL-safe reads then fail against production behaviour while tests
  still pass.

### 4 · Error taxonomy and the problem+json wire format
- **files:** `backend/app/errors.py`
- **change:** `AppError(status, code, title, detail, errors=None, extra=None)` + `NotFound` 404,
  `Conflict` 409, `Unauthorized` 401, `Forbidden` 403, `ValidationFailed` 422,
  `StaleWrite` 409 `code="stale_write"`, **`Locked` 423, `TooManyRequests` 429, `InternalError` 500**;
  a `problem()` serializer emitting `{type,title,status,detail,code,errors?,<extra>}`.
- **check:** `uv run python -c` asserting each class's status and code, `"code" in problem(...)`,
  `problem(ValidationFailed(errors=[{"enrollment_id": 1}]))["errors"][0]["enrollment_id"] == 1`,
  and `Locked(extra={"retry_after_seconds": 900})` round-trips the extra member.
- **depends:** 2
- **risk:** ~20 downstream assertions depend on `code` (F03 `self_lockout`, F06 `no_active_year`,
  F10 `already_enrolled`, F11 `idempotency_conflict`, …); a body without it fails four features'
  acceptance and cannot be repaired without editing a shared file.

### 5 · Money, pagination and shared request contracts
- **files:** `backend/app/money.py`, `backend/app/pagination.py`, `backend/app/schemas/common.py`
- **change:** `as_minor`/`major`/`format_minor` with integer-only arithmetic and **no locale/Babel**
  (`"₱1,234.50"` built by string composition); `Page[T]` (`Generic[T]` + `BaseModel`), async
  `paginate(db, stmt, page, page_size, *, id_column=None)` that injects `order_by(id)` only when the
  statement has none; the shared `page`/`page_size` query dependency (default 20, max 100);
  `ExpectedUpdatedAt`, the `Idempotency-Key` header dependency, `Role = Literal[...]`, and an
  `ORMBase` response model that cannot expose `password_hash`.
- **check:** `uv run python -c` asserting `format_minor(123450, "PHP") == "₱1,234.50"`,
  `format_minor(0, "PHP") == "₱0.00"`, `format_minor(-50, "PHP")` renders a leading minus,
  `as_minor(1.5)` raises, `set(Page[int].model_json_schema()["properties"]) == {"items","total","page","page_size"}`, and `Role.__args__` equals the three role literals.
- **depends:** 3
- **risk:** a non-generic `Page` breaks the OpenAPI schema for all 20 list endpoints, i.e. for every
  frontend feature's generated types; locale-based money formatting is non-deterministic on this
  image (only `C.utf8` is generated).

### 6 · Security, capabilities and audit
- **files:** `backend/app/security.py`, `backend/app/permissions.py`, `backend/app/audit.py`
- **change:** Argon2id hash/verify via `pwdlib`, `new_session_token()`/`hash_token()` (sha256),
  `set_session_cookie`/`clear_session_cookie` with `httponly`, `samesite="lax"`, `path="/"`,
  `secure` from settings and `max_age = ttl_hours * 3600`; `CAPABILITIES` exactly as §4; and
  `audit.record(db, *, actor, action, entity_type, entity_id, before=None, after=None)` where
  `actor` may be `None` (F02 audits a failed login before any user exists).
- **check:** `uv run python -c` asserting `verify_password(pw, hash_password(pw))` true / wrong
  false, the stored hash starts `$argon2`, the cookie header string carries all five attributes with
  `Max-Age=43200`, `CAPABILITIES == {…the §4 table…}` as a literal comparison, and
  `inspect.signature(audit.record)` shows `actor` keyword-only with a `None` default.
- **depends:** 2
- **risk:** a single capability typo 403s F07/F10/F11/F15's happy path; wrong cookie flags break
  F23's cookie checklist and F17's middleware.

### 7 · Kernel models and the 14 stub modules
- **files:** `backend/app/models/{__init__,user,session,audit_log}.py` + `school_year, level, section,
  subject, teacher, student, fee_schedule, enrollment, grade, status_event, ledger_entry,
  document_sequence, idempotency_key, backup_run` (stubs)
- **change:** `users` (email `UNIQUE COLLATE NOCASE`, `role` CHECK on the three literals, soft-delete
  flags, `failed_attempts`, `locked_until` aware, `last_login_at`), `sessions` (`token_hash` UNIQUE,
  FK `users`, index on `user_id`), `audit_log` (nullable `actor_user_id`, before/after JSON);
  14 stubs = docstring-only modules; `models/__init__.py` imports all 17 modules so `Base.metadata`
  is complete without a later shared edit.
- **check:** `uv run python -c "import app.models; from app.database import Base; print(sorted(Base.metadata.tables))"` → exactly `['audit_log', 'sessions', 'users']`, and a loop importing all 14 stub module paths succeeds.
- **depends:** 3
- **risk:** one stub with a placeholder mapped class bakes a placeholder table into the immutable
  baseline and forces `add_column` revisions instead of one `create_table` per wave; a stub that
  exports nothing but is skipped by `models/__init__` silently drops a later table from
  `Base.metadata` (which F09's export and F26's schema check both read).

### 8 · Routers, app factory and health
- **files:** `backend/app/routers/__init__.py`, `health.py`, `auth.py`, `users.py`, `school_years.py`,
  `levels.py`, `sections.py`, `subjects.py`, `teachers.py`, `fee_schedules.py`, `students.py`,
  `enrollments.py`, `grades.py`, `status_events.py`, `ledger.py`, `reports.py`, `transcripts.py`,
  `system.py`, `backend/app/main.py`
- **change:** `create_app()` with lifespan engine dispose, `AppError` **and
  `RequestValidationError`** handlers emitting problem+json, `X-Request-ID` echo middleware, a
  `ROUTERS` registry iterated into `/api/v1`, `health` at `/health` **and** `/api/v1/health`, and
  `openapi_url="/api/v1/openapi.json"`; every stub exposes `router = APIRouter()` and no logic.
- **check:** `uv run python -c` asserting the route set from `create_app()` contains `/health`,
  `/api/v1/health`, `/api/v1/openapi.json` and one route per each of the 16 prefixes; plus an
  in-process `ASGITransport` GET of `/health` returning 200 with `{status, version, time}`.
- **depends:** 4, 5, 6, 7
- **risk:** a hardcoded `include_router` list makes F11's sub-routers a shared-file edit — an
  immediate PROTOCOL stop condition at S11; registration order can shadow `/health`.

### 9 · Test harness — the highest-leverage file in the project
- **files:** `backend/tests/conftest.py`, `backend/tests/test_health.py`, `backend/tests/test_kernel.py`
- **change:** `conftest` provides `db_path` (**schema already created**), `engine` (async, PRAGMAs,
  `create_all` over the complete `Base.metadata`), `session_factory`, `session` (raw `AsyncSession`),
  `app`, `client` (cookie jar, **no** default `X-Requested-With`/`Origin`), `anon_client`,
  `client_for_ip`, `settings_override` (`session_secure=false`, tmp `backup_dir`, `environment=test`),
  `user_factory(...) -> user with a known password`, `auth_client(role_or_user)`, `audit_rows(session)`,
  `freeze_time`. F01's tests cover: `/health` 200 without a session and the `/api/v1/health` mount;
  problem+json shape for `NotFound` incl. its `code`; `paginate` envelope + deterministic order;
  `format_minor`; a **probe route that itself carries `require_role`** (so F03/F23's `app.routes`
  sweeps do not trip on it) rejecting registrar 403 and missing cookie 401; `audit.record` row with
  actor + entity ids; Argon2 verify/reject.
- **check:** `cd backend && uv run pytest -q tests/test_health.py tests/test_kernel.py` → all pass.
- **depends:** 8
- **risk:** every fixture missing here is permanently unaddable (shared file). F02 cannot log in
  without a known password, F03 cannot self-deactivate without a user-bound client, F06/F10/F14
  cannot prove partial unique indexes without a raw `session`, and no later test can be written at all
  if `asyncio_mode` is wrong.

### 10 · Alembic baseline
- **files:** `backend/migrations/env.py`, `backend/migrations/script.py.mako`,
  `backend/migrations/versions/0001_baseline.py`
- **change:** async-capable `env.py` that imports `app.models` **before** `target_metadata = Base.metadata`,
  sets `render_as_batch=True` in both the offline and online `context.configure` calls, and reads the
  URL from settings; a hand-written baseline creating `users`, `sessions`, `audit_log` with their
  CHECK/UNIQUE constraints and the `sessions(user_id)` index; `downgrade()` drops in reverse FK order.
- **check:** `cd backend && DATABASE_URL=sqlite+aiosqlite:////tmp/f01.db uv run alembic upgrade head && DATABASE_URL=sqlite+aiosqlite:////tmp/f01.db uv run alembic check` → "No new upgrade operations detected", and `sqlite3 /tmp/f01.db ".tables"` lists `users sessions audit_log alembic_version`.
- **depends:** 7
- **risk:** nothing in F01–F14 ever runs `alembic`; a baseline that disagrees with the models survives
  every wave unnoticed until F26's schema check, and a missing `render_as_batch` makes the first
  column change in W1 unemittable.

### 11 · Verification entry points
- **files:** `Makefile`, `scripts/check.sh`, `scripts/generate-contract.sh`
- **change:** targets `install dev test lint typecheck contract check clean db-upgrade seed`; the
  Makefile computes the nvm bin dir into `PATH` itself (verified necessary — `bash -lc` has no node);
  `check` runs backend `ruff check`, `ruff format --check`, `mypy app`, `pytest -q`, frontend
  `pnpm lint`, `pnpm typecheck`, `pnpm test --run`, then `make contract` and the drift diff;
  `check.sh` is the same sequence failing fast; `seed` prints that seeding arrives with F09 and exits 0.
- **check:** `make check` exits 0 from a clean tree, and a negative test — add an unused import to a
  scratch module and confirm `bash scripts/check.sh` exits non-zero — proves it fails closed.
- **depends:** 2–10
- **risk:** a PATH shim that silently fails makes `make check` skip every frontend check and still
  exit 0, which is the single most dangerous false green in this plan.

### 12 · Web scaffold, app shell and shared libraries
- **files:** `web/package.json`, `tsconfig.json`, `next.config.ts`, `postcss.config.mjs`,
  `tailwind.config.ts`, `vitest.config.ts`, `.env.example`, `src/app/{layout,page,providers,globals.css}`,
  `src/lib/{api-client,format,query-keys,utils}.ts`, `src/components/ui/*`, `tests/setup.ts`,
  `tests/api-client.test.ts`
- **change:** pins from §4 with **`typescript@5.9.3`**; `"use client"` `Providers` wrapping
  `QueryClientProvider`; `apiFetch<T>(path, init)` honouring caller headers untouched (F20 passes
  `Idempotency-Key`), parsing problem+json into `ApiError {status, code, title, detail, errors, …extra}`;
  `formatMoney(minor, currency)` via `Intl.NumberFormat("en-PH")` plus `Asia/Manila` date helpers;
  a `queryKeys` factory covering the 15 resources F17–F22 actually use (session, users, school-years
  + active, levels, sections, subjects, teachers, fee-schedules, students, student(id), enrollments,
  suggested-placement, ledger, balance, reports, grades, status-events, transcript, system status,
  backups) with parameterised keys; `cn()` + Button/Input/Select/Dialog/Badge/Toast primitives;
  `tests/setup.ts` wiring `setupServer` with `beforeAll`/`afterEach(resetHandlers)`/`afterAll` under
  a jsdom environment whose URL is a secure context.
- **check:** `cd web && pnpm install && pnpm typecheck && pnpm test --run && pnpm build` → exit 0, with
  the build log naming `next 15.5.x`.
- **depends:** 0
- **risk:** unpinned `typescript` resolves to 7.0.2 and `next build` dies (reproduced today); the
  api-client/query-keys surface is shared, so any drift forces F17–F22 to re-derive it illegally.

### 13 · Contract snapshot and drift pipeline
- **files:** `openapi/openapi.json`, `web/src/api/generated/schema.d.ts`
- **change:** `scripts/generate-contract.sh` dumps `create_app().openapi()` deterministically
  (sorted keys, `indent=2`, trailing newline) and runs `openapi-typescript` against the committed
  snapshot, never a live server; `make contract` composes both; the generated TS is committed.
- **check:** `make contract && git add openapi/openapi.json web/src/api/generated/schema.d.ts && git commit -m "F01 contract snapshot" && make contract && git diff --exit-code openapi/openapi.json web/src/api/generated/schema.d.ts` → exit 0, and `python3 -c "import json;print('/api/v1/health' in json.load(open('openapi/openapi.json'))['paths'])"` prints `True`.
- **depends:** 8, 12
- **risk:** an unsorted or route-order-dependent dump makes the drift check flap forever, and the
  snapshot then has to be re-committed each wave to keep the gate green.

### 14 · Infrastructure artifacts
- **files:** `docker-compose.yml`, `Caddyfile`, `docs/adr/0001-stack.md`
- **change:** `api` (uvicorn, **1 worker**, `data/` volume), `web` (Next standalone), `proxy` (Caddy
  on **8080**, `/api/*` → `api:8000`, else `web:3000`); the ADR records the stack choice and the
  SQLite single-writer constraint. The 8080 port is an F24 dependency that no F01 text names.
- **check:** `uvx yamllint -d relaxed docker-compose.yml` exits 0, and
  `grep -qE '8080' docker-compose.yml && grep -q 'api:8000' Caddyfile` exits 0; `docs/adr/0001-stack.md`
  is non-empty. `docker compose config` is recorded as **not runnable** (no docker in this environment).
- **depends:** 11
- **risk:** a port mismatch breaks F24's `E2E_BASE_URL` default; an unpinned image or 2+ workers
  contradicts the single-writer constraint the ADR promises.

### 15 · Acceptance sweep and the session record
- **files:** `.claude/sessions/S01-foundation.md`
- **change:** run both acceptance commands plus `scripts/check_features.py`, then write the session
  record in ORDER's template with `- Status: done` and the deviations from §6.
- **check:** the three commands in §2 all exit 0; `ls .claude/sessions/S01-foundation.md` exists and
  `grep -q '^- Status:' .claude/sessions/S01-foundation.md`.
- **depends:** 1–14
- **risk:** without the record, ORDER's progress rule says S01 never happened and S02 has no shipped
  shape to assume — the whole sequence stalls on a missing file.

## 6 · Deviations to record in the S01 session record

1. `code`, `errors: list[dict]` and `extra` added to the problem body, plus 423/429/500 classes —
   contradicts `PROTOCOL.md:106-107`, required by F02/F03/F09/F10/F11.
2. `CAPABILITIES` corrected (§4) rather than the literal f01:188-192 table — required by F11:229.
3. `paginate` takes a session and an `id_column` — f01:179 omits both.
4. `TimestampMixin` gains `onupdate` — f01:156 says server defaults only.
5. `users.email` is `COLLATE NOCASE` — f01:161 says plain `UNIQUE`.
6. `web/src/components/ui/*` created in F01 — claimed by F18:37 as "(F01 scaffold)" but absent from
   F01's Owned files.
7. `web/src/api/generated/schema.d.ts` committed — in no Owned list, required by the drift check.
8. `docker compose config` not run; `yamllint` substituted — no docker in this environment.
9. `make seed` prints a notice — `app/cli.py` belongs to F09.
10. Model stubs are docstring-only, so the baseline contains three tables — the literal reading of
    "stub" plus PROTOCOL:75's immutability clause.
11. Doc-level contradictions found and left unamended (they belong to ORDER's amendment process, not
    to F01): PROTOCOL's root `.env.example` vs `backend/.env.example` + `web/.env.example`; audit
    signature positional (PROTOCOL:112) vs keyword-only (f01:184); "list endpoints sort by `id`"
    (PROTOCOL:39) vs F06 ordered by `start_date DESC`; F03 declaring `depends: [F01]` while
    requiring F02; the unowned `sections.school_year_id` FK promised by F04:121-125.

## 7 · Riskiest assumption and the cheapest experiment that refutes it

**The assumption:** that F01's shared-file surface — `conftest.py` fixtures, the error body, the
capability matrix, the router registry and the stub shape — can be frozen now from the *documents*
alone, so the next 25 sessions never need an amendment to add what they need.

**The cheapest experiment that would refute it:** write `tests/conftest.py` and then, before writing
any other file, transcribe ten real test bodies from the *actual* spec — `f02:148-153` (login with a
known password, 403 rotation ticket, 423 lockout, 429 rate limit), `f03:137-141` (self-deactivation
by the acting user), `f06:124-131` (raw-`UPDATE` partial-index proof), `f10:182-191` (raw-insert
`ux_enrollments_active`, accounting 403 read/write split) and `f11:229-235` (200-entry journal with
`Idempotency-Key` replay) — against that conftest **without editing it**. Every line those ten bodies
cannot express is a fixture or contract gap that would otherwise surface as a blocked session
somewhere in S02–S11. The same experiment run against `errors.problem()` and `CAPABILITIES` refutes
decision §4 in the same sitting. Cost: under an hour; the failure it pre-empts first appears in S02
(auth), i.e. roughly 25 sessions before F26 would catch it.
