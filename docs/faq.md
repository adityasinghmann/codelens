# FAQ

**Does my code leave my machine?**
No. The backend listens on 127.0.0.1; embeddings and explanations come from
your local Ollama. There is no telemetry. See [Privacy](privacy.md).

**Do I need Ollama?**
No. Without it CodeLens indexes everything and answers with keyword search
(BM25 over code, names and their sub-words, with exact-name boosting). Ollama
adds search by meaning, and Explain.

**Why is it called hybrid?**
Two rankings — semantic similarity and keyword relevance — are merged with
reciprocal-rank fusion. Exact names come first. Each result says which found it.

**Is the vector search approximate?**
No. It is exact: every candidate is scored. At the size of one repository that
is fast enough (≈50 ms for 20,000 chunks on 2 CPUs; see
[Evaluation](evaluation.md)), and it never misses a result.

**Which languages?**
Python, TypeScript/TSX, JavaScript, Go, Rust, Java, C, C++, CUDA by structure;
Markdown by section; YAML, TOML and text by window.

**Where is the index stored?**
In VS Code's global storage for the extension, never in your repository.
**Clear Index** / **Clear All Data** remove it.

**Does it work over SSH / WSL / in containers / Codespaces?**
Yes — it runs on the remote side, next to the code.

**How is this related to other projects named CodeLens?**
This project and Nikhil Mourya's
[CodeLens](https://github.com/TryingtobeingNikhil/CodeLens) grew from the same
hackathon code. Hybrid ranking, the query language and the suggestions follow
ideas from his version, re-implemented here. VS Code's built-in "CodeLens"
(the references-above-functions feature) is unrelated.
