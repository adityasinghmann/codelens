"""
Query engine: hybrid semantic + keyword search.

    1. Semantic  - the query is embedded and scored against every candidate
                   chunk's vector with exact cosine similarity.
    2. Keyword   - BM25 over symbol names, qualified names, identifier
                   sub-words, paths and code, via SQLite FTS5.
    3. Fusion    - the two ranked lists are merged with Reciprocal-Rank Fusion
                   (RRF). An exact symbol-name match is promoted to the top.
    4. Collapse  - heavily overlapping text windows are reduced to one.

Either half alone still answers. If Ollama is down, the model is not pulled,
or nothing has been embedded yet, keyword search answers and the response
carries a warning that says why.

Why RRF rather than adding the scores: cosine similarity and BM25 live on
unrelated scales (BM25 is unbounded and corpus-dependent), so any weighted sum
needs per-corpus tuning to mean anything. RRF only uses ranks, which are
comparable across the two lists by construction.

The hybrid design - RRF with k=60 and an exact-symbol bonus sized to beat a
first place in both lists - follows Nikhil Mourya's CodeLens (MIT). The
implementation is this codebase's, sits behind the VectorStore Protocol, and
its constants are checked against the retrieval evaluation in tests/eval/.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ollama import AsyncClient

from backend.config import Settings
from backend.db_client import get_db
from backend.text import fts_match_expression, query_tokens, symbol_key
from backend.vector_store import SearchFilters, VectorStore

logger = logging.getLogger(__name__)

#: RRF smoothing constant. 60 is the value from the original RRF paper
#: (Cormack, Clarke & Buettcher, 2009) and the usual default.
RRF_K = 60

#: Added to a chunk whose symbol name equals the query exactly. Must beat
#: being ranked first in BOTH lists, 2 / (RRF_K + 1) ~= 0.0328.
EXACT_SYMBOL_BONUS = 0.05

#: Added on top when the name is also spelled exactly as typed. The exact-name
#: lookup folds case and underscores, so `_read` also matches `read` and
#: `handle` also matches `Handle`; the one that was typed must come first even
#: if the other is ranked first in both lists.
EXACT_SPELLING_BONUS = 0.035

#: Added when a word of a short, name-like query equals the chunk's symbol
#: name. Smaller than one RRF step at the top of a list, so it breaks ties
#: rather than overriding relevance.
PARTIAL_SYMBOL_BONUS = 0.01

#: How many candidates each half contributes before fusion.
MIN_CANDIDATES = 40

#: A query that is a single identifier or dotted path: `validateToken`,
#: `db_client.search`. Only these trigger the exact-symbol lookup.
_NAME_LIKE = re.compile(r"[\w$]+(?:\.[\w$]+)*")

#: Window-style chunks that can overlap their neighbours.
_WINDOW_KINDS = {"window"}


class EmbeddingModelMismatch(RuntimeError):
    """
    Raised when the index was built with a different embedding model.

    Vectors from two different models are not comparable: scoring one against
    the other produces plausible-looking numbers that mean nothing. Refusing is
    the only honest option.
    """


class EmbeddingUnavailable(RuntimeError):
    """The query could not be embedded (Ollama down, model not pulled...)."""


class ExplainError(RuntimeError):
    """The local chat model could not answer."""


def _get_ollama_client() -> AsyncClient:
    return AsyncClient(host=Settings.OLLAMA_HOST)


async def embed_query(text: str) -> List[float]:
    """Embed a query with the same model and task prefix used for documents."""
    try:
        resp = await _get_ollama_client().embeddings(
            model=Settings.EMBED_MODEL, prompt=f"search_query: {text}")
        vector = list(resp.embedding) if hasattr(resp, "embedding") else resp["embedding"]
    except Exception as e:
        raise EmbeddingUnavailable(str(e) or type(e).__name__) from e
    if not vector:
        raise EmbeddingUnavailable("the model returned an empty embedding")
    return vector


@dataclass
class SearchPlan:
    """What to search for, after the query string has been understood."""
    text: str
    filters: SearchFilters = field(default_factory=SearchFilters)

    def describe(self) -> Dict[str, List[str]]:
        f = self.filters
        out = {"in": list(f.include_paths), "not_in": list(f.exclude_paths),
               "lang": list(f.languages), "kind": list(f.kinds)}
        if f.path_prefix:
            out["path_prefix"] = [f.path_prefix]
        return out


# ---------------------------------------------------------------------------
# Query language
#
#     retry logic in:backend -in:tests lang:py kind:function
#
# Filters are split from the text and become one SearchFilters, applied to
# both halves of the search before anything is scored.
# ---------------------------------------------------------------------------

#: `lang:` value -> the language labels the parser stores.
LANG_ALIASES: Dict[str, List[str]] = {
    "py": ["python"], "python": ["python"],
    "ts": ["typescript", "tsx"], "typescript": ["typescript", "tsx"], "tsx": ["tsx"],
    "js": ["javascript"], "javascript": ["javascript"], "jsx": ["javascript"],
    "go": ["go"], "golang": ["go"],
    "rs": ["rust"], "rust": ["rust"],
    "java": ["java"],
    "c": ["c"], "h": ["c", "cpp"],
    "cpp": ["cpp"], "c++": ["cpp"], "cc": ["cpp"], "cxx": ["cpp"], "hpp": ["cpp"],
    "cu": ["cuda"], "cuda": ["cuda"], "cuh": ["cuda"],
    "md": ["markdown"], "markdown": ["markdown"], "docs": ["markdown", "text"],
    "yaml": ["yaml"], "yml": ["yaml"], "toml": ["toml"],
    "txt": ["text"], "text": ["text"],
}

#: `kind:` value -> the symbol_type values the parser stores.
KIND_ALIASES: Dict[str, List[str]] = {
    "function": ["function"], "fn": ["function"], "func": ["function"], "def": ["function"],
    "method": ["method", "constructor"], "constructor": ["constructor"], "ctor": ["constructor"],
    "class": ["class"], "interface": ["interface"], "trait": ["interface"],
    "type": ["type", "struct", "interface", "enum"], "struct": ["struct"], "enum": ["enum"],
    "impl": ["impl"], "module": ["module"], "namespace": ["module"],
    "section": ["section"], "heading": ["section"], "doc": ["section", "window"],
    "window": ["window"], "block": ["window"],
}

# A filter token: optional '-', a known key, ':', then a quoted or bare value.
# Must start the query or follow whitespace, so "http://x" or "12:30" are
# never read as filters (the key must also be one of in/lang/kind).
_FILTER = re.compile(r'(?:(?<=\s)|^)(-?)(in|lang|kind):(?:"([^"]*)"?|(\S*))', re.IGNORECASE)


def parse_query(raw: str) -> SearchPlan:
    """
    Split `in:`, `-in:`, `lang:` and `kind:` filters out of a query string.

    A filter whose value is empty or not (yet) a known alias - `lang:pyth`
    while it is still being typed - is dropped, not searched as text, so
    search-as-you-type results do not empty out mid-keystroke. `-lang:` and
    `-kind:` are accepted and ignored the same way. Unknown keys stay text.
    """
    filters = SearchFilters()

    def take(m: "re.Match[str]") -> str:
        negated, key = m.group(1) == "-", m.group(2).lower()
        quoted, bare = m.group(3), m.group(4)
        value = (quoted if quoted is not None else bare or "").strip().strip("/")
        if not value:
            return " "
        if key == "in":
            (filters.exclude_paths if negated else filters.include_paths).append(value)
        elif key == "lang" and not negated:
            for lang in LANG_ALIASES.get(value.lower(), []):
                if lang not in filters.languages:
                    filters.languages.append(lang)
        elif key == "kind" and not negated:
            for kind in KIND_ALIASES.get(value.lower(), []):
                if kind not in filters.kinds:
                    filters.kinds.append(kind)
        return " "

    text = re.sub(r"\s+", " ", _FILTER.sub(take, raw)).strip()
    return SearchPlan(text=text, filters=filters)


def _overlap(a: Dict[str, Any], b: Dict[str, Any]) -> float:
    """Fraction of the shorter chunk's lines that the two chunks share."""
    lo = max(a["start_line"], b["start_line"])
    hi = min(a["end_line"], b["end_line"])
    if hi < lo:
        return 0.0
    shorter = min(a["end_line"] - a["start_line"], b["end_line"] - b["start_line"]) + 1
    return (hi - lo + 1) / max(1, shorter)


def collapse(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Drop near-duplicates, keeping the better-ranked of each pair.

    Sliding windows overlap their neighbours by design, so one passage can
    surface two or three times. Semantic chunks of the same file never
    overlap each other except container/leaf, which carry different content
    (header vs body) and are both kept.
    """
    kept: List[Dict[str, Any]] = []
    for r in results:
        if r.get("symbol_type") in _WINDOW_KINDS and any(
            k["file_path"] == r["file_path"]
            and k.get("symbol_type") in _WINDOW_KINDS
            and _overlap(k, r) > 0.5
            for k in kept
        ):
            continue
        kept.append(r)
    return kept


def _check_model(db: VectorStore, repo_id: str) -> Dict[str, Any]:
    meta = db.get_index_metadata(repo_id) or {}
    indexed_model = meta.get("embedding_model")
    if indexed_model and indexed_model != Settings.EMBED_MODEL and db.has_embeddings(repo_id):
        raise EmbeddingModelMismatch(
            f"This index was built with embedding model {indexed_model!r} but the "
            f"backend is configured for {Settings.EMBED_MODEL!r}. Vectors from "
            f"different models are not comparable. Re-index this repository."
        )
    return meta


async def hybrid_search(
    plan: SearchPlan,
    repo_id: str,
    top_k: int = 10,
    mode: str = "hybrid",
    live: bool = False,
) -> Dict[str, Any]:
    """
    Run a SearchPlan. mode is "hybrid", "semantic" or "keyword".

    Returns {"results", "warnings", "mode", "terms"}; `mode` is what actually
    ran, which differs from the request when semantic search was unavailable.
    """
    db = get_db()
    meta = _check_model(db, repo_id)
    warnings: List[str] = []
    text = plan.text.strip()
    filters = plan.filters

    # A query that is only filters ("kind:class in:api") lists what matches.
    if not text:
        if filters.is_empty():
            return {"results": [], "warnings": [], "mode": "none", "terms": []}
        ids = db.list_chunks(repo_id, top_k, filters)
        rows = db.get_chunks(ids)
        results = [{**rows[c], "score": None, "rank_score": None, "match": "filter"}
                   for c in ids if c in rows]
        return {"results": results, "warnings": [], "mode": "filter", "terms": []}

    candidates = max(MIN_CANDIDATES, top_k * 5)

    # -- semantic ------------------------------------------------------------
    qvec: Optional[List[float]] = None
    vector_hits: List[Tuple[str, float]] = []
    if mode in ("hybrid", "semantic"):
        if not db.has_embeddings(repo_id):
            warnings.append(
                "No embeddings yet, so this is keyword search only. Start Ollama "
                f"and pull {Settings.EMBED_MODEL!r}, then re-index to enable semantic search.")
        else:
            try:
                qvec = await embed_query(text)
            except EmbeddingUnavailable as e:
                warnings.append(f"Semantic search unavailable, showing keyword matches only: {e}")
            if qvec is not None:
                indexed_dim = meta.get("embedding_dimension") or 0
                if indexed_dim and len(qvec) != indexed_dim:
                    raise EmbeddingModelMismatch(
                        f"The query embedding has {len(qvec)} dimensions but this index "
                        f"was built with {indexed_dim}. Re-index this repository.")
                vector_hits = db.vector_search(qvec, repo_id, candidates, filters)

    # -- keyword -------------------------------------------------------------
    keyword_hits: List[Tuple[str, float]] = []
    exact: List[str] = []
    if mode in ("hybrid", "keyword") or (mode == "semantic" and qvec is None):
        match = fts_match_expression(text, prefix_last=live)
        if match:
            keyword_hits = db.keyword_search(match, repo_id, candidates, filters)
        key = symbol_key(text) if _NAME_LIKE.fullmatch(text) else ""
        if key:
            exact = db.exact_symbols(key, repo_id, candidates, filters)

    # What actually ran: semantic or hybrid only if a query vector existed.
    ran = mode if (mode != "keyword" and qvec is not None) else "keyword"

    # -- reciprocal-rank fusion ----------------------------------------------
    fused: Dict[str, float] = {}
    sources: Dict[str, set] = {}
    for source, hits in (("semantic", vector_hits), ("keyword", keyword_hits)):
        for rank, (cid, _score) in enumerate(hits):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
            sources.setdefault(cid, set()).add(source)
    for cid in exact:
        fused.setdefault(cid, 0.0)
        sources.setdefault(cid, set()).add("keyword")

    rows = db.get_chunks(list(fused))

    key = symbol_key(text) if _NAME_LIKE.fullmatch(text) else ""
    # Only a name-like query of one or two words boosts symbols matching one
    # of its words. In a sentence, an ordinary word that happens to be some
    # helper's name ("where is the config loaded" vs def config()) must not
    # jump the queue.
    words = {t for t in query_tokens(text) if len(t) >= 4} if len(text.split()) <= 2 else set()
    for cid, row in rows.items():
        full = symbol_key(row.get("qualified_name") or row.get("symbol_name") or "")
        name = symbol_key(row.get("symbol_name") or "")
        if key and ((full == key or full.endswith("." + key)) if "." in key else name == key):
            fused[cid] += EXACT_SYMBOL_BONUS
            spelled = (row.get("qualified_name") or "") if "." in key else (row.get("symbol_name") or "")
            if spelled == text or ("." in key and spelled.endswith("." + text)):
                fused[cid] += EXACT_SPELLING_BONUS
        elif name and name in words:
            fused[cid] += PARTIAL_SYMBOL_BONUS

    # Every result carries its cosine similarity when a query vector exists,
    # including keyword-only hits, so `score` always means the same thing.
    similarity: Dict[str, float] = dict(vector_hits)
    if qvec is not None:
        missing = [cid for cid in fused if cid not in similarity]
        similarity.update(db.vector_scores(qvec, missing))

    ordered = sorted((cid for cid in fused if cid in rows), key=lambda c: -fused[c])
    results: List[Dict[str, Any]] = []
    for cid in ordered:
        src = sources[cid]
        sim = similarity.get(cid)
        results.append({
            **rows[cid],
            # Cosine similarity clamped to [0, 1]; None when this chunk or the
            # query has no vector. A similarity - never a confidence.
            "score": None if sim is None else max(0.0, min(1.0, sim)),
            # The fused RRF score that actually ordered the results.
            "rank_score": round(fused[cid], 6),
            "match": "both" if len(src) == 2 else next(iter(src)),
        })
    results = collapse(results)[:top_k]
    return {"results": results, "warnings": warnings, "mode": ran,
            "terms": query_tokens(text)}


# ---------------------------------------------------------------------------
# Explain
# ---------------------------------------------------------------------------

async def _chat(messages: List[Dict[str, str]]) -> str:
    try:
        resp = await _get_ollama_client().chat(model=Settings.EXPLAIN_MODEL, messages=messages)
        content = resp.message.content if hasattr(resp, "message") else resp["message"]["content"]
        return (content or "").strip()
    except Exception as e:
        logger.warning("Explain failed: %s", e)
        lowered = str(e).lower()
        if "not found" in lowered or "pull" in lowered:
            raise ExplainError(
                f"model not pulled: run `ollama pull {Settings.EXPLAIN_MODEL}`") from e
        raise ExplainError(
            f"Explain needs Ollama running with {Settings.EXPLAIN_MODEL!r} "
            f"(`ollama pull {Settings.EXPLAIN_MODEL}`). Error: {e}") from e


async def explain_results(question: str, results: Sequence[Dict[str, Any]]) -> str:
    """Answer a question in 2-3 sentences, using the top results as context."""
    context = "\n\n".join(
        f"--- {r['file_path']}:{r['start_line']}-{r['end_line']} ({r['symbol_name']})\n"
        f"{(r.get('chunk_text') or '')[:2000]}"
        for r in results[:3])
    return await _chat([
        {"role": "system", "content": "You are a code navigation assistant. Answer in 2-3 "
                                      "sentences. Reference specific function names and files. "
                                      "Plain text only."},
        {"role": "user", "content": f"Codebase context:\n{context}\n\nQuestion: {question}"},
    ])


async def run_query(
    query: str,
    repo_id: str,
    top_k: int = 10,
    explain: bool = False,
    language: str | None = None,
    path_prefix: str | None = None,
    symbol_type: str | None = None,
    mode: str = "hybrid",
    live: bool = False,
    plan: Optional[SearchPlan] = None,
) -> Dict[str, Any]:
    """
    The API entry point. Builds a SearchPlan from the query and the
    structured filter fields, runs it, and optionally explains the top hits.
    """
    legacy = SearchFilters.from_legacy(language, path_prefix, symbol_type)
    if plan is None:
        plan = parse_query(query)
    plan = SearchPlan(text=plan.text, filters=plan.filters.merged(legacy))

    data = await hybrid_search(plan, repo_id, top_k=top_k, mode=mode, live=live)
    data["filters"] = plan.describe()

    explanation: str | None = None
    if explain and data["results"]:
        try:
            # Never send search filters to the model: it explains code, and
            # "in:backend -in:tests" is noise to it.
            explanation = await explain_results(plan.text or query, data["results"])
        except ExplainError as e:
            explanation = f"Explain mode unavailable: {e}"
    data["explain_text"] = explanation
    return data


def run_query_sync(query: str, repo_id: str, top_k: int = 10,
                   explain: bool = False, **filters) -> Dict[str, Any]:
    """Synchronous wrapper for CLI usage."""
    return asyncio.run(run_query(query, repo_id, top_k, explain, **filters))
