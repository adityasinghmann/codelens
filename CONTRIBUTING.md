# Contributing to CodeLens

Thanks for helping. This file is the short version; the
[architecture page](https://adityasinghmann.github.io/codelens/architecture/) explains how the pieces fit.

## Set up

```bash
./setup.sh          # .venv with the backend + dev tools, npm ci, extension build
./start.sh          # backend on 127.0.0.1:8000 (Ollama optional)
```

Press **F5** in VS Code to launch an Extension Development Host. On Windows,
create the venv by hand: `py -3 -m venv .venv && .venv\Scripts\pip install -r requirements.txt -e ".[dev]"`.

## Tests

| Command | What it covers |
|---|---|
| `python -m pytest -q` | backend: store (both vector backends), indexer, parser, query, API, crash safety, eval floors |
| `npx jest` | extension: webview safety, lifecycle, SSE, paths, multi-root, Doctor |
| `python -m tests.eval.run [--corpus demo] [--embedder ollama]` | retrieval quality: Recall@1/5, MRR |
| `python -m scripts.benchmark_search` | search latency at 20k chunks |
| `python -m scripts.perf_budget` | the CI performance budgets |
| `npm run demo` | regenerate the demo video, GIFs and screenshots |

No test needs Ollama or network access.

## Conventions

- **Measure, don't claim.** Every number in the docs, README and commit
  messages comes from a command someone can re-run. Exact search is exact; it
  is never called ANN.
- **Commit messages** say what was wrong or missing, what changed, why that
  design, and how it was verified.
- **Schema changes** bump `SCHEMA_VERSION`; the index is a cache and is rebuilt.
- **HTTP contract changes** update `backend/main.py` (the source of truth) and
  `extension/src/apiTypes.ts`; incompatible ones bump `API_VERSION` in both
  `backend/__init__.py` and `extension/src/config.ts`.
- **Webview code** never inserts backend data as HTML.
- If a refactor renames labelled code, update `tests/eval/queries.py`; don't
  delete the query or lower a floor.

## Releasing

See [docs/RELEASING.md](docs/RELEASING.md).
