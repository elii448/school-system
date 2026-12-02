# CLAUDE.md — instructions for an AI coding session

This repository is built by a fixed sequence of 26 sessions. Each session implements exactly one
feature. Do not improvise scope: the plan of record is in `.claude/`.

## Read first, in this order

1. `.claude/prds/school-management-system.prd.md` — the requirements.
2. `.claude/FEATURES.md` — the catalog and wave map.
3. `.claude/ORDER.md` — session order, session-record template, amendment process.
4. `.claude/PROTOCOL.md` — how work is executed (this file summarizes it; PROTOCOL wins).
5. `.claude/commands/<feature>.md` — the contract you implement.
6. `.claude/sessions/` — what earlier sessions actually shipped.
7. `.claude/amendments/` — active amendments targeting your feature. **An amendment overrides the
   command file** within its stated scope.

Find the next session: the lowest `S<NN>` with no record in `.claude/sessions/`. Read no repository
file except the ones you own and the dependency files your feature names.

## Environment

Everything runs inside WSL, wrapped:

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && <command>"
```

| Fact | Detail |
|---|---|
| `make` | not system-wide; it is at `~/.local/bin/make` (from a user-local deb) |
| `node` / `pnpm` | under nvm (`~/.nvm/versions/node/*/bin`), **not** on a non-interactive `PATH` |
| `uv` | `~/.local/bin/uv`, on the login `PATH` |
| `docker` | **absent** on this host; `docker compose` commands are unverified |
| Python | 3.14.4; the whole backend stack installs with no compiler |
| Shell quoting | `wsl.exe ... bash -lc "complex 'string'"` mangles quotes — put multi-command work in a script file and run `bash /path/script.sh` |

## Commands

```bash
make install      # uv sync + pnpm install
make check        # THE gate: ruff, format, pyright, pytest, eslint, tsc, vitest, contract drift
make test         # pytest + vitest
make contract     # regenerate openapi/openapi.json + web/src/api/generated/schema.d.ts
make db-upgrade   # alembic upgrade head
make api          # uvicorn :8000, one worker
make web          # next dev :3000
```

## Invariants (never violate)

1. **Money is integer minor units** (`*_minor`), never floats; responses carry `currency`.
2. **The ledger is append-only**; voiding posts a mirrored reversing entry. Receipt numbers are never
   reused.
3. **At most one active school year**, and one `status='enrolled'` enrollment per
   `(student_id, school_year_id)` — enforced by **partial unique indexes in SQLite**, not by
   application checks alone.
4. **Every mutation is role-gated and audited** in the same transaction
   (`require_role(...)` + `audit.record(...)`).
5. **Every endpoint declares `response_model`**; collections use `Page[T]`
   (`{items,total,page,page_size}`); errors are problem+json with a `code`.
6. **No feature edits a shared file.** If you need one changed, stop and report.

## Shared files (F01 and the wave integrator only)

```
backend/pyproject.toml            backend/alembic.ini            backend/migrations/**
backend/app/main.py               backend/app/config.py          backend/app/database.py
backend/app/errors.py             backend/app/money.py           backend/app/pagination.py
backend/app/security.py           backend/app/audit.py           backend/app/permissions.py
backend/app/dependencies.py       backend/app/routing.py         backend/app/models/__init__.py
backend/app/routers/__init__.py   backend/app/schemas/common.py  backend/tests/conftest.py
backend/tests/test_health.py      Makefile                       scripts/check.sh
docker-compose.yml                Caddyfile                      .env.example (per app)
openapi/openapi.json              web/package.json               web/tsconfig.json
web/next.config.ts                web/tailwind.config.ts         web/postcss.config.mjs
web/vitest.config.ts              web/src/app/layout.tsx         web/src/app/page.tsx
web/src/app/providers.tsx         web/src/app/globals.css        web/src/lib/api-client.ts
web/src/lib/format.ts             web/src/lib/query-keys.ts      web/tests/setup.ts
web/src/api/generated/schema.d.ts
```

## Adding your feature

1. **Edit your model stub** — `backend/app/models/<name>.py` is a docstring-only module. Add the
   mapped classes, `__table_args__` (CHECK, UNIQUE, partial indexes) and `TimestampMixin` where the
   table has `updated_at`. Class names are yours to choose; table and column names are contract.
   Never edit `models/__init__.py` — it already imports every module.
2. **Edit your router stub** — `backend/app/routers/<name>.py` exposes `router = APIRouter()`. Add
   routes; `main.py` mounts it under `/api/v1<prefix>` from the `ROUTERS` registry. A sub-path needs
   no shared edit.
3. **Create** your schemas (`app/schemas/<name>.py`), service (`app/services/<name>_service.py`) and
   tests (`tests/test_<name>.py`).
4. **Write the Pydantic schemas first** — they *are* the OpenAPI contract; frontend types are
   generated from them.
5. **Do not run `alembic`.** Define and edit models only; the wave integrator generates the revision.
6. **Do not edit `tests/conftest.py`.** The fixtures you need already exist (see below).

### Fixtures available in `conftest.py`

`db_path` (schema created), `engine`, `session_factory`, `session` (raw, for index proofs),
`app`, `client` (cookie jar, no CSRF headers by default), `anon_client`,
`client_factory(ip=...)`, `settings_override(**values)`, `user_factory(role, ...)` (known password
`conftest.DEFAULT_PASSWORD`), `auth_client(role_or_user)` with `auth_client.create_user(role)`,
`audit_rows(session)`, `freeze_time` (freezegun).

### Route introspection

`app.routes` does **not** contain included routes under Starlette 1.10. Use
`from app.routing import iter_api_routes` — it returns `ApiRoute(path, methods, dependency_calls, name)`.

## Definition of done for a session

1. The feature file's acceptance command exits 0.
2. `make check` is green from a clean tree; the contract regenerates with no diff.
3. `.claude/sessions/S<NN>-<slug>.md` exists, `- Status:` set, deviations and open questions listed.
4. `python3 scripts/check_features.py` exits 0.
5. Report in four sections only: **Files**, **Commands**, **Acceptance**, **Deviations**.

## Traps already discovered (do not rediscover them)

1. **PRAGMA listeners must attach to `engine.sync_engine`**, not the `AsyncEngine` — on the async
   engine they silently never fire.
2. **Pin `typescript@5.9.3`.** `typescript@7` (now the default resolution) breaks Next 15's config
   loader with `Cannot read properties of undefined (reading 'fileExists')`.
3. **`pytest-asyncio` is strict by default**; `asyncio_mode = "auto"` and
   `asyncio_default_fixture_loop_scope` are set in `pyproject.toml`. Do not add `@pytest.mark.asyncio`.
4. **No `locale`/Babel in this image** (only `C.utf8`). `money.format_minor` is integer string
   composition, deterministic and locale-free.
5. **`TimestampMixin.updated_at` has `onupdate`** — that is what makes `expected_updated_at` mismatch
   detectable. Keep timestamps timezone-aware; naive/aware mixing fails silently on SQLite.
6. **`users.email` is `UNIQUE COLLATE NOCASE`**; compare emails case-insensitively.
7. **`alembic.ini` has no `sqlalchemy.url`** and no `[loggers]` section — `env.py` reads the URL from
   settings and does not call `fileConfig`.
8. **SQLAlchemy 2.1**: `Mixin.column` on a mapped class attribute is a `MappedColumn`, not an
   `InstrumentedAttribute`; use `.column`.
9. **Starlette 1.10 `_IncludedRouter`** — see "Route introspection" above.
10. **`make seed` is a placeholder** until F09 ships `app/cli.py`; do not depend on it.
11. **`pyright` is a Python package but runs on Node.** `make` and `scripts/check.sh` put the nvm
    bin directory on `PATH`; a bare `uv run pyright` in a shell without `node` will fail.

## Stuck?

- A needed change lands in a shared file → stop and report (PROTOCOL stop conditions).
- A dependency's shipped shape differs from your feature file → stop and report; do not adapt silently.
- A fact invalidates a later feature → write an amendment (`.claude/amendments/A<session>-<target>.md`),
  never edit that feature's file.
