#!/usr/bin/env bash
set -euo pipefail

# Restore Harness PostgreSQL dump and optional uploads tarball.
# Usage: ./scripts/restore.sh backups/harness-db-<stamp>.dump.gz [backups/harness-uploads-<stamp>.tar.gz]
DB_DUMP="${1:?Provide path to .dump.gz}"
UPLOADS_TAR="${2:-}"

echo "[restore] Restoring PostgreSQL from ${DB_DUMP}..."
gunzip -c "$DB_DUMP" | docker compose exec -T db pg_restore \
  -U "${POSTGRES_USER:-harness}" \
  -d "${POSTGRES_DB:-harness}" \
  --clean --if-exists --no-owner

if [[ -n "$UPLOADS_TAR" ]]; then
  echo "[restore] Restoring uploads from ${UPLOADS_TAR}..."
  docker compose exec -T api tar -xzf - -C /var/lib/harness < "$UPLOADS_TAR"
fi

echo "[restore] Done."
