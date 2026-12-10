#!/usr/bin/env bash
# ============================================================
# CodeLens - development setup (macOS and Linux).
#
# Creates a project-local virtual environment in .venv, installs the backend
# and its test dependencies into it, and builds the VS Code extension.
#
# Ollama is OPTIONAL. Without it CodeLens indexes and answers with keyword
# search (BM25 over code and identifiers); with it, semantic search is added.
# This script never installs Ollama for you and never pipes a script from the
# internet into a shell. On Windows, use the VS Code extension, which
# provisions its own environment.
# ============================================================
set -euo pipefail

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
ok()   { printf "${GREEN}ok${NC}    %s\n" "$*"; }
warn() { printf "${YELLOW}note${NC}  %s\n" "$*"; }
fail() { printf "${RED}error${NC} %s\n" "$*"; exit 1; }

cd "$(dirname "$0")"
EMBED_MODEL="${EMBED_MODEL:-nomic-embed-text}"

# 1. Python 3.10+ -------------------------------------------------------------
PYTHON=""
for py in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$py" >/dev/null 2>&1 && \
       "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        PYTHON="$py"; break
    fi
done
[ -n "$PYTHON" ] || fail "Python 3.10+ not found. Install it from https://python.org"
ok "Python: $($PYTHON --version)"

# 2. Virtual environment --------------------------------------------------------
if [ ! -x .venv/bin/python ]; then
    "$PYTHON" -m venv .venv || fail "Could not create .venv (on Debian/Ubuntu: apt install python3-venv)"
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
.venv/bin/python -m pip install --quiet -e ".[dev]"
ok "Backend installed into .venv"

# 3. Ollama (optional) ----------------------------------------------------------
if command -v ollama >/dev/null 2>&1; then
    ok "Ollama found: $(command -v ollama)"
    if ollama list 2>/dev/null | grep -q "^${EMBED_MODEL}"; then
        ok "Embedding model ${EMBED_MODEL} is pulled"
    else
        warn "Embedding model not pulled. For semantic search run: ollama pull ${EMBED_MODEL}"
    fi
else
    warn "Ollama not found. CodeLens will use keyword search only."
    warn "For semantic search, install Ollama from https://ollama.com, then: ollama pull ${EMBED_MODEL}"
fi

# 4. Extension (optional) -------------------------------------------------------
if command -v npm >/dev/null 2>&1; then
    npm ci --silent && npx tsc -p ./ && ok "VS Code extension built (dist/)"
else
    warn "npm not found - skipping the extension build"
fi

echo
ok "Done. Start the backend with: ./start.sh"
