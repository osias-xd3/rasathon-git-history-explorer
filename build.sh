#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

RUN_FRONTEND=1
RUN_BACKEND=1
RUN_TESTS=1
OFFLINE=0

usage() {
  cat <<'EOF'
Usage: ./build.sh [OPTIONS]

Build the prebuilt frontend bundle (frontend/dist/) and set up/verify the Python backend.

Options:
  --frontend-only   Only install, check, test, and build frontend/
  --backend-only    Only set up backend/.venv, install requirements, and run pytest
  --skip-tests      Skip npm test and pytest (still runs tsc --noEmit and vite build)
  --offline         Pass --offline to npm ci / uv pip install when running offline
  -h, --help        Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --frontend-only)
      RUN_BACKEND=0
      shift
      ;;
    --backend-only)
      RUN_FRONTEND=0
      shift
      ;;
    --skip-tests)
      RUN_TESTS=0
      shift
      ;;
    --offline)
      OFFLINE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ "$RUN_FRONTEND" -eq 1 ]]; then
  echo "==> [frontend] Installing dependencies and building frontend/dist/..."
  cd "$ROOT_DIR/frontend"
  if [[ "$OFFLINE" -eq 1 ]]; then
    npm ci --offline
  else
    npm ci
  fi
  npx tsc --noEmit
  if [[ "$RUN_TESTS" -eq 1 ]]; then
    npm test
  fi
  npm run build

  if [[ ! -f "$ROOT_DIR/frontend/dist/index.html" ]]; then
    echo "ERROR: frontend/dist/index.html was not produced." >&2
    exit 1
  fi
  echo "==> [frontend] Prebuilt SPA verified at frontend/dist/index.html"
fi

if [[ "$RUN_BACKEND" -eq 1 ]]; then
  echo "==> [backend] Setting up Python virtual environment..."
  cd "$ROOT_DIR/backend"
  if command -v uv >/dev/null 2>&1; then
    if [[ ! -d .venv ]]; then
      uv venv .venv
    fi
    if [[ "$OFFLINE" -eq 1 ]]; then
      uv pip install --python .venv/bin/python --offline -r requirements.txt
    else
      uv pip install --python .venv/bin/python -r requirements.txt
    fi
  else
    if [[ ! -d .venv ]]; then
      python3 -m venv .venv
    fi
    if [[ "$OFFLINE" -eq 1 ]]; then
      .venv/bin/pip install --no-index -r requirements.txt
    else
      .venv/bin/pip install -r requirements.txt
    fi
  fi

  if [[ "$RUN_TESTS" -eq 1 ]]; then
    echo "==> [backend] Running pytest..."
    .venv/bin/pytest -v
  fi
fi

echo ""
echo "Build complete."
echo "Start the app with:"
echo "  cd \"$ROOT_DIR/backend\" && .venv/bin/python -m app.main"
echo "Then open http://127.0.0.1:8000"
