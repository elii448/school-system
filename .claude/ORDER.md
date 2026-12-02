# Execution order

One session = one feature = one slash command. 26 features, 26 sessions, in numeric order.

This file is the authority for **when** each feature runs and **how** an earlier session may change
later ones. `.claude/PROTOCOL.md` is the authority for **how** work is done. The two are read at the
start of every session.

## The sequence

Numeric order is a valid sequential execution of the whole dependency graph: every dependency of a
feature has a lower number than the feature. Run it top to bottom. Do not skip ahead because a later
feature looks easier — the contracts are written against the state left by the previous session.

| S | Command | Feature | Finished when |
|---|---|---|---|
| S01 | `/f01-foundation` | Foundation and contract pipeline | `make check` green, contract regenerates with no diff |
| S02 | `/f02-auth-sessions` | Login and session lifecycle | login/logout/rotation tests pass |
| S03 | `/f03-users-roles` | Users and role administration | admin creates users; RBAC baseline table passes |
| S04 | `/f04-levels-sections` | Levels and sections | levels/sections CRUD tests pass |
| S05 | `/f05-subjects-teachers` | Subjects and teachers | catalogue tests pass; teachers cannot log in |
| S06 | `/f06-school-years` | School years and activation | partial unique index proven; activation atomic |
| S07 | `/f07-students` | Students | search, duplicate warning, soft delete pass |
| S08 | `/f08-fee-schedules` | Fee schedules and items | itemised totals and copy-forward pass |
| S09 | `/f09-backup-restore` | Backup, restore, exports | restore round-trip and corrupt-archive rejection pass |
| S10 | `/f10-enrollment-core` | Enrollment core | duplicate enrollment 409; placement validation passes |
| S11 | `/f11-ledger-engine` | Ledger posting engine | replay idempotent; balance equals journal sum |
| S12 | `/f12-enrollment-charges` | Enrollment → tuition auto-posting | enroll → accounting sees correct balance |
| S13 | `/f13-grades` | Grades | bulk upsert idempotent; range and threshold enforced |
| S14 | `/f14-progression` | Progression and status events | decisions couple to enrollment status as specified |
| S15 | `/f15-reports` | Reports and reconciliation exports | CSV and totals match the ledger |
| S16 | `/f16-transcripts` | Transcripts | multi-year fixture renders; partial history renders |
| S17 | `/f17-web-shell-auth` | Web shell and auth UI | role-filtered nav and guard pass |
| S18 | `/f18-admin-config-ui` | Admin configuration UI | every admin screen edits against mocks |
| S19 | `/f19-enrollment-desk-ui` | Students and enrollment desk UI | desk flow completes; confirm panel shows charges |
| S20 | `/f20-accounting-ui` | Accounting and ledger UI | double-submit produces one entry |
| S21 | `/f21-grades-transcript-ui` | Grades, progression, transcript UI | grade grid and transcript render |
| S22 | `/f22-system-backup-ui` | System and backup UI | staleness banner and run-backup pass |
| S23 | `/f23-security-hardening` | Security and audit hardening | checklist backed by passing tests |
| S24 | `/f24-e2e-suite` | End-to-end suite | four Playwright specs pass |
| S25 | `/f25-docs-runbooks` | Documentation and runbooks | a newcomer can deploy and restore from the docs |
| S26 | `/f26-release-gate` | Release gate and restore sign-off | all gates green, restore drill signed, `v0.1.0` |

Wave numbers in `FEATURES.md` remain as a grouping label (which features were designed together).
They do **not** authorise parallel execution. If you ever need to parallelise, the wave labels say
what is safe; the session order is what the contracts assume.

## Session protocol

### Before the feature

1. Read this file, then `.claude/PROTOCOL.md`, then the command file for this session.
2. Read `.claude/sessions/` — the record of what earlier sessions actually shipped.
3. Read `.claude/amendments/` — any amendment whose `target` is this feature. **An amendment
   overrides the command file** where the two disagree, and only within the amendment's stated scope.
4. If a dependency's shipped shape differs from what this file assumes, stop and report instead of
   adapting silently.

### After the feature

1. Acceptance command green.
2. Write `.claude/sessions/S<NN>-<slug>.md` (template below). This is the only progress signal — a
   session is done when its record exists.
3. Run the replan check (next section). Create amendment files if needed.
4. Run the consistency checker. It must exit 0 before the next session starts.
5. Stop. Do not start the next feature in the same session.

### Session record template

`.claude/sessions/S07-students.md`:

```markdown
# S07 · Students

- Status: done | partial | blocked
- Commands run: (the acceptance command and its result)
- Shipped: files created/edited
- Deviations from the command file: none | list
- Contract drift: did any request or response differ from the command file? (yes/no + detail)
- Downstream impact: which later features (by ID) are affected, and why
- Amendments created: A07-F10, ... or none
- Open questions for the user: none | list
- Next session ready: yes | no (and what blocks it)
```

## Replanning: changing a later feature from what this session learned

The plan is a hypothesis about how to build the system. Sessions produce facts. Amend later features
when a fact invalidates them — without letting the work grow.

### Triggers (amend)

- An earlier feature shipped a contract that differs from what a later feature's file assumes
  (field name, status code, error code, endpoint shape, table column).
- A PRD open question got answered (e.g. the accounting officer's spreadsheet shows per-unit fees, so
  F15's totals need a unit-aware column).
- A dependency's real behaviour makes a later test impossible as written.
- A later feature needs a path that a shipped feature already owns — retarget it to the shipped
  owner and say so.

### Forbidden (escalate instead)

- Adding scope beyond the PRD. New user-facing capability becomes a **new feature at the end of the
  sequence** (F27+), never an insertion.
- Reordering. Dependencies only point backwards; an amendment that would require a later feature to
  run first is rejected — escalate to the user.
- Editing a completed feature file. Corrections to shipped work are a new feature (F27+), or a bug
  fix listed under "Open questions" for the user to schedule.
- Changing a future feature's owned paths without listing the old and new path in the amendment.
- Growing the amendment beyond the stated reason.

### How

Create `.claude/amendments/A<session>-<target>.md` — never overwrite an existing one, never rewrite
the command file it targets:

```markdown
---
target: F15
from_session: S12
date: 2026-03-04
kind: contract-change | assumption-change | ownership-change | test-change
status: active | superseded
---

## Reason
One paragraph: the fact learned, with the session record that proves it.

## Contract change
Exact diff in words: which endpoint, field, status code, column, or test changes, from → to.

## Impacted paths
Paths added, removed, or retargeted.

## Tests to add or change
Concrete test names in the target feature.

## Scope check
Why this is not new scope: cite the PRD line it serves.
```

Rules:

- One amendment, one reason. If a session needs two unrelated changes, write two files.
- Amendments are append-only; to reverse one, write a new amendment with `status: superseded` and
  point at the file it replaces.
- The target feature's prompt must be read together with every active amendment before coding.
- Maximum three active amendments per target. A fourth means the target's contract was wrong — stop
  and ask the user to re-plan that feature instead of layering patches.
- `scripts/check_features.py` validates that every amendment's `target` exists and that no target
  exceeds three active amendments.

### What "learned" may not do

It may not pull work forward, add users, add fields "while we are here", or restyle completed UI. The
ledger of record for scope is the PRD's milestone table; if a session believes the PRD is wrong, that
goes in "Open questions for the user", not into code.

## Progress

There is no mutable status table. Progress is the set of files in `.claude/sessions/`:

- `S01` … `S26` existing = those sessions are complete.
- The next session to run is the lowest number without a record.
- A session record with `Status: blocked` stops the sequence; resolve it before continuing.

If the environment allows editing files (a normal checkout, not the create-only WSL path), you may
additionally append a one-line summary to `PROGRESS.md`; the session records remain authoritative.

## Consistency check

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && python3 scripts/check_features.py"
```

Exit 0 is required before every session. It verifies IDs, dependencies, numeric order, required
sections, owned-path disjointness, shared-file claims, amendment targets, and catalog coverage.
