#!/usr/bin/env bash
# Idempotent Ubuntu 22.04/24.04 bootstrap for Exit Interview Management Platform.
set -euo pipefail

APP_ROOT="${APP_ROOT:-/opt/exit-interview-platform}"

echo "[1/6] Installing system prerequisites..."
sudo apt-get update
sudo apt-get install -y \
  python3.10 python3.10-venv python3-pip \
  postgresql postgresql-contrib \
  redis-server \
  ffmpeg \
  nginx certbot python3-certbot-nginx \
  curl git

echo "[2/6] Enabling PostgreSQL and Redis..."
sudo systemctl enable --now postgresql redis-server

echo "[3/6] Installing Ollama and pulling local Qwen3 model..."
if ! command -v ollama >/dev/null 2>&1; then
  curl -fsSL https://ollama.com/install.sh | sh
fi
sudo systemctl enable --now ollama
ollama pull qwen3:14b || ollama pull qwen3:8b

echo "[4/6] Setting up Python 3.10 virtual environment..."
cd "${APP_ROOT}/backend"
python3.10 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "[5/6] Creating private storage directories..."
mkdir -p "${APP_ROOT}/storage/recordings" "${APP_ROOT}/storage/transcripts" "${APP_ROOT}/storage/reports"

echo "[6/6] Bootstrap complete. Next:"
echo "  1. Configure ${APP_ROOT}/backend/.env from .env.example"
echo "  2. Run .venv/bin/alembic upgrade head"
echo "  3. Configure Nginx site and systemd units (see README.md)"
