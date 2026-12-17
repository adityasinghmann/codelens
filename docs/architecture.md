# Architecture

```
VS Code extension (TypeScript)                       FastAPI backend (Python, 127.0.0.1 only)
┌─────────────────────────────────────┐  HTTP     ┌──────────────────────────────────────────────┐
│ sidebar webview  panel.html/.js     │ ────────► │ POST /index  (SSE progress)  POST /query     │
│   (strict CSP, text-only rendering) │  via host │ POST /explain  GET /suggest  /status /health │
│ searchPanel · indexing · client     │           ├──────────────────────────────────────────────┤
│ backendProcess (spawn, health,      │           │ indexer ── file_filter (.gitignore, caps)    │
│   identity check, auto-restart)     │           │    │      tree_sitter_parser (chunks + docs) │
│ pythonEnv (private venv)            │           │    │      embeddings → Ollama (optional)     │
│ Doctor · logs · walkthrough         │           │    ▼                                         │
└─────────────────────────────────────┘           │ VectorStore Protocol                         │
                                                  │   LocalVectorStore  (numpy cosine)           │
                                                  │   SqliteVecStore    (sqlite-vec cosine)      │
                                                  │   one SQLite file: chunks + FTS5 + vectors   │
                                                  │ query: parse filters → semantic + BM25 →     │
                                                  │        reciprocal-rank fusion → collapse     │
                                                  └──────────────────────────────────────────────┘
```

## Chunking

tree-sitter parses Python, TypeScript/TSX, JavaScript, Go, Rust, Java, C, C++
and CUDA (as C++). Code is split into **leaves** (functions, methods,
constructors — emitted whole) and **containers** (classes, structs, impls,
interfaces, namespaces — emitted header-only: declaration, docstring, fields
and method signatures, without method bodies), so no code is embedded twice.
Doc comments directly above a declaration are part of its chunk; Go methods are
qualified by their receiver. Markdown is split by heading. Anything else, or a
parse failure, falls back to 40-line windows with 10 lines of overlap.

## Identity and incremental indexing

```
chunk_id     = hash(repo_id, file_path, symbol_type, qualified_name[, ordinal])
content_hash = hash(chunk_text)
```

`chunk_id` contains no line numbers, so adding an import above a function does
not change its identity. A file whose content hash is current is skipped without
parsing; the hash is stored only after its chunks are, so an interrupted write is
never mistaken for a finished one, and it includes the version, so each release
parses every file once. Files the walk no longer yields are removed at the end of a
completed pass. Re-indexing a changed file diffs by `chunk_id`: unchanged text
keeps its vector (only line numbers move); changed text is re-embedded; new
chunks are added; vanished ones deleted. A chunk stored without a vector (no
Ollama) is embedded on the first pass that can.

## Store

One SQLite file per index (WAL mode):

- `repositories`, `files`, `chunks` — every row scoped by `repo_id`; search
  cannot run unscoped
- `chunks_fts` — FTS5 external-content index over symbol name, qualified name,
  identifier sub-words, path and body (Porter stemming), kept in sync **by
  triggers**, so it changes in the same transaction as the row
- `embedding` — nullable float32 blob; never a zero vector

Vector search is **exact**: every candidate row is scored, either by a numpy
matrix-vector product or by sqlite-vec's `vec_distance_cosine` inside SQLite.
There is no approximate index. Filters are applied in SQL before any scoring.

## Ranking

1. Filters (`in:`, `-in:`, `lang:`, `kind:`) become one SQL clause for every path.
2. Semantic: the query is embedded; top `max(40, 5·k)` by cosine.
3. Keyword: FTS5 `MATCH` (every token quoted, so input is always literal),
   BM25 weighted symbol 10 · qualified name 4 · sub-words 3 · path 2 · body 1.
4. **Reciprocal-rank fusion**, k = 60: score = Σ 1/(60 + rank). RRF uses only
   ranks because cosine and BM25 live on unrelated scales.
5. An exact symbol-name match gets +0.05 (more than first place in both lists,
   2/61 ≈ 0.033), plus +0.035 if it is spelled exactly as typed, because the
   lookup folds case and underscores; a partial match +0.01 for one- or two-word queries.
6. Overlapping windows are collapsed.

Each result carries `score` (cosine, or null), `rank_score` (fused) and `match`.

## Process model

The backend ships inside the `.vsix` and runs from the extension's install
directory in a private venv keyed by the requirements and interpreter version.
The index lives in VS Code's global storage. The extension adopts an existing
backend only if `/health` identifies it as CodeLens with a compatible
`api_version`, and restarts a crashed backend with backoff.
