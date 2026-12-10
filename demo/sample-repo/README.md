# Acme Orders (CodeLens demo repository)

A small, realistic multi-language codebase used to demonstrate and test CodeLens.
It is not a working product; it exists so that natural-language questions have
clear right answers.

| Part | Language | What it does |
|---|---|---|
| `services/orders` | Python | HTTP API for orders, auth, payments, the database layer |
| `web` | TypeScript | Browser client, cart state, auth middleware |
| `gateway` | Go | Edge gateway: rate limiting, JWT checks, reverse proxy |
| `worker` | Rust | Background job queue: image resizing, invoices |

See `../queries.md` for the demo queries.
