#!/usr/bin/env bash
# Read-only preflight check for Ubuntu production deployment:
# Verifies MySQL connection & Alembic schema, Python .venv packages, FFmpeg, Redis, Nginx, and Ollama Qwen3.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKEND_DIR="${APP_ROOT}/backend"
VENV_PY="${BACKEND_DIR}/.venv/bin/python"

echo "=== ExitPulse HR Server Preflight Check ==="
echo "Project root: ${APP_ROOT}"
echo ""

echo "[1/5] System Tools & Services"
for cmd in python3.10 ffmpeg ffprobe mysql redis-cli nginx ollama nvidia-smi; do
  if command -v "${cmd}" >/dev/null 2>&1; then
    printf "  OK      %-14s -> %s\n" "${cmd}" "$(command -v "${cmd}")"
  else
    printf "  MISSING %-14s\n" "${cmd}"
  fi
done
if command -v redis-cli >/dev/null 2>&1; then
  printf "  Redis PING            -> %s\n" "$(redis-cli ping 2>/dev/null || echo 'FAILED')"
fi
echo ""

echo "[2/5] Python Virtual Environment & Packages"
if [[ ! -x "${VENV_PY}" ]]; then
  echo "  MISSING .venv Python at ${VENV_PY}"
  echo "  Fix: cd \"${BACKEND_DIR}\" && python3.10 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  exit 1
fi
"${VENV_PY}" --version

"${VENV_PY}" - <<'PY'
import importlib

required = [
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("pydantic", "pydantic"),
    ("pydantic_settings", "pydantic-settings"),
    ("sqlalchemy", "sqlalchemy"),
    ("alembic", "alembic"),
    ("pymysql", "pymysql"),
    ("cryptography", "cryptography"),
    ("jwt", "PyJWT"),
    ("argon2", "argon2-cffi"),
    ("httpx", "httpx"),
    ("reportlab", "reportlab"),
    ("faster_whisper", "faster-whisper"),
    ("transformers", "transformers"),
    ("onnxruntime", "onnxruntime"),
    ("soundfile", "soundfile"),
    ("scipy", "scipy"),
    ("sklearn", "scikit-learn"),
    ("celery", "celery"),
    ("redis", "redis"),
]

optional_ai = [
    ("torch", "torch"),
    ("torchaudio", "torchaudio"),
    ("IndicTransToolkit", "IndicTransToolkit"),
    ("nemo.collections.asr", "nemo_toolkit[asr]"),
]

missing_req = []
for mod, pkg in required:
    try:
        importlib.import_module(mod)
        print(f"  OK      {pkg}")
    except Exception as exc:
        missing_req.append(pkg)
        print(f"  MISSING {pkg} ({exc})")

print("\n[3/5] Optional GPU / Translation / Indic AI Modules")
for mod, pkg in optional_ai:
    try:
        m = importlib.import_module(mod)
        extra = ""
        if mod == "torch":
            extra = f" | cuda_available={m.cuda.is_available()}"
        print(f"  OK      {pkg}{extra}")
    except Exception:
        print(f"  NOT SET {pkg}")

if missing_req:
    print("\nMissing required pip packages:", ", ".join(missing_req))
PY
echo ""

echo "[4/5] Database Connection & Alembic Migration Status"
cd "${BACKEND_DIR}" || exit 1
"${VENV_PY}" - <<'PY'
from sqlalchemy import inspect, text
from app.core.config import get_settings
from app.database.session import build_engine

settings = get_settings()
scheme = settings.DATABASE_URL.split("://", 1)[0]
print(f"  Configured dialect: {scheme}")

try:
    eng = build_engine(settings.DATABASE_URL)
    with eng.connect() as conn:
        conn.execute(text("SELECT 1"))
    tables = sorted(inspect(eng).get_table_names())
    print(f"  DB Connection: OK ({len(tables)} tables)")
    if tables:
        print(f"  Tables: {', '.join(tables)}")
    else:
        print("  Tables: NONE (run: .venv/bin/alembic upgrade head)")
    eng.dispose()
except Exception as exc:
    print(f"  DB Connection: FAILED -> {exc}")
PY

if [[ -x "${BACKEND_DIR}/.venv/bin/alembic" ]]; then
  echo "  Alembic current:"
  "${BACKEND_DIR}/.venv/bin/alembic" current 2>&1 | sed 's/^/    /'
  echo "  Alembic heads:"
  "${BACKEND_DIR}/.venv/bin/alembic" heads 2>&1 | sed 's/^/    /'
fi
echo ""

echo "[5/5] Ollama Service & Qwen Model"
"${VENV_PY}" - <<'PY'
import httpx
from app.core.config import get_settings

settings = get_settings()
url = settings.OLLAMA_BASE_URL.rstrip("/") + "/api/tags"
print(f"  Configured model: {settings.OLLAMA_MODEL}")
try:
    r = httpx.get(url, timeout=5.0)
    r.raise_for_status()
    models = [m.get("name", "") for m in r.json().get("models", [])]
    print(f"  Ollama reachable: OK ({len(models)} model(s) installed)")
    for m in models:
        print(f"    - {m}")
    if any(m == settings.OLLAMA_MODEL or m.startswith(settings.OLLAMA_MODEL.split(":")[0]) for m in models):
        print(f"  Target model check: OK ({settings.OLLAMA_MODEL} available)")
    else:
        print(f"  Target model check: MISSING -> run: ollama pull {settings.OLLAMA_MODEL}")
except Exception as exc:
    print(f"  Ollama check: FAILED -> {exc}")
PY
echo ""
echo "=== Preflight Check Complete ==="
