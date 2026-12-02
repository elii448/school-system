---
id: F02
wave: 1
depends: [F01]
unblocks: [F07, F17, F23]
exclusive: true
description: "F02 · W1 Login and session lifecycle"
argument-hint: "[optional scope note]"
---

# F02 · Login and session lifecycle

## Session

Session **S02 of 26**. Run `/f02-auth-sessions` alone and stop when the acceptance command is
green. Predecessor: S01 `/f01-foundation`. Next: S03 `/f03-users-roles`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F02, then
this file.

## Prompt

You are implementing **F02 · Login and session lifecycle**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   kernel modules named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Kernel modules you may read: `app/database.py`, `app/security.py`, `app/errors.py`, `app/audit.py`,
`app/permissions.py`, `app/dependencies.py`, `app/models/user.py`, `app/models/session.py`,
`app/models/audit_log.py`, `tests/conftest.py`.

This feature is the only one that writes sessions. Every later feature authenticates through the
dependency F01 provided; do not reimplement authentication elsewhere.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 1. Three people — registrar, accounting officer, administrator — each get one account
and see only their own work. Every record and every ledger entry must be attributable to a named
person, which starts with a reliable login.

## Depends on / unblocks

Depends: F01. Unblocks: F07, F17, F23.

## Owned files

- edit `backend/app/routers/auth.py` (stub created by F01)
- create `backend/app/schemas/auth.py`
- create `backend/app/services/auth_service.py`
- create `backend/tests/test_auth.py`
- create `backend/tests/test_lockout.py`

## Contract slice

### Endpoints (all under `/api/v1`, router prefix `/auth`)

```
POST /auth/login
  body: {email, password}
  200  {user: {id, email, full_name, role, must_change_password}} + Set-Cookie sms_session
  401  invalid credentials — generic detail, never reveals whether the email exists
  403  {type, title, status:403, detail, code:"password_change_required", rotation_ticket:"..."}
  423  account locked — problem+json with `retry_after_seconds`
  429  login rate limit exceeded

POST /auth/logout
  204, revokes the current session row, clears the cookie
  requires: bare get_current_user (a rotation ticket is NOT accepted here)

GET /auth/me
  200  {id, email, full_name, role, must_change_password, last_login_at}
  requires: bare get_current_user

POST /auth/change-password
  body: {current_password, new_password, rotation_ticket?: string}
  204, sets must_change_password=false, revokes every other session of that user
  400  current password wrong
  422  new password fails policy (min 12 chars, not equal to current)
  Auth: session cookie OR a valid rotation ticket
```

### Login sequence (all inside one transaction)

1. Normalise the email (trim, lowercase) and look the user up.
2. Unknown email → run an Argon2 verify against a dummy hash anyway (constant-time behaviour), then
   401.
3. `is_active = false` → 403 (do not leak credentials validity).
4. `locked_until` in the future → 423 with the remaining seconds, no password check.
5. Wrong password → increment `failed_attempts`; when it reaches `login_max_failures` set
   `locked_until = now + login_lockout_minutes`; write `audit` `auth.login_failed`; return 401 (423 on
   the attempt that trips the lock).
6. Correct password, but `must_change_password` → **create no session**, mint a rotation ticket
   (below), audit `auth.rotation_required`, return 403 with `code:"password_change_required"` and the
   ticket as an extension field.
7. Correct password and no rotation needed → reset `failed_attempts`, set `last_login_at`, create the
   session, audit `auth.login`, return the user with the cookie set.

### Session

- Token: `secrets.token_urlsafe(32)`; store only `sha256(token)` in `sessions.token_hash`.
- Cookie: name from settings, `httponly=True`, `samesite="lax"`, `path="/"`, `secure` from settings,
  `max_age = session_ttl_hours * 3600`.
- One session row per login, plus `ip` and `user_agent` from the request.
- Logout revokes only the presented session. Password change revokes all sessions of the user.
- Expired (`expires_at <= now`) or revoked sessions never authenticate.

### Rotation ticket

- stdlib only (`hmac`, `hashlib`, `base64`, `json`, `time`) — no new dependency.
- Payload `{"uid": <int>, "exp": <unix ts>, "purpose": "password_change"}`, signed with
  `settings.secret_key` using HMAC-SHA256, encoded `base64url(payload).base64url(sig)`.
- Valid for 10 minutes, single use is not required, rejected if the signature is invalid, expired, or
  the purpose differs.
- `change-password` accepts the ticket only when `must_change_password` is still true.

### Login rate limit

In-process sliding window in `auth_service` (no new dependency — `slowapi` is not installed and
`pyproject.toml` is a shared file):
`deque` of timestamps keyed by client IP, max 10 attempts per 60 s, thread-safe with a `threading.Lock`.
Exceeding it → 429. Document in a module docstring that this is per-worker and therefore adequate
because the API runs with a single uvicorn worker.

### Audit

`auth.login`, `auth.logout`, `auth.login_failed`, `auth.rotation_required`, `auth.password_changed`.
Never store the password or the token in `before_json`/`after_json`.

## Feature rules

- `must_change_password` users cannot obtain a session at all — the only path forward is the rotation
  ticket plus `change-password`, then a normal login.
- A password reset performed by an administrator (F03) sets `must_change_password = true` and revokes
  the target user's sessions, so this flow is reachable in normal operation.
- Generic messages only: never say "no such user" or "wrong password" differently from each other.
- Timing: verify a dummy hash for unknown emails.

## Tests to write

`tests/test_auth.py`: login returns 200 + cookie and `/auth/me` works with it; logout clears the
cookie and the session no longer authenticates; identical 401 for unknown email and wrong password;
inactive user → 403; login while `must_change_password` returns 403 with a ticket and sets **no**
cookie; change-password via ticket then login with the new password succeeds; change-password via a
session revokes other sessions; new password shorter than 12 → 422; audit rows exist for login,
logout and failure, and contain no secrets.

`tests/test_lockout.py`: five wrong passwords lock the account (423 with `retry_after_seconds`);
while locked, the correct password still returns 423; after `locked_until` passes (freeze time with
`freezegun` or a monkeypatched clock) login succeeds; a successful login resets `failed_attempts`;
11 login attempts from one IP in a minute → 429; a different IP is unaffected.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_auth.py tests/test_lockout.py -q"
```

Expected: all tests pass; no new entry in `pyproject.toml` dependencies.

## Traps

- Set `session_secure = false` in test settings, or the test client will not send the cookie.
- `httpx.ASGITransport` keeps cookies on the client; use an explicit fresh client for
  "no cookie" cases.
- Compare ticket signatures with `hmac.compare_digest`.
- `locked_until` must be timezone-aware UTC; mixing naive and aware datetimes breaks the comparison
  silently on SQLite.
- Do not return `password_hash` anywhere — `GET /auth/me` declares an explicit `response_model`.
- The failed-attempt increment must survive a rolled-back response: commit before raising.
