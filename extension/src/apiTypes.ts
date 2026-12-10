/**
 * TypeScript mirror of the CodeLens HTTP contract.
 *
 * The authoritative definition is the Pydantic model block in
 * `backend/main.py` - those models are what FastAPI validates every request
 * and response against at runtime, so they cannot drift from the server's
 * behaviour. This file exists only so the extension side is type-checked
 * against the same shapes; when you change a model there, change it here.
 *
 * This replaces the former shared/types.ts, which declared a contract
 * (workspace_path, include_patterns, exclude_patterns, IndexStatus) that
 * neither the backend nor the extension ever used.
 */

/** POST /index request body. */
export interface IndexRequest {
    /** Absolute path to the repository root to index. */
    repo_path: string;
    /** Discard this repository's existing index and rebuild it from scratch. */
    force_reindex: boolean;
}

/** POST /query request body. */
export interface QueryRequest {
    query: string;
    /** 1..20 inclusive; the backend rejects anything outside that range. */
    top_k: number;
    explain: boolean;
    /** hybrid (default), semantic or keyword. */
    mode?: 'hybrid' | 'semantic' | 'keyword';
    /** Search-as-you-type: the final word is matched as a prefix. */
    live?: boolean;
    /**
     * Repository to search. Results are always scoped to exactly one
     * repository; omitting this searches the most recently indexed one.
     */
    repo_path?: string;

    /** Restrict to one language, e.g. "python". */
    language?: string;
    /** Restrict to a repository-relative path prefix, e.g. "backend/". */
    path_prefix?: string;
    /** Restrict to one symbol kind, e.g. "method". */
    symbol_type?: string;
}

/** One search hit. */
export interface QueryResult {
    chunk_id: string;
    symbol_name: string;
    /** Dotted path, e.g. "module.Class.method". */
    qualified_name: string;
    /** function | method | class | interface | module | ... */
    symbol_type: string;
    parent_symbol: string | null;
    file_path: string;
    start_line: number;
    end_line: number;
    language: string;
    chunk_text: string;
    /**
     * Cosine similarity in [0, 1], or null for keyword-only hits.
     * A similarity, not a probability.
     */
    score: number | null;
    /** Fused reciprocal-rank score that ordered the results. */
    rank_score: number | null;
    /** Which search found it. */
    match: 'semantic' | 'keyword' | 'both' | 'filter';
}

/** POST /query response body. */
export interface QueryResponse {
    results: QueryResult[];
    explain_text: string | null;
    query_ms: number;
    total_indexed: number;
    /** What actually ran: hybrid, semantic, keyword, filter or none. */
    mode: string;
    /** Why the answer is degraded (e.g. Ollama down); empty otherwise. */
    warnings: string[];
    /** Query tokens, for highlighting. */
    terms: string[];
    /** Filters understood from the query string and the structured fields. */
    filters: { in?: string[]; not_in?: string[]; lang?: string[]; kind?: string[]; path_prefix?: string[] };
}

/** GET /status response body. */
export interface StatusResponse {
    indexed_chunks: number;
    last_indexed: string | null;
    /** Root of the repository these numbers describe. */
    repo_path: string | null;
    db_path: string;
    embed_model: string;
    watching: boolean;
    embedded_chunks: number;
    indexed_files: number;
    watch_error: string | null;
    schema_version: number;
    index_bytes: number;
    repositories: number;
    indexing: boolean;
}

/** GET /health response body. */
export interface HealthResponse {
    /** Always "codelens" for a real CodeLens backend. */
    service: string;
    version: string;
    /** Bumped on incompatible HTTP contract changes. */
    api_version: number;
    /** Whether the Ollama server answered. */
    ollama: boolean;
    /** Whether the local index directory is present and readable. */
    index: boolean;
    ollama_error: string | null;
    /** hybrid when Ollama answers and the model is pulled, else keyword_only. */
    mode: 'hybrid' | 'keyword_only';
    embed_model: string;
    embed_model_pulled: boolean;
    vector_backend: string;
}

/**
 * POST /index streams these as Server-Sent Events (`data: <json>\n\n`).
 * They are not FastAPI response models, so the backend emits them as plain
 * dicts from indexer_worker(); the shapes below are that emission.
 */
export type IndexEvent =
    IndexProgressEvent | IndexCompleteEvent | IndexErrorEvent | IndexNoticeEvent | IndexCancelledEvent;

/** The run stopped early (cancel, or the client hung up). */
export interface IndexCancelledEvent {
    type: 'cancelled';
    processed_files: number;
    total_files: number;
    duration_ms: number;
}

/** Informational, not an error - e.g. "indexing for keyword search only". */
export interface IndexNoticeEvent {
    type: 'notice';
    message: string;
}

export interface IndexProgressEvent {
    type: 'progress';
    /** Repository-relative path of the file just processed. */
    file: string;
    processed_files: number;
    total_files: number;
    processed_chunks: number;
}

export interface IndexCompleteEvent {
    type: 'complete';
    total_files: number;
    processed_files: number;
    total_chunks: number;
    /** Chunks embedded and written this run. */
    stored: number;
    /** Chunks left alone because their content_hash was unchanged. */
    skipped: number;
    /** Chunks that could not be embedded or stored. */
    failed: number;
    duration_ms: number;
    /** Chunks with a vector, out of indexed_chunks. */
    embedded_chunks: number;
    indexed_chunks: number;
    mode: 'hybrid' | 'keyword_only';
    /** Files left out of the walk, by reason (gitignored, too_large, ...). */
    skipped_files: Record<string, number>;
    /** False when the file watcher could not start; see watch_error. */
    watching: boolean;
    watch_error: string | null;
}

export interface IndexErrorEvent {
    type: 'error';
    message: string;
    /** Repository-relative path, or 'system' for a whole-run failure. */
    file: string;
}


/** POST /explain request body. Never contains search filters. */
export interface ExplainRequest {
    code: string;
    file_path?: string;
    symbol_name?: string;
    language?: string;
    question?: string | null;
}

export interface ExplainResponse {
    explanation: string;
    model: string;
    explain_ms: number;
}

export interface SuggestResponse {
    suggestions: { query: string; why: string }[];
    languages: string[];
    kinds: string[];
}

export interface RepositoryInfo {
    repo_id: string;
    root_path: string;
    created_at: string;
    updated_at: string;
    indexed_chunks: number;
    embedded_chunks: number;
}

export interface RepositoriesResponse {
    repositories: RepositoryInfo[];
}
