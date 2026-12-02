# School management system — one entry point for every check.
#
# Two environment quirks are handled here rather than in a shell profile:
#   * `make` is not installed system-wide (this host uses a user-local copy);
#   * node/pnpm live under nvm and are absent from a non-interactive `bash -lc`.
# The PATH line below is what makes `make check` work from the acceptance
# wrapper without touching ~/.bashrc.

SHELL := /usr/bin/env bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
BACKEND := $(ROOT)/backend
WEB := $(ROOT)/web

NODE_BIN := $(lastword $(sort $(wildcard $(HOME)/.nvm/versions/node/*/bin)))
export PATH := $(NODE_BIN):$(HOME)/.local/bin:$(PATH)

PYTEST := cd $(BACKEND) && uv run pytest -q
RUFF := cd $(BACKEND) && uv run ruff

.PHONY: install dev api web test lint typecheck contract check clean db-upgrade seed

## install: backend venv (uv) + frontend node_modules (pnpm)
install:
	cd $(BACKEND) && uv sync
	cd $(WEB) && pnpm install

## dev: print how to run both servers
dev:
	@echo "Run 'make api' and 'make web' in separate terminals (one uvicorn worker)."

## api: uvicorn with reload, one worker (SQLite is single-writer)
api:
	cd $(BACKEND) && uv run uvicorn app.main:app --reload --port 8000

## web: Next.js dev server
web:
	cd $(WEB) && pnpm dev

## test: backend and frontend test suites
test:
	$(PYTEST)
	cd $(WEB) && pnpm test --run

## lint: ruff check + format check, eslint
lint:
	cd $(BACKEND) && uv run ruff check .
	cd $(BACKEND) && uv run ruff format --check .
	cd $(WEB) && pnpm lint

## typecheck: mypy (backend) + tsc (frontend)
typecheck:
	cd $(BACKEND) && uv run mypy app
	cd $(WEB) && pnpm typecheck

## contract: regenerate the OpenAPI snapshot and the TypeScript types
contract:
	bash $(ROOT)/scripts/generate-contract.sh

## check: the full gate — fails on the first failure
check: 
	bash $(ROOT)/scripts/check.sh

## db-upgrade: apply migrations to the configured database
db-upgrade:
	cd $(BACKEND) && uv run alembic upgrade head

## seed: placeholder until F09 ships app.cli
seed:
	@echo "Seeding arrives with F09 (python -m app.cli seed). Nothing to do at F01."

## clean: remove caches and build output (never the database)
clean:
	rm -rf $(BACKEND)/.pytest_cache $(BACKEND)/.mypy_cache $(BACKEND)/.ruff_cache
	rm -rf $(WEB)/.next $(WEB)/coverage $(WEB)/test-results
	find $(BACKEND) -name __pycache__ -type d -prune -exec rm -rf {} +
