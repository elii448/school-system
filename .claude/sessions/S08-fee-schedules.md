# S08 · Fee schedules and items

- Status: done
- Commands run:
  - `uv run pytest tests/test_fee_schedules.py -q` → **58 passed** (RED first: 53 failed / 1 passed against the F01 stub router, before any F08 code existed)
  - `uv run pytest tests/test_rbac_matrix.py -q` → 29 passed (the sweep now covers the 8 new routes)
  - `uv run ruff check` / `ruff format --check` on the 5 owned files → clean
  - `uv run pyright` on the 4 app files → 0 errors
  - `PYTHONPATH=. uv run python` OpenAPI probe → 5 path templates / 8 operations under `/api/v1/fee-schedules`, exactly the contract's 8 endpoints
- Shipped:
  - `backend/app/models/fee_schedule.py` — `FeeSchedule`, `FeeScheduleItem`, `CATEGORY_VALUES`; `UniqueConstraint(school_year_id, level_id)`, two CHECKs (`category`, `amount_minor >= 0`), `Index("ix_fee_items_schedule", fee_schedule_id, sort_order)`, `ON DELETE CASCADE`, `TimestampMixin` on both tables
  - `backend/app/schemas/fee_schedule.py` — `FeeScheduleSummary`, `FeeScheduleItem`, `FeeScheduleDetail`, four request models, `MAX_AMOUNT_MINOR = 100_000_000`
  - `backend/app/services/fee_schedule_service.py` — aggregate read path, create/update/add/update/delete item, `item_in_use`, `copy_items`
  - `backend/app/routers/fee_schedules.py` — the 8 routes
  - `backend/tests/test_fee_schedules.py` — 58 tests
- Deviations from the command file: none in scope; the contract's under-specified points are resolved below and were flagged at plan time, not silently.
  - `POST /fee-schedules` returns `FeeScheduleSummary`, not the literal `{school_year_id, level_id}`: the literal body carries no `id`, so no client could address the row it just created, and PROTOCOL requires a declared `response_model`. A strict superset of the specified fields.
  - `PATCH /fee-schedules/{id}` returns `FeeScheduleDetail` (the only shape that carries `notes`), not a bare `{notes}`.
  - `copy-from` 409 codes were unnamed by the contract: `copy_target_not_empty` (target already has items) and `item_in_use` (a replaced item is referenced).
  - `copy-from` rejects any `mode` other than `replace` with a framework 422; copying a schedule onto itself is a 409 `copy_target_not_empty` (pinned by a test).
  - 404 codes were unnamed: `fee_schedule_not_found`, `fee_schedule_item_not_found`, `source_schedule_not_found`.
  - Audit action names were unnamed: `fee_schedule.created`, `fee_schedule.updated`, `fee_schedule.item_created` / `.item_updated` / `.item_deleted`, `fee_schedule.copied`.
  - No `expected_updated_at` on either PATCH: the contract's shapes have no timestamps and no 409-on-stale. PROTOCOL's concurrency convention is therefore **not** honoured on these two routes — deliberate, because adding a field the contract omits would be new scope.
  - No `currency` member in any response, although PROTOCOL invariant 1 says responses carry it; the contract's Shapes block is explicit and has none.
  - `sort_order` default is `COALESCE(MAX(sort_order), -1) + 1` scoped to the schedule; `sort_order` may also be supplied on create.
  - `notes` is trimmed; a blank string clears to `NULL`; no length cap (the column is `TEXT` and the contract adds none).
- Review: `code-reviewer` and `security-reviewer` both ran (the diff touches authorization, database queries and user input). No CRITICAL finding. Fixes applied from the two reviews:
  - copying a schedule **onto itself** with `mode=replace` used to delete the target and then re-read the now-empty source — an unrecoverable wipe. It is now a 409 `copy_source_is_target` before any delete, and `copy_items` takes `BEGIN IMMEDIATE` so two concurrent copies cannot double a target's items.
  - `sort_order` is capped at `SQLITE_INT_MAX - 1` and a derived overflow returns 422 `sort_order_exhausted` instead of a SQLite `OverflowError` 500.
  - an out-of-range `page` returns 422 `page_out_of_range` instead of a 500 (the offset is derived, so `page` itself cannot be bounded in the router; the root fix belongs to the shared `pagination.py` and is flagged for the integrator).
  - an FK `IntegrityError` now re-resolves which parent is missing instead of always blaming `school_year_id`.
  - audit assertions added for `fee_schedule.item_created` and `fee_schedule.item_updated`, the two actions the contract's audit bullet did not cover.
- Residual, documented rather than patched:
  - `item_in_use` answers "not in use" while `ledger_entries` is absent, so its 409 branch cannot be tested until F11 ships. F11 must also wrap `delete_item`/`copy_items` in `try/except IntegrityError → rollback`: their check-then-write becomes FK-racing once the ledger references items.
  - `notes` has no length cap (the contract adds none), and `copy_items` loads both item sets into memory (no per-schedule item cap).
  - the deterministic `IntegrityError → schedule_exists` translation is proven only by a raw-session constraint test plus the concurrent-create test's outcome; the race-lost branch is not directly unit-tested.
- Contract drift: **yes, additive only** — the create/patch response bodies are supersets of the literal bodies in the contract (see the two bullets above). No request field was added, no endpoint added or removed, and the DDL matches the contract exactly, including the absence of any stored `total_minor`.
- Downstream impact:
  - F10/F12/F18/F23 consume `FeeScheduleSummary`/`FeeScheduleDetail`. The `PATCH` responses being `Detail` rather than `{notes}` is a superset, so no consumer breaks.
  - **F11** must add a `fee_schedule_item_id` column to `ledger_entries` for the `item_in_use` guard to start returning true. That column name is F11's contract, not F08's; the guard checks both the table and the column and answers "not in use" while either is missing.
- Amendments created: none. F08's ambiguities are recorded here rather than as amendments because no later feature's file assumes the wrong shape; A3 (copy-from "appends" vs "409 if non-empty" is self-contradictory) is worth a contract reword at the next planning pass, but it does not invalidate any later feature.
- Open questions for the user:
  1. Does a money-bearing response (`total_minor`, `tuition_minor`, …) need the `currency` member that PROTOCOL invariant 1 requires? The contract omits it; the frontend will need it for formatting.
  2. Should the two `PATCH` routes accept `expected_updated_at` like the other master-data features (F04/F06/F07), for consistency and stale-write protection?
  3. `copy-from` wording: "appends to the target's existing items, and … a 409 is returned if the target already has items" cannot both hold. Current behaviour is 409-unless-`mode=replace`, which is the operative clause.
- Next session ready: yes — S09 `/f09-backup-restore` may begin. No shared file was touched, no migration was generated, and the working tree contains only the five owned paths.
