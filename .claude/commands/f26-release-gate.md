---
id: F26
wave: 8
session: 26
depends: [F24, F25]
unblocks: []
exclusive: true
branch: feat/release-gate/f26
branched_from: feat/docs-runbooks/f25
description: "F26 · S26 Release gate and restore sign-off"
argument-hint: "[optional scope note]"
---

# F26 · Release gate and restore sign-off

## Branch

- **Branch:** `feat/release-gate/f26`
- **Branched from:** `feat/docs-runbooks/f25` — the S25 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/docs-runbooks/f25` (stacked PR). Retarget to `main` only after S25's
  PR merges.

```bash
git switch feat/docs-runbooks/f25
git switch -c feat/release-gate/f26
```

> **Guardrail — stop if S25 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S25-docs-runbooks.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/docs-runbooks/f25` succeeds.
> 3. On `feat/release-gate/f26`, this exits 0:
>    `git merge-base --is-ancestor feat/docs-runbooks/f25 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S25 record. The sequence is strictly serial: S26's contract assumes the state
> S25 left behind.
>
> This feature is done only when `.claude/sessions/S26-release-gate.md` says `- Status: done`;
> that record closes the sequence and releases `v0.1.0`.

## Session

Session **S26 of 26**. Run `/f26-release-gate` alone. This is the last session: when it is green the
system is handed over.
Predecessor: S25 `/f25-docs-runbooks`. Next: none — the MVP is complete.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F26, then this
file.

## Prompt

You are implementing **F26 · Release gate and restore sign-off** — the release decision, not new
functionality.

1. Read `.claude/PROTOCOL.md`, then this file. Read every session record in `.claude/sessions/` and
   every amendment in `.claude/amendments/`.
2. Run the gate below in order. Any failure stops the session: report it, do not paper over it.
3. Create only the paths under "Owned files". Do not change application code in this session; a fix
   discovered here is reported and scheduled, not made.
4. Tag the release only after every gate item passes.
5. Report in the four-section format from PROTOCOL.md.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD's success metrics are testable claims, and this is where each one is either proven or honestly
reported as unproven. It is also where the school's records stop being a project and become an
operational asset that someone has actually restored once.

## Depends on / unblocks

Depends: F24, F25. Unblocks: nothing — this closes the MVP.

## Owned files

- create `docs/release-checklist.md`
- create `CHANGELOG.md`
- create `docs/runbooks/restore-drill-log.md`

## Contract slice

### The gate (run in this order)

1. **Clean clone build** — from a scratch copy of the repo: `make install && make check`. Must pass
   with no local modifications.
2. **Contract** — `make contract` then `git diff --exit-code openapi/openapi.json
   web/src/api/generated/schema.d.ts`. No drift.
3. **Coverage** — `pytest --cov=app --cov-report=term-missing`; record the total and confirm the
   ledger, enrollment, and auth modules are at or above 80%.
4. **Migrations** — `alembic upgrade head` on an empty database, then `alembic downgrade base` if a
   downgrade is defined, then up again; the schema matches a fresh `create_all` from the models.
5. **End-to-end** — the four Playwright specs against the composed stack (F24).
6. **Backup** — run a backup, confirm the run row and the archive, then run the restore drill:
   restore into a separate path, start the API against it, and verify per-table counts and the
   ledger-summary total for a seeded year.
7. **Security** — `pytest tests/test_security.py` green; the checklist in `docs/security-checklist.md`
   has no "not proven" row, or each remaining one is listed as accepted risk with the user's name.
8. **Documentation** — `deploy.md` and `backup-restore.md` re-read against the final code; any drift
   fixed in this session is reported as a doc edit, not applied silently.

### `docs/release-checklist.md`

A table with one row per gate item: item, command, result, evidence (count, hash, screenshot path, or
test name), date, and signer. Nothing is marked pass without evidence.

### `docs/runbooks/restore-drill-log.md`

```
## Restore drill — <YYYY-MM-DD>
- Archive: <path> (sha256 <first 12>)
- Restored into: <path>
- Row counts: students N, enrollments N, ledger_entries N, grades N
- Ledger summary total for <school year>: <amount>
- Matches the source database: yes/no
- Performed by: <name>
- Duration: <minutes>
```

Future drills append new sections below; the file is append-only by convention.

### `CHANGELOG.md`

`v0.1.0` under "Added", grouped by the six PRD milestones, one line each, in the user's language (what
the school can now do), not the developer's (which module changed). A "Not implemented" section listing
the PRD's deferred items verbatim.

### Tagging

`git tag -a v0.1.0 -m "School Management System MVP"` **only** after items 1–8 pass. If the tag already
exists, stop and report — do not force it.

## Feature rules

- No code changes in this session, including "obvious" ones. Report and schedule; the user decides.
- No metric is marked pass on inspection alone; every claim cites a command's output.
- A failed item blocks the tag. A tagged release with a known-failing gate is worse than an untagged
  good one.
- Record what remains open honestly — the PRD's open questions (tuition composition, calendar shape,
  progression authority, volume, hosting) belong in the changelog's "Open" section with their current
  status.

## Tests to write

This session adds no application tests; it runs the existing ones as the gate. Each gate item's
evidence is recorded in `docs/release-checklist.md`, and a gate item without evidence is a failure.

- `make check` and the Playwright suite exit 0 from a clean clone;
- the restore drill prints per-table counts and a ledger total matching the source database;
- `tests/test_security.py` passes with no "not proven" rows left in the checklist.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && make check && cd backend && uv run pytest tests/test_security.py -q --cov=app --cov-fail-under=80"
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/web && pnpm exec playwright test"
```

Expected: both commands exit 0; the checklist has no unevidenced pass; the restore drill is recorded
with real numbers; `v0.1.0` is tagged.

## Traps

- `make check` on a clean clone often fails on a missing `.env` — confirm `.env.example` is copied in
  `make install`, or the gate fails for a reason that is not a real defect.
- Coverage thresholds can be met by an untested file being excluded; check the `term-missing` report,
  not just the number.
- The restore drill must use a **copy** of the database path, never the live one; a drill that
  overwrites production is how backups get a reputation for being dangerous.
- Playwright against a stale container tests the old build — rebuild the images as part of the gate.
- `git tag` requires the working tree clean; the reports this session writes must be committed first
  by the user, not by you.
