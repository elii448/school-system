---
id: F22
wave: 5
session: 22
depends: [F09]
unblocks: [F24]
exclusive: true
description: "F22 · S22 System and backup UI"
argument-hint: "[optional scope note]"
---

# F22 · System and backup UI

## Session

Session **S22 of 26**. Run `/f22-system-backup-ui` alone and stop when the acceptance command is
green. Predecessor: S21 `/f21-grades-transcript-ui`. Next: S23 `/f23-security-hardening`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F22, then this
file.

## Prompt

You are implementing **F22 · System and backup UI**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   dependencies named below.
2. Implement the contract in "Contract slice" exactly. If something is missing or contradicts the
   PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Readable dependencies: `web/src/lib/*`, `web/src/api/generated/schema.d.ts`,
`web/src/components/admin/DataTable.tsx` (F18), the backend schema `app/schemas/system.py` (F09).

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The PRD's problem statement is that the school has **no backup** and may already have lost the legacy
records. A backup that runs silently and fails silently is the same as no backup. This screen exists so
a school administrator can see, without reading logs, whether the records are actually protected.

## Depends on / unblocks

Depends: F09. Unblocks: F24.

## Owned files

- create `web/src/app/(app)/admin/system/page.tsx`
- create `web/src/components/system/BackupStatus.tsx`
- create `web/src/components/system/BackupHistory.tsx`
- create `web/src/components/system/RunBackupButton.tsx`
- create `web/tests/system.test.tsx`

## Contract slice

### `/admin/system`

`BackupStatus` reads `GET /api/v1/system/status`:

- a large state card: **Protected** (green, last backup < 24 h) or **Needs attention** (amber,
  `is_stale: true`) with the age in human words ("Last backup 3 days ago");
- never backed up → red card with the sentence "This school's records are not being backed up." and a
  prominent run-backup button;
- secondary line: app version, database path, backup count, currency.

`RunBackupButton` posts `POST /api/v1/system/backups/run` and shows: idle → running (spinner, disabled)
→ success (archive name, size, sha256 shortened to 12 chars + "copied to clipboard") → failure
(the server's error text, plus "Try again"). It is disabled while pending and for 5 s after success to
discourage double runs.

`BackupHistory` paginates `GET /api/v1/system/backups`: started, duration, status badge, size, sha256
(truncated with a copy button), trigger. A `failed` row expands to show the error.

Footer note, in the administrator's language: "Backups are stored on this machine. Copy them to another
drive — the school's records must survive this computer." — because off-machine copy is the documented
operator step (F25), not something the app can verify.

## Feature rules

- No restore button. Restore is a documented command-line procedure (F25); offering it in a web UI
  would let a tired person destroy the database.
- Never show a backup as successful unless the API reported `status: "success"`.
- No archive deletion from the UI.
- The staleness wording must stay factual ("no backup in 24 h"), not reassuring.

## Tests to write

`web/tests/system.test.tsx` (MSW):

- status with a recent backup renders "Protected" and the age;
- `is_stale: true` renders "Needs attention" with the amber styling hook;
- no backup ever → the red card and the exact sentence;
- run backup: pending state disables the button, success shows the archive name and sha256, failure
  shows the server error;
- the button is disabled for 5 s after success (fake timers);
- history renders a `failed` row that expands to the error text;
- the footer warns about copying backups off the machine;
- a 403 renders the no-access message.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/web && pnpm typecheck && pnpm vitest run tests/system.test.tsx"
```

Expected: typecheck clean; all system tests pass.

## Traps

- `is_stale` is computed by the server; do not recompute "24 h" in the client or the two will
  disagree during a DST-free but clock-skewed session.
- Formatting the age must use the server's `last_backup_age_hours` when present and fall back to the
  timestamp — a missing timestamp with a non-null age is possible right after a run.
- The clipboard API needs a fallback for non-secure contexts; wrap it and show the full value in a
  tooltip when copying is unavailable.
- `POST /system/backups/run` is synchronous and can take seconds on a large database; keep the query
  cache consistent by invalidating both status and history on success.
- Do not add a "download backup" link — the archives are server-local paths and exposing them is a
  data-leak path.
