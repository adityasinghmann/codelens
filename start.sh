#!/usr/bin/env bash
# CodeLens - run the backend from the project .venv (created by ./setup.sh).
#
# Ollama is optional: if it is installed but not running it is started, and if
# it is absent the backend runs in keyword-only mode. Nothing is downloaded.
set -euo pipefail
cd "$(dirname "$0")"

PORT="${CODELENS_PORT:-8000}"
[ -x .venv/bin/python ] || { echo "No .venv - run ./setup.sh first"; exit 1; }

if command -v ollama >/dev/null 2>&1; then
    if ! curl -fs "${OLLAMA_HOST:-http://localhost:11434}/api/tags" >/dev/null 2>&1; then
        echo "Starting Ollama in the background (log: /tmp/ollama-codelens.log)"
        ollama serve >/tmp/ollama-codelens.log 2>&1 &
        for _ in $(seq 1 20); do
            curl -fs "${OLLAMA_HOST:-http://localhost:11434}/api/tags" >/dev/null 2>&1 && break
            sleep 0.5
        done
    fi
    echo "Mode: hybrid (semantic + keyword) if the embedding model is pulled"
else
    echo "Mode: keyword-only (Ollama not installed)"
fi

export CODELENS_INDEX_PATH="${CODELENS_INDEX_PATH:-$PWD/.codelens_index}"
echo "Index: $CODELENS_INDEX_PATH"
echo "Backend: http://127.0.0.1:${PORT}  (GET /health, POST /index, POST /query)"
exec .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port "$PORT"
