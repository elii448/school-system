# ADR 0001 — Stack choice and the SQLite single-writer constraint

- Status: accepted
- Date: 2026-12-02
- Deciders: project owner

## Context

A small church-run school needs one system in which the registrar enrolls a student once and the
accounting officer sees that student's tuition balance without re-keying anything. The operators are
a registrar, an accounting officer and an occasional administrator. There is no operations team, no
managed database, and no budget for one; the system must be deployable on a single machine (or a
single small VM) and restorable from a file.

## Decision

- **Backend**: Python 3.12+, FastAPI, SQLAlchemy 2.x async, Pydantic v2, Alembic.
- **Database**: SQLite, in WAL mode, with `foreign_keys=ON` and a 5000 ms busy timeout on every
  connection.
- **Frontend**: Next.js 15 App Router, React 19, TypeScript (strict), Tailwind CSS, TanStack Query.
- **Contract**: the FastAPI OpenAPI document is the single source of truth; the committed snapshot
  `openapi/openapi.json` generates `web/src/api/generated/schema.d.ts`, and a drift check fails the
  build when the two disagree.
- **Delivery**: docker-compose with three services behind one origin — `api`, `web`, and a Caddy
  proxy that routes `/api/*` to FastAPI and everything else to Next.

## Consequences — the single-writer constraint

SQLite allows one writer at a time. That is acceptable here (a few operators, not thousands of
concurrent users) but it constrains the deployment in ways that are easy to break by accident:

1. **Exactly one API process.** `uvicorn --workers 1`. Two workers would produce
   `database is locked` under concurrent writes even though WAL allows concurrent readers.
2. **Writes are serialised deliberately.** Features that must not interleave (school-year
   activation, receipt numbering, ledger posting) take the write lock up front with
   `BEGIN IMMEDIATE`, and retry rather than deadlock.
3. **The database is a file on a volume**, not a network share. The `school-data` volume is the unit
   of backup and restore; copying it while the API writes requires the backup path in F09, not `cp`.
4. **The ledger is append-only** and voiding posts a mirrored reversing entry, so a corrupted write
   is correctable by a new entry rather than by an in-place update.
5. **A migration to PostgreSQL remains possible** because the application talks to SQLAlchemy, not
   to SQLite directly — but partial unique indexes and `BEGIN IMMEDIATE` would have to be revisited.

## Alternatives considered

- **PostgreSQL**: better concurrency, but a service to run, tune and back up — the opposite of the
  community's stated capacity.
- **A hosted BaaS**: keeps data outside the school's control, and the PRD asks for a backup the
  school can restore itself.
- **A spreadsheet**: the status quo this project exists to replace.
