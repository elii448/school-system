---
id: F03
wave: 1
depends: [F01]
unblocks: [F18, F23]
exclusive: true
description: "F03 · W1 Users and role administration"
argument-hint: "[optional scope note]"
---

# F03 · Users and role administration

## Session

Session **S03 of 26**. Run `/f03-users-roles` alone and stop when the acceptance command is green.
Predecessor: S02 `/f02-auth-sessions`. Next: S04 `/f04-levels-sections`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F03, then this file.

## Prompt

You are implementing **F03 · Users and role administration**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   kernel modules named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Kernel modules you may read: `app/dependencies.py`, `app/permissions.py`, `app/security.py`,
`app/errors.py`, `app/audit.py`, `app/models/user.py`, `app/models/session.py`, `tests/conftest.py`.
Dependency feature you may read: `backend/app/services/auth_service.py` (F02) for session revocation.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

PRD milestone 1. The administrator — an occasional operator, not a daily one — creates the registrar
and accounting accounts, assigns the one role each needs, and resets a password without an email
server.

## Depends on / unblocks

Depends: F01. Unblocks: F18, F23.

## Owned files

- edit `backend/app/routers/users.py` (stub created by F01)
- create `backend/app/schemas/user.py`
- create `backend/app/services/user_service.py`
- create `backend/tests/test_users.py`
- create `backend/tests/test_rbac_matrix.py`

## Contract slice

### Endpoints (prefix `/users`, administrator only — every route uses `require_role("administrator")`)

```
GET   /users?q=&role=&is_active=&page=&page_size=
  200  envelope of UserSummary {id, email, full_name, role, is_active,
                                must_change_password, last_login_at, created_at}
  `q` matches email or full name, case-insensitive

POST  /users
  body: {email, full_name, role}        role ∈ administrator|registrar|accounting
  201  {user: UserSummary, temporary_password: str}   ← returned exactly once
  409  email already exists
  422  invalid role / weak input

PATCH /users/{id}
  body: {full_name?, role?, is_active?}
  200  UserSummary
  404  unknown id
  409  `code:"self_lockout"` when the actor deactivates or changes the role of their own account
  409  `code:"last_administrator"` when the change would leave zero active administrators

POST  /users/{id}/reset-password
  200  {temporary_password: str}   ← returned exactly once
  404  unknown id
  side effects: must_change_password = true, every session of that user revoked
```

### User creation and reset rules

- `temporary_password` = `secrets.token_urlsafe(12)` (16 chars); shown once in the response, never
  stored in plaintext, never logged.
- New users and reset users get `must_change_password = true`, so their next login lands on the F02
  rotation path.
- Password policy applies to admin-set temporary passwords too: at least 12 characters.
- Deactivating a user revokes their sessions immediately (a live cookie must stop working).
- Email is stored trimmed and lowercase; uniqueness is case-insensitive.
- Roles are exactly the three PRD roles; there is no role creation, no permission editing, no
  student/parent/teacher accounts.

### Service layer

`user_service.py` holds `list_users`, `create_user`, `update_user`, `reset_password`,
`set_active`, `revoke_sessions`. Routers stay thin: validate, call the service, translate domain
exceptions into HTTP errors. Every mutation writes an audit row (`user.created`, `user.updated`,
`user.password_reset`) inside the same transaction.

### RBAC matrix test (wave-1 baseline)

`tests/test_rbac_matrix.py` builds an explicit table for the routes that exist at this wave and
asserts each cell:

| route | administrator | registrar | accounting | anonymous |
|---|---|---|---|---|
| `GET /health` | 200 | 200 | 200 | 200 |
| `POST /api/v1/auth/login` | — | — | — | 200/401 |
| `GET /api/v1/auth/me` | 200 | 200 | 200 | 401 |
| `GET /api/v1/users` | 200 | 403 | 403 | 401 |
| `POST /api/v1/users` | 201 | 403 | 403 | 401 |
| `PATCH /api/v1/users/{id}` | 200 | 403 | 403 | 401 |
| `POST /api/v1/users/{id}/reset-password` | 200 | 403 | 403 | 401 |

Add a helper `assert_role_guard(route)` that walks `app.routes` and, for every path under
`/api/v1` outside a documented public allowlist (`auth/login`, `auth/me`, `auth/logout`,
`auth/change-password`, `health`, `openapi.json`), asserts at least one dependency originating from
`app.dependencies` is present. Record in the test's docstring that F23 completes this matrix for all
later routes — do not try to pre-declare routes that do not exist yet.

## Feature rules

- Self-protection: the acting administrator cannot deactivate themselves or remove their own admin
  role, and the system refuses to leave zero active administrators.
- There is no self-service registration, no email sending, no invite flow.
- List responses never include `password_hash`.

## Tests to write

`tests/test_users.py`: create returns a temporary password exactly once and the new user cannot log
in without rotating; duplicate email (including different case) → 409; list filters by `q`, `role`,
`is_active` and paginates deterministically; patch updates full name and role and audits; self
deactivation → 409 `self_lockout`; removing the last administrator → 409 `last_administrator`;
reset-password returns a new temporary password and revokes that user's existing session (the old
cookie stops authenticating); a deactivated user's live session is rejected.

`tests/test_rbac_matrix.py`: every cell of the table above; the guard helper finds a dependency on all
listed protected routes; `password_hash` appears in no response body.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_users.py tests/test_rbac_matrix.py -q"
```

Expected: all tests pass; no route in the allowlist other than the six documented ones.

## Traps

- Revoking sessions requires an update statement over `sessions.user_id`; do it in the same
  transaction as the user change so a deactivation cannot leave a live session.
- `last_administrator` must be checked with a locking read (`SELECT ... FOR UPDATE` is unavailable on
  SQLite — use a single `UPDATE ... WHERE (SELECT count(*) ...) > 1` shape or an `IMMEDIATE`
  transaction) so two concurrent deactivations cannot both pass.
- Pydantic `EmailStr` requires `email-validator`; it is in F01's dependencies. If it is not, use a
  `constr` with `@` validation and say so in Deviations rather than editing `pyproject.toml`.
- Do not return the temporary password in the audit `after_json`.
