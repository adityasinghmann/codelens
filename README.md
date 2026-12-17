<div align="center">

<img src="media/icon.png" width="96" alt="CodeLens">

# CodeLens

### Search your code by meaning and by name — locally

[![CI](https://github.com/adityasinghmann/codelens/actions/workflows/ci.yml/badge.svg)](https://github.com/adityasinghmann/codelens/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**Ask a question in plain English, or type part of a name. Get the function. Jump to the line.**
No account, no API keys, no telemetry, no code leaving the machine.

[Try it](#try-it-in-60-seconds) · [How it works](#architecture) · [Evaluation](#measured-not-claimed) · [Limitations](#limitations) · [Docs](docs/index.md)

<img src="media/demo.gif" width="860" alt="CodeLens demo">

<sub>Rendered from a real capture by <code>npm run demo</code>. This capture ran without Ollama, so every
result is keyword search — the badges and the title card say so.</sub>

</div>

---

## What CodeLens is

A VS Code extension plus a local FastAPI backend that searches a codebase two
ways at once:

- **by meaning** — tree-sitter splits code into functions, classes and methods
  (with their doc comments), a local [Ollama](https://ollama.com) model embeds
  each one, and the query is compared to every chunk by cosine similarity, so
  *"where do user sessions expire?"* can find `invalidate_jwt_token()`;
- **by name and words** — an FTS5 keyword index (BM25) over symbol names, their
  camelCase/snake_case sub-words, paths and code, so `validateToken` finds
  `validate_token` first.

The two rankings are merged with reciprocal-rank fusion. **Ollama is optional:**
without it, CodeLens indexes everything and answers with keyword search, says so,
and fills in the vectors the first time Ollama is available.

Everything runs on your machine. The backend listens on `127.0.0.1` only; the
only other address it talks to is your Ollama (default `localhost:11434`).

## Try it in 60 seconds

1. Build and install the extension. You need Node 20+, Python 3.10+ and the
   `code` command on your `PATH`:
   ```bash
   git clone https://github.com/adityasinghmann/codelens.git && cd codelens
   npm ci && npx vsce package --out codelens.vsix
   code --install-extension codelens.vsix
   ```
2. Open `demo/sample-repo` in VS Code.
3. Run **CodeLens: Index Workspace**. The first start builds a private Python
   environment (a minute or two, once).
4. Search: `where do we retry failed requests` · `validateToken` ·
   `auth in:api -in:tests lang:ts` — the queries in [demo/queries.md](demo/queries.md).

Or open it with no install at all:
[![Open in GitHub Codespaces](https://img.shields.io/badge/Open%20in-Codespaces-blue?logo=github)](https://codespaces.new/adityasinghmann/codelens)
— the dev container builds the extension and opens the demo (keyword mode; there is no Ollama in the container).

| Sidebar | Filters | Without Ollama |
|---|---|---|
| <img src="media/screenshots/results-dark.png" width="260"> | <img src="media/screenshots/filtered-light.png" width="260"> | <img src="media/screenshots/offline-dark.png" width="260"> |

## Features

- **Hybrid search** with a badge on every result saying how it was found
  (`semantic`, `keyword`, `both`) and its cosine similarity when there is one.
- **Query syntax:** `in:src`, `-in:tests`, `lang:py`, `kind:function`; filter
  pills; filter-only queries list symbols. [Full syntax →](docs/usage.md)
- **Search as you type** with stale-response dropping; Quick Pick search too.
- **Explain Selection** and **Find Similar Code** (Explain needs Ollama).
- **Suggestions** built from your repository's own symbols.
- Python, TypeScript/TSX, JavaScript, Go, Rust, Java, **C, C++, CUDA** by
  structure; Markdown by section; YAML/TOML/text by window.
- Respects **`.gitignore`** and **`.codelensignore`**; skips large, binary and minified files.
- **Incremental** indexing and a file watcher; **cancel** any time.
- **Multi-root** workspaces; Remote-SSH, WSL, Dev Containers and Codespaces.
- **Doctor**, **Show Logs**, **Report Issue** (no code or paths in it),
  **Clear Index**, **Clear All Data**, a Get Started walkthrough.
- Backend **auto-restart** with backoff; refuses to adopt a different program on its port.

---

## Architecture

```
┌──────────────────────────── your machine, fully offline ──────────────────────────────┐
│                                                                                        │
│  VS Code extension (TypeScript)                                                        │
│  ┌──────────────────────────────────────┐                                              │
│  │ sidebar webview  panel.html/panel.js │  text-only rendering, nonce-only CSP         │
│  │ searchPanel · indexing · client      │  queries, index progress, cancel             │
│  │ backendProcess                       │  spawn, /health identity, auto-restart       │
│  │ pythonEnv · toolResolver             │  private venv, Python/Ollama discovery        │
│  │ doctor · logger · folders            │  diagnostics, output channel, multi-root     │
│  └──────────────────┬───────────────────┘                                              │
│                     │ HTTP 127.0.0.1 (Host header must be loopback)                    │
│                     ▼                                                                  │
│  FastAPI backend (backend/main.py)                                                     │
│  ┌───────────────────────────┬───────────────────────────────────────────────┐         │
│  │ indexer.py                │ query.py                                      │         │
│  │  file_filter.py           │  parse in:/-in:/lang:/kind: → SearchFilters   │         │
│  │  tree_sitter_parser.py    │  semantic (cosine) ─┐                         │         │
│  │  incremental diff         │  keyword (BM25) ────┼─► RRF + exact-name boost│         │
│  │  embeddings ──► Ollama ◄──┼── query embedding   ┘   → collapse windows    │         │
│  │  (optional)               │                                               │         │
│  └─────────────┬─────────────┴───────────────────────┬───────────────────────┘         │
│                ▼                                     ▼                                 │
│          VectorStore Protocol  (backend/vector_store.py)                               │
│          ┌─────────────────────────────────────────────────────────────┐               │
│          │ LocalVectorStore  exact cosine in numpy                     │               │
│          │ SqliteVecStore    exact cosine in SQLite (sqlite-vec)       │               │
│          │ one SQLite file: repositories · files · chunks (vectors)    │               │
│          │                  chunks_fts (FTS5, trigger-synchronised)    │               │
│          └─────────────────────────────────────────────────────────────┘               │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### How the data is organised

```
repositories  repo_id (hash of the normalised root) · root_path
files         file_id · repo_id · path · content_hash · language
chunks        id · chunk_id · repo_id · file_id · symbol_name · qualified_name · symbol_type
              · parent_symbol · file_path · start_line · end_line · language · chunk_text
              · content_hash · search_terms · symbol_key · embedding (NULL until embedded)
chunks_fts    FTS5 over symbol_name, qualified_name, search_terms, file_path, chunk_text
```

Every search takes a `repo_id`; there is no unscoped search.

## Design decisions

### Why tree-sitter, not fixed-size splits

Splitting code every N lines cuts functions in half. CodeLens parses the real
AST and extracts complete units, split into two kinds:

- **Leaves** — functions, methods, constructors, arrow functions, type aliases.
  Emitted whole; the walk stops there.
- **Containers** — classes, interfaces, `impl` blocks, structs, traits, enums,
  namespaces. Emitted *header-only* (declaration, docstring, fields, method
  signatures — no method bodies); the walk continues inside.

Without that split a class is embedded once with all its methods and again as
one chunk per method. On this repository the split removes about 32% of the
chunk text that would otherwise be embedded.

A **doc comment directly above** a declaration — Go, Rust, Java, C/C++,
TypeScript put it there as a sibling node — is part of its chunk; a comment
separated by a blank line is not. Go methods are qualified by their receiver
(`Limiter.Allow`). C/C++ names come from the declarator chain (they used to be
reported as their return type). Markdown is split by heading. Anything else, or
a parse failure, falls back to a 40-line window with 10 lines of overlap.

### Why hybrid, and why reciprocal-rank fusion

Embeddings are good at intent and bad at exact identifiers; BM25 is the
opposite. Cosine similarity and BM25 live on unrelated scales (BM25 is
unbounded and corpus-dependent), so a weighted sum would need tuning per
repository to mean anything. RRF uses only ranks: score = Σ 1/(60 + rank) over
both lists. An exact symbol-name match gets +0.05, which beats first place in
both lists (2/61 ≈ 0.033), and the spelling that was typed gets a further
+0.035, so `_flush` is not answered with `flush`. The approach follows Nikhil Mourya's
[CodeLens](https://github.com/TryingtobeingNikhil/CodeLens); the
implementation here is independent and its constants were checked by a sweep
(see [Measured](#measured-not-claimed)).

### Why local embeddings, and why optional

`nomic-embed-text` via Ollama keeps code on the machine with no keys or rate
limits. But requiring it meant an offline machine had an empty index — a chunk
that could not be embedded was dropped. Now a chunk is **stored without a
vector** (never with a zero vector), so keyword search finds it at once, and the
next pass that can reach Ollama embeds exactly those chunks. The index run
probes Ollama once, so an offline machine does not wait out a timeout per chunk.

### Why SQLite and exact cosine similarity

The index is one file: copy it, back it up, delete it. Vector search is
**exhaustive and exact** — every candidate row is scored — with no ANN index.
Filters run in SQL before any scoring. Two interchangeable implementations sit
behind the `VectorStore` Protocol and run the same test suite:

- `LocalVectorStore` — reads `(chunk_id, embedding)` only, one numpy
  matrix-vector product, `argpartition` for the top *k*
- `SqliteVecStore` — sqlite-vec's `vec_distance_cosine()` in the same SELECT
  as the filters, `ORDER BY … LIMIT k`; the vectors never enter Python

sqlite-vec's own `vec0` KNN table is deliberately not used: KNN-then-filter
loses results whenever a filter excludes some of the k nearest.

The keyword index is an FTS5 **external-content** table kept in sync by
triggers, so it changes in the same transaction as the row it describes —
tested with FTS5's own integrity check after every write path.

### Incremental indexing

```
chunk_id     = hash(repo_id, file_path, symbol_type, qualified_name[, ordinal])
content_hash = hash(chunk_text)
```

`chunk_id` excludes line numbers, so adding an import above a function costs no
embedding. A file whose content hash is current is skipped without parsing; the
hash is recorded only after its chunks are written, so a crash cannot mark a
half-written file as done. Re-indexing a changed file diffs against what is stored:

| Case | Action |
|---|---|
| same `chunk_id`, same `content_hash`, has a vector | keep it; update line numbers only |
| same `chunk_id`, same `content_hash`, no vector yet | embed it (backfill) |
| same `chunk_id`, different `content_hash` | re-embed, update in place |
| new `chunk_id` | embed and insert |
| stored `chunk_id` no longer present | delete |

`{A:h1, B:h2, C:h3}` → `{A:h1, B:h99, D:h4}` costs exactly two embeddings.

### Repository isolation, watching, robustness

- `repo_id` derives from the resolved, case-normalised root, so `C:\Repo` and
  `c:\repo` are one repository; repositories never see each other's chunks.
- The watcher handles create, modify, delete and move, debounced per path, on
  one long-lived loop, with the same file predicate as the full walk
  (`.gitignore`, size, binary, minified). If it cannot start, the index still
  completes and `/status` says why it is not watching.
- Each file's chunks are written in one transaction. A SIGKILL mid-index leaves
  every file whole or absent and the next run finishes the job (tested).
- The embedding dimension and model are recorded; a mismatch is refused (409),
  never scored.

### Security

The backend binds `127.0.0.1`, refuses non-loopback `Host` headers (blocking
DNS rebinding from web pages) and admits only VS Code webviews through CORS.
The sidebar renders index content as text, never HTML, under a nonce-only CSP.
Jump-to-file refuses paths outside the workspace. In Restricted Mode nothing
starts. See [SECURITY.md](SECURITY.md).

---

## Measured, not claimed

Every number here comes from a script in this repository; CI enforces floors.

**Retrieval quality with a real embedding model** (`nomic-embed-text` through
Ollama, on a GitHub Actions runner), over two sets of labelled queries:

| corpus | mode | Recall@1 | Recall@5 | MRR@10 |
|---|---|---|---|---|
| demo (25 queries) | semantic | 0.880 | 1.000 | 0.930 |
| | keyword | 0.840 | 1.000 | 0.913 |
| | **hybrid** | **0.920** | **1.000** | **0.960** |
| this repository (44 queries) | semantic | 0.841 | 0.955 | 0.894 |
| | keyword | 0.773 | 0.977 | 0.863 |
| | **hybrid** | 0.818 | **0.977** | **0.902** |

> **Read these honestly.** The query sets are small and were labelled by this
> project, so one query is worth 2–4 points. Hybrid has the best MRR on both and
> is never behind on Recall@5; on this repository semantic-only ranks one more
> query first. Every push is also checked against floors using a deterministic
> lexical stand-in, because the per-push CI has no model.

**Real repositories** — `python -m scripts.benchmark_repo`, keyword index, 4-CPU
GitHub runners, the slower of two runs:

| repository | files | lines | chunks | first index | nothing changed | peak memory |
|---|---|---|---|---|---|---|
| Django 5.1 | 3,498 | 636 k | 37,100 | 44.4 s | 3.8 s | 86 MB |
| CPython 3.13.0 | 3,868 | 2.2 M | 99,380 | 61.3 s | 4.0 s | 207 MB |
| TypeScript 5.6.2 | 43,722 | 3.7 M | 182,743 | 459.8 s | 47.1 s | 171 MB |

In each, 200 sampled symbols searched by exact name all came back first.

**Latency** — hybrid top-8 p95 with 768-dimension vectors, 100 queries, worst of
six runs on GitHub runners: 37 ms at 5,000 chunks, 131 ms at 20,000, 294 ms at
50,000. At 50,000 chunks sqlite-vec halves semantic p95 against numpy (47–55%
lower).

**Parsing** — `python -m scripts.benchmark_parse`: 1,100–1,580 files/s
(114–164k lines/s) through tree-sitter chunking, depending on the machine. **On a 15 W laptop** (Ryzen 5
7530U) all 410 Python tests pass on Python 3.10, and hybrid p95 stays under
85 ms up to 5,000 chunks.

**Budgets** — `python -m scripts.perf_budget` (CI fails at +20%), baselines
recorded on the GitHub Actions Ubuntu runner: backend cold start 723 ms, idle
memory 86 MB, peak while indexing 200 files 108 MB, re-index of one edited file
1.9 ms, hybrid p95 at 20k chunks 193 ms. (The 2-CPU development container
measured 470 ms / 80 MB / 102 MB / 1.9 ms / 93 ms; the runner is slower.)

Details: [docs/evaluation](docs/evaluation.md).

---

## Setup

### Using the extension

Install it (above). On first activation it finds Python (setting → `PATH` →
platform defaults, including the Windows `py -3` launcher), creates a private
venv in VS Code's global storage, installs `requirements.txt`, starts the
backend on `127.0.0.1:8000` and waits for `/health`. The index lives in the
same global storage — not in your repository, and not in the install directory
(where every update used to wipe it).

### Running the backend directly

```bash
./setup.sh      # .venv, backend + dev tools, extension build; Ollama optional
./start.sh      # backend on 127.0.0.1:8000
```

or with Docker (`docker compose up` starts the backend and Ollama, both on
loopback). See [Install](docs/install.md).

### Configuration

All settings, with defaults, are in [Configuration](docs/configuration.md).
The common ones: `codelens.autoIndex`, `codelens.searchScope`,
`codelens.searchMode`, `codelens.embedModel`, `codelens.ollamaHost`,
`codelens.maxFileSizeKB`, `codelens.port`.

## API contract

`GET /health` · `POST /index` (SSE) · `POST /index/cancel` · `POST /query` ·
`POST /explain` · `GET /suggest` · `GET /status` · `GET /repositories` ·
`POST /clear` · `POST /clear_all`. The Pydantic models in `backend/main.py` are
the source of truth; `extension/src/apiTypes.ts` mirrors them.
[Reference →](docs/api.md)

## Running the tests

```bash
python -m pytest -q          # 400+ runs: every store test against numpy AND sqlite-vec
npx jest                     # extension: webview XSS, lifecycle, SSE, paths, multi-root, Doctor
python -m tests.eval.run     # retrieval quality (add --corpus demo, --embedder ollama)
python -m scripts.benchmark_search
python -m scripts.benchmark_repo PATH  # index and search a real checkout
python -m scripts.benchmark_parse  # tree-sitter parsing throughput
python -m scripts.perf_budget
npm run demo                 # regenerate the video, GIFs and screenshots
```

No test needs Ollama or network access. CI runs Python 3.10 and 3.12 on Ubuntu
and Windows plus macOS, the performance budgets, and a smoke test that installs
the packaged `.vsix` into a fresh VS Code on all three platforms, indexes the
demo repository without Ollama and checks three queries.

---

## Limitations

Current, real, and worth knowing before relying on this:

- **Vector search is exhaustive.** Linear in corpus size: 45–80 ms per
  semantic query over 20,000 chunks on a GitHub runner. There is no ANN index.
- **The first semantic index is slow** — one Ollama round-trip per chunk,
  bounded to 4 at a time. Keyword search is available immediately.
- **The quality evaluation is small**: 69 queries over two codebases, labelled by
  this project. It catches regressions; it is not an independent benchmark.
- **Changing `codelens.embedModel` invalidates the vectors.** Semantic queries
  are refused until **Rebuild Index**, rather than returning meaningless scores.
- **Schema upgrades rebuild the index** (it is a cache): re-index after updating.
- **One live watcher per backend.** Several repositories can be indexed and
  searched; only the most recently indexed is watched. Others catch up on their
  next (incremental) index.
- **Container chunks are header-only**, so text that only exists inside a
  method body matches the method, never its class.
- **Package-level comments are not indexed** (a Go `// Package x …` comment is
  attached to no declaration).
- **`symbol_type` and `qualified_name` are best-effort** per grammar; same-named
  symbols in one file are told apart by a positional ordinal.
- **CUDA is parsed with the C++ grammar**, which recovers around
  `__global__`/`__device__` but is not a CUDA grammar.
- **No authentication.** The backend assumes a single trusted local user.

## Possible future extensions

Not implemented. Nothing in this section exists in the code.

- An approximate index (HNSW/IVF) for repositories where linear scan stops being acceptable
- A cross-encoder reranker over the fused top results
- Watching more than one repository at once
- Reusing git to bound re-indexing to changed files
- Cross-file relationships ("callers of this")
- Evaluation on an independent, larger code-search benchmark

---

## Project structure

```
codelens/
├── backend/
│   ├── main.py                 # FastAPI app + the API contract models
│   ├── query.py                # query language, hybrid search, RRF, explain
│   ├── indexer.py              # walk, incremental diff, embedding, watcher
│   ├── file_filter.py          # .gitignore/.codelensignore, size, binary, minified
│   ├── tree_sitter_parser.py   # AST chunking, doc comments, Markdown sections
│   ├── text.py                 # identifier splitting, FTS5 query building
│   ├── vector_store.py         # VectorStore Protocol + SearchFilters
│   ├── db_client.py            # LocalVectorStore, SqliteVecStore, schema, FTS5
│   ├── suggest.py              # suggestions from the repository's symbols
│   └── config.py
├── extension/
│   ├── src/                    # extension host (TypeScript)
│   ├── media/                  # webview: panel.html, panel.js; walkthrough
│   └── test/                   # Jest tests; smoke/ for the clean-machine test
├── tests/                      # pytest suite; eval/ for retrieval quality
├── demo/                       # sample repository, queries, capture + renderer
├── scripts/                    # benchmark, performance budgets, version bump
├── docs/                       # documentation site (MkDocs)
├── media/                      # icon, demo video/GIF, screenshots
└── .github/                    # CI, release, docs, demo, CodeQL, Dependabot
```

## Contributing, security, releases

[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) ·
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md) ·
[docs/RELEASING.md](docs/RELEASING.md)

## Credits

This project and [Nikhil Mourya's CodeLens](https://github.com/TryingtobeingNikhil/CodeLens)
grew from the same hackathon code. Hybrid ranking with reciprocal-rank fusion
and an exact-symbol bonus, identifier sub-word indexing, the `in:`/`lang:`/`kind:`
query language and repository-derived suggestions follow ideas from his version
(MIT); they are re-implemented here behind this project's `VectorStore` Protocol.

MIT licensed. No telemetry.
