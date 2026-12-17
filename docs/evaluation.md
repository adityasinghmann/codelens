# Evaluation & performance

Every number here is produced by a script in the repository, and CI fails if
quality or speed regresses past a floor.

## Retrieval quality

`python -m tests.eval.run` indexes a corpus into a temporary index and runs
labelled queries in three modes. Two corpora:

- **repo** — this codebase's backend and extension (44 queries: 23
  natural-language, 9 exact symbols, 7 partial identifiers, 5 filtered)
- **demo** — `demo/sample-repo` (25 queries, including every query in the demo video)

### With a real embedding model

`python -m tests.eval.run --embedder ollama`, model `nomic-embed-text`, run by the
[Benchmarks workflow](https://github.com/adityasinghmann/codelens/actions/workflows/benchmarks.yml)
on a GitHub Actions runner (December 2026). Every chunk was embedded.

| corpus | mode | R@1 | R@5 | MRR@10 | p50 | p95 |
|---|---|---|---|---|---|---|
| demo (25) | semantic | 0.880 | 1.000 | 0.930 | 39.8 ms | 47.2 ms |
| demo | keyword | 0.840 | 1.000 | 0.913 | 2.4 ms | 2.9 ms |
| demo | **hybrid** | **0.920** | **1.000** | **0.960** | 41.1 ms | 50.8 ms |
| repo (44) | semantic | **0.841** | 0.955 | 0.894 | 44.4 ms | 54.5 ms |
| repo | keyword | 0.773 | **0.977** | 0.863 | 3.0 ms | 4.5 ms |
| repo | **hybrid** | 0.818 | **0.977** | **0.902** | 48.5 ms | 58.2 ms |

Latency here includes embedding the query on the runner's CPU, which is most of it.

Hybrid has the best MRR on both corpora. It is not best at everything: on the repo
corpus semantic-only ranks one more query first. Hybrid's one repo query outside
the top 5 is "fuse semantic and keyword rankings" (rank 6).

!!! warning "How much these numbers can carry"
    The sets are small - one query is 2.3 points on repo and 4 on demo - and were
    written and labelled by this project. They catch regressions and compare modes;
    they are not an independent benchmark.

### With the offline stand-in

The per-push CI has no model, so it uses the **hash** embedder: deterministic
signed feature hashing of identifier sub-words. It is *lexical* - it knows nothing
about meaning - and checks the keyword index, fusion and the exact-symbol path.

**demo corpus** (25 queries, 117 chunks):

| mode | R@1 | R@5 | MRR@10 | p50 | p95 |
|---|---|---|---|---|---|
| semantic (hash) | 0.760 | 0.920 | 0.840 | 1.4 ms | 1.8 ms |
| keyword | 0.840 | 1.000 | 0.913 | 0.9 ms | 1.1 ms |
| **hybrid** | **0.920** | **1.000** | **0.950** | 1.9 ms | 2.2 ms |

**repo corpus** (44 queries, 341 chunks):

| mode | R@1 | R@5 | MRR@10 |
|---|---|---|---|
| semantic (hash) | 0.568 | 0.841 | 0.675 |
| keyword | 0.773 | 0.977 | 0.863 |
| hybrid | 0.682 | 0.955 | 0.785 |

Here keyword-only beats hybrid: with a lexical stand-in, the "semantic" half is a
noisier copy of the keyword half, and fusing them costs precision. The real model
above reverses that.

**Constants.** A sweep (`--sweep`, hash embedder) over RRF k ∈ {10, 30, 60, 100}
and the exact-symbol bonus ∈ {0, 0.01, 0.05}: promoting exact names is worth R@1
0.545 → 0.682 on the repo corpus at k = 60; with it on, k changes MRR by at most
0.004, so the standard k = 60 stays. With `nomic-embed-text` the promotion is worth
0.773 → 0.818, and k then makes no difference.

**CI floors** (`tests/test_eval_guard.py`): repo hybrid R@5 ≥ 0.90 and MRR ≥
0.75; every exact-symbol query ranked first; no filtered query loses its answer;
hybrid within one query of the better half; every demo query found (R@5 ≥ 0.95).

## Latency

`python -m scripts.benchmark_search --queries 100`, 768 dimensions, p95, the worst
of six runs (two on each of three GitHub runners: Linux x86_64, 4 CPUs, Python
3.13). Runners differ, so the same measurement varied by up to about 2x between them:

| chunks | keyword top-40 (FTS5) | semantic top-8 (numpy) | semantic top-8 (sqlite-vec) | hybrid top-8 (sqlite-vec) |
|---|---|---|---|---|
| 5,000 | 13.9 ms | 34.2 ms | 19.9 ms | 36.8 ms |
| 20,000 | 46.3 ms | 168.3 ms | 80.0 ms | 131.3 ms |
| 50,000 | 105.0 ms | 357.9 ms | 188.2 ms | 294.1 ms |

Both backends are exact. sqlite-vec is faster at every size - 47-55% lower p95 at
50,000 chunks, comparing within each run - which is why `auto` prefers it.

## Real repositories

`python -m scripts.benchmark_repo PATH` runs the backend's indexing steps over a
real checkout, keyword-only (embedding cost belongs to the model and its machine).
Pinned tags, the slower of two runs for each column, Linux x86_64, 4 CPUs, Python 3.13:

| repository | files | lines | chunks | first index | unchanged pass | peak memory | index on disk | exact-name search p95 |
|---|---|---|---|---|---|---|---|---|
| Django 5.1 | 3,498 | 636,019 | 37,100 | 44.4 s | 3.8 s | 85.7 MB | 70.0 MB | 53.9 ms |
| CPython 3.13.0 | 3,868 | 2,207,942 | 99,380 | 61.3 s | 4.0 s | 206.7 MB | 194.6 MB | 122.8 ms |
| TypeScript 5.6.2 | 43,722 | 3,744,664 | 182,743 | 459.8 s | 47.1 s | 171.0 MB | 341.1 MB | 226.7 ms |

Runner speed matters more than any digit here: TypeScript took 280.7 s on the faster
runner, and an earlier run indexed Django in 17.9 s.

Two changes came out of this benchmark. The unchanged pass over CPython took 24.0 s
when every file was parsed again; skipping files whose hash is current brought it to
4.0 s. And only 97.5% of 200 CPython symbols came back first when searched by exact
name, because the lookup folds case and underscores; ranking the typed spelling first made
it 100% on all three.

## Test coverage

Backend: 442 tests, 89% (statements and branches, `pytest --cov=backend --cov-branch`).

## Parsing throughput

`python -m scripts.benchmark_parse` times the CPU half of indexing - read,
tree-sitter parse and symbol chunking, no embedding - over this repository's
157 tracked source files (15,769 lines, 923 chunks), median of 10 passes:

| machine | files/s | lines/s | chunks/s |
|---|---|---|---|
| GitHub runner, 4 CPUs, Python 3.13 (159 files, 959 chunks) | 1,099-1,571 | 113,796-164,083 | 6,630-9,574 |
| Linux x86_64, 2 CPUs, Python 3.13 | 1,578 | 158,534 | 9,279 |
| 15 W laptop (Ryzen 5 7530U), Python 3.10 | 782 | 78,512 | 4,595 |

## On a 15 W laptop

CodeLens is built to run beside an editor on ordinary hardware. On an AMD Ryzen
5 7530U laptop (Linux VM with 4 vCPUs and 3 GB RAM, Python 3.10):

- the full Python suite passes - 410 tests in 98 s;
- hybrid top-8 p95 is 43.5 ms over 2,000 chunks and 83.0 ms over 5,000 (worse
  of two runs) - the size of a typical project;
- the backend holds 79 MB idle and 83 MB at its peak while indexing 200 files.

## Performance budgets

`python -m scripts.perf_budget` fails CI when any of these is more than 20%
(plus 5 ms / 5 MB) worse than `perf/budgets.json`. The baseline was recorded
on the runner that enforces it — GitHub Actions `ubuntu-latest` — which is
slower than the development container the other numbers on this page came from:

| metric | CI baseline | dev container |
|---|---|---|
| backend cold start (venv already built) | 723 ms | 470 ms |
| backend memory, idle | 86 MB | 80 MB |
| backend memory, peak while indexing 200 files | 108 MB | 102 MB |
| re-index one edited file (200-file repo) | 1.9 ms | 1.9 ms |
| hybrid query p95, 20k chunks | 193 ms | 93 ms |

## Crash safety

`tests/test_crash_safety.py` SIGKILLs a real indexing process mid-run, then
checks `PRAGMA integrity_check`, FTS consistency, that every file is all-or-
nothing, and that the next run completes the index.
