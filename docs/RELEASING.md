# Releasing CodeLens

A release is one git tag. Everything after the tag is automated by
`.github/workflows/release.yml`; what follows is the one-time setup that only
a human can do (accounts and tokens), then the routine.

## One-time setup

### 1. VS Code Marketplace publisher

1. Sign in at <https://marketplace.visualstudio.com/manage> with a Microsoft account.
2. Create a publisher with the ID **`adityasinghmann`** — it must equal the
   `publisher` field in `package.json`.
3. Create an Azure DevOps personal access token: <https://dev.azure.com> → User
   settings → Personal access tokens → New token.
   - Organization: **All accessible organizations**
   - Scopes: **Custom defined → Marketplace → Manage**
   - Expiry: up to one year (put a reminder in your calendar).
4. In the GitHub repository: **Settings → Secrets and variables → Actions → New
   repository secret**, name **`VSCE_PAT`**, value the token.

### 2. Open VSX (for VSCodium, Cursor, Gitpod, …)

1. Sign in at <https://open-vsx.org> with GitHub and sign the Publisher Agreement
   (Settings → Publisher Agreement).
2. Create an access token (Settings → Access Tokens).
3. Create the namespace once: `npx ovsx create-namespace adityasinghmann -p <token>`.
4. Add the token as the repository secret **`OVSX_PAT`**.

### 3. GitHub Container Registry

Nothing to do: the workflow pushes `ghcr.io/adityasinghmann/codelens-backend`
with the built-in `GITHUB_TOKEN`. After the first release, make the package
public if you want anonymous pulls (Packages → codelens-backend → Package
settings → Change visibility).

### 4. GitHub Pages (docs site)

Settings → Pages → Build and deployment → Source: **GitHub Actions**.

If a secret is missing, that publishing step is skipped with a clear log line;
the GitHub Release and the container image are still produced.

## Each release

```bash
python -m scripts.bump_version 0.6.0     # backend, package.json, pyproject, CHANGELOG
# edit CHANGELOG.md: describe the release under [0.6.0]
git commit -am "Release 0.6.0"
git tag v0.6.0
git push && git push --tags
```

The tag runs the full CI matrix and the clean-machine smoke test first; only if
they pass does it publish:

- a GitHub Release with the `.vsix`, the changelog section and `media/demo.gif`
- `ghcr.io/adityasinghmann/codelens-backend:0.6.0` and `:latest` (amd64 + arm64)
- the VS Code Marketplace and Open VSX listings (when the secrets exist)

The tag must match the version in `package.json`; the workflow refuses a
mismatch rather than publishing the wrong number.
