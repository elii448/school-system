# S17 · Web shell, auth UI and role navigation

- Status: done
- Branch: `feat/web-shell-auth/f17`, created from `feat/transcripts/f16` (guard verified before any
  edit: `.claude/sessions/S16-transcripts.md` says `- Status: done`, `git rev-parse --verify
  feat/transcripts/f16` succeeds, `git merge-base --is-ancestor feat/transcripts/f16 HEAD` exits 0
  on the new branch, and no active amendment targets F17 — the five present are `A01-F03`,
  `A01-F23`, `A01-F25`, `A02-F23`, `A11-F12`). PR base is `feat/transcripts/f16`, stacked.
- Size tier: **large** (`orch-add-feature`: 14 owned paths — more than the 2–5 of `standard` — one
  cross-cutting seam of middleware + route-group layout + session hook + nav + two forms, but no new
  dependency and no open design question). Phases run: 0 → 1 → 2 → 4 → 5 → 6; Gate 1 pre-approved by
  the user ("let the planner finish, I am pre approving it"), Gate 2 pre-authorised in the same
  request ("commit, push, and create a PR") and still presented before committing.
- Commands run:
  - `pnpm typecheck` → **0**; `pnpm lint` (`eslint .`) → **0**.
  - `pnpm vitest run tests/login.test.tsx tests/nav.test.tsx tests/guard.test.tsx` → **28 failed,
    7 passed** first (RED). Every failure was behavioural (`expected undefined to be truthy`, a role
    present that the role may not see, `Unable to find role="alert"`, no rotation form) — not an
    import or transform error. The 7 passes are vacuous by construction: the pass-through cases a
    no-op guard satisfies.
  - … then **35 passed** after the implementation, with the one failure in *my own test*, not the
    code: I had asserted the administrator sees `/enrollment` and `/accounting`. The contract's
    `NAV` table restricts those to `registrar` and `accounting` respectively, so the table — not the
    role name — is authoritative; the test was corrected and an assertion added that the
    administrator does *not* get either link.
  - … then **42 passed** after the review fixes, and **44 passed** final (the extraction of
    `shouldRedirectToLogin` added two cases).
  - `pnpm build` (`next build`) → **0**: `/` unchanged, `/dashboard` static, `/login` dynamic (it
    reads `searchParams`), middleware 25.9 kB, no route-group collision and no Suspense bailout.
    `scripts/check.sh` never runs `next build`, so this was run by hand.
  - `pnpm vitest run tests/api-client.test.ts tests/format.test.ts` (regression on the shared
    transport and formatter) → **16 passed**.
  - Mutation checks (4/4 killed): removing the `visibleNav` filter → 4 nav tests fail; removing the
    middleware cookie check → the unauthenticated-redirect test fails; reverting `safeNext` to the
    literal-only blacklist → the three control-character tests fail; removing the single-shot 401
    predicate → `shouldRedirectToLogin` fails. **The first attempt at the 401 mutation survived** —
    see Review below.
  - `python3 scripts/check_features.py` → PASS.
- Shipped:
  - `web/src/lib/nav.ts` — `NavItem`, the deeply frozen `NAV` table (13 routes), and
    `visibleNav(role, items = NAV)`, filtered recursively and in table order.
  - `web/src/lib/session.ts` — `Role`, `Session`, `AuthUser`, `LoginResponse`, `SESSION_COOKIE_NAME`,
    `SESSION_EXPIRED_PATH`, `shouldRedirectToLogin`, and `useSession()` over `GET /api/v1/auth/me`
    with `queryKeys.session()`. A 401 removes the cached session, marks itself done, and replaces
    with `/login?expired=1`.
  - `web/src/middleware.ts` — Edge guard. Cookie **presence only**, never decoded or trusted;
    `Response.redirect(…, 307)`; public paths `/login`, `/`, `/api/*`, `/_next/*` and an asset
    extension allow-list; `config.matcher` excludes the API and `_next` assets with a real path
    boundary.
  - `web/src/components/auth/LoginForm.tsx` — 200 (`setQueryData` then `router.replace`), 401
    (one generic sentence), 403 `password_change_required` (ticket in component state only), 423
    (lock with the remaining minutes), 429; `safeNext` open-redirect guard; submit disabled while
    pending.
  - `web/src/components/auth/RotatePasswordForm.tsx` — temporary/new/confirm, client-side 12-char
    floor using the server's own message, confirmation match, posts the ticket, returns to the login
    form with the success message; a lost ticket says so and offers the way back.
  - `web/src/components/layout/AppShell.tsx`, `RoleNav.tsx`, `UserMenu.tsx` — `<nav>` + one `<main>`,
    `aria-current="page"` on leaves only, a `<md` disclosure, name/role/sign-out.
  - `web/src/app/(app)/layout.tsx`, `(app)/dashboard/page.tsx`, `(auth)/login/page.tsx` — the session
    gate (skeleton, failure state, or shell), the dashboard placeholder, and the centred login card
    with the school name. `/` (`app/page.tsx`) was **not** touched.
  - `web/tests/login.test.tsx`, `nav.test.tsx`, `guard.test.tsx` — 44 tests, seven of them
    adversarial (see Review).
- Deviations from the command file:
  - **A 401 goes to `/login?expired=1`, not `/login`, and middleware lets that one path through with
    a cookie.** The literal contract loops forever: middleware sends any cookie-bearing request on
    `/login` to `/dashboard`, the layout 401s, and the hook replaces back to `/login`. The flag is
    static and carries no secret; the rotation ticket, which does, never travels in the URL. The
    login page reads it and shows "Your session expired. Sign in again."
  - **`visibleNav` takes an optional second argument** (`items = NAV`) so the recursion can be
    tested on a tree where the parent is visible and only one child is. The shipped table cannot
    prove recursion: no parent is visible to a role that cannot see all of its children. The
    one-argument call and its result are unchanged.
  - **`shouldRedirectToLogin(error, alreadyRedirected)` is exported** from `lib/session.ts`. The
    end-to-end test cannot produce a second 401 for the same mount — clearing the cache detaches the
    query — so the guard itself had to become assertable; see Review.
  - **`Session`/`Role` are declared locally**, as the contract specifies. `openapi/openapi.json` and
    `web/src/api/generated/schema.d.ts` are F01-era artefacts containing only `/health`, so there is
    no generated auth type to consume; regeneration is the wave integrator's step (PROTOCOL
    "Contract").
  - **`setQueryData` fills `last_login_at: null`.** `/auth/login` returns `AuthUser`, which has no
    `last_login_at`; filling it makes the cached value a complete `Session`, so the shell renders
    without a skeleton flash and the next `/auth/me` refetch supplies the real timestamp.
  - **Middleware returns `Response.redirect`, not `NextResponse.redirect`.** Identical Edge result
    (307 + absolute `Location`), but it keeps `next/server` out of the module's runtime import graph,
    which is what makes the guard importable under jsdom without a mock. `config.matcher` was added
    (the contract is silent); the in-code predicate stays authoritative.
  - **The static-asset rule is an extension allow-list, not "the last segment has a dot".** A future
    route named `/students.json` must not be mistaken for an asset and skip the guard. The matcher
    uses `api(?:/|$)` for the same reason: `(?!api|…)` would let `/apidocs` bypass the guard
    entirely.
  - **The login surface never echoes a server `detail`** outside the 423 lock message. F02 answers
    `403 account_inactive` before the password check, so echoing its detail ("This account is not
    active") would confirm that an email exists; the generic sentence is shown instead.
  - **`isError` excludes a 401** — being signed out is a redirect in progress, not an error — and
    `(app)/layout.tsx` renders a failure state with a "Try again" action for every real failure.
    Without it, a 500 from `/auth/me` rendered a permanent blank page (`retry: false` everywhere and
    no refetch on focus).
  - **The administrator sees four top-level links, not six.** The contract's test list says
    "administrator has all", but its `NAV` table restricts `/enrollment` to `registrar` and
    `/accounting` to `accounting`. The table is the concrete spec, so "all" means all the table
    grants, and the test now also asserts the two links are *absent*.
  - **Contract artefacts not regenerated** and no alembic revision — both are the integrator's step;
    no shared file was touched.
  - **No TDD checkpoint commits.** PROTOCOL's "Git" section forbids a feature session from
    committing, so the slice lands as one conventional commit after Gate 2, with the RED/GREEN
    evidence in this record.
- Contract drift: **no endpoint, field, status code or ordering was added, removed or renamed.** The
  frontend consumes F02's API exactly as shipped (`/auth/login`, `/auth/logout`, `/auth/me`,
  `/auth/change-password`; codes `invalid_credentials`, `password_change_required`,
  `account_inactive`, `account_locked`, `too_many_requests`, `invalid_rotation_ticket`; top-level
  `rotation_ticket` and `retry_after_seconds`). The local `Session` type matches `MeResponse`
  field-for-field.
- Review: `code-reviewer` → **0 CRITICAL / 0 HIGH, 2 MEDIUM, 3 LOW, 1 INFO**; `security-reviewer` →
  **0 CRITICAL, 1 HIGH, 1 MEDIUM, 2 LOW**. Everything is fixed except the one inherited from F02:
  - security HIGH (fixed): `safeNext` was bypassable with a control character — the URL parser
    deletes tab/newline/CR, so `?next=/%09/evil.example` reached `router.replace("/\t/evil.example")`,
    which Next resolves to protocol-relative `https://evil.example`. `<Link>` refuses that; `replace`
    does not. The guard now rejects control/whitespace/backslash code points **and** compares the
    resolved origin a second time, and three control-character payloads plus a repeated-parameter
    payload are in the suite.
  - code MEDIUM (fixed): a repeated `?next=` arrives as `string[]`, so `raw.startsWith` threw after a
    *successful* login, surfacing as "Sign in failed" while the cookie had been set. The page
    normalises the parameter and the guard rejects non-strings; covered by a test.
  - code MEDIUM (fixed): the app layout discarded `isError` → blank page on any non-401 failure. Now
    a failure state with a "Try again" action, and 401 is not counted as an error.
  - code LOW (fixed): the "redirects only once" test could not fail — mutation-verified: removing the
    guard left it green. The rule was extracted as `shouldRedirectToLogin` and is now asserted
    directly; the mutation now kills it.
  - code LOW (fixed): the pending-state test raced an 80 ms MSW delay. It now holds the response open
    with a deferred and releases it after the assertion.
  - code LOW (fixed): sign-out navigated even when `/auth/logout` failed, which left the httpOnly
    cookie live and bounced the user back to the dashboard, silently. It now stays put and says so.
  - security LOW (fixed): `STATIC_ASSET` treated any dotted path as public and the matcher exempted
    any path starting with `api`. Both are now bounded; two tests pin them.
  - security LOW (fixed): non-401 login failures echoed the server's `detail` (an existence oracle
    via `account_inactive`/423). Generic message now.
  - security MEDIUM (not fixed here, inherited): F02 answers `403 account_inactive` and `423
    account_locked` **before** verifying the password, so both are account-existence oracles
    (`login_max_failures` 5, 10 attempts/min/IP). The fix belongs in `auth_service.py`, not in this
    feature's display layer; recorded as an open question for F23.
  - INFO (recorded): the `/login?expired=1` deviation above, and the fact that an authenticated user
    can now view that page.
  - Both reviewers confirmed: the rotation ticket exists only in component state (never URL, storage,
    logs); the cookie is never decoded client-side; `visibleNav` is used only to render links and
    decides nothing; `full_name`/`role` are rendered as escaped JSX text; no new dependency; no
    secret or real PII in the fixtures.
- Downstream impact:
  - **F18–F22** build their pages under `(app)/` and render inside `AppShell`; they add links to
    `lib/nav.ts` only if a route is missing, and must not add client-side role gates — the API stays
    the authority.
  - **F24** (e2e) logs in as each of the three roles: the nav assertions are in
    `web/tests/nav.test.tsx`, and the login page is `/login?next=<path>` with an open-redirect guard
    that falls back to `/dashboard`.
  - **F23** (hardening) should own the F02 enumeration oracle, and should re-confirm that no page
    added in F18–F22 is protected *only* by a hidden link.
  - The `/login?expired=1` contract of `useSession` is what stops a revoked cookie from looping; a
    later change to the middleware's `/login` rule must keep the `expired` exception.
- Amendments created: none. Nothing learned here invalidates a later feature's contract.
- Open questions for the user:
  1. Should F23 make `auth_service.login` verify the password before answering 403/423 (or return
     one uniform 401 with a constant-time delay)? Today both statuses confirm that an account exists.
  2. F02's rotation ticket stays replayable for its full 600 s while `must_change_password` is true.
     Is that acceptable (it still requires the current password), or should it be single-use?
  3. Should an authenticated user be able to view `/login` at all? Today the guard sends a
     cookie-bearing `/login` to `/dashboard`, and only `/login?expired=1` is reachable.
- Next session ready: yes — S18 `/f18-admin-config-ui`.
