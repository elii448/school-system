---
id: F01
wave: 0
depends: []
unblocks: [F02, F03, F04, F05, F06, F09]
exclusive: true
description: "F01 · W0 Foundation and contract pipeline"
argument-hint: "[optional scope note]"
---

# F01 · Foundation and contract pipeline

## Session

Session **S01 of 26**. Run `/f01-foundation` alone and stop when the acceptance commands are green.
Predecessor: none. Next: S02 `/f02-auth-sessions`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F01, then this file.

## Prompt

You are implementing **F01 · Foundation and contract pipeline** — the shared kernel every later
feature builds on.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you create.
2. Create the repository scaffold exactly as specified. Do not invent extra endpoints, tables,
   settings, or libraries. If the contract below is ambiguous, stop and report it.
3. Create every path under "Owned files". Every model and router stub listed below must exist,
   because `models/__init__.py` and `routers/__init__.py` import all of them and `main.py`
   registers all of them — later features only fill them in.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" commands and make them pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

This feature is the only one allowed to create shared files. Everything after it edits only its own
paths.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD needs one system in which enrollment and tuition share a single record. That requires a
single backend kernel — typed errors, money handling, audit, role gating, a contract pipeline — so
that 25 later features can be written in parallel without re-deciding fundamentals.

## Depends on / unblocks

Depends: — (first feature). Unblocks: F02, F03, F04, F05, F06, F09 (and, transitively, all others).

## Owned files

Backend:
- create `backend/pyproject.toml`
- create `backend/alembic.ini`
- create `backend/migrations/env.py`
- create `backend/migrations/script.py.mako`
- create `backend/migrations/versions/0001_baseline.py`
- create `backend/.env.example`
- create `backend/app/__init__.py`
- create `backend/app/main.py`
- create `backend/app/config.py`
- create `backend/app/database.py`
- create `backend/app/errors.py`
- create `backend/app/money.py`
- create `backend/app/pagination.py`
- create `backend/app/security.py`
- create `backend/app/audit.py`
- create `backend/app/permissions.py`
- create `backend/app/dependencies.py`
- create `backend/app/schemas/__init__.py`
- create `backend/app/schemas/common.py`
- create `backend/app/services/__init__.py`
- create `backend/app/models/__init__.py`
- create `backend/app/models/user.py`
- create `backend/app/models/session.py`
- create `backend/app/models/audit_log.py`
- create `backend/app/models/school_year.py` (stub)
- create `backend/app/models/level.py` (stub)
- create `backend/app/models/section.py` (stub)
- create `backend/app/models/subject.py` (stub)
- create `backend/app/models/teacher.py` (stub)
- create `backend/app/models/student.py` (stub)
- create `backend/app/models/fee_schedule.py` (stub)
- create `backend/app/models/enrollment.py` (stub)
- create `backend/app/models/grade.py` (stub)
- create `backend/app/models/status_event.py` (stub)
- create `backend/app/models/ledger_entry.py` (stub)
- create `backend/app/models/document_sequence.py` (stub)
- create `backend/app/models/idempotency_key.py` (stub)
- create `backend/app/models/backup_run.py` (stub)
- create `backend/app/routers/__init__.py`
- create `backend/app/routers/health.py`
- create `backend/app/routers/auth.py` (stub)
- create `backend/app/routers/users.py` (stub)
- create `backend/app/routers/school_years.py` (stub)
- create `backend/app/routers/levels.py` (stub)
- create `backend/app/routers/sections.py` (stub)
- create `backend/app/routers/subjects.py` (stub)
- create `backend/app/routers/teachers.py` (stub)
- create `backend/app/routers/fee_schedules.py` (stub)
- create `backend/app/routers/students.py` (stub)
- create `backend/app/routers/enrollments.py` (stub)
- create `backend/app/routers/grades.py` (stub)
- create `backend/app/routers/status_events.py` (stub)
- create `backend/app/routers/ledger.py` (stub)
- create `backend/app/routers/reports.py` (stub)
- create `backend/app/routers/transcripts.py` (stub)
- create `backend/app/routers/system.py` (stub)
- create `backend/tests/conftest.py`
- create `backend/tests/test_health.py`
- create `backend/tests/test_kernel.py`

Frontend:
- create `web/package.json`
- create `web/tsconfig.json`
- create `web/next.config.ts`
- create `web/postcss.config.mjs`
- create `web/tailwind.config.ts`
- create `web/vitest.config.ts`
- create `web/.env.example`
- create `web/src/app/layout.tsx`
- create `web/src/app/globals.css`
- create `web/src/app/page.tsx`
- create `web/src/lib/api-client.ts`
- create `web/src/lib/format.ts`
- create `web/src/lib/query-keys.ts`
- create `web/src/app/providers.tsx`
- create `web/tests/setup.ts`
- create `web/tests/api-client.test.ts`

Repository:
- create `.gitignore`
- create `Makefile`
- create `scripts/check.sh`
- create `scripts/generate-contract.sh`
- create `docker-compose.yml`
- create `Caddyfile`
- create `openapi/openapi.json`
- create `docs/adr/0001-stack.md`

## Contract slice

### Settings (`app/config.py`, pydantic-settings, `.env`)

`app_name`, `app_version`, `environment` (`development`/`production`), `database_url`
(default `sqlite+aiosqlite:///./data/school.db`), `session_cookie_name` (`sms_session`),
`session_ttl_hours` (12), `session_secure` (true in production), `secret_key`, `currency` (`PHP`),
`locale` (`en-PH`), `timezone` (`Asia/Manila`), `backup_dir` (`./data/backups`),
`login_max_failures` (5), `login_lockout_minutes` (15), `allowed_origins` (list).

### Database (`app/database.py`)

- Async engine from `database_url`; `Base = DeclarativeBase`.
- On connect: `PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`.
- `get_session()` dependency factory; `DbSession = Annotated[AsyncSession, Depends(get_session)]` in
  `app/dependencies.py`.
- `TimestampMixin` (`created_at`, `updated_at`, server defaults, UTC).

### Kernel tables

```
users(id, email UNIQUE, full_name, role CHECK IN (administrator,registrar,accounting),
      password_hash, is_active, must_change_password, failed_attempts, locked_until,
      last_login_at, created_at, updated_at)

sessions(id INTEGER PK, token_hash UNIQUE, user_id FK users, expires_at, revoked_at,
         ip, user_agent, created_at)

audit_log(id, actor_user_id NULL, action, entity_type, entity_id, before_json, after_json,
          ip, created_at)
```

### Kernel modules

- `errors.py`: `AppError(status, code, title, detail)` hierarchy — `NotFound`, `Conflict`,
  `Unauthorized`, `Forbidden`, `ValidationFailed`, `StaleWrite`. Exception handler emits
  `application/problem+json` with `{type, title, status, detail, errors?}`.
- `money.py`: `as_minor(value)`, `major(minor)`, `format_minor(minor, currency)`; reject floats;
  `Currency` constant from settings.
- `pagination.py`: `Page[T]` generic model `{items, total, page, page_size}`; `paginate(select, page,
  page_size)` helper that applies deterministic `order_by(Model.id)` when no order is given.
- `security.py`: `hash_password`, `verify_password` (Argon2id via `pwdlib[argon2]`),
  `new_session_token()`, `hash_token()`, `set_session_cookie(response, token, ttl)`,
  `clear_session_cookie(response)`.
- `audit.py`: `record(db, *, actor, action, entity_type, entity_id, before=None, after=None)` —
  inserts `audit_log`, never raises on serialization of missing values.
- `permissions.py`: capability matrix and `CAPABILITIES: dict[str, set[str]]`:

  | role | capabilities |
  |---|---|
  | administrator | `users:write`, `config:write`, `students:read`, `enrollment:read`, `grades:read`, `ledger:read`, `reports:read`, `system:write` |
  | registrar | `students:write`, `config:read`, `enrollment:write`, `grades:write`, `ledger:read`, `reports:read` |
  | accounting | `ledger:write`, `students:read`, `enrollment:read`, `config:read`, `reports:read` |

- `dependencies.py`: `get_db`, `get_current_user` (reads the session cookie, valid non-revoked
  non-expired session, active user), `require_role(*roles)` factory returning a dependency that
  raises 403, and `require_capability(cap)` built on `CAPABILITIES`.

### Routers

`health.py`: `GET /health` — **unauthenticated**, returns `{"status":"ok","version":...,"time":...}`.

Every stub router exposes `router = APIRouter()` and is registered in `main.py` under `/api/v1`
with its prefix: `auth`, `users`, `school-years`, `levels`, `sections`, `subjects`, `teachers`,
`fee-schedules`, `students`, `enrollments`, `grades`, `status-events`, `ledger`, `reports`,
`transcripts`, `system`. `health` is registered without the `/api/v1` prefix **and** additionally
mounted at `/api/v1/health`.

`main.py`: `create_app()` factory, lifespan that disposes the engine, problem+json handler, request
ID middleware (`X-Request-ID` echoed), and `app.openapi()` served at `/api/v1/openapi.json`.

### Tests infrastructure (`tests/conftest.py`)

Provides: `db_path` (tmp_path file), `engine`, `session_factory`, `client` (httpx `ASGITransport`
with `get_db` overridden), `user_factory(role, ...)` that inserts a hashed user, `auth_client(role)`
that seeds a session row and sets the `sms_session` cookie, and `audit_rows(session)`.

### Frontend scaffold

Next.js 15 App Router, TypeScript `strict: true`, Tailwind, a `Providers` component with
`QueryClientProvider`, `lib/api-client.ts` exporting `apiFetch<T>(path, init)` (base URL from
`NEXT_PUBLIC_API_BASE`, `credentials: "include"`, `X-Requested-With: XMLHttpRequest`, problem+json
parsing into a typed `ApiError`), `lib/format.ts` with `formatMoney(minor, currency)` using
`Intl.NumberFormat("en-PH", {style:"currency", currency})` and date helpers in `Asia/Manila`,
`lib/query-keys.ts` with the key factory for all planned resources.

`package.json` scripts: `dev`, `build`, `lint`, `typecheck`, `test`, `generate:api-types`
(`openapi-typescript ../openapi/openapi.json -o src/api/generated/schema.d.ts`).

### `Makefile`

Targets: `install`, `dev`, `test`, `lint`, `typecheck`, `contract`, `check`, `clean`, `db-upgrade`,
`seed`. `check` runs: backend `ruff check`, `ruff format --check`, `mypy app`, `pytest -q`; frontend
`pnpm lint`, `pnpm typecheck`, `pnpm test --run`; then `make contract` and a `git diff --exit-code
openapi/openapi.json web/src/api/generated/schema.d.ts` drift check.

### `scripts/check.sh`

Runs the same checks as a single shell entry point and exits non-zero on the first failure.

### Infrastructure

`docker-compose.yml`: `api` (uvicorn, **1 worker**, volume `data/`), `web` (Next.js standalone),
`proxy` (Caddy) — `Caddyfile` routes `/api/*` to `api:8000` and everything else to `web:3000` on one
origin. `docs/adr/0001-stack.md`: one page recording the stack choice and the SQLite single-writer
constraint.

## Feature rules

- One uvicorn worker only; SQLite is single-writer.
- `create_all` is never used in production paths; Alembic owns the schema. Tests may use `create_all`
  from `Base.metadata`.
- Stub modules must import cleanly and contain no business logic.
- No feature code beyond the kernel belongs here.

## Tests to write

`tests/test_health.py`: `/health` returns 200 without a session; response matches
`{status, version, time}`.
`tests/test_kernel.py`: problem+json shape for a raised `NotFound`; `paginate` returns the envelope
with deterministic order; `money.format_minor` renders `₱1,234.50`; `require_role` rejects a
registrar from an admin-only probe route (403) and rejects a missing cookie (401); `audit.record`
writes a row with actor and entity ids; Argon2 hash verifies and rejects.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make install && make check"
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make contract && git diff --exit-code openapi/openapi.json web/src/api/generated/schema.d.ts"
```

Expected: `make check` exits 0; every stub module imports; the contract command leaves no diff;
`openapi/openapi.json` contains `/api/v1/health`; `docker compose config` validates.

## Traps

- `PRAGMA journal_mode=WAL` must be issued on every connection (use a `connect` event listener), not
  only at startup.
- Alembic must be configured with `render_as_batch=True`; SQLite cannot `ALTER` most columns.
- The `Page[T]` generic needs `Generic[T]` + `BaseModel`; a plain `dict` breaks the OpenAPI schema.
- Next.js 15 route handlers/params are async — keep the scaffold free of dynamic routes so no
  signature decision leaks into later features.
- `openapi-typescript` must run against the committed snapshot, not a live server.
- Registration order in `main.py` must not shadow `/health`; mount it last or on a distinct prefix.
