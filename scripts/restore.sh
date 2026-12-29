#!/usr/bin/env bash
# Restore PostgreSQL database and private storage from a backup directory created by backup.sh.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 /var/backups/exit-interview/<TIMESTAMP>"
  exit 1
fi

BACKUP_DIR="$1"
APP_ROOT="${APP_ROOT:-/opt/exit-interview-platform}"

if [[ ! -f "${BACKUP_DIR}/exit_interviews.dump" || ! -f "${BACKUP_DIR}/storage.tar.gz" ]]; then
  echo "Missing exit_interviews.dump or storage.tar.gz in ${BACKUP_DIR}"
  exit 1
fi

if [[ -f "${APP_ROOT}/backend/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${APP_ROOT}/backend/.env"
  set +a
fi

echo "[1/3] Stopping application services..."
sudo systemctl stop exit-interview-worker exit-interview-beat exit-interview-api || true

echo "[2/3] Restoring PostgreSQL database..."
pg_restore --clean --if-exists --no-owner --dbname="${DATABASE_URL}" "${BACKUP_DIR}/exit_interviews.dump"

echo "[3/3] Restoring storage archive..."
tar -xzf "${BACKUP_DIR}/storage.tar.gz" -C "${APP_ROOT}"

sudo systemctl start exit-interview-api exit-interview-worker exit-interview-beat || true
echo "Restore completed from ${BACKUP_DIR}"
