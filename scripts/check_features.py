#!/usr/bin/env python3
"""Consistency checker for the .claude/ feature-command set.

Validates the 26 feature command files, the session order, the amendment log and
the index documents. Stdlib only, no network, no writes.

Usage:
    python3 scripts/check_features.py            # check everything
    python3 scripts/check_features.py --verbose  # also print the parsed catalog

Exit codes:
    0  consistent
    1  errors found (printed as ERROR lines)
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMANDS = ROOT / ".claude" / "commands"
FEATURES_MD = ROOT / ".claude" / "FEATURES.md"
ORDER_MD = ROOT / ".claude" / "ORDER.md"
PROTOCOL_MD = ROOT / ".claude" / "PROTOCOL.md"
AMENDMENTS = ROOT / ".claude" / "amendments"
SESSIONS = ROOT / ".claude" / "sessions"

EXPECTED_FEATURES = 26

REQUIRED_SECTIONS = [
    "## Prompt",
    "## Why",
    "## Depends on / unblocks",
    "## Owned files",
    "## Contract slice",
    "## Feature rules",
    "## Tests to write",
    "## Acceptance",
    "## Traps",
]

# Files owned by F01 and the wave integrator only (see .claude/PROTOCOL.md).
SHARED_PATHS = {
    "backend/pyproject.toml",
    "backend/alembic.ini",
    "backend/app/main.py",
    "backend/app/config.py",
    "backend/app/database.py",
    "backend/app/errors.py",
    "backend/app/money.py",
    "backend/app/pagination.py",
    "backend/app/security.py",
    "backend/app/audit.py",
    "backend/app/permissions.py",
    "backend/app/dependencies.py",
    "backend/app/models/__init__.py",
    "backend/app/routers/__init__.py",
    "backend/app/schemas/common.py",
    "backend/tests/conftest.py",
    "backend/tests/test_health.py",
    "Makefile",
    "scripts/check.sh",
    "docker-compose.yml",
    "Caddyfile",
    ".env.example",
    "openapi/openapi.json",
    "web/package.json",
    "web/tsconfig.json",
    "web/next.config.ts",
    "web/tailwind.config.ts",
    "web/postcss.config.mjs",
    "web/vitest.config.ts",
    "web/src/app/layout.tsx",
    "web/src/app/globals.css",
    "web/src/lib/api-client.ts",
    "web/src/lib/format.ts",
    "web/src/lib/query-keys.ts",
}

OWN_PATH_RE = re.compile(r"^\s*-\s*(create|edit)\s+`([^`]+)`")
SESSION_FILE_RE = re.compile(r"^S(\d{2})-([a-z0-9-]+)\.md$")


@dataclass
class Ownership:
    path: str
    action: str
    feature: str
    session: int


@dataclass
class Feature:
    id: str
    num: int
    slug: str
    wave: int
    session: int
    depends: list[str]
    unblocks: list[str]
    exclusive: bool
    path: Path
    text: str
    body: str
    owns: list[Ownership] = field(default_factory=list)


errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def warn(msg: str) -> None:
    warnings.append(msg)


def parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse the small YAML subset used by the command files."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    block = text[3:end].strip("\n")
    body = text[end + 4 :].lstrip("\n")
    data: dict[str, object] = {}
    for raw in block.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            items = [p.strip().strip('"').strip("'") for p in inner.split(",") if p.strip()]
            data[key] = items
        elif value.lower() in ("true", "false"):
            data[key] = value.lower() == "true"
        elif value.isdigit():
            data[key] = int(value)
        else:
            data[key] = value
    return data, body


def load_features() -> list[Feature]:
    features: list[Feature] = []
    if not COMMANDS.is_dir():
        err(f"missing directory: {COMMANDS.relative_to(ROOT)}")
        return features
    for path in sorted(COMMANDS.glob("f*.md")):
        text = path.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(text)
        name = path.stem
        m = re.match(r"f(\d{2})-([a-z0-9-]+)$", name)
        if not m:
            err(f"{path.name}: filename must be fNN-slug.md")
            continue
        num, slug = int(m.group(1)), m.group(2)
        fid = str(fm.get("id") or "")
        if not fid:
            err(f"{path.name}: missing `id` in frontmatter")
            fid = f"F{num:02d}"
        if fid != f"F{num:02d}":
            err(f"{path.name}: id {fid} does not match filename (expected F{num:02d})")
        wave = fm.get("wave")
        if not isinstance(wave, int):
            err(f"{path.name}: `wave` must be an integer")
            wave = 0
        session = fm.get("session", num)
        if not isinstance(session, int):
            err(f"{path.name}: `session` must be an integer")
            session = num
        if session != num:
            err(f"{path.name}: session {session} must equal feature number {num}")
        depends = fm.get("depends") or []
        unblocks = fm.get("unblocks") or []
        if not isinstance(depends, list) or not isinstance(unblocks, list):
            err(f"{path.name}: depends/unblocks must be lists")
            depends, unblocks = [], []
        f = Feature(
            id=fid,
            num=num,
            slug=slug,
            wave=wave,
            session=session,
            depends=[str(d) for d in depends],
            unblocks=[str(u) for u in unblocks],
            exclusive=bool(fm.get("exclusive", True)),
            path=path,
            text=text,
            body=body,
        )
        for line in body.splitlines():
            om = OWN_PATH_RE.match(line)
            if om:
                f.owns.append(Ownership(om.group(2).strip(), om.group(1), fid, session))
        features.append(f)
    features.sort(key=lambda x: x.num)
    return features


def check_sections(f: Feature) -> None:
    headings = set()
    for line in f.body.splitlines():
        if line.startswith("## "):
            headings.add(line.strip())
    for section in REQUIRED_SECTIONS:
        if section not in headings:
            err(f"{f.path.name}: missing section `{section}`")
            continue
        start = f.body.find(section)
        nxt = f.body.find("\n## ", start + len(section))
        content = f.body[start + len(section) : nxt if nxt != -1 else None].strip()
        if not content:
            err(f"{f.path.name}: section `{section}` is empty")


def check_catalog(features: list[Feature]) -> None:
    if len(features) != EXPECTED_FEATURES:
        err(f"expected {EXPECTED_FEATURES} feature files, found {len(features)}")
    expected_ids = [f"F{i:02d}" for i in range(1, EXPECTED_FEATURES + 1)]
    found_ids = [f.id for f in features]
    for fid in expected_ids:
        if fid not in found_ids:
            err(f"missing feature {fid}")
    duplicates = {fid for fid in found_ids if found_ids.count(fid) > 1}
    for fid in sorted(duplicates):
        err(f"duplicate feature id {fid}")

    for doc, label in ((FEATURES_MD, "FEATURES.md"), (ORDER_MD, "ORDER.md"), (PROTOCOL_MD, "PROTOCOL.md")):
        if not doc.exists():
            err(f"missing {label}: {doc.relative_to(ROOT)}")
    if FEATURES_MD.exists():
        text = FEATURES_MD.read_text(encoding="utf-8")
        for f in features:
            if f"/{f.path.stem}" not in text:
                err(f"FEATURES.md does not list command /{f.path.stem}")
    if ORDER_MD.exists():
        text = ORDER_MD.read_text(encoding="utf-8")
        for f in features:
            if f"/{f.path.stem}" not in text:
                err(f"ORDER.md does not list command /{f.path.stem}")


def check_graph(features: list[Feature]) -> None:
    by_id = {f.id: f for f in features}
    for f in features:
        for dep in f.depends:
            if dep not in by_id:
                err(f"{f.path.name}: depends on unknown {dep}")
                continue
            if by_id[dep].num >= f.num:
                err(f"{f.path.name}: dependency {dep} must have a lower number")
            if by_id[dep].wave >= f.wave and by_id[dep].num != 1:
                err(
                    f"{f.path.name}: dependency {dep} is in wave {by_id[dep].wave}, "
                    f"not earlier than wave {f.wave}"
                )
        for dep in f.depends:
            if dep in by_id and f.id not in by_id[dep].unblocks:
                err(f"{by_id[dep].path.name}: must list {f.id} in unblocks (it depends on it)")
        for ub in f.unblocks:
            if ub not in by_id:
                err(f"{f.path.name}: unblocks unknown {ub}")
            elif ub in by_id and f.id not in by_id[ub].depends:
                warn(f"{f.path.name}: lists {ub} in unblocks but {ub} does not depend on it")

    # cycle detection
    state: dict[str, int] = {}

    def visit(node: str, stack: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            cycle = " -> ".join(stack[stack.index(node) :] + [node])
            err(f"dependency cycle: {cycle}")
            return
        state[node] = 1
        for dep in by_id[node].depends:
            if dep in by_id:
                visit(dep, stack + [node])
        state[node] = 2

    for f in features:
        visit(f.id, [])


def check_ownership(features: list[Feature]) -> None:
    by_path: dict[str, list[Ownership]] = {}
    for f in features:
        if not f.exclusive:
            continue
        for own in f.owns:
            by_path.setdefault(own.path, []).append(own)
            if own.path in SHARED_PATHS and f.id != "F01":
                err(f"{f.path.name}: claims shared file `{own.path}`")

    for path, claims in sorted(by_path.items()):
        claims.sort(key=lambda c: (c.session, c.feature))
        first = claims[0]
        if first.action != "create":
            err(f"`{path}`: first claim must be `create`, found `{first.action}` in {first.feature}")
        seen: dict[int, str] = {}
        for c in claims:
            if c.session in seen:
                err(
                    f"`{path}`: claimed twice in session S{c.session:02d} "
                    f"({seen[c.session]} and {c.feature})"
                )
            seen[c.session] = c.feature
        for c in claims[1:]:
            if c.session <= first.session:
                err(f"`{path}`: {c.feature} claims it at or before the creating session")
            if c.action == "create":
                warn(
                    f"{c.feature}: marks `{path}` as `create` but {first.feature} created it "
                    f"in S{first.session:02d} — treated as an edit"
                )


def check_amendments(features: list[Feature]) -> None:
    by_id = {f.id: f for f in features}
    if not AMENDMENTS.is_dir():
        return
    active: dict[str, int] = {}
    for path in sorted(AMENDMENTS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(text)
        target = str(fm.get("target") or "")
        status = str(fm.get("status") or "active")
        if not target:
            err(f"{path.name}: missing `target`")
            continue
        if target not in by_id:
            err(f"{path.name}: target {target} does not exist")
            continue
        if status == "active":
            active[target] = active.get(target, 0) + 1
        for section in ("## Reason", "## Contract change", "## Impacted paths", "## Tests to add or change"):
            if section not in body:
                err(f"{path.name}: missing section `{section}`")
    for target, count in sorted(active.items()):
        if count > 3:
            err(f"{target}: {count} active amendments (maximum 3) — re-plan the feature instead")


def check_sessions() -> None:
    if not SESSIONS.is_dir():
        return
    existing = 0
    for path in sorted(SESSIONS.glob("*.md")):
        if not SESSION_FILE_RE.match(path.name):
            err(f"sessions/{path.name}: expected S<NN>-<slug>.md")
            continue
        existing += 1
        text = path.read_text(encoding="utf-8")
        if "- Status:" not in text:
            err(f"sessions/{path.name}: missing `- Status:` line")
    if existing:
        print(f"INFO  {existing} session record(s) present; next is S{existing + 1:02d}")


def main() -> int:
    verbose = "--verbose" in sys.argv
    features = load_features()
    if not features:
        print("ERROR no feature files found in .claude/commands")
        return 1

    check_catalog(features)
    for f in features:
        check_sections(f)
    check_graph(features)
    check_ownership(features)
    check_amendments(features)
    check_sessions()

    if verbose:
        print(f"{'ID':4} {'S':>3} {'W':>2}  {'command':32} depends")
        for f in features:
            deps = ",".join(f.depends) or "-"
            print(f"{f.id:4} {f.session:3} {f.wave:2}  {f.path.stem:32} {deps}")

    for w in warnings:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")

    if errors:
        print(f"\nFAIL  {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1

    owned = sum(len(f.owns) for f in features if f.exclusive)
    print(
        f"\nPASS  {len(features)} features, {owned} owned paths, "
        f"{len(warnings)} warning(s)"
    )
    print(f"NEXT  session S01 -> /{features[0].path.stem}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
