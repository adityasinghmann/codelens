# Troubleshooting

Start with **CodeLens: Doctor**. It checks each item below and prints a fix for
anything wrong. **CodeLens: Show Logs** has the details, including the backend's
own output.

| Doctor says | What to do |
|---|---|
| **Python — FAIL** | Install Python 3.10+ from python.org, or set `codelens.pythonPath`. On Debian/Ubuntu also `apt install python3-venv`. |
| **Backend environment — WARN, not provisioned** | Run **CodeLens: Restart Backend**; the first start builds it. If pip fails, the log quotes pip's error (often a missing wheel for a very new Python — try 3.12). |
| **Backend — FAIL, nothing answered** | **Restart Backend**, then **Show Logs** for the traceback. |
| **Backend — FAIL, port used by another program** | Something else is on port 8000. Stop it, or set `codelens.port`. |
| **Backend — FAIL, speaks API …** | An older CodeLens backend (e.g. one you started by hand) is on the port. Stop it. |
| **Ollama — WARN** | Optional. Without it search is keyword-only. Install and start Ollama for semantic search. |
| **Embedding model — WARN, not pulled** | `ollama pull nomic-embed-text`, then **Index Workspace**. |
| **File watcher — WARN** | Edits are picked up at the next index. On Linux, raise the inotify limit: `echo fs.inotify.max_user_watches=524288 \| sudo tee -a /etc/sysctl.conf && sudo sysctl -p`. |
| **Disk usage — WARN** | **CodeLens: Clear All Data** removes every index and the venv. |

## Other symptoms

**Results are all `keyword`, never `semantic`.** The status bar says `keyword`
when there are no vectors. Start Ollama, pull the model and re-index.

**"This index was built with embedding model X" (409).** You changed
`codelens.embedModel`. Run **CodeLens: Rebuild Index (full)**.

**A file is missing from results.** It may be gitignored, in `.codelensignore`,
over `codelens.maxFileSizeKB`, binary or minified. The index summary lists how
many files were skipped and why.

**Explain says the model is not pulled.** `ollama pull mistral` (or your
`codelens.explainModel`).

**Restricted Mode.** CodeLens does nothing in an untrusted workspace. Trust it
(*Manage Workspace Trust*) to enable search.

Still stuck? **CodeLens: Report Issue** opens a GitHub issue with versions and
counts filled in — no code, paths or queries.
