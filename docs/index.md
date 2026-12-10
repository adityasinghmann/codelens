---
hide: [navigation, toc]
---

<div align="center" markdown>

![CodeLens](assets/icon.svg){ width="96" }

# CodeLens

**Search your code by meaning and by name — locally.**

Type what the code *does*, or part of its name. CodeLens finds the function,
across Python, TypeScript, Go, Rust, Java, C/C++ and CUDA, and jumps you there.
No account, no telemetry, no code leaving your machine.

[Install from the Marketplace](https://marketplace.visualstudio.com/items?itemName=adityasinghmann.codelens){ .md-button .md-button--primary }
[Open VSX](https://open-vsx.org/extension/adityasinghmann/codelens){ .md-button }
[Download the .vsix](https://github.com/adityasinghmann/codelens/releases/latest){ .md-button }

<video src="assets/demo.mp4" controls muted playsinline width="100%"></video>

<small>The video is rendered from a real capture by `npm run demo`. This capture ran
without Ollama, so the results are keyword search — the badges and title card say so.</small>

</div>

## Try it in 60 seconds

1. Install CodeLens (button above) and make sure Python 3.10+ is installed.
2. Clone the repository and open its `demo/sample-repo` folder in VS Code.
3. Run **CodeLens: Index Workspace** (the first start builds a private Python
   environment; that takes a minute or two once).
4. Search: `where do we retry failed requests`, `validateToken`,
   `auth in:api -in:tests lang:ts`.

Or skip installing anything: open the repository in **GitHub Codespaces** — the
dev container builds CodeLens and opens the demo for you.

## What makes it different

| | |
|---|---|
| **Hybrid ranking** | Keyword (BM25 over code, names and their camelCase/snake_case words) and semantic (local embeddings) results are fused by reciprocal-rank fusion. Exact names come first. |
| **Works offline, even without Ollama** | Without an embedding model, CodeLens still indexes and answers with keyword search, and says so. Add Ollama later; vectors are filled in incrementally. |
| **Understands code structure** | tree-sitter splits code into functions, methods and classes with their doc comments; Markdown splits by section. |
| **Incremental** | Re-indexing re-embeds only chunks whose text changed; moving code costs nothing. A file watcher keeps the index current. |
| **Measured** | Retrieval quality and latency are measured in CI — see [Evaluation](evaluation.md). |
