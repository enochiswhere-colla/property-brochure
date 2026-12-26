#!/usr/bin/env bash
# Non-Docker one-command local run (Mode A).
# Usage: ./scripts/run-local.sh   then open http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

if [ ! -d backend/.venv ]; then
  echo "Creating Python venv (first run only)..."
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install --upgrade pip
fi
# Always sync dependencies so updates never run against stale packages.
backend/.venv/bin/pip install -q -r backend/requirements.txt
backend/.venv/bin/python -c "import cv2, numpy" 2>/dev/null || \
  echo "WARN: photo-cleaning packages (OpenCV) are missing; cleaning will show the reason in the app. Re-run this script with internet on."
backend/.venv/bin/python -m playwright install chromium >/dev/null 2>&1 || \
  echo "WARN: Playwright Chromium install failed; URL extraction/PDF need it. See docs/TROUBLESHOOTING.md"

if [ ! -f frontend/dist/index.html ] || [ -n "$(find frontend/src frontend/public frontend/index.html -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]; then
  echo "Building frontend screens..."
  (cd frontend && npm install && npm run build)
fi

export BROCHURE_DATA_DIR="${BROCHURE_DATA_DIR:-$ROOT/data}"
export BROCHURE_TEMPLATES_DIR="$ROOT/templates"
export BROCHURE_FRONTEND_DIST="$ROOT/frontend/dist"
mkdir -p "$BROCHURE_DATA_DIR"
LANIP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "Property brochure app running at http://localhost:${PORT:-8000}"
if [ -n "$LANIP" ]; then
  echo "On your phone app, type: ${LANIP}:${PORT:-8000}"
  echo "(Phone and computer must be on the same Wi-Fi.)"
fi
exec backend/.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port "${PORT:-8000}"
