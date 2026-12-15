#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${DELI_PYTHON:-/opt/homebrew/bin/python3.14}"
exec "$PYTHON" "$DIR/labelprinter/gui.py" "$@"
