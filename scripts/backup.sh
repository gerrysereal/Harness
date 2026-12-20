#!/usr/bin/env bash
set -euo pipefail

# Nightly backup for Harness PostgreSQL database and uploaded files.
BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$BACKUP_DIR"

echo "[backup] Dumping PostgreSQL..."
docker compose exec -T db pg_dump \
  -U "${POSTGRES_USER:-harness}" \
  -d "${POSTGRES_DB:-harness}" \
  --format=custom \
  | gzip -9 > "${BACKUP_DIR}/harness-db-${STAMP}.dump.gz"

echo "[backup] Archiving uploaded files..."
docker compose exec -T api tar -czf - -C /var/lib/harness uploads \
  > "${BACKUP_DIR}/harness-uploads-${STAMP}.tar.gz"

echo "[backup] Pruning backups older than ${RETENTION_DAYS} days..."
find "$BACKUP_DIR" -type f -name 'harness-*' -mtime "+${RETENTION_DAYS}" -delete

echo "[backup] Completed: ${STAMP}"
