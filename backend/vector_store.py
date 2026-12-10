"""
The storage interface the rest of the backend depends on.

This exists for architectural separation and testability. Two
implementations satisfy it, and they differ in one thing only - how vector
similarity is computed:

  * LocalVectorStore      exact cosine in numpy (always available)
  * SqliteVecStore        exact cosine in SQLite via the sqlite-vec extension,
                          used when the extension can be loaded

Both are exhaustive, exact search; neither is an approximate index. What the
Protocol buys:

  * the indexer and query layer depend on a named interface rather than on a
    concrete SQLite class, so what storage owes them is written down in one
    place instead of being implied by whichever methods happen to be called
  * a test can substitute a fake store without a database
  * a future backend has an explicit contract to satisfy

Protocol rather than an abstract base class deliberately: LocalVectorStore does
not inherit from anything, and structural typing keeps the dependency pointing
one way - storage knows nothing about this module.
"""

from dataclasses import dataclass, field
from typing import (Any, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple,
                    runtime_checkable)


@dataclass
class SearchFilters:
    """
    Restrictions applied before any scoring, by every search path.

    The same object narrows the semantic search, the keyword search, the
    exact-symbol lookup and a filter-only listing, so a filter can never apply
    to one half of a hybrid query and not the other.

      include_paths   `in:x`   - any of them, matched at a path-segment start
      exclude_paths   `-in:x`  - none of them
      languages       `lang:`  - any of them (already resolved from aliases)
      kinds           `kind:`  - any of them (symbol_type values)
      path_prefix     legacy structured filter: repo-relative prefix
    """
    include_paths: List[str] = field(default_factory=list)
    exclude_paths: List[str] = field(default_factory=list)
    languages: List[str] = field(default_factory=list)
    kinds: List[str] = field(default_factory=list)
    path_prefix: Optional[str] = None

    def is_empty(self) -> bool:
        return not (self.include_paths or self.exclude_paths or self.languages
                    or self.kinds or self.path_prefix)

    @classmethod
    def from_legacy(cls, language: Optional[str] = None, path_prefix: Optional[str] = None,
                    symbol_type: Optional[str] = None) -> "SearchFilters":
        """The original structured API fields, as a SearchFilters."""
        return cls(
            languages=[language] if language else [],
            kinds=[symbol_type] if symbol_type else [],
            path_prefix=path_prefix or None,
        )

    def merged(self, other: Optional["SearchFilters"]) -> "SearchFilters":
        """Combine two filter sets (query-string filters plus API fields)."""
        if other is None:
            return self

        def union(a: List[str], b: List[str]) -> List[str]:
            return list(dict.fromkeys([*a, *b]))

        return SearchFilters(
            include_paths=union(self.include_paths, other.include_paths),
            exclude_paths=union(self.exclude_paths, other.exclude_paths),
            languages=union(self.languages, other.languages),
            kinds=union(self.kinds, other.kinds),
            path_prefix=self.path_prefix or other.path_prefix,
        )


@runtime_checkable
class VectorStore(Protocol):
    """Everything the indexer and query layer need from storage."""

    # -- repositories ------------------------------------------------------

    def ensure_repository(self, root_path: str) -> str:
        """Register a repository (idempotent) and return its repo_id."""

    def get_repository(self, repo_id: str) -> Optional[Dict[str, Any]]:
        """One repository's record, or None."""

    def list_repositories(self) -> List[Dict[str, Any]]:
        """Every known repository, most recently updated first."""

    def most_recent_repository(self) -> Optional[Dict[str, Any]]:
        """The most recently indexed repository, or None."""

    def touch_repository(self, repo_id: str) -> None:
        """Mark a repository as just used."""

    def delete_repository(self, repo_id: str) -> None:
        """Remove a repository and everything under it. Must not touch others."""

    def clear_repository_content(self, repo_id: str) -> None:
        """Drop a repository's files and chunks, keeping the repository row."""

    # -- files -------------------------------------------------------------

    def upsert_file(self, repo_id: str, rel_path: str, content_hash: str,
                    language: str = "") -> str:
        """Record a file and return its file_id."""

    def get_file(self, repo_id: str, rel_path: str) -> Optional[Dict[str, Any]]:
        """One file's record, or None."""

    def list_files(self, repo_id: str) -> List[Dict[str, Any]]:
        """Every file recorded for a repository."""

    def delete_file(self, repo_id: str, rel_path: str) -> None:
        """Remove a file and its chunks from one repository."""

    # -- chunks ------------------------------------------------------------

    def get_chunks_for_file(self, file_id: str) -> Dict[str, Dict[str, Any]]:
        """
        Stored chunks for one file, keyed by chunk_id.

        Returns identity and change-detection metadata, not embeddings: this
        feeds the incremental diff, which never needs the vectors.
        """

    def upsert_chunks(self, repo_id: str, file_id: str,
                      chunks: Sequence[Dict[str, Any]],
                      embeddings: Sequence[Sequence[float]]) -> None:
        """Insert or replace chunks, keyed by chunk_id."""

    def update_chunk_lines(self, updates: Iterable[Dict[str, Any]]) -> None:
        """Move a chunk's line numbers without touching its embedding."""

    def set_embeddings(self, items: Sequence[Tuple[str, Sequence[float]]]) -> None:
        """
        Attach vectors to chunks that were stored without one, by chunk_id.

        Chunks are stored even when embedding is unavailable, so keyword
        search works offline; this fills their vectors in later.
        """

    def delete_chunks(self, chunk_ids: Sequence[str]) -> None:
        """Remove chunks by id."""

    # -- metadata ----------------------------------------------------------

    def set_index_metadata(self, repo_id: str, embedding_model: Optional[str] = None,
                           embedding_dimension: Optional[int] = None,
                           status: Optional[str] = None) -> None:
        """Record how this repository's index was built. Fields are merged."""

    def get_index_metadata(self, repo_id: str) -> Optional[Dict[str, Any]]:
        """How this repository's index was built, or None."""

    # -- read path ---------------------------------------------------------
    #
    # Every read takes a repo_id: there is no unscoped search. Methods that
    # return ids return chunk_id strings; get_chunks() hydrates them.

    def search(self, embedding: Sequence[float], repo_id: str, top_k: int = 10,
               language: Optional[str] = None, path_prefix: Optional[str] = None,
               symbol_type: Optional[str] = None,
               filters: Optional[SearchFilters] = None) -> List[Dict[str, Any]]:
        """
        Rank this repository's chunks against a query vector (semantic only).

        Optional filters narrow the candidate set before scoring. Results are
        ordered by descending similarity and carry a `score`, which is cosine
        similarity - never a probability or a confidence.
        """

    def vector_search(self, embedding: Sequence[float], repo_id: str, k: int,
                      filters: Optional[SearchFilters] = None) -> List[Tuple[str, float]]:
        """
        [(chunk_id, cosine similarity)] best first, over chunks that have a
        vector. Exact, exhaustive scoring.
        """

    def vector_scores(self, embedding: Sequence[float],
                      chunk_ids: Sequence[str]) -> Dict[str, float]:
        """Cosine similarity of specific chunks; chunks without a vector are absent."""

    def keyword_search(self, match: str, repo_id: str, k: int,
                       filters: Optional[SearchFilters] = None) -> List[Tuple[str, float]]:
        """
        [(chunk_id, bm25)] best first for an FTS5 MATCH expression. bm25 is
        SQLite's: lower (more negative) is better.
        """

    def exact_symbols(self, key: str, repo_id: str, k: int,
                      filters: Optional[SearchFilters] = None) -> List[str]:
        """
        chunk_ids whose symbol name equals `key` after normalisation (case and
        punctuation folded). A dotted key matches the end of qualified names.
        """

    def list_chunks(self, repo_id: str, k: int,
                    filters: Optional[SearchFilters] = None) -> List[str]:
        """chunk_ids matching the filters alone, in path then line order."""

    def get_chunks(self, chunk_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        """Full records for these chunk_ids, keyed by chunk_id."""

    def has_embeddings(self, repo_id: str) -> bool:
        """Whether any chunk of this repository has a vector."""

    def count_embedded(self, repo_id: Optional[str] = None) -> int:
        """Number of chunks that have a vector."""

    def symbol_names(self, repo_id: str, limit: int) -> List[Tuple[str, str, str, str]]:
        """[(symbol_name, symbol_type, language, file_path)] for suggestions."""

    def count(self, repo_id: Optional[str] = None) -> int:
        """Number of stored chunks, for one repository or overall."""

    def count_files(self, repo_id: Optional[str] = None) -> int:
        """Number of recorded files, for one repository or overall."""
