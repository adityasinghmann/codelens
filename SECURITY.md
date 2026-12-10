# Security policy

## Reporting a vulnerability

Please report privately through **[GitHub Security Advisories](https://github.com/adityasinghmann/codelens/security/advisories/new)**
— not in a public issue. Include what an attacker could do, and steps to
reproduce. You should hear back within a week. Fixes are released as a patch
version and credited (unless you prefer otherwise).

## Supported versions

The latest minor release receives security fixes.

## Security model, briefly

- The backend listens on **127.0.0.1 only** and has **no authentication**: any
  local process can query it. It refuses requests whose `Host` header is not a
  loopback name, which blocks DNS-rebinding attacks from web pages, and CORS
  admits only VS Code webviews.
- The sidebar webview renders every string from the index as text, never HTML,
  under a nonce-only Content-Security-Policy.
- Jump-to-file refuses paths that resolve outside the workspace.
- In VS Code's Restricted Mode nothing is started or indexed.
- CodeLens makes no network calls except to the local backend and to the
  Ollama address you configure (default `localhost:11434`). There is no
  telemetry.
- The Docker image runs as a non-root user; publish its port on loopback only.
