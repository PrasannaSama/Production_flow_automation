#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "$PYTHON_BIN" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
  else
    echo "ERROR: Python 3 is not installed or not on PATH." >&2
    exit 1
  fi
fi

if ! "$PYTHON_BIN" -c "import streamlit" >/dev/null 2>&1; then
  echo "ERROR: Streamlit is not installed in $PYTHON_BIN. Run: $PYTHON_BIN -m pip install -r requirements.txt" >&2
  exit 1
fi

exec "$PYTHON_BIN" -m streamlit run app.py \
  --server.headless=true \
  --browser.gatherUsageStats=false \
  --server.address="${HOST:-0.0.0.0}" \
  --server.port="${PORT:-8501}" </dev/null
