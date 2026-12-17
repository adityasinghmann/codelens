# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/). One version covers the extension,
the backend and the Python package; `python -m scripts.bump_version X.Y.Z`
keeps them in step.

## [Unreleased]

### Added
- **Benchmarks workflow** (`.github/workflows/benchmarks.yml`): retrieval quality
  with a real embedding model, latency at three index sizes, three pinned
  open-source repositories, and coverage, all on GitHub runners.
- `python -m scripts.benchmark_repo PATH` indexes and searches a real checkout.

### Changed
- Re-indexing skips files whose content has not changed without parsing them.
- CI tests a branch through its pull request instead of testing every commit twice.

### Fixed
- A file deleted while nothing was watching stayed searchable forever. A completed
  index pass now removes it.
- Searching for an exact name ranks the spelling that was typed first: `_flush`
  used to return `flush`.
- Watcher tests failed at random on loaded Windows runners.

## [0.5.0] - 2026-12-10

### Added
- **Hybrid search.** An FTS5 keyword index (BM25 over symbol names, identifier
  sub-words, paths and code, with Porter stemming) is fused with semantic search
  by reciprocal-rank fusion. Exact symbol names rank first in any naming style.
- **Works without Ollama.** Chunks are indexed for keyword search when no
  embedding model is available, and vectors are filled in on the next pass that
  can reach one. `/health` reports `hybrid` or `keyword_only`.
- **Query language:** `in:`, `-in:`, `lang:`, `kind:` filters, applied before
  ranking; filter-only queries; live prefix search while typing.
- **Optional sqlite-vec backend** for exact cosine inside SQLite (used when the
  extension loads; numpy otherwise). Both run the full test suite.
- **Explain** (`POST /explain`, Explain Selection) and **Find Similar**.
- **Suggestions** built from the indexed repository's own symbols.
- **C, C++, CUDA and Markdown** chunking; doc comments attached to their
  declarations; Go methods qualified by receiver.
- **.gitignore / .codelensignore**, a file size cap, and binary/minified skips.
- Sidebar rebuilt: live search, filter pills, match badges, term highlighting,
  Copy / Explain / Similar on every result, strict CSP.
- Quick Pick search, walkthrough, Doctor, Show Logs, Report Issue, Clear Index,
  Clear All Data, auto-index on open, multi-root workspaces, Restricted Mode.
- Backend auto-restart with backoff; index cancel; `/clear`, `/repositories`.
- Retrieval evaluation (`python -m tests.eval.run`) with CI floors, a crash-safety
  test, performance budgets, generated demo video/GIFs/screenshots, Docker image,
  release automation and a documentation site.

### Changed
- Index schema 3 (rebuilt automatically on first start; re-index to restore).
- The index lives in VS Code's global storage instead of the extension's
  install directory, where every update deleted it.
- `in:x` means a directory (any depth) or a file, never a name prefix.

### Fixed
- Webview XSS: result text was inserted as HTML.
- Syntax highlighting corrupted snippets containing string literals.
- C/C++ functions were named after their return type.
- The watcher could not embed (Ollama client bound to another event loop) and
  ignored edits to non-code files.
- A server on the backend port that was not CodeLens was adopted as the backend.
- A watcher that failed to start crashed the index and reported "watching".
- Copy did nothing.

### Security
- The API refuses non-loopback `Host` headers (DNS rebinding).

## [0.2.0]

Baseline before this changelog: semantic search over a SQLite vector store with
exact cosine similarity, incremental re-indexing by stable chunk identity,
repository isolation, a bundled backend with its own virtual environment.
