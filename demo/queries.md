# Demo queries

These run against [`demo/sample-repo`](sample-repo) in the demo video and GIFs,
and the same list (`queries.json`) is part of the retrieval evaluation
(`python -m tests.eval.run --corpus demo`), so every demo is also a regression test.

| Scene | Query | What it shows |
|---|---|---|
| Semantic | `where do we retry failed requests` | Finds `retry_with_backoff` (Python), `fetchWithRetry` (TypeScript) and the Go proxy's retrying transport — none of which contain the word "failed requests" verbatim. |
| Exact symbol | `validateToken` | Exact-name boost: the TypeScript `validateToken`, Python `validate_token` and Go `ValidateToken` all match, whatever the naming style. |
| Partial identifier | `retry` | Identifier sub-words: `fetchWithRetry`, `RetryingTransport`. |
| Filtered | `auth in:api -in:tests lang:ts` | Only TypeScript under an `api/` folder, tests excluded — shown as removable pills. |
| Explain | select `retry_with_backoff` → Explain Selection | A local model explains it beside the editor. |
| Find Similar | `RetryingTransport.RoundTrip` → Similar | Other retry loops in other languages. |
| Offline | `rate limit requests per client` with Ollama stopped | Keyword search still answers (`Limiter.Allow`), with a banner saying why. |
