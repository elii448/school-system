# Feature index and execution order

26 features, 9 waves (0–8). Each row is one slash command: `.claude/commands/<command>.md`.
Read `.claude/PROTOCOL.md` first; each command file carries its own implementation prompt.

Source of truth for requirements: `.claude/prds/school-management-system.prd.md`.

## Wave map

```
W0  F01
W1  F02  F03  F04  F05  F06
W2  F07  F08  F09  F17
W3  F10  F11  F18
W4  F12  F13  F14  F15
W5  F16  F19  F22
W6  F20  F21  F23
W7  F24  F25
W8  F26
```

Wave labels group features that were designed together. **Execution is strictly serial**: one
feature per session, in numeric order, exactly as listed in `.claude/ORDER.md`. Do not run two
features in one session, and do not start the next session until the current one's acceptance
command is green and its session record is written.

## Catalog

| ID | Command | W | Depends | Ships |
|---|---|---|---|---|
| F01 | `/f01-foundation` | 0 | — | FastAPI/Next scaffold, SQLite+WAL, config, errors, money, pagination, security, audit, RBAC deps, users+sessions tables, all model/router stubs, Alembic baseline, `make check`, Docker/Caddy, OpenAPI snapshot + TS type generation |
| F02 | `/f02-auth-sessions` | 1 | F01 | Login/logout/me/change-password, session cookie, lockout, login rate limit, forced first-login password change |
| F03 | `/f03-users-roles` | 1 | F01 | Admin user CRUD, role assignment, deactivate, password reset, RBAC matrix test |
| F04 | `/f04-levels-sections` | 1 | F01 | Levels (ordinal, stage, passing grade) and sections per year+level |
| F05 | `/f05-subjects-teachers` | 1 | F01 | Subject catalogue, teacher records (no logins) |
| F06 | `/f06-school-years` | 1 | F01 | School years, single-active invariant, activation |
| F07 | `/f07-students` | 2 | F02 | Student records, search, duplicate warning, soft delete; the profile view is composed by F19 from the student, enrollment and balance endpoints |
| F08 | `/f08-fee-schedules` | 2 | F04, F06 | Fee schedules per year+level, itemised categories, copy-forward |
| F09 | `/f09-backup-restore` | 2 | F01 | Backup/restore/export CLI, checksum manifest, retention, `backup_runs`, system endpoints |
| F17 | `/f17-web-shell-auth` | 2 | F02 | Login UI, app shell, role-filtered nav, route guard, forced password change screen |
| F10 | `/f10-enrollment-core` | 3 | F06, F07, F08 | Enrollment create/list/placement/status, partial unique index, optimistic concurrency |
| F11 | `/f11-ledger-engine` | 3 | F06, F07 | Charges, payments, adjustments, gapless receipt numbers, idempotency, void by reversal, balance |
| F18 | `/f18-admin-config-ui` | 3 | F03, F04, F05, F06, F08 | Admin screens: users, years, levels, sections, subjects, teachers, fee editor |
| F12 | `/f12-enrollment-charges` | 4 | F10, F11 | Auto-post tuition on enrollment, unbilled flag and filter |
| F13 | `/f13-grades` | 4 | F10 | Bulk grade upsert per enrollment, 0–100 validation, passing threshold |
| F14 | `/f14-progression` | 4 | F06, F10 | Append-only progression/transfer decisions, enrollment coupling, next-level suggestion |
| F15 | `/f15-reports` | 4 | F10, F11 | Enrollment summary, ledger summary, adjustments log, reconciliation CSV |
| F16 | `/f16-transcripts` | 5 | F10, F13, F14 | Derived transcript across years with status at year end |
| F19 | `/f19-enrollment-desk-ui` | 5 | F10, F12 | Student search/create, enrollment desk flow, confirm panel with charges and balance, detail tabs shell |
| F22 | `/f22-system-backup-ui` | 5 | F09 | Backup status, staleness banner, run-backup, history, exports |
| F20 | `/f20-accounting-ui` | 6 | F11, F15 | Payment intake with idempotency, charges/adjustments, ledger table, reports, CSV download |
| F21 | `/f21-grades-transcript-ui` | 6 | F13, F14, F16 | Grade grid, progression panel, printable transcript |
| F23 | `/f23-security-hardening` | 6 | F02–F16 | CSRF/origin checks, cookie flags, PII leak audit, audit coverage, security checklist |
| F24 | `/f24-e2e-suite` | 7 | F17–F22 | Playwright: role logins, enroll→balance, payment→balance, grades→transcript |
| F25 | `/f25-docs-runbooks` | 7 | F21, F23 | README, deploy/backup/restore runbooks, operator guide, restore-drill log |
| F26 | `/f26-release-gate` | 8 | F24, F25 | Full gate, coverage, restore sign-off, `v0.1.0` tag, PRD metric mapping |

## Wave gate (integrator, after every wave)

1. Collect every feature report; any failure blocks the wave.
2. Review `git diff --name-only` — no path outside the wave's owned lists, no shared file touched.
3. Backend waves: `alembic revision --autogenerate` → review → one revision; commit it.
4. Regenerate `openapi/openapi.json` and `web/src/api/generated/schema.d.ts`; commit the snapshot.
5. `make check` from a clean tree; fix or return to the owning feature.
6. Commit; append what the wave enables to `docs/runbooks/operations.md` (created in F25).
7. Update the status table below.

These six steps are the integrator's closing work for a session; the feature's own acceptance is the
first half. See `.claude/ORDER.md` for the session protocol, the session-record template, and the
amendment process for changing a later feature from what a session learned.

## Status

Progress is authoritative in `.claude/sessions/` — a feature is done when its session record
exists. This table is a convenience copy; update it only if the environment allows editing files.

| ID | Status | Notes |
|---|---|---|
| F01 | pending | |
| F02 | pending | |
| F03 | pending | |
| F04 | pending | |
| F05 | pending | |
| F06 | pending | |
| F07 | pending | |
| F08 | pending | |
| F09 | pending | |
| F10 | pending | |
| F11 | pending | |
| F12 | done | S12 — auto-post on enroll, unbilled flag/filter; billing level frozen after first posting |
| F13 | done | S13 — idempotent batch upsert, remarks from the level threshold, year-spanning reads |
| F14 | done | S14 — append-only decisions, enrollment coupling, graduated guard (and the status-route bypass closed) |
| F15 | done | S15 — enrollment summary, ledger summary, adjustment log, reconciliation CSV; effective-entries totals agree with `/ledger`; CSV is BOM/CRLF with formula neutralisation |
| F16 | done | S16 — derived transcript across years; one row per enrollment, a decision-only year rendered with null placement, HALF_UP Decimal average as a JSON number, role-gated read for all three staff roles |
| F17 | done | S17 — app shell, role-filtered nav, middleware guard (cookie presence only), login 401/403/423/429, forced password rotation, anti-loop /login?expired=1, open-redirect guard |
| F18 | pending | |
| F19 | pending | |
| F20 | pending | |
| F21 | pending | |
| F22 | pending | |
| F23 | pending | |
| F24 | pending | |
| F25 | pending | |
| F26 | pending | |

## PRD milestone mapping

| PRD milestone | Features |
|---|---|
| 1 · Accounts and roles | F02, F03 |
| 2 · School year and tuition | F04, F05, F06, F08 |
| 3 · Single-record enrollment | F07, F10, F12, F19 |
| 4 · Tuition ledger | F11, F15, F20 |
| 5 · Grades, progression, transcript | F13, F14, F16, F21 |
| 6 · Data durability | F09, F22, F24, F26 |

## Consistency check

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && python3 scripts/check_features.py"
```

Verifies: IDs present and unique, dependencies exist and point to earlier waves, no cycles,
`unblocks` symmetric with `depends`, required sections non-empty in every command file, owned paths
pairwise disjoint (except declared later-wave edits of earlier stubs), no feature claims a shared
file, and every command file is listed in this catalog.
