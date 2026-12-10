---
id: F23
wave: 6
session: 23
depends: [F02, F03, F04, F05, F06, F07, F08, F09, F10, F11, F12, F13, F14, F15, F16]
unblocks: [F25]
exclusive: false
branch: feat/security-hardening/f23
branched_from: feat/system-backup-ui/f22
description: "F23 · S23 Security and audit hardening"
argument-hint: "[optional scope note]"
---

# F23 · Security and audit hardening

## Branch

- **Branch:** `feat/security-hardening/f23`
- **Branched from:** `feat/system-backup-ui/f22` — the S22 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/system-backup-ui/f22` (stacked PR). Retarget to `main` only after S22's
  PR merges.

```bash
git switch feat/system-backup-ui/f22
git switch -c feat/security-hardening/f23
```

> **Guardrail — stop if S22 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S22-system-backup-ui.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/system-backup-ui/f22` succeeds.
> 3. On `feat/security-hardening/f23`, this exits 0:
>    `git merge-base --is-ancestor feat/system-backup-ui/f22 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S22 record. The sequence is strictly serial: S23's contract assumes the state
> S22 left behind.
>
> This feature is done only when `.claude/sessions/S23-security-hardening.md` says `- Status: done`;
> that record is what lets S24 begin.

## Session

Session **S23 of 26**. Run `/f23-security-hardening` alone and stop when the acceptance command is
green. Predecessor: S22 `/f22-system-backup-ui`. Next: S24 `/f24-e2e-suite`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F23, then this
file.

## Prompt

You are implementing **F23 · Security and audit hardening** — a review pass with teeth, not a feature.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the backend application,
   its tests, and this feature's own files.
2. This is the **only** feature allowed to edit files owned by other features. Every such edit must be
   minimal, justified by a failing claim below, and listed individually in the report. Do not
   refactor, rename, or reformat anything.
3. Produce `tests/test_security.py` that proves each claim, and `docs/security-checklist.md` that maps
   each claim to its test.
4. Run the "Acceptance" command and make it pass.
5. Report in the four-section format from PROTOCOL.md: every file you touched outside your own, with
   the one-line reason. Do not commit.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

This system replaces hand reconciliation for a school that has no technical staff. The realistic
threat is not a sophisticated attacker: it is a shared computer at the registrar's desk, a leaked
password, and a person able to change a grade or delete a payment without a trace. The invariant that
protects the school is the audit trail and the role boundary.

## Depends on / unblocks

Depends: F02–F16 (every backend feature). Unblocks: F25.

## Owned files

- create `backend/tests/test_security.py`
- create `docs/security-checklist.md`
- edit (only if a claim below fails) any file under `backend/app/` or `backend/tests/`, each one
  reported individually with its reason.

Because this feature is deliberately non-exclusive, it is excluded from the owned-path disjointness
check. It is the only feature with `exclusive: false`.

## Contract slice

Ten claims. Each must be proven by a named test in `tests/test_security.py`.

1. **Mutation guard.** Every `POST`/`PATCH`/`PUT`/`DELETE` route under `/api/v1` rejects a request that
   lacks both `X-Requested-With: XMLHttpRequest` and a valid same-origin `Origin` header, with 403
   `code:"csrf_guard"`. Test by iterating `app.routes` and sending a cookie-authenticated request with
   neither header.
2. **Cookie flags.** The login `Set-Cookie` carries `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure`
   when `environment=production`.
3. **Session fixation.** The token before login and the token after login differ; logging in twice
   yields two rows and revoking one leaves the other valid; password change revokes all.
4. **Password storage.** `users.password_hash` starts with `$argon2`; no response body anywhere
   contains the substring `password_hash` or a stored hash (scan every `GET` in a seeded fixture).
5. **RBAC completeness.** Extend the wave-1 matrix (F03's file may be edited) to **every** route:
   a table built from `app.routes` plus each role, asserting 200/201/204 for the documented roles and
   403 for every other authenticated role, 401 anonymous. A route with no `require_role` dependency
   fails the test.
6. **Audit coverage.** For one representative mutation of every module (user, year, level, section,
   subject, teacher, fee schedule, student, enrollment, ledger post, ledger void, grade, status event,
   backup run), exactly one `audit_log` row is written with the correct actor and entity id.
7. **No destructive ledger path.** A source scan asserts no `UPDATE`/`DELETE` statement targets
   `ledger_entries` anywhere in `app/`, so the append-only invariant cannot be broken by a later
   refactor.
8. **Injection and enumeration.** Search parameters containing `'`, `%`, `_`, `" OR 1=1 --` return an
   empty result set or a 422, never a 500 and never extra rows; an unknown id returns 404 rather than
   leaking existence through a different status code for another role.
9. **Rate limiting.** 11 failed logins from one IP in a minute → 429, and the account is not locked by
   rate-limit traffic alone (the lockout counter is separate).
10. **Secrets.** No secret literal in tracked source: `tests/test_security.py` scans `app/` and
    `backend/.env.example` for `secret_key` values that are not placeholders, and asserts settings come
    from the environment.

Rules for edits in this feature:

## Feature rules

- Fix only what a failing claim proves. One edit, one reason, listed in the report.
- Never change a contract (status code, field name, path) to make a test pass. Fix the guard, not the
  contract. If a genuine contract bug is found, stop and report it — the user schedules it.
- Prefer adding a dependency or a middleware over rewriting a handler.
- If the CSRF guard is missing app-wide, add it once in `main.py` (a shared file). That is the single
  justified shared-file edit of this feature; report it prominently.

## Tests to write

`backend/tests/test_security.py` — one test per claim above, each named
`test_claim_<n>_<slug>`, plus a module docstring listing the ten claims so the checklist and the tests
cannot drift.

`docs/security-checklist.md`:

```markdown
# Security checklist
| # | Claim | Test | Status | Notes |
|---|-------|------|--------|-------|
| 1 | Mutation guard ... | test_claim_1_mutation_guard | pass | added CSRF middleware in main.py |
```

Every row cites its test. A claim that cannot be proven is stated as "not proven" with the reason —
never marked pass without a test.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_security.py -q && cd ../ && make check"
```

Expected: security tests pass and the full `make check` stays green — proving the hardening edits did
not break another feature.

## Traps

- The CSRF guard test must authenticate the *cookie*, not the route's role, or a 403 from RBAC masks a
  missing guard.
- `app.routes` includes `/openapi.json`, `/docs`, and `/redoc`; either disable them in production or
  exclude them explicitly with a comment.
- Auditing a void writes one row for the void action; the mirrored ledger entry is not a second user
  action — assert exactly one.
- Scanning source for `DELETE FROM ledger_entries` must tolerate the string inside comments and this
  test itself.
- The RBAC sweep will find routes F01 left public by accident; fixing them is in scope, changing their
  paths is not.
