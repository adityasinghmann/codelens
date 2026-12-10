# Usage

## Search

Open the **CodeLens** view in the activity bar, or press **Ctrl+Shift+Alt+F**
(**⌘⇧⌥F** on macOS). Results update as you type; **Enter** runs a full search
(with Explain, if ticked).

![results](assets/screenshots/results-dark.png){ width="420" }

Each result shows **how it was found** — `semantic`, `keyword` or `both` — and,
when there is a vector, its cosine similarity. Click to open at the line;
**Copy**, **Explain** and **Similar** are on every card.

**CodeLens: Search (Quick Pick)** does the same from the command palette.

## Query syntax

Filters go anywhere in the query and are shown as pills (click to remove):

| Filter | Meaning | Examples |
|---|---|---|
| `in:<dir or file>` | under a directory at any depth, or a file (extension optional). Repeat for "any of". | `in:api` `in:src/auth` `in:routes` |
| `-in:<dir or file>` | exclude | `-in:tests` `-in:vendor` |
| `lang:<language>` | language | `py` `ts` `js` `go` `rs` `java` `c` `cpp` `cuda` `md` `yaml` `toml` |
| `kind:<kind>` | symbol kind | `function` `method` `class` `interface` `type` `struct` `enum` `module` `section` |

- A query of **only filters** lists matching symbols: `kind:class in:models`.
- **Exact names win:** `validateToken` ranks `validate_token`, `ValidateToken`
  and `validateToken` first, whatever the naming style.
- A filter still being typed (`lang:pyth`) is ignored rather than searched.
- `in:api` matches `api/` and `src/api/`, never `apikeys/`.

## Explain

Select code → right-click → **CodeLens: Explain Selection** (**Ctrl+Shift+Alt+E**).
A local chat model (default `mistral`) explains it beside the editor. Needs Ollama.

## Find Similar

Select code → **CodeLens: Find Similar Code**, or **Similar** on a result. The
code itself is the query (semantic when available).

## Indexing

- **CodeLens: Index Workspace** — incremental; only changed chunks are re-embedded.
- **CodeLens: Rebuild Index (full)** — from scratch (after changing the embedding model).
- **Cancel** from the sidebar or the notification; what was indexed stays searchable.
- Respected: `.gitignore`, `.codelensignore`, `codelens.maxFileSizeKB`; binaries
  and minified bundles are skipped.

## Multi-root workspaces

Each folder has its own index. `codelens.searchScope` chooses the active editor's
folder (default) or **all folders**, merged by rank. **Index All Workspace
Folders** indexes each.
