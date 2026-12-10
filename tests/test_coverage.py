"""
Indexing coverage and correctness (phase 2.6).

C, C++ and CUDA symbol names, Markdown sections, UTF-8 safety, and the single
file predicate shared by the walk and the watcher: .gitignore semantics, the
size cap, and binary / minified detection.
"""

import asyncio
import os
import threading

import pytest

from backend.config import Settings
from backend.file_filter import FileFilter, SkipReason, looks_minified
from backend.indexer import Indexer, chunk_file
from backend.tree_sitter_parser import extract_chunks


# -- C / C++ / CUDA -------------------------------------------------------

C_SRC = """#include <stdio.h>
struct Point { int x; int y; };

static int add(int a, int b) { return a + b; }

char *dup_string(const char *s) { return 0; }
"""

CPP_SRC = """namespace geo {
class Shape {
public:
    double area() const { return 0.0; }
};
}

int geo_count() { return 1; }
"""

CUDA_SRC = """#include <cuda_runtime.h>

__global__ void matmulKernel(const float *a, const float *b, float *c, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) c[i] = a[i] * b[i];
}

__device__ float clampValue(float v) { return v < 0 ? 0 : v; }
"""


def _names(chunks):
    return {c["symbol_name"] for c in chunks}


def test_c_functions_are_named_after_their_declarator_not_their_return_type():
    chunks = extract_chunks("math.c", C_SRC)
    names = _names(chunks)
    # Before: every C/C++ function was named "int" / "char" (its return type).
    assert {"add", "dup_string", "Point"} <= names
    assert "int" not in names and "char" not in names
    assert all(c["language"] == "c" for c in chunks)


def test_cpp_methods_are_qualified_by_namespace_and_class():
    chunks = extract_chunks("shape.cpp", CPP_SRC)
    by_name = {c["symbol_name"]: c for c in chunks}
    assert by_name["area"]["qualified_name"] == "shape.geo.Shape.area"
    assert by_name["area"]["symbol_type"] == "method"
    assert by_name["geo_count"]["symbol_type"] == "function"


def test_cuda_kernels_are_extracted_and_labelled_cuda():
    chunks = extract_chunks("kernels.cu", CUDA_SRC)
    names = _names(chunks)
    assert {"matmulKernel", "clampValue"} <= names
    assert all(c["language"] == "cuda" for c in chunks)


# -- Markdown ---------------------------------------------------------------

MD = """Intro paragraph before any heading.

# Guide

Top level text.

## Setup

Install things.

```bash
# not a heading
pip install x
```

### Windows

Use py -3.

## Usage

Run it.
"""


def test_markdown_is_chunked_by_section_with_qualified_headings():
    chunks = extract_chunks("README.md", MD)
    sections = {c["symbol_name"]: c for c in chunks if c["symbol_type"] == "section"}
    assert set(sections) == {"Guide", "Setup", "Windows", "Usage"}
    assert sections["Windows"]["qualified_name"] == "README.Guide.Setup.Windows"
    # The '# not a heading' comment inside the fence stays in Setup.
    assert "# not a heading" in sections["Setup"]["chunk_text"]
    assert all(c["language"] == "markdown" for c in chunks)
    # The preamble survives as a window.
    assert any("Intro paragraph" in c["chunk_text"] for c in chunks)


def test_text_formats_get_real_language_labels():
    assert extract_chunks("cfg.yaml", "a: 1\n")[0]["language"] == "yaml"
    assert extract_chunks("pyproject.toml", "[x]\na=1\n")[0]["language"] == "toml"


# -- UTF-8 ----------------------------------------------------------------

def test_multibyte_source_keeps_exact_text_and_lines(tmp_path):
    # Tree-sitter reports byte offsets. Slicing a str with them garbles any
    # file containing multibyte characters before the symbol.
    src = (
        '# 日本語のコメント — ünïcödé\n'
        'def grüße(名前):\n'
        '    """Sagt Hallo — 👋"""\n'
        '    return f"Hallo {名前}"\n'
        '\n'
        'def after_emoji():\n'
        '    return "✓"\n'
    )
    chunks = {c["symbol_name"]: c for c in extract_chunks("u.py", src)}
    # The comment directly above is attached as the symbol's doc comment.
    assert chunks["grüße"]["chunk_text"].startswith("# 日本語のコメント — ünïcödé\ndef grüße(名前):")
    assert chunks["grüße"]["start_line"] == 1
    assert "👋" in chunks["grüße"]["chunk_text"]
    assert chunks["after_emoji"]["chunk_text"] == 'def after_emoji():\n    return "✓"'
    assert chunks["after_emoji"]["start_line"] == 6


# -- File filter --------------------------------------------------------------

def _filter_for(make_repo, files):
    root = make_repo(files)
    return root, FileFilter(root)


def test_gitignore_root_nested_and_negation(make_repo):
    root, ff = _filter_for(make_repo, {
        ".gitignore": "*.log.py\ngenerated/\n!keep.log.py\n",
        "app.py": "def a(): pass\n",
        "debug.log.py": "def b(): pass\n",
        "keep.log.py": "def c(): pass\n",
        "generated/out.py": "def d(): pass\n",
        "pkg/.gitignore": "local_only.py\n",
        "pkg/local_only.py": "def e(): pass\n",
        "pkg/shared.py": "def f(): pass\n",
        "other/local_only.py": "def g(): pass\n",
    })
    files, skipped = ff.walk()
    rel = {os.path.relpath(f, root).replace(os.sep, "/") for f in files}
    assert rel == {"app.py", "keep.log.py", "pkg/shared.py", "other/local_only.py"}
    # A nested .gitignore applies only below its own directory.
    assert "other/local_only.py" in rel
    assert skipped.get(SkipReason.GITIGNORED, 0) >= 2


def test_codelensignore_is_honoured(make_repo):
    root, ff = _filter_for(make_repo, {
        ".codelensignore": "fixtures/\n",
        "fixtures/big.py": "x = 1\n",
        "src.py": "def a(): pass\n",
    })
    files, _ = ff.walk()
    assert [os.path.basename(f) for f in files] == ["src.py"]


def test_size_cap_binary_and_minified(make_repo, monkeypatch):
    monkeypatch.setattr(Settings, "MAX_FILE_BYTES", 2000)
    root, ff = _filter_for(make_repo, {
        "ok.py": "def a():\n    return 1\n",
        "huge.py": "x = 1\n" * 1000,
        "bundle.min.js": "var a=1;" * 200,
    })
    with open(os.path.join(root, "blob.py"), "wb") as fh:
        fh.write(b"def a():\x00\x01\x02 pass\n")
    assert ff.check(os.path.join(root, "ok.py")) is None
    assert ff.check(os.path.join(root, "huge.py")) == SkipReason.TOO_LARGE
    assert ff.check(os.path.join(root, "blob.py")) == SkipReason.BINARY
    assert ff.check(os.path.join(root, "bundle.min.js")) == SkipReason.MINIFIED


def test_minified_heuristic_leaves_ordinary_code_alone():
    ordinary = "\n".join(f"def f{i}(x):\n    return x + {i}" for i in range(50))
    assert not looks_minified(ordinary)
    assert looks_minified("a" * 20000)


def test_indexer_walk_uses_the_filter(store, make_repo):
    root = make_repo({
        ".gitignore": "secret.py\n",
        "secret.py": "def s(): pass\n",
        "visible.py": "def v(): pass\n",
        "docs/guide.md": "# Guide\n\ntext\n",
    })
    indexer = Indexer(root)
    names = sorted(os.path.basename(p) for p in indexer.walk_repo())
    assert names == ["guide.md", "visible.py"]
    assert indexer.last_skipped == {SkipReason.GITIGNORED: 1}


def test_watcher_predicate_matches_the_walk_for_markdown_and_gitignored(store, make_repo):
    from backend.indexer import RepoEventHandler

    root = make_repo({".gitignore": "ignored.py\n", "a.py": "x=1\n"})
    indexer = Indexer(root)
    handler = RepoEventHandler(indexer, worker=None)
    # Previously the watcher only reacted to grammar extensions, so README
    # edits never reached the index until a full re-index.
    assert handler._is_indexable(os.path.join(root, "README.md"))
    assert not handler._is_indexable(os.path.join(root, "ignored.py"))
    assert not handler._is_indexable(os.path.join(root, "node_modules", "x.py"))


# -- Ollama client per event loop --------------------------------------------

def test_each_event_loop_gets_its_own_ollama_client(store, make_repo):
    indexer = Indexer(make_repo({"a.py": "x = 1\n"}))

    async def grab():
        return indexer.ollama_client

    seen = []

    def in_thread():
        loop = asyncio.new_event_loop()
        try:
            seen.append(loop.run_until_complete(grab()))
            seen.append(loop.run_until_complete(grab()))
        finally:
            loop.close()

    t = threading.Thread(target=in_thread)
    t.start()
    t.join()
    first_loop_client = seen[0]
    assert seen[1] is first_loop_client  # reused within one loop

    # A different loop (the watcher's) must not inherit a client bound to
    # the first, now-closed loop.
    other = asyncio.run(grab())
    assert other is not first_loop_client


# -- doc comments and Go receivers ---------------------------------------------

GO_SRC = """package rl

// Limiter limits requests.
type Limiter struct{ n int }

// Allow reports whether a request may proceed.
// It spends a token.
func (l *Limiter) Allow() bool { return true }

// unrelated comment, separated by a blank line

func Free() {}
"""

TS_DOC = """/** Check a token. */
export function validateToken(t: string): boolean { return !!t; }

// Adds one.
export const inc = (x: number) => x + 1;
"""


def test_go_methods_are_qualified_by_their_receiver_and_types_are_named():
    chunks = {c["qualified_name"]: c for c in extract_chunks("rl.go", GO_SRC)}
    assert "rl.Limiter.Allow" in chunks
    assert chunks["rl.Limiter.Allow"]["symbol_type"] == "method"
    assert chunks["rl.Limiter.Allow"]["parent_symbol"] == "Limiter"
    assert "rl.Limiter" in chunks  # the type, not "type_declaration"


def test_doc_comments_directly_above_are_attached():
    chunks = {c["symbol_name"]: c for c in extract_chunks("rl.go", GO_SRC)}
    allow = chunks["Allow"]
    assert allow["chunk_text"].startswith("// Allow reports whether a request may proceed.\n// It spends a token.\nfunc")
    assert allow["start_line"] == 6
    # A comment separated by a blank line is about something else.
    assert "unrelated" not in chunks["Free"]["chunk_text"]


def test_doc_comments_through_export_and_const_wrappers():
    chunks = {c["symbol_name"]: c for c in extract_chunks("a.ts", TS_DOC)}
    assert chunks["validateToken"]["chunk_text"].startswith("/** Check a token. */")
    assert chunks["inc"]["chunk_text"].startswith("// Adds one.")
