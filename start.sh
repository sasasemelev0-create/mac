#!/usr/bin/env bash
# ASCII only on purpose: avoids encoding problems in shells with non-UTF8 locales.
set -e
cd "$(dirname "$0")"

VENV=".venv"
PYEXE="$VENV/bin/python"

echo "============================================"
echo "  Yandex reviews analyzer - setup & launch"
echo "============================================"
echo

if [ ! -x "$PYEXE" ]; then
  echo "[1/3] Creating virtual environment..."
  if command -v python3 >/dev/null 2>&1; then
    BASE=python3
  elif command -v python >/dev/null 2>&1; then
    BASE=python
  else
    echo "ERROR: Python not found. Install Python 3.10+ and retry."
    exit 1
  fi
  "$BASE" -m venv "$VENV"
fi

echo "[2/3] Installing dependencies..."
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

"$PYEXE" -m pip install --quiet --disable-pip-version-check --upgrade pip
"$PYEXE" -m pip install --quiet --disable-pip-version-check -r requirements.txt

if [ ! -f ".env" ]; then
  cp .env.example .env
fi

echo "[3/3] Starting server..."
echo
echo "      URL  : http://127.0.0.1:8000"
echo "      Stop : Ctrl+C"
echo
exec "$PYEXE" run.py
