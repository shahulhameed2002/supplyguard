#!/usr/bin/env bash
# One command to run SupplyGuard locally without Docker (macOS / Linux / Git Bash).
#   ./run_local.sh            -> builds the frontend, starts mock ERP (:8100) and the app (:8000)
set -euo pipefail
cd "$(dirname "$0")"

PY=${PYTHON:-python3}
if [ ! -d backend/.venv ]; then
  echo "== creating Python virtual environment"
  "$PY" -m venv backend/.venv
fi
# shellcheck disable=SC1091
source backend/.venv/bin/activate 2>/dev/null || source backend/.venv/Scripts/activate
pip install -q -r backend/requirements.txt
[ -f backend/.env ] || cp backend/.env.example backend/.env

echo "== building the frontend"
(cd frontend && { [ -d node_modules ] || npm install --no-audit --no-fund; } && npm run build)

cd backend
echo "== starting mock ERP on http://localhost:8100"
uvicorn mock_erp.main:app --port 8100 > ../erp.log 2>&1 &
ERP_PID=$!
trap 'kill $ERP_PID 2>/dev/null || true' EXIT
sleep 1
echo "== starting SupplyGuard on http://localhost:8000  (API docs: http://localhost:8000/docs)"
uvicorn app.main:app --port 8000
