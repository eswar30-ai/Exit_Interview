#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RESET_DB="${1:-}"

find "$ROOT_DIR" \( -name "__pycache__" -o -name ".pytest_cache" \) -type d -prune -exec rm -rf {} +

for sub in recordings transcripts reports; do
  target="$ROOT_DIR/storage/$sub"
  if [ -d "$target" ]; then
    find "$target" -mindepth 1 ! -name ".gitkeep" -exec rm -rf {} +
  fi
done

if [ "$RESET_DB" = "--reset-db" ] && [ -f "$ROOT_DIR/backend/exit_interviews.db" ]; then
  rm -f "$ROOT_DIR/backend/exit_interviews.db"
  echo "Removed local dev SQLite DB."
fi

echo "Deployment cleanup complete."
