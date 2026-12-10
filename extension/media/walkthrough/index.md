# Index

**CodeLens: Index Workspace** walks the folder, respects `.gitignore` and
`.codelensignore`, skips files over 1 MB, binaries and minified bundles, and splits
code into functions, methods and classes with tree-sitter (Python, TypeScript,
JavaScript, Go, Rust, Java, C, C++, CUDA; Markdown by section).

Re-indexing is incremental: unchanged code is never re-embedded. A file watcher
keeps the index current as you save. Cancel at any time — what was indexed stays
searchable.
