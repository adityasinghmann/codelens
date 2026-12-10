#!/usr/bin/env bash
# Build everything the demo needs inside the dev container.
set -euo pipefail
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt -e ".[dev]"
npm ci --silent
npx tsc -p ./
npx vsce package --out codelens.vsix
echo "CodeLens built. The extension installs when VS Code attaches; open the CodeLens view and search."
