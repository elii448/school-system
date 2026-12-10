---
id: F25
wave: 7
session: 25
depends: [F21, F23]
unblocks: [F26]
exclusive: true
branch: feat/docs-runbooks/f25
branched_from: feat/e2e-suite/f24
description: "F25 · S25 Documentation, runbooks and handover"
argument-hint: "[optional scope note]"
---

# F25 · Documentation, runbooks and handover

## Branch

- **Branch:** `feat/docs-runbooks/f25`
- **Branched from:** `feat/e2e-suite/f24` — the S24 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/e2e-suite/f24` (stacked PR). Retarget to `main` only after S24's
  PR merges.

```bash
git switch feat/e2e-suite/f24
git switch -c feat/docs-runbooks/f25
```

> **Guardrail — stop if S24 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S24-e2e-suite.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/e2e-suite/f24` succeeds.
> 3. On `feat/docs-runbooks/f25`, this exits 0:
>    `git merge-base --is-ancestor feat/e2e-suite/f24 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S24 record. The sequence is strictly serial: S25's contract assumes the state
> S24 left behind.
>
> This feature is done only when `.claude/sessions/S25-docs-runbooks.md` says `- Status: done`;
> that record is what lets S26 begin.

## Session

Session **S25 of 26**. Run `/f25-docs-runbooks` alone and stop when the acceptance command is green.
Predecessor: S24 `/f24-e2e-suite`. Next: S26 `/f26-release-gate`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F25, then this
file.

## Prompt

You are implementing **F25 · Documentation, runbooks and handover**.

1. Read `.claude/PROTOCOL.md`, then this file. Read the whole application and every session record in
   `.claude/sessions/` before writing — the docs must describe what actually shipped.
2. Write the documents below. Every command must be one you have run or verified against the repo;
   every path must exist.
3. Create or edit only the paths under "Owned files".
4. Run the "Acceptance" verification and make it pass.
5. Report in the four-section format from PROTOCOL.md. Do not commit.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD's top risk: "Low technical capacity in the community leaves the system unmaintainable after
handover." The code is not the handover — these documents are. The registrar and accounting officer
must be able to run their day without calling a developer, and whoever takes over the machine must be
able to restore it from a backup without reading source code.

## Depends on / unblocks

Depends: F21, F23. Unblocks: F26.

## Owned files

- create `README.md`
- create `docs/operator-guide.md`
- create `docs/runbooks/deploy.md`
- create `docs/runbooks/backup-restore.md`
- create `docs/runbooks/operations.md`
- create `docs/runbooks/troubleshooting.md`
- create `docs/adr/0002-sqlite-single-writer.md`

## Contract slice

### `README.md`

What the system is (one paragraph from the PRD problem), who uses it (three roles), the stack, the
five commands that matter (`make install`, `make dev`, `make check`, backup, restore), a link to every
runbook, and the repo layout in one table. No badges, no marketing.

### `docs/operator-guide.md` — for the registrar and accounting officer

Written for a person, not a developer:

- enrolling a student on enrollment day (what to type, what the confirm panel means, what "unbilled"
  means and who to tell);
- recording a payment and reading a balance, including what "Credit" means;
- entering grades and recording a promotion;
- opening a new school year and setting tuition (for the administrator);
- printing a transcript;
- **what to do when the system is down on an enrollment day** — the paper fallback: use the CSV export,
  record enrollments on paper, enter them when the system returns, and never create a second active
  enrollment.

Each task is a numbered list of clicks with the exact labels from the UI. Screenshots are not required;
labels are.

### `docs/runbooks/deploy.md`

Prerequisites (Docker, a machine with a UPS, a second disk), first install step by step, `.env`
production settings, `alembic upgrade head`, the Caddy origin, creating the first administrator,
activating the first school year, and the upgrade procedure (backup → pull → migrate → restart →
verify). Includes the exact commands and the expected output of each.

### `docs/runbooks/backup-restore.md`

- how the nightly backup runs and where files land;
- the **off-machine copy** step (the operator's responsibility) with two concrete options;
- the restore procedure: stop the service, run `python -m app.cli restore --archive ... --yes`, start
  the service, verify counts and the balance report;
- what a successful restore looks like (the printed per-table counts);
- the restore-drill schedule: once per school year, recorded in `restore-drill-log.md` (F26).

### `docs/runbooks/operations.md`

Day-to-day: start/stop, reading `/system/status`, what "Needs attention" means, log locations, disk
space, rotating backups, and the list of waves/features shipped (the session records condensed).

### `docs/runbooks/troubleshooting.md`

Table of symptom → likely cause → action: "database is locked", "cannot log in / account locked",
"backup failing", "disk full", "page shows no access", "student not found in search", "receipt number
skipped". Each with a command or a UI path.

### `docs/adr/0002-sqlite-single-writer.md`

Why SQLite, the single-writer constraint, the expected volume (the PRD's unknown, stated as an
assumption), and the exact conditions under which the team must migrate to PostgreSQL — so a future
maintainer does not have to rediscover it.

## Feature rules

- Every command is copy-pasteable and was run at least once during this session. If a command cannot
  be verified, label it "unverified" explicitly.
- No documentation of unbuilt features. The PRD's deferred items (attendance, report cards, payments
  online, portals, SMS) get one "Not implemented" section with a pointer to the PRD.
- The operator guide never mentions SQL, Python, or Docker unless the task requires it.
- Keep every runbook under 150 lines; longer means it is really two documents.

## Tests to write

Documentation has no test suite. Verification is the acceptance command plus this checklist, recorded
in the session report:

- every command in `docs/runbooks/*.md` was executed once on this machine, or is labelled
  "unverified";
- every path mentioned in a runbook exists in the repository;
- `README.md` links resolve to real files;
- `deploy.md` was followed end to end on a scratch checkout and the outcome recorded.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && ls README.md docs/operator-guide.md docs/runbooks/*.md docs/adr/0002-sqlite-single-writer.md && grep -c 'wsl.exe\|docker compose\|python -m app.cli' docs/runbooks/*.md"
```

Plus a manual check: follow `deploy.md` on a clean checkout in a scratch directory and record in the
report whether it worked first time. If it did not, fix the document, not the reader.

## Traps

- A runbook that says "run the tests" without the exact command is not a runbook.
- Paths drift: verify every `./data`, `backend/`, `web/` reference against the real tree.
- The restore procedure must include deleting `-wal`/`-shm` siblings; a restore that leaves them
  silently returns old data.
- Do not document environment variables that `config.py` does not read.
- The operator guide's paper-fallback section is not optional — the PRD lists "no fallback" as an open
  operational risk.
