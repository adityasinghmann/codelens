# Install

## Requirements

- **VS Code 1.86+** (or VSCodium, Cursor — via Open VSX)
- **Python 3.10+** on `PATH`, or set `codelens.pythonPath`
- **Optional: [Ollama](https://ollama.com)** for semantic search and Explain

## Install the extension

- **Marketplace:** search for *CodeLens — Local Hybrid Code Search* in the
  Extensions view, or `code --install-extension adityasinghmann.codelens`.
- **Open VSX:** `adityasinghmann/codelens`.
- **.vsix:** download from [Releases](https://github.com/adityasinghmann/codelens/releases),
  then *Extensions → ⋯ → Install from VSIX…*

On first start CodeLens creates a private virtual environment in VS Code's
storage and installs its backend's dependencies there (one or two minutes,
once). Nothing is installed globally. The walkthrough (*Help → Get Started*)
covers the rest.

## Add semantic search (optional)

=== "macOS"
    ```bash
    brew install ollama        # or the app from ollama.com
    ollama serve &
    ollama pull nomic-embed-text
    ollama pull mistral        # only for Explain
    ```
=== "Linux"
    Install from <https://ollama.com/download>, then
    ```bash
    ollama pull nomic-embed-text
    ollama pull mistral        # only for Explain
    ```
=== "Windows"
    Run the installer from <https://ollama.com/download>, then in a terminal:
    ```powershell
    ollama pull nomic-embed-text
    ollama pull mistral
    ```

Then run **CodeLens: Index Workspace**. Chunks indexed before Ollama was
available get their vectors on this pass; nothing else is redone.

## Remote development

CodeLens is a *workspace* extension: under Remote-SSH, WSL, Dev Containers and
Codespaces it installs and runs on the remote side, next to the code. Python
must exist there. Ollama, if used, must be reachable from there
(`codelens.ollamaHost`).

## Docker (backend only, no VS Code)

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD:/repos/me:ro" \
  ghcr.io/adityasinghmann/codelens-backend:latest
curl -X POST 127.0.0.1:8000/index -H 'Content-Type: application/json' -d '{"repo_path":"/repos/me"}'
curl -X POST 127.0.0.1:8000/query -H 'Content-Type: application/json' -d '{"query":"retry", "repo_path":"/repos/me"}'
```

`docker compose up` in the repository starts the backend and Ollama together.
Publish ports on `127.0.0.1` only: the API has no authentication.

## From source

```bash
git clone https://github.com/adityasinghmann/codelens && cd codelens
./setup.sh && ./start.sh     # backend on 127.0.0.1:8000
```
