#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
fi

echo "Installing dependencies..."
.venv/bin/python -m pip install -q -r requirements.txt

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "Created .env from .env.example -- remember to paste your real SARVAM_API_KEY in sarvam_service/.env"
fi

echo "Starting Loka x Sarvam Python layer on http://127.0.0.1:8081 (forwarding to Rust on http://127.0.0.1:8082)..."
exec .venv/bin/uvicorn main:app --host 127.0.0.1 --port 8081 --reload --timeout-graceful-shutdown 3
