#!/bin/bash
# JewelDesk Launcher for macOS
set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR" || { echo "ERROR: Could not locate JewelDesk folder."; exit 1; }

URL="http://127.0.0.1:5001"
VENV_PY="$SCRIPT_DIR/.venv/bin/python"

echo "========================================="
echo "  JewelDesk — Offline Jewellery Billing"
echo "========================================="

# Check if virtual environment exists
if [ ! -x "$VENV_PY" ]; then
  echo ""
  echo "ERROR: Virtual environment not found (.venv)."
  echo "Please run the one-time setup from README.md first:"
  echo "  python3 -m venv .venv"
  echo "  source .venv/bin/activate"
  echo "  pip install -r requirements.txt"
  echo ""
  read -r -p "Press Enter to close..." _
  exit 1
fi

# Check if JewelDesk is already running on port 5001
if curl -fsS "$URL/health" >/dev/null 2>&1; then
  echo "JewelDesk is already running at $URL"
  open "$URL"
  exit 0
fi

# Start server and open browser shortly after
echo "Starting JewelDesk at $URL ..."
echo "Keep this window open while using JewelDesk."
echo "Press Ctrl+C to stop the server."
echo ""

(
  sleep 2
  open "$URL"
) &

"$VENV_PY" "$SCRIPT_DIR/app.py"
EXIT_CODE=$?

if [ $EXIT_CODE -ne 0 ]; then
  echo ""
  echo "JewelDesk stopped unexpectedly (exit code $EXIT_CODE)."
  echo "Check logs/jeweldesk.log for details."
  read -r -p "Press Enter to close..." _
fi
