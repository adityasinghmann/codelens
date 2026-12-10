# Architecture

## Request flow

Browsers talk to the **gateway**, which checks the JWT, applies a per-client
token-bucket rate limit and proxies to the **orders service**. The orders
service owns the database. Slow work (image resizing, invoice PDFs) is pushed
onto the **worker** queue.

## Retries

Every outbound HTTP call retries transient failures with exponential backoff
and full jitter. The gateway proxy retries idempotent requests only.

## Authentication

Tokens are HMAC-signed JWTs. The gateway validates the signature and expiry;
the orders service re-validates for defence in depth.
