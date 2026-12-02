# School Management System

The registrar and the accounting officer currently keep enrollment and tuition twice — a dated legacy
application for tracking, a formula-driven spreadsheet for auditing — and reconcile them by hand. This
system replaces both: the registrar enrolls a student once, and accounting immediately sees and updates
that student's tuition balance. There is no second system to re-key into and no spreadsheet to reconcile.

**Users:** administrator (accounts, school years, tuition), registrar (students, sections, enrollment),
accounting (charges, payments, balances). There are no student, parent or teacher logins.

**Stack:** FastAPI + SQLAlchemy async + SQLite (WAL, single writer) + Alembic · Next.js 15 + React 19 +
Tailwind · one origin behind Caddy · the FastAPI OpenAPI document is the contract, and
`web/src/api/generated/schema.d.ts` is generated from it.

**Status:** F01 (foundation and contract pipeline) is shipped. Twenty-five features remain in
`.claude/ORDER.md`; the next session is S02.

## Quickstart

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make install"
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make check"
```

## Commands

Everything runs through the `Makefile`; `make check` is the gate.

| Command | What it does |
|---|---|
| `make install` | backend venv (`uv sync`) + `web` node_modules (`pnpm install`) |
| `make check` | the full gate: ruff, format, pyright, pytest, eslint, tsc, vitest, contract drift |
| `make test` | backend pytest + frontend vitest |
| `make lint` | `ruff check`, `ruff format --check`, `eslint` |
| `make typecheck` | `pyright` + `tsc --noEmit` |
| `make contract` | regenerate `openapi/openapi.json` and the TypeScript types |
| `make db-upgrade` | `alembic upgrade head` |
| `make api` | uvicorn on `:8000`, one worker (SQLite is single-writer) |
| `make web` | Next.js dev server on `:3000` |
| `make clean` | drop caches and build output; never the database |
| `make seed` | placeholder — seeding ships with F09 (`python -m app.cli seed`) |

## Repository layout

| Path | Contents |
|---|---|
| `backend/app/` | the kernel: settings, database, errors, money, pagination, security, audit, RBAC, routers |
| `backend/app/models/` | one module per table; 14 are stubs owned by later features |
| `backend/app/routers/` | one module per resource prefix; 16 are stubs |
| `backend/migrations/` | Alembic; the integrator runs autogenerate once per backend wave |
| `backend/tests/` | pytest harness; `conftest.py` is shared and frozen |
| `web/src/` | Next.js App Router, `lib/` for transport and formatting, `components/ui/` primitives |
| `web/tests/` | vitest + React Testing Library + MSW |
| `openapi/` | the committed contract snapshot |
| `docs/adr/` | decisions with their consequences |
| `.claude/` | the plan of record: PRD, feature commands, protocol, session records, amendments |

## Documentation

- [`CONTRIBUTING.md`](CONTRIBUTING.md) — how to work in this repository.
- [`CLAUDE.md`](CLAUDE.md) — the same rules written for an AI coding session.
- [`.claude/PROTOCOL.md`](.claude/PROTOCOL.md) — the authoritative execution rules.
- [`.claude/ORDER.md`](.claude/ORDER.md) — the 26-session sequence.
- [`docs/adr/0001-stack.md`](docs/adr/0001-stack.md) — why this stack, and the single-writer constraint.

## Not implemented yet

Attendance, report cards, online payments, student/parent/teacher portals, notifications and
multi-campus operation are deliberately out of scope for the MVP. See
[`.claude/prds/school-management-system.prd.md`](.claude/prds/school-management-system.prd.md).

> **Environment note:** this host has no `make` and no `docker` system-wide, and `node`/`pnpm` come
> from nvm. The `Makefile` adds those paths itself; `docker compose` commands are unverified here.
