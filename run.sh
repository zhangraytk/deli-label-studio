#!/usr/bin/env bash
# Deli FunLabel native macOS workspace launcher
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export DELI_LABEL_ROOT="$DIR"
export PYTHONPATH="$DIR${PYTHONPATH:+:$PYTHONPATH}"

if [ -x "/opt/homebrew/bin/python3.14" ]; then
    export DELI_PYTHON="/opt/homebrew/bin/python3.14"
elif [ -x "/opt/homebrew/opt/python@3.14/bin/python3" ]; then
    export DELI_PYTHON="/opt/homebrew/opt/python@3.14/bin/python3"
else
    export DELI_PYTHON="$(command -v python3)"
fi

exec swift run --package-path "$DIR/macapp" DeliLabelStudio "$@"
