#!/usr/bin/env bash
# The full verification gate. Fails on the first failure; also run by `make check`.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
WEB="$ROOT/web"

# node/pnpm come from nvm and are not on a non-interactive PATH.
NODE_BIN="$(ls -d "$HOME"/.nvm/versions/node/*/bin 2>/dev/null | sort -V | tail -1 || true)"
if [ -n "${NODE_BIN:-}" ]; then
  export PATH="$NODE_BIN:$HOME/.local/bin:$PATH"
fi

step() {
  printf '\n=== %s ===\n' "$1"
}

step "backend: ruff check"
(cd "$BACKEND" && uv run ruff check .)

step "backend: ruff format --check"
(cd "$BACKEND" && uv run ruff format --check .)

step "backend: pyright"
(cd "$BACKEND" && uv run pyright)

step "backend: pytest"
(cd "$BACKEND" && uv run pytest -q)

step "frontend: pnpm lint"
(cd "$WEB" && pnpm lint)

step "frontend: pnpm typecheck"
(cd "$WEB" && pnpm typecheck)

step "frontend: pnpm test --run"
(cd "$WEB" && pnpm test --run)

step "contract: regenerate snapshot and generated types"
bash "$ROOT/scripts/generate-contract.sh"

step "contract: drift check"
git diff --exit-code openapi/openapi.json web/src/api/generated/schema.d.ts

printf '\nAll checks passed.\n'
