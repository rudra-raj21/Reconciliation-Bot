#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Starting Autonomous 3-Way AP Reconciliation Bot..."
echo "  Backend:  http://localhost:8000 (docs: http://localhost:8000/docs)"
echo "  Frontend: http://localhost:3000"

cleanup() {
  echo ""
  echo "Shutting down servers..."
  [[ -n "${BACK_PID:-}" ]] && kill "$BACK_PID" 2>/dev/null || true
  [[ -n "${FRONT_PID:-}" ]] && kill "$FRONT_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

cd "$ROOT_DIR/backend"
DEMO_MOCK_AI="${DEMO_MOCK_AI:-true}" ./.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 &
BACK_PID=$!

cd "$ROOT_DIR/frontend"
if [[ ! -d ".next" ]]; then
  npm run build
fi
NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://localhost:8000}" npm run start -- -p 3000 &
FRONT_PID=$!

wait "$BACK_PID" "$FRONT_PID"
