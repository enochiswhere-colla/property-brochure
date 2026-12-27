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

# Screens: never run a stale frontend/dist. The stamp checker compares
# dist/version.txt (version + source hash) and source timestamps:
#   0 = fresh (Node not needed), 3 = legacy dist with no stamp but no
#   source newer than it, 2 = stale/missing (rebuild required).
DIST_STATE=2
DIST_REASON="the ready-made screens folder (frontend/dist) is missing"
if [ -f packaging/frontend_dist_stamp.py ]; then
  set +e
  DIST_REASON="$(backend/.venv/bin/python packaging/frontend_dist_stamp.py check --root "$ROOT")"
  DIST_STATE=$?
  set -e
elif [ -f frontend/dist/index.html ]; then
  DIST_STATE=3
  DIST_REASON="the screens checker (packaging/frontend_dist_stamp.py) is missing, so the screens could not be verified"
fi
if [ "$DIST_STATE" -eq 0 ]; then
  echo "Screens check: $DIST_REASON."
elif command -v npm >/dev/null 2>&1; then
  echo "Screens need rebuilding: $DIST_REASON."
  echo "Building the screens now. This can take a few minutes..."
  (cd frontend && npm install && npm run build)
  if [ -f packaging/frontend_dist_stamp.py ]; then
    backend/.venv/bin/python packaging/frontend_dist_stamp.py write --root "$ROOT" >/dev/null
  fi
  echo "Screens rebuilt."
elif [ "$DIST_STATE" -eq 3 ]; then
  echo "WARNING: $DIST_REASON."
  echo "Node.js is not installed, so the screens cannot be rebuilt or"
  echo "fully verified. Starting with the screens as they are. Install"
  echo "Node 20 or newer from https://nodejs.org/ to rebuild them."
else
  echo "Cannot start: $DIST_REASON," >&2
  echo "and Node.js is not installed to rebuild the screens." >&2
  echo "Starting anyway would show old screens, so nothing was started." >&2
  echo "Either use the full package (which includes fresh frontend/dist)," >&2
  echo "or install Node 20 or newer from https://nodejs.org/ and run" >&2
  echo "this script again." >&2
  exit 1
fi

export BROCHURE_DATA_DIR="${BROCHURE_DATA_DIR:-$ROOT/data}"
export BROCHURE_TEMPLATES_DIR="$ROOT/templates"
export BROCHURE_FRONTEND_DIST="$ROOT/frontend/dist"
mkdir -p "$BROCHURE_DATA_DIR"
LANIP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "Brochures running at http://localhost:${PORT:-8000}"
if [ -n "$LANIP" ]; then
  echo "On your phone app, type: ${LANIP}:${PORT:-8000}"
  echo "(Phone and computer must be on the same Wi-Fi.)"
fi
exec backend/.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port "${PORT:-8000}"
