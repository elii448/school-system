#!/usr/bin/env bash
# Daily backup wrapper for cron/systemd-timer (installed by the F25 deployment docs).
#
#   PYTHON=/opt/school-system/.venv/bin/python ./scripts/backup.sh --dest /var/backups/sms
#
# It exits with the CLI's status (0 ok, 1 unexpected, 2 refused), so a timer unit
# can alert on any non-zero exit. The database itself is never copied by `cp`;
# `app.cli backup` uses the SQLite backup API.
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$BACKEND_DIR"

exec "${PYTHON:-python}" -m app.cli backup "$@"
