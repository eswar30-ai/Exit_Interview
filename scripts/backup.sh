#!/usr/bin/env bash
# Backup MySQL database and private exit-interview storage (recordings, transcripts, PDF reports).
set -euo pipefail

BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/exit-interview}"
APP_ROOT="${APP_ROOT:-/opt/exit-interview-platform}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"
DEST="${BACKUP_ROOT}/${TIMESTAMP}"

if [[ -f "${APP_ROOT}/backend/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${APP_ROOT}/backend/.env"
  set +a
fi

mkdir -p "${DEST}"

echo "[1/3] Dumping MySQL database..."
MYSQL_HOST="${MYSQL_HOST:-127.0.0.1}"
MYSQL_PORT="${MYSQL_PORT:-3306}"
MYSQL_USER="${MYSQL_USER:-exit_user}"
MYSQL_DATABASE="${MYSQL_DATABASE:-exit_interviews}"
MYSQL_PWD="${MYSQL_PASSWORD:-}" mysqldump \
  --single-transaction \
  --routines \
  --triggers \
  -h "${MYSQL_HOST}" -P "${MYSQL_PORT}" -u "${MYSQL_USER}" "${MYSQL_DATABASE}" \
  > "${DEST}/exit_interviews.sql"

echo "[2/3] Archiving storage directory..."
tar -czf "${DEST}/storage.tar.gz" -C "${APP_ROOT}" storage

echo "[3/3] Pruning backups older than ${RETENTION_DAYS} days..."
find "${BACKUP_ROOT}" -mindepth 1 -maxdepth 1 -type d -mtime +"${RETENTION_DAYS}" -exec rm -rf {} +

echo "Backup completed at ${DEST}"
