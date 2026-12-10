## What and why

<!-- What was wrong or missing, and what this changes. -->

## How it was verified

<!-- Tests added or changed; commands run; real measured numbers if performance or
     retrieval quality is affected (python -m tests.eval.run, scripts/benchmark_search.py). -->

## Checklist

- [ ] `python -m pytest -q` and `npx jest` pass
- [ ] Schema changed? `SCHEMA_VERSION` bumped in `backend/db_client.py`
- [ ] HTTP contract changed? `backend/main.py` models, `extension/src/apiTypes.ts`, and `API_VERSION` if incompatible
- [ ] User-visible change? `CHANGELOG.md` under **Unreleased**
- [ ] No unmeasured numbers in docs or commit messages
