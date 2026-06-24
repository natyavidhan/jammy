#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -d .venv ]; then
    python3 -m venv .venv
fi

./.venv/bin/pip install -q --upgrade pip >/dev/null
./.venv/bin/pip install -q -r requirements.txt

exec ./.venv/bin/python main.py
