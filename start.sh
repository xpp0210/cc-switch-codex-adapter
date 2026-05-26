#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON=python
command -v python3 &>/dev/null && PYTHON=python3
"$PYTHON" "$SCRIPT_DIR/launch.py" start "$@"
