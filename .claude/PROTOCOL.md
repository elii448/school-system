# Implementation protocol

Read this before running any feature command. This file is the single source of truth for *how*
work is executed. Feature command files add only their own contract; they never restate these rules.

## Reading order

1. `.claude/prds/school-management-system.prd.md` — requirements
2. `.claude/FEATURES.md` — waves, dependencies, status
3. this file — rules
4. your feature command file — the contract you implement

Read no other repository file except the ones you own and the dependency files your feature names.

## Environment

Everything runs inside WSL, wrapped:

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && <command>"
```

The DSH session must be in **full access** mode; otherwise the sandbox cannot start a command on
this workspace at all. Expected toolchain: `python3.12+`, `uv`, `node 20+`, `pnpm`, `git`, `docker`.
Never start a long-running dev server inside a feature task.

## Hard invariants

1. **Money is integer minor units.** Fields end in `*_minor`; never floats, never decimals in
   transport. Responses carry `currency`. Default `PHP`.
2. **The ledger is append-only.** No update, no delete. Voiding posts a mirrored reversing entry
   that references the original. Receipt numbers are never reused.
3. **At most one active school year**, and at most one `status='enrolled'` enrollment per
   `(student_id, school_year_id)`. Both are enforced by *partial unique indexes* in SQLite, not by
   application checks alone.
4. **Every mutation is role-gated and audited.** Use `Depends(require_role(...))` and call
   `audit.record(...)` in the same transaction as the change.
5. **Every endpoint declares `response_model`.** Collections use the envelope
   `{items, total, page, page_size}`; list endpoints sort deterministically by `id`. Errors are
   RFC 7807 `application/problem+json`.
6. **No feature edits a shared file.** Shared files belong to F01 and to the wave integrator.

## Shared files

These are created by F01 and later touched only by the wave integrator. A feature that needs a
change here must stop and report it.

```
backend/pyproject.toml            backend/alembic.ini            backend/migrations/**
backend/app/main.py               backend/app/config.py          backend/app/database.py
backend/app/errors.py             backend/app/money.py           backend/app/pagination.py
backend/app/security.py           backend/app/audit.py           backend/app/permissions.py
backend/app/dependencies.py       backend/app/models/__init__.py backend/app/routers/__init__.py
backend/app/schemas/common.py     backend/tests/conftest.py      backend/tests/test_health.py
Makefile                          scripts/check.sh               docker-compose.yml
Caddyfile                         .env.example                   openapi/openapi.json
web/package.json                  web/tsconfig.json              web/next.config.ts
web/tailwind.config.ts            web/postcss.config.mjs         web/vitest.config.ts
web/src/app/layout.tsx            web/src/app/globals.css        web/src/lib/api-client.ts
web/src/lib/format.ts             web/src/lib/query-keys.ts
```

## Stub pre-wiring

F01 creates every SQLAlchemy model module (`backend/app/models/<name>.py`) and every router module
(`backend/app/routers/<name>.py`, each exposing `router = APIRouter()`), and registers all routers in
`main.py`. A feature *edits* its two stubs and *creates* its schemas, services, and tests. This is the
only permitted "created by an earlier wave, edited by a later wave" pattern; it is why model and
router paths appear in both F01 and the owning feature.

## Migrations

Workers never run `alembic`. Define and edit models only. The wave integrator runs
`alembic revision --autogenerate` once per backend wave, reviews the diff, and commits it. Migrations
are immutable once committed; a mistake is corrected by a new revision.

## Contract

Workers write Pydantic schemas; those define the OpenAPI contract. The integrator regenerates
`openapi/openapi.json` and `web/src/api/generated/schema.d.ts` at every wave boundary, and the wave
fails on an unexplained diff. Frontend workers consume only the generated types — never a locally
re-declared payload shape.

## Testing

- Backend: `pytest`, `httpx.ASGITransport`, a per-test SQLite file under `tmp_path`. No server, no
  network, no shared database file.
- Frontend: `vitest` + React Testing Library + MSW mocks generated from the contract types.
- Run only your own test files. Do not run the whole suite; the integrator does that.
- Every feature adds at least one adversarial case (duplicate, stale write, replay, out-of-range,
  corrupt archive, unauthorized role).

## Git

Do not commit, do not rebase, do not touch `.git`. The wave integrator commits and reviews
`git diff --name-only` against the owned-path lists before committing.

## Conventions

| Concern | Convention |
|---|---|
| Base path | `/api/v1` |
| IDs | integers |
| Timestamps | ISO-8601 UTC; display in `Asia/Manila` |
| Pagination | `?page=` (1-based), `?page_size=` (default 20, max 100) |
| Errors | `{type, title, status, detail, errors?}` with `Content-Type: application/problem+json` |
| Status codes | 201 created · 400 malformed · 401 unauthenticated · 403 wrong role · 404 missing · 409 conflict/duplicate/stale · 422 validation |
| Soft delete | `is_active = false`; never hard-delete rows that carry history |
| Concurrency | mutating payloads accept `expected_updated_at`; mismatch → 409 |
| Idempotency | `Idempotency-Key` header required on ledger posting; replay returns the stored response, a different body under the same key → 409 |
| RBAC | `require_role("administrator" \| "registrar" \| "accounting")` in `app/dependencies.py` |
| Audit | `audit.record(db, actor, action, entity_type, entity_id, before, after)` |

## Report format

Reply with exactly these four sections and nothing else:

```
## Files
created/edited paths, one per line

## Commands
each command run, wrapped as above, with its exit status

## Acceptance
each criterion from the feature file marked pass/fail with one line of evidence

## Deviations
anything not implemented as specified, plus open questions — or "none"
```

## Stop conditions

Stop and report instead of deciding when: a needed change lands in a shared file; a dependency's
code is absent; the contract slice is ambiguous or contradicts the PRD; a test cannot pass without
changing another feature's owned file; or the acceptance command cannot run in this environment.
