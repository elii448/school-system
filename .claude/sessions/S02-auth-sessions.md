# S02 · Login and session lifecycle

- Status: done
- **Commands run:**
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_health.py -q"` → **PASS** (4 passed), environment baseline.
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_auth.py tests/test_lockout.py -q"` → **PASS**, final **24 passed** (first run, before any implementation: **7 failed / 404** — every new test red for the missing routes).
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run ruff check app tests && uv run ruff format && uv run pyright"` → **PASS** (0 errors, 0 warnings).
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && python3 scripts/check_features.py"` → **PASS** (26 features, 255 owned paths, 0 warnings).
  - `wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && git status --porcelain"` → five F02 paths, the session record, and `docker-compose.yml` (authorised below); nothing else.
  - Proxy-header verification (temporary script, deleted): parsed `docker-compose.yml` with PyYAML, asserted the `api` command carries the flag, and drove `uvicorn.middleware.proxy_headers.ProxyHeadersMiddleware` with the same trust list — trusted peer + `X-Forwarded-For: 203.0.113.9` → `203.0.113.9`; `X-Forwarded-For: 1.2.3.4, 203.0.113.9` → still `203.0.113.9` (client prefix cannot spoof); untrusted peer → unchanged; no header → unchanged. `uvicorn --help` confirms the flag exists.
  - NOT run: `make check` / `make contract` (both regenerate `openapi/openapi.json` + `schema.d.ts`, which the wave integrator owns), `alembic` (models unchanged), `docker compose config` (docker is absent on this host), the whole pytest suite (PROTOCOL: run only your own files).
- **Shipped:** `backend/app/routers/auth.py` (four routes), `backend/app/schemas/auth.py`,
  `backend/app/services/auth_service.py`, `backend/tests/test_auth.py` (18 tests),
  `backend/tests/test_lockout.py` (6 tests), and — **authorised shared-file edit** —
  `docker-compose.yml` (trusted-proxy list for the API command). No model, migration, config,
  `conftest` or dependency change; no new package (`hmac`/`hashlib`/`base64`/`json`/`time`/`deque`/
  `threading` are stdlib, `anyio` ships with Starlette).
- **Deviations from the command file:**
  1. **Error codes are named** (`invalid_credentials`, `account_inactive`, `account_locked`,
     `too_many_requests`, `invalid_rotation_ticket`, `invalid_current_password`) — the contract
     fixes statuses, not `code` values; clients branch on `code` per the S01 deviation.
  2. **`/auth/change-password` declares and can return 429.** The contract lists 204/400/422 only.
     The ticket is a bearer string, so the endpoint shares the in-process limiter under its own
     bucket (`change-password:<ip>`) — a login flood cannot block the forced-rotation flow, and an
     anonymous caller cannot exhaust the bucket because only requests that resolved an actor are
     counted.
  3. **A wrong `current_password` is audited** (`auth.login_failed`, reason
     `invalid_current_password`) — the contract's audit list has no separate action for it.
  4. **Failed login attempts are committed on the 401/423 path**, and `login` opens with
     `BEGIN IMMEDIATE` so parallel guesses cannot lose a counter increment; the counter stays at
     `login_max_failures` while locked and is cleared only when an expired lock is observed (it was
     previously zeroed on the locking attempt, which made a locked row indistinguishable from an
     administrative lock).
  5. **Argon2 runs in a worker thread** (`anyio.to_thread.run_sync`), so a hash cannot stall the
     event loop. The SQLite write lock is still held across the hash (~50–150 ms per login): with
     one uvicorn worker, three staff accounts and the 10/min limiter this is a deliberate,
     bounded trade-off; the atomic `UPDATE … RETURNING` variant removes it if throughput matters.
  6. **`/auth/login` takes `email` as a plain string**, not `EmailStr`, so the only 401/403/423
     outcomes are the contract's — a malformed address never becomes an undocumented 422.
  7. **`MeResponse.last_login_at` is normalised to UTC-aware** on the way out (SQLite returns a
     naive datetime).
  8. **423 and 429 bodies carry `retry_after_seconds`** plus a `Retry-After` header; the contract
     requires the field on 423 only.
  9. **`docker-compose.yml` edited (shared file, user-authorised at the S02 review).** The `api`
     command now passes `--proxy-headers --forwarded-allow-ips "172.16.0.0/12,127.0.0.1"`. Caddy is
     the only published entry point, so without this `request.client.host` is the proxy for every
     request: one shared login bucket for all staff, and `sessions.ip`/audit `ip` recording the
     proxy. `backend/Dockerfile` is deliberately unchanged (uvicorn's safe `127.0.0.1` default), so
     an image run directly with a published port cannot have its forwarded header spoofed by the
     Docker NAT gateway; a deployment that proxies the image without compose must set
     `FORWARDED_ALLOW_IPS` itself. **The wave integrator must keep this line** and widen the CIDR if
     the host overrides Docker's default address pools.
- **Contract drift:** none in request/response shape or status codes. The only body additions are
  the protocol-required `rotation_ticket` on the 403 and `retry_after_seconds` on 423/429; the
  problem+json envelope still carries `code` (S01 deviation). `openapi/openapi.json` and
  `web/src/api/generated/schema.d.ts` are **not** regenerated (integrator's job) — expect a diff
  there at the wave boundary.
- **Downstream impact:**
  - **F03** — an administrator reset must set `must_change_password = true` and revoke the target's
    sessions; `_revoke_sessions` is reusable. The user list/admin unlock needs the lockout columns
    as shipped here (`failed_attempts` stays at the threshold while `locked_until` is in the
    future).
  - **F17** — the login UI consumes `POST /auth/login` (200 envelope, 403 + `rotation_ticket`,
    423 `retry_after_seconds`, 429), `GET /auth/me`, `POST /auth/logout`,
    `POST /auth/change-password`; the ticket is the only way out of a forced change.
  - **F23** — owns CSRF/origin checks and the PII/audit sweep; login CSRF was deliberately left
    there. Audit rows now carry `ip` in their JSON for login attempts, but `audit.record` still
    hard-codes `AuditLog.ip = None` (shared file).
  - **F24** — the e2e suite must log in through these endpoints and must not assume a cookie
    survives a 403 rotation response (it never sets one). The compose change is what makes rate
    limiting and audit IPs correct for that suite.
- **Amendments created:** none. The shared-file edit is recorded here rather than as an amendment
  because no later feature's contract changes: F23 still owns CSRF/origin checks, and the
  `docker-compose.yml` line is an F02 correctness fix, not a change to any command file.
- **Open questions for the user:** none blocking. Remaining deferrals (confirmed, not questions):
  1. **Pre-auth request body size (LOW)** — no `Content-Length` cap in shared `backend/app/main.py`
     or the `Caddyfile`; a huge JSON body is buffered before validation. Integrator/F23 territory.
  2. **Contract-mandated enumeration/lockout DoS** — inactive → 403 and locked → 423 reveal account
     state, and five requests lock any known account for 15 minutes. Implemented as specified; F03
     should add an admin unlock and F23 should alert on repeated lockouts.
- **Next session ready:** yes — `/f03-users-roles`.
