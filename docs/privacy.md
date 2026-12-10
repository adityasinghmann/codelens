# Privacy

- **No telemetry.** CodeLens collects nothing and sends nothing about you,
  your code or your searches anywhere.
- **Local only.** The backend binds 127.0.0.1. The only other address it
  contacts is the Ollama server you configure (`codelens.ollamaHost`, default
  `localhost:11434`). If you point that at another machine, code chunks are
  sent there to be embedded — your choice.
- **What is stored, and where.** The index (code chunks, their vectors and a
  keyword index) and the backend's Python environment live in VS Code's global
  storage for the extension. **CodeLens: Clear All Data** deletes both;
  uninstalling removes them where VS Code allows.
- **Bug reports** opened with **Report Issue** contain versions, platform and
  index counts only. File paths in error messages are replaced with `<path>`.
  You see and edit the text before submitting.
- **Logs** stay in VS Code's Output panel.
