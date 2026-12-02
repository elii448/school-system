#!/usr/bin/env bash
# Regenerate the committed contract artifacts:
#   openapi/openapi.json            (from the FastAPI app, no live server)
#   web/src/api/generated/schema.d.ts (openapi-typescript, from the snapshot)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
WEB="$ROOT/web"

NODE_BIN="$(ls -d "$HOME"/.nvm/versions/node/*/bin 2>/dev/null | sort -V | tail -1 || true)"
if [ -n "${NODE_BIN:-}" ]; then
  export PATH="$NODE_BIN:$HOME/.local/bin:$PATH"
fi

cd "$BACKEND"
uv run python - "$ROOT/openapi/openapi.json" <<'PY'
"""Dump the OpenAPI document deterministically from create_app()."""
import json
import pathlib
import sys

from app.main import create_app

out = pathlib.Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
spec = create_app().openapi()
out.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"wrote {out} ({len(spec.get('paths', {}))} paths)")
PY

cd "$WEB"
pnpm run generate:api-types
