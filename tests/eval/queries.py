"""
Labelled queries over this repository's own code.

Each entry: the query, the category, and the acceptable answers as suffixes
of qualified names (a hit counts if its qualified_name ends with one of them,
after the module prefix). Categories:

  nl        natural-language description, few or no shared words
  symbol    an exact symbol name, possibly in another naming style
  partial   a fragment of an identifier or a couple of its words
  filtered  a query using in: / -in: / lang: / kind:

Keep labels honest: if the code moves, update the label, don't drop the query.
"""

QUERIES = [
    # -- natural language ----------------------------------------------------
    {"q": "where do we retry chunks whose embedding failed", "cat": "nl",
     "expect": ["Indexer.index_file"]},
    {"q": "split camelCase identifiers into words", "cat": "nl",
     "expect": ["text.split_identifier"]},
    {"q": "fuse semantic and keyword rankings", "cat": "nl",
     "expect": ["query.hybrid_search"]},
    {"q": "drop overlapping sliding windows from the results", "cat": "nl",
     "expect": ["query.collapse"]},
    {"q": "refuse to search an index built with a different model", "cat": "nl",
     "expect": ["query._check_model", "query.EmbeddingModelMismatch"]},
    {"q": "decide whether a file is minified", "cat": "nl",
     "expect": ["file_filter.looks_minified"]},
    {"q": "apply nested gitignore rules", "cat": "nl",
     "expect": ["FileFilter.is_gitignored"]},
    {"q": "stop the backend process with escalating signals", "cat": "nl",
     "expect": ["BackendController.stop"]},
    {"q": "check a path cannot escape the workspace folder", "cat": "nl",
     "expect": ["paths.resolveInsideRoot"]},
    {"q": "parse server sent events split across network chunks", "cat": "nl",
     "expect": ["SseParser.push", "sseParser.SseParser"]},
    {"q": "find a python interpreter on windows linux and mac", "cat": "nl",
     "expect": ["pythonEnv.resolveBasePython", "pythonEnv.pathCandidates",
                "pythonEnv.defaultCandidates"]},
    {"q": "create the virtual environment and pip install requirements", "cat": "nl",
     "expect": ["pythonEnv.ensureBackendEnv"]},
    {"q": "debounce file system events before reindexing", "cat": "nl",
     "expect": ["_IndexWorker.submit", "indexer._IndexWorker"]},
    {"q": "handle a file being renamed", "cat": "nl",
     "expect": ["RepoEventHandler.on_moved"]},
    {"q": "build the WHERE clause for search filters", "cat": "nl",
     "expect": ["db_client.filter_sql"]},
    {"q": "compute cosine similarity inside sqlite", "cat": "nl",
     "expect": ["SqliteVecStore._cosine", "SqliteVecStore.vector_search",
                "db_client.SqliteVecStore"]},
    {"q": "drop and rebuild the database when the schema version changes", "cat": "nl",
     "expect": ["LocalVectorStore._init_schema"]},
    {"q": "report that the sqlite database is locked by another writer", "cat": "nl",
     "expect": ["db_client.IndexBusyError", "LocalVectorStore._write"]},
    {"q": "name of a C function from its declarator", "cat": "nl",
     "expect": ["tree_sitter_parser._declarator_name"]},
    {"q": "split markdown into sections by heading", "cat": "nl",
     "expect": ["tree_sitter_parser._markdown_sections"]},
    {"q": "is ollama running and is the embedding model pulled", "cat": "nl",
     "expect": ["main.probe_ollama_models", "main.probe_ollama_sync", "main._model_listed"]},
    {"q": "keep one ollama client per event loop", "cat": "nl",
     "expect": ["Indexer.ollama_client"]},
    {"q": "move a chunk's line numbers without re-embedding it", "cat": "nl",
     "expect": ["LocalVectorStore.update_chunk_lines"]},

    # -- exact symbols ---------------------------------------------------------
    {"q": "fts_match_expression", "cat": "symbol", "expect": ["text.fts_match_expression"]},
    {"q": "parseQuery", "cat": "symbol", "expect": ["query.parse_query"]},
    {"q": "resolveInsideRoot", "cat": "symbol", "expect": ["paths.resolveInsideRoot"]},
    {"q": "keyword_search", "cat": "symbol",
     "expect": ["LocalVectorStore.keyword_search"]},
    {"q": "assignChunkIds", "cat": "symbol", "expect": ["db_client.assign_chunk_ids"]},
    {"q": "IndexBusyError", "cat": "symbol", "expect": ["db_client.IndexBusyError"]},
    {"q": "validate_repo_path", "cat": "symbol", "expect": ["main.validate_repo_path"]},
    {"q": "BackendController.restart", "cat": "symbol",
     "expect": ["BackendController.restart"]},
    {"q": "symbol_key", "cat": "symbol", "expect": ["text.symbol_key"]},

    # -- partial identifiers ---------------------------------------------------
    {"q": "chunk ids", "cat": "partial",
     "expect": ["db_client.assign_chunk_ids", "db_client.chunk_id_for"]},
    {"q": "probe health", "cat": "partial", "expect": ["backendProcess.probeHealth"]},
    {"q": "exact symbols", "cat": "partial", "expect": ["LocalVectorStore.exact_symbols"]},
    {"q": "index terms", "cat": "partial", "expect": ["text.index_terms"]},
    {"q": "env stamp", "cat": "partial", "expect": ["pythonEnv.envStamp"]},
    {"q": "watchdog", "cat": "partial",
     "expect": ["Indexer.start_watchdog", "Indexer.stop_watchdog"]},
    {"q": "sliding window", "cat": "partial",
     "expect": ["tree_sitter_parser._sliding_window"]},

    # -- filtered ----------------------------------------------------------------
    {"q": "stop kind:method lang:ts", "cat": "filtered",
     "expect": ["BackendController.stop"]},
    {"q": "embed in:backend kind:function", "cat": "filtered",
     "expect": ["query.embed_query"]},
    {"q": "search -in:tests kind:method in:backend/db_client", "cat": "filtered",
     "expect": ["LocalVectorStore.search", "LocalVectorStore.vector_search",
                "LocalVectorStore.keyword_search"]},
    {"q": "health lang:py -in:tests", "cat": "filtered",
     "expect": ["main.api_health", "main.HealthResponse"]},
    {"q": "parser in:extension", "cat": "filtered",
     "expect": ["sseParser.SseParser", "SseParser.push", "sseParser.parseEventBlock"]},
]
