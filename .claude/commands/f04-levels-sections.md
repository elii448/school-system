---
id: F04
wave: 1
depends: [F01]
unblocks: [F08, F18, F23]
exclusive: true
description: "F04 · W1 Levels and sections"
argument-hint: "[optional scope note]"
---

# F04 · Levels and sections

## Session

Session **S04 of 26**. Run `/f04-levels-sections` alone and stop when the acceptance command is green.
Predecessor: S03 `/f03-users-roles`. Next: S05 `/f05-subjects-teachers`.
Read `.claude/ORDER.md`, then any active amendment in `.claude/amendments/` targeting F04, then this file.

## Prompt

You are implementing **F04 · Levels and sections**.

1. Read `.claude/PROTOCOL.md`, then this file. Read nothing else except the files you own and the
   kernel modules named below.
2. Implement the contract in "Contract slice" exactly — no extra endpoints, columns, or fields. If
   something is missing or contradicts the PRD, stop and report it.
3. Edit or create only the paths under "Owned files". Never touch a shared file; if you need one
   changed, stop and report.
4. Write the tests under "Tests to write".
5. Run the "Acceptance" command and make it pass.
6. Report in the four-section format from PROTOCOL.md. Do not commit.

Kernel modules you may read: `app/dependencies.py`, `app/permissions.py`, `app/errors.py`,
`app/audit.py`, `app/pagination.py`, `app/models/__init__.py`, `tests/conftest.py`.

Optional user scope note (honour it if present): $ARGUMENTS

## Why

The school spans primary through tertiary, so "level" is the unit that carries a tuition rate and a
passing grade. Sections are the placement the registrar picks on enrollment day. Both are shared
master data, defined once by the administrator.

## Depends on / unblocks

Depends: F01. Unblocks: F08, F18, F23.

## Owned files

- edit `backend/app/models/level.py` (stub created by F01)
- edit `backend/app/models/section.py` (stub created by F01)
- edit `backend/app/routers/levels.py` (stub created by F01)
- edit `backend/app/routers/sections.py` (stub created by F01)
- create `backend/app/schemas/level.py`
- create `backend/app/schemas/section.py`
- create `backend/app/services/level_service.py`
- create `backend/app/services/section_service.py`
- create `backend/tests/test_levels.py`
- create `backend/tests/test_sections.py`

## Contract slice

### `levels`

```
levels(
  id INTEGER PK,
  name TEXT NOT NULL UNIQUE,
  code TEXT NOT NULL UNIQUE,
  stage TEXT NOT NULL CHECK (stage IN ('primary','secondary','tertiary')),
  ordinal INTEGER NOT NULL UNIQUE,          -- progression order, e.g. Kinder=0, Grade 1=1
  passing_grade NUMERIC(4,2) NOT NULL DEFAULT 75,
  is_active BOOLEAN NOT NULL DEFAULT 1,
  created_at, updated_at
)
```

```
GET   /levels?include_inactive=false      → envelope, ordered by ordinal
GET   /levels/{id}                        → 200 | 404
POST  /levels                             → 201 | 409 duplicate name or code | 422
PATCH /levels/{id}                        → 200 | 404 | 409 | 422 invalid passing_grade
```

Writes: administrator. Reads: all three roles.

Validation: `ordinal >= 0`; `passing_grade` between 0 and 100 with at most two decimals; `name` and
`code` trimmed and non-empty; `stage` one of the three literal values.

### `sections`

```
sections(
  id INTEGER PK,
  school_year_id INTEGER NOT NULL,          -- indexed; see "Feature rules" for why there is no FK
  level_id INTEGER NOT NULL REFERENCES levels(id),
  name TEXT NOT NULL,
  capacity INTEGER NULL,
  is_active BOOLEAN NOT NULL DEFAULT 1,
  created_at, updated_at,
  UNIQUE (level_id, school_year_id, name)
)
CREATE INDEX ix_sections_year ON sections(school_year_id);
CREATE INDEX ix_sections_year_level ON sections(school_year_id, level_id);
```

```
GET   /sections?school_year_id=&level_id=&include_inactive=false  → envelope, ordered by (level_id, name)
GET   /sections/{id}                                              → 200 | 404
POST  /sections                                                   → 201 | 409 duplicate name in year+level | 422
PATCH /sections/{id}                                              → 200 | 404 | 409 | 422
```

Writes: administrator. Reads: all three roles.

Validation: `capacity` when present must be `> 0`; `school_year_id` and `level_id` must be positive
integers; `level_id` must exist in `levels`.

## Feature rules

- **No foreign key on `school_year_id`, deliberately.** `school_years` is owned by F06, which lands in
  the same wave; a same-wave FK would make this feature's tests fail before F06 exists. The
  application validates the integer and F06's queries join on it. Document this in the model
  docstring: "FK to school_years is enforced at the application layer; add the constraint in a later
  migration once both waves are merged." Do not edit F06's files to add it.
- Sections are per (year, level). A section is reusable across years only by creating a new row.
- Deactivation is soft (`is_active=false`); nothing is ever deleted, because enrollments reference it.
- Names are unique per (year, level), not globally.
- No capacity enforcement here — enrollment (F10) decides whether to warn.

## Tests to write

`tests/test_levels.py`: create/read/list ordered by `ordinal`; duplicate name → 409; duplicate code →
409; duplicate ordinal → 409; `stage` outside the three values → 422; `passing_grade` 101 → 422;
registrar and accounting can read but not write (403); patch is audited; `include_inactive` toggles
the result set.

`tests/test_sections.py`: create in a year+level; duplicate name in the same year+level → 409; the
same name in a different level is allowed; list filters by year and by year+level; capacity 0 → 422;
unknown `level_id` → 422; patch renames and audits; non-admin write → 403.

## Acceptance

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system/backend && uv run pytest tests/test_levels.py tests/test_sections.py -q"
```

Expected: all tests pass; `models/__init__.py` still imports cleanly.

## Traps

- The unique constraint on sections is a composite; SQLite needs either `UniqueConstraint(...)` in
  `__table_args__` or a named `Index(..., unique=True)`. A partial index is not needed here.
- `passing_grade` as `Numeric(4,2)` comes back as `Decimal`; Pydantic must serialise it as a number
  with two decimals and the schema must not silently convert it to float for display.
- Patching a model that is referenced by `enrollments` (later feature) must never change `id`.
- Do not add `level_id` to subjects — F05's catalogue is global by design.
