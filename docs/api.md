# HTTP API

The backend listens on `127.0.0.1` only. Requests must carry a loopback `Host`
(`127.0.0.1`, `localhost`, `[::1]`). The Pydantic models in `backend/main.py`
are the source of truth; `extension/src/apiTypes.ts` mirrors them.

## `GET /health`

```json
{"service": "codelens", "version": "0.5.0", "api_version": 2,
 "ollama": false, "index": true, "ollama_error": "All connection attempts failed",
 "mode": "keyword_only", "embed_model": "nomic-embed-text",
 "embed_model_pulled": false, "vector_backend": "sqlite-vec"}
```

## `POST /index` → Server-Sent Events

Body: `{"repo_path": "/abs/path", "force_reindex": false}`. Events
(`data: <json>\n\n`):

| type | fields |
|---|---|
| `notice` | `message` — e.g. "Indexing for keyword search only: …" |
| `progress` | `file`, `processed_files`, `total_files`, `processed_chunks` |
| `error` | `message`, `file` (one file failed; the run continues) |
| `complete` | `total_files`, `processed_files`, `total_chunks`, `stored`, `skipped`, `failed`, `duration_ms`, `embedded_chunks`, `indexed_chunks`, `mode`, `skipped_files`, `watching`, `watch_error` |
| `cancelled` | `processed_files`, `total_files`, `duration_ms` |

409 if the same repository is already indexing; 503 if the index is locked by
another process. `POST /index/cancel {"repo_path"}` stops at the next file;
closing the stream does too.

## `POST /query`

```json
{"query": "auth in:api -in:tests lang:ts", "repo_path": "/abs/path", "top_k": 8,
 "mode": "hybrid", "live": false, "explain": false,
 "language": null, "path_prefix": null, "symbol_type": null}
```

Response:

```json
{"results": [{"chunk_id": "…", "symbol_name": "validateToken",
   "qualified_name": "auth.validateToken", "symbol_type": "function",
   "parent_symbol": null, "file_path": "web/src/api/auth.ts",
   "start_line": 14, "end_line": 23, "language": "typescript",
   "chunk_text": "…", "score": null, "rank_score": 0.06639, "match": "keyword"}],
 "mode": "keyword", "warnings": ["No embeddings yet, …"], "terms": ["auth"],
 "filters": {"in": ["api"], "not_in": ["tests"], "lang": ["typescript", "tsx"], "kind": []},
 "explain_text": null, "query_ms": 2, "total_indexed": 117}
```

`score` is cosine similarity in [0, 1] — never a probability — or null when
there is no vector. 400 for an empty query or unindexed repository; 409 if the
index was built with a different embedding model.

## Other endpoints

| Endpoint | Purpose |
|---|---|
| `POST /explain` `{code, file_path?, symbol_name?, language?, question?}` | explanation from the local chat model; 503 with the fix if unavailable |
| `GET /suggest?repo_path=` | example queries from the repository's own symbols |
| `GET /status` | chunks, embedded chunks, files, watcher, schema, disk use |
| `GET /repositories` | every indexed repository with counts |
| `POST /clear` `{repo_path}` · `POST /clear_all` | forget one / all indexes |
