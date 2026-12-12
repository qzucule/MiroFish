#!/usr/bin/env bash
# MiroFish Standalone — arranque em Linux/macOS
set -e
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python || true)
if [ -z "$PY" ]; then
  echo "O Python 3.10+ não foi encontrado. Instale-o (https://www.python.org/downloads/) ou use o executável das Releases."
  exit 1
fi
if [ ! -x ".venv/bin/python" ]; then
  echo "A preparar o ambiente pela primeira vez (1-2 minutos)…"
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python -m mirofish serve "$@"
