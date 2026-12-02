# Working in this repository

This is the contributor guide. The authoritative execution rules are
[`.claude/PROTOCOL.md`](.claude/PROTOCOL.md); this file is the practical path through them.

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Python | 3.12+ (3.14 verified) | `uv` manages the venv |
| uv | 0.13+ | on `PATH` |
| Node | 20+ (26.13.1 verified) | via nvm on this host |
| pnpm | 12.x | installed with node |
| git | any recent | |
| make | 4.x | on this host it is user-local at `~/.local/bin/make` |
| pyright | 1.1.4xx | installed by `uv sync`; needs `node` on `PATH` (the `Makefile` adds it) |
| docker | optional | needed only to run the compose stack |

Everything runs inside WSL:

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && <command>"
```

## First run

```bash
make install          # backend venv + web node_modules
make check            # the gate: lint, types, tests, contract drift
make api              # http://localhost:8000/health
make web              # http://localhost:3000
```

`make` resolves `node`/`pnpm` itself, so it works from a non-interactive shell. If you invoke
`pnpm` directly, put `~/.nvm/versions/node/*/bin` on your `PATH` first.

## The workflow: one session = one feature

1. Read `.claude/ORDER.md`, then `.claude/PROTOCOL.md`, then the command file for the next session.
2. Read `.claude/sessions/` for what earlier sessions actually shipped, and
   `.claude/amendments/` for any active amendment targeting your feature — **an amendment overrides
   the command file** within its stated scope.
3. Implement only the paths your feature owns. Never edit a shared file
   (see [`.claude/PROTOCOL.md`](.claude/PROTOCOL.md) §Shared files).
4. Run the feature's acceptance command and `make check`.
5. Write `.claude/sessions/S<NN>-<slug>.md` — a session is only done when its record exists.
6. Run `python3 scripts/check_features.py`; it must exit 0.
7. If your session learned something that invalidates a later feature, write an amendment rather than
   editing that feature's file.

Do not start the next session in the same working tree until the current one is green.

## Commits

- Commit **after** the gate is green and the session record exists.
- One commit per session (or one per coherent step within a session), conventional subject lines:
  `feat(F07): students`, `fix(F11): receipt gap`, `docs(F25): runbooks`.
- Never commit generated clutter: `.venv/`, `node_modules/`, `.next/`, `data/`, `.tmp/` are ignored.
- `openapi/openapi.json` and `web/src/api/generated/schema.d.ts` **are** committed; a diff in them is
  a contract change and must be deliberate.

## Code conventions

- **Money is integer minor units**, always: `123450` + `currency: "PHP"`. No floats, no decimals in
  transport. Use `app/money.py`; never format by hand.
- **Errors are problem+json** with a machine-readable `code`: raise `AppError` subclasses from
  `app/errors.py` and let the handler serialize them. Never return `{"detail": "..."}`.
- **Every endpoint declares `response_model`.** Collections use `Page[T]`
  (`{items,total,page,page_size}`) and `paginate(db, stmt, page, page_size)`.
- **Every mutation is role-gated and audited**: `Depends(require_role(...))` and `audit.record(...)`
  in the same transaction.
- **Python**: ruff with line length 100; `pyright` clean; annotate every function.
- **TypeScript**: `strict`, no `any`, response types come from `@/api/generated/schema` — never
  re-declare a payload shape locally.
- **Time**: store timezone-aware UTC; display in `Asia/Manila` via `lib/format.ts`.
- **Soft delete**: `is_active = false`; never hard-delete a row that carries history. The ledger is
  append-only and voids by a mirrored reversing entry.

## Tests

- Backend: `pytest`, `httpx.ASGITransport`, a per-test SQLite file under `tmp_path`. No server, no
  network, no shared database file.
- Frontend: `vitest` + React Testing Library + MSW. Handlers match the exact `/api/v1/...` paths.
- Run your own test files while iterating; `make check` runs the whole suite.
- **`backend/tests/conftest.py` is shared and frozen.** If a fixture you need is missing, that is a
  blocked session — report it, do not edit the file.
- Every feature adds at least one adversarial case: duplicate, stale write, replay, out-of-range,
  corrupt archive, or unauthorized role.

## Pull request checklist

- [ ] Acceptance command from the feature file passes, output pasted in the report.
- [ ] `make check` is green from a clean tree.
- [ ] `python3 scripts/check_features.py` exits 0.
- [ ] No path outside the feature's owned files was touched; no shared file was edited.
- [ ] `.claude/sessions/S<NN>-<slug>.md` exists with `- Status:` set.
- [ ] Contract changes are regenerated and committed (`openapi/openapi.json`,
      `web/src/api/generated/schema.d.ts`).
- [ ] Deviations and open questions are listed, not silently absorbed.
- [ ] Report uses the four sections: Files, Commands, Acceptance, Deviations.

## Reporting

Feature reports use exactly this shape (see `PROTOCOL.md`):

```
## Files
## Commands
## Acceptance
## Deviations
```
