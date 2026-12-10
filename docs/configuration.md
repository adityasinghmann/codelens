# Configuration

| Setting | Default | What it does |
|---|---|---|
| `codelens.autoIndex` | `ask` | Index on open: `ask` (once per workspace, remembered), `always`, `never` |
| `codelens.searchScope` | `activeFolder` | `activeFolder` or `allFolders` in a multi-root workspace |
| `codelens.searchMode` | `hybrid` | `hybrid`, `semantic` or `keyword` |
| `codelens.topK` | `10` | Results per search (1–20) |
| `codelens.embedModel` | `nomic-embed-text` | Ollama embedding model (changing it needs **Rebuild Index**) |
| `codelens.explainModel` | `mistral` | Ollama chat model for Explain |
| `codelens.ollamaHost` | `http://localhost:11434` | Where Ollama listens |
| `codelens.maxFileSizeKB` | `1000` | Larger files are not indexed |
| `codelens.pythonPath` | *(auto)* | Interpreter used to build the backend's venv |
| `codelens.ollamaPath` | *(auto)* | `ollama` executable, put on the backend's PATH |
| `codelens.port` | `8000` | Loopback port for the backend |
| `codelens.startupTimeoutSeconds` | `30` | How long to wait for the backend |
| `codelens.autoRestart` | `true` | Restart after a crash (3 times in 5 minutes, with backoff) |
| `codelens.logLevel` | `info` | Output channel verbosity |

## Ignore files

`.codelensignore` uses `.gitignore` syntax and is read alongside `.gitignore`,
at any level. Use it for generated or vendored code you keep in git but never
want in search results.

## Backend environment variables

For running the backend directly (`./start.sh`, Docker):

| Variable | Default |
|---|---|
| `CODELENS_INDEX_PATH` | `./.codelens_index` |
| `OLLAMA_HOST` | `http://localhost:11434` |
| `EMBED_MODEL` / `EXPLAIN_MODEL` | `nomic-embed-text` / `mistral` |
| `CODELENS_VECTOR_BACKEND` | `auto` (`sqlite-vec` if loadable, else `numpy`) |
| `CODELENS_MAX_FILE_BYTES` | `1000000` |
| `EMBED_CONCURRENCY` / `EMBED_BATCH_SIZE` | `4` / `20` |
| `CODELENS_ALLOWED_HOSTS` | *(none)* — extra Host names to accept, for a local proxy |
