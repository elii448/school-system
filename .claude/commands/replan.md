---
description: "End-of-session replan: record the session, decide downstream impact, write amendments"
argument-hint: "<session number, e.g. 12>"
---

# Replan after a session

Run this **at the end of every session**, after the feature's acceptance command is green and before
the next session starts. It does three things: records what happened, decides whether any later
feature must change, and proves the plan is still consistent.

Session number to process: `$ARGUMENTS`

## 1 · Record the session

Determine the feature for that session from `.claude/ORDER.md`, then create
`.claude/sessions/S<NN>-<slug>.md` (never overwrite an existing record). Use the template in
`ORDER.md` exactly:

```
# S<NN> · <Feature name>

- Status: done | partial | blocked
- Commands run:
- Shipped:
- Deviations from the command file:
- Contract drift:
- Downstream impact:
- Amendments created:
- Open questions for the user:
- Next session ready:
```

`Next session ready: no` stops the sequence. Say precisely what blocks it.

## 2 · Decide downstream impact

Walk the remaining features in `.claude/ORDER.md` from this session forward and ask, for each:

- Does it assume a field, status code, error code, column, path, or helper that shipped differently?
- Does it assume a behaviour this session proved impossible or different?
- Does it claim ownership of a path this session already used for something else?
- Did an answer to a PRD open question land, which one of them implements?

Anything that fails one of those questions needs an amendment. Anything that merely *could* be nicer
does not — that is scope creep and belongs in "Open questions for the user".

## 3 · Write amendments

For each affected feature, create `.claude/amendments/A<NN>-<target>.md` using the five-section
template in `ORDER.md` (`Reason`, `Contract change`, `Impacted paths`, `Tests to add or change`,
`Scope check`). Rules:

- Never rewrite the target command file. The amendment is additive and overrides it only where it
  says so.
- One reason per file. Two unrelated fixes = two files.
- Do not exceed three active amendments for one target; a fourth means the target's contract was
  wrong — stop and tell the user to re-plan that feature.
- Never reorder features, never pull work forward, never add capability the PRD does not ask for.

If nothing is affected, write no amendments and say so in the record. That is the normal case and the
good case.

## 4 · Re-check consistency

```bash
wsl.exe -d Ubuntu-26.04 -- bash -lc "cd ~/projects/school-system && python3 scripts/check_features.py"
```

Must exit 0. Fix the report's findings (usually a wrong `target` or a fourth amendment) before
finishing. Then report to the user:

- session status,
- what shipped and what deviated,
- amendments written and why,
- the next command to run, and whether it is ready,
- any question only the user can answer.
