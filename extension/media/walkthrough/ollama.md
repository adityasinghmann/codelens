# Semantic search (optional)

Without Ollama, CodeLens uses **keyword search**: BM25 over symbol names, their
camelCase/snake_case words, paths and code. Exact names still jump to the top.

For **search by meaning**, add Ollama:

| OS | Install | Then |
|---|---|---|
| macOS | `brew install ollama` or the app from ollama.com | `ollama pull nomic-embed-text` |
| Linux | see ollama.com/download | `ollama pull nomic-embed-text` |
| Windows | the installer from ollama.com | `ollama pull nomic-embed-text` |

Re-index afterwards; vectors are filled in for chunks that have none.
For **Explain**, also `ollama pull mistral` (or set `codelens.explainModel`).
