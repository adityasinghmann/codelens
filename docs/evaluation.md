# Evaluation & performance

Every number here is produced by a script in the repository, and CI fails if
quality or speed regresses past a floor.

## Retrieval quality

`python -m tests.eval.run` indexes a corpus into a temporary index and runs
labelled queries in three modes. Two corpora:

- **repo** — this codebase's backend and extension (44 queries: 23
  natural-language, 9 exact symbols, 7 partial identifiers, 5 filtered)
- **demo** — `demo/sample-repo` (25 queries, including every query in the demo video)

!!! warning "Which embedder produced these numbers"
    The tables below use the **hash** stand-in embedder: deterministic signed
    feature hashing of identifier sub-words. It is *lexical* — it knows nothing
    about meaning — and it is what CI can run without a model. It measures the
    keyword index, fusion and the exact-symbol path. It does **not** measure a
    real model's semantic quality. Run `python -m tests.eval.run --embedder ollama`
    with Ollama for that; no number from a real model is published here yet.

**demo corpus** (25 queries, 117 chunks):

| mode | R@1 | R@5 | MRR@10 | p50 | p95 |
|---|---|---|---|---|---|
| semantic (hash) | 0.760 | 0.920 | 0.840 | 1.4 ms | 1.8 ms |
| keyword | 0.840 | 1.000 | 0.913 | 0.9 ms | 1.1 ms |
| **hybrid** | **0.920** | **1.000** | **0.950** | 1.9 ms | 2.2 ms |

**repo corpus** (44 queries, 332 chunks):

| mode | R@1 | R@5 | MRR@10 | p50 | p95 |
|---|---|---|---|---|---|
| semantic (hash) | 0.568 | 0.841 | 0.677 | 2.2 ms | 2.8 ms |
| keyword | 0.773 | 0.977 | 0.863 | 1.2 ms | 1.8 ms |
| hybrid | 0.682 | 0.955 | 0.788 | 3.1 ms | 3.9 ms |

On the repo corpus keyword-only beats hybrid at R@1: with a lexical stand-in,
the "semantic" half is a noisier copy of the keyword half, and fusing them
costs precision. Whether a real semantic model reverses that is what the
Ollama run is for.

**Constants.** A sweep (`--sweep`) over RRF k ∈ {10, 30, 60, 100} and the
exact-symbol bonus ∈ {0, 0.01, 0.05}: the bonus is worth R@1 0.591 → 0.705 on
the repo corpus; k changes MRR by at most 0.006 (one query moving one rank), so
the standard k = 60 stays.

**CI floors** (`tests/test_eval_guard.py`): repo hybrid R@5 ≥ 0.90 and MRR ≥
0.75; every exact-symbol query ranked first; no filtered query loses its answer;
hybrid within one query of the better half; every demo query found (R@5 ≥ 0.95).

## Latency

`python -m scripts.benchmark_search` — 20,000 chunks × 768 dimensions, 20
queries after a warm-up (Linux x86_64, 2 CPUs, Python 3.13):

| operation | mean |
|---|---|
| semantic top-8, numpy | 57.4 ms |
| semantic top-8, sqlite-vec | 48.9 ms |
| keyword top-40, FTS5 | 23.8 ms |
| hybrid top-8 end to end | 79.6 ms (sqlite-vec) / 84.4 ms (numpy) |

sqlite-vec measured 9–15% faster than numpy on the mean across two runs at
this size, and 19–22% lower on p95 in two later runs; the gap widens as the index grows (below), which is why `auto` prefers it.
Both are exact.

### Scaling with index size

`python -m scripts.benchmark_search --chunks N`, p95 over 20 queries, the worse
of two runs kept (Linux x86_64, 2 CPUs, Python 3.13):

| chunks | keyword top-40 (FTS5) | semantic top-8 (sqlite-vec) | hybrid top-8 (sqlite-vec) |
|---|---|---|---|
| 5,000 | 7.5 ms | 14.0 ms | 27.3 ms |
| 20,000 | 27.5 ms | 60.8 ms | 95.1 ms |
| 50,000 | 82.0 ms | 145.6 ms | 224.4 ms |

At 50,000 chunks sqlite-vec roughly halves semantic latency against numpy:
p95 143 ms vs 274 ms and 146 ms vs 349 ms in the two runs (48–58% lower). Hybrid
top-8 stays at 224 ms p95 at that size, against 314–364 ms with numpy.

## Parsing throughput

`python -m scripts.benchmark_parse` times the CPU half of indexing - read,
tree-sitter parse and symbol chunking, no embedding - over this repository's
157 tracked source files (15,769 lines, 923 chunks), median of 10 passes:

| machine | files/s | lines/s | chunks/s |
|---|---|---|---|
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
