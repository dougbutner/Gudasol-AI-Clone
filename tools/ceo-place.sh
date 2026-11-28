#!/bin/bash
# LaunchAgent entry: cadence post + one fill when a niche is under ready_min.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="/usr/local/bin:/opt/homebrew/bin:/Users/fresh/miniforge3/x86/bin:$PATH"
PYTHON="${CEO_PYTHON:-/Users/fresh/miniforge3/x86/bin/python3}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python3)"
fi
mkdir -p "$ROOT/nango/logs"
"$PYTHON" "$ROOT/tools/ceo.py" place >>"$ROOT/nango/logs/place.log" 2>&1
"$PYTHON" "$ROOT/tools/ceo.py" skool-place >>"$ROOT/nango/logs/skool-place.log" 2>&1
