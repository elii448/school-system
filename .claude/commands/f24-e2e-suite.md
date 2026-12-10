---
id: F24
wave: 7
session: 24
depends: [F17, F18, F19, F20, F21, F22]
unblocks: [F26]
exclusive: true
branch: feat/e2e-suite/f24
branched_from: feat/security-hardening/f23
description: "F24 · S24 End-to-end suite"
argument-hint: "[optional scope note]"
---

# F24 · End-to-end suite

## Branch

- **Branch:** `feat/e2e-suite/f24`
- **Branched from:** `feat/security-hardening/f23` — the S23 branch. Never branch from `main`,
  from an earlier feature, or from a later one.
- **PR base:** `feat/security-hardening/f23` (stacked PR). Retarget to `main` only after S23's
  PR merges.

```bash
git switch feat/security-hardening/f23
git switch -c feat/e2e-suite/f24
```

> **Guardrail — stop if S23 is not done.** Before creating the branch or editing any file,
> verify:
>
> 1. `.claude/sessions/S23-security-hardening.md` exists and its status line is `- Status: done`.
> 2. `git rev-parse --verify feat/security-hardening/f23` succeeds.
> 3. On `feat/e2e-suite/f24`, this exits 0:
>    `git merge-base --is-ancestor feat/security-hardening/f23 HEAD`.
>
> If any check fails: **do not implement this feature.** Make no commit and do not work around the
> gap — stop and flag it to the user with the failing check and the missing or partial
> S23 record. The sequence is strictly serial: S24's contract assumes the state
> S23 left behind.
>
> This feature is done only when `.claude/sessions/S24-e2e-suite.md` says `- Status: done`;
> that record is what lets S25 begin.

## Session

Session **S24 of 26**. Run `/f24-e2e-suite` alone and stop when the acceptance command is green.
Predecessor: S23 `/f23-security-hardening`. Next: S25 `/f25-docs-runbooks`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F24, then this
file.

## Prompt

You are implementing **F24 · End-to-end suite**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   application.
2. Implement the four specs exactly. Each spec asserts an outcome a human cares about, not an
   implementation detail.
3. Create or edit only the paths under "Owned files".
4. Run the "Acceptance" command against a running stack and make it pass.
5. Report in the four-section format from PROTOCOL.md. Do not commit.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

Every unit test can pass while the registrar cannot enroll a student, because the frontend and the
backend disagree about a field, a cookie, a redirect, or a role. Four end-to-end specs cover exactly
the flows the PRD's hypothesis depends on.

## Depends on / unblocks

Depends: F17–F22 (all UI). Unblocks: F26.

## Owned files

- create `web/playwright.config.ts`
- create `web/e2e/fixtures.ts`
- create `web/e2e/seed.ts`
- create `web/e2e/auth-roles.spec.ts`
- create `web/e2e/enrollment.spec.ts`
- create `web/e2e/payment.spec.ts`
- create `web/e2e/grades-transcript.spec.ts`
- create `web/e2e/README.md`

## Contract slice

### Harness

- `playwright.config.ts`: base URL from `E2E_BASE_URL` (default `http://localhost:8080`, the Caddy
  port from `docker-compose.yml`); `webServer` is **not** configured — the suite runs against an
  already-running stack so it can also be pointed at a staging machine.
- One worker, `fullyParallel: false`, retries 0 locally and 1 in CI (a retry hides flake; the report
  must show it).
- Traces, screenshots and videos retained on failure.
- `seed.ts`: idempotent setup through the API — one administrator (from `create-admin`), one
  registrar, one accounting user, one school year with three levels and fee schedules, two sections,
  and three subjects. It must be safe to run twice and must not delete anything it did not create
  (identify its rows by a `E2E-` prefix on codes and names).
- `fixtures.ts`: typed page helpers — `loginAs(page, role)`, `enrollStudent(page, data)`,
  `postPayment(page, amount)`, `readBalance(page)`.

### Spec 1 · `auth-roles.spec.ts`

- each of the three roles logs in and lands on `/dashboard`;
- the registrar's nav has Enrollment and no Accounting; accounting's nav has Accounting and no
  Enrollment; the administrator's nav has Administration with all seven children;
- navigating directly to `/admin/users` as the registrar fails closed (no user table visible; either a
  redirect or the no-access message, and the API call returns 403);
- sign out returns to `/login` and a reload of `/dashboard` redirects to login.

### Spec 2 · `enrollment.spec.ts` — **the hypothesis**

- the registrar creates a student through the desk, places them in the seeded section, and sees the
  confirmation panel with a non-zero `charges_posted` and the formatted balance;
- in a **separate browser context**, the accounting officer logs in, searches the same student, and
  sees the same balance and the tuition charge line — with no data entry by accounting anywhere in the
  test;
- enrolling the same student again in the same year shows the existing placement, not a duplicate.

### Spec 3 · `payment.spec.ts`

- accounting posts a payment; the receipt number matches `AR-\d{4}-\d{6}` and the balance decreases by
  exactly the amount;
- double-clicking the submit button produces exactly one new ledger row and one receipt number;
- voiding that payment restores the previous balance and leaves both rows visible, the original marked
  voided;
- the reconciliation CSV downloads and contains the student's row with the expected totals.

### Spec 4 · `grades-transcript.spec.ts`

- the registrar enters three grades, saves, and reloads to see them persisted;
- an out-of-range grade is rejected inline before saving;
- recording a promotion marks the enrollment completed and shows it in the status timeline;
- the transcript shows the year with its subjects, average and decision, and the overall status badge.

## Feature rules

- No `page.waitForTimeout`. Wait on locators and network responses.
- No CSS-class selectors; use roles, labels and visible text (`getByRole`, `getByLabel`).
- Each spec is independent: its own test data (unique student number via the `E2E-` prefix and a
  timestamp), no ordering dependency between files.
- No mocking. These run against the real stack.
- A failing spec must leave a trace and a screenshot; that is the whole debugging value.

## Tests to write

The four spec files above. `web/e2e/README.md` documents: how to start the stack, how to seed, how to
run (`pnpm exec playwright test`), how to view a trace, and that a red spec blocks S25.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && docker compose up -d && sleep 20 && cd web && pnpm exec playwright install --with-deps chromium && pnpm exec playwright test"
```

Expected: all four specs pass against the composed stack; artifacts exist for any failure.

## Traps

- The session cookie is `SameSite=Lax`; Playwright contexts are separate browsers, so each role needs
  its own `browser.newContext()` — do not reuse a page and clear cookies by hand.
- Caddy must proxy `/api/*` before the SPA catch-all, or the browser receives HTML for API calls and
  every assertion fails with a confusing message.
- The seed must create the school year *before* any enrollment and activate it, or the desk has no
  default year.
- A double-click test must click twice faster than the first request completes; use
  `Promise.all([button.click(), button.click()])` on a deliberately slow route, then assert one row.
- Playwright's trace viewer needs `trace: "retain-on-failure"` and `outputDir` under `web/test-results`,
  which must be gitignored.
