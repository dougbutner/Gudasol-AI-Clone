#!/bin/bash
# Crontab and LaunchAgent entry. Posts on the Chicago cadence, then fills
# each niche until its ready buffer is full. The post lock is not held
# during the fill, so a long render does not block the next post.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="/Library/Frameworks/Python.framework/Versions/3.10/bin:/usr/local/bin:/opt/homebrew/bin:/Users/fresh/miniforge3/x86/bin:$PATH"
export PYTHONUNBUFFERED=1
PYTHON="${CEO_PYTHON:-/Users/fresh/miniforge3/x86/bin/python3}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python3)"
fi
mkdir -p "$ROOT/nango/logs" "$HOME/Downloads/PyCron"
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) ceo-place"
"$PYTHON" "$ROOT/tools/ceo.py" place >>"$ROOT/nango/logs/place.log" 2>&1 || true
"$PYTHON" "$ROOT/tools/ceo.py" skool-place >>"$ROOT/nango/logs/skool-place.log" 2>&1 || true
