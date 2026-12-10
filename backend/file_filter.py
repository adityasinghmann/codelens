"""
Which files get indexed.

One predicate, used by both the full-repository walk and the file watcher.
They previously disagreed: the walk indexed Markdown, TOML and YAML while the
watcher only reacted to source files, so editing a README never updated the
index until the next full re-index.

A file is indexed when all of these hold:

  * its extension is one CodeLens can chunk (a grammar or a text format)
  * no directory on its path is in IGNORE_DIRS
  * it is not ignored by a .gitignore or .codelensignore anywhere above it,
    with git's semantics: patterns are relative to the file that declares
    them, `!pattern` re-includes, and a deeper file overrides a shallower one
  * it is not larger than Settings.MAX_FILE_BYTES
  * it is not binary (a NUL byte in its first 8 KiB)
  * it is not minified (very long average or maximum line length) - a
    minified bundle is one enormous "line" that chunks into noise and costs
    as much to embed as a real module
"""

import os
import logging
import threading
from typing import Dict, List, Optional, Tuple

import pathspec

from backend.config import Settings
from backend.tree_sitter_parser import LANGUAGES, TEXT_LANGUAGES

logger = logging.getLogger(__name__)

IGNORE_DIRS = {"node_modules", ".git", "vendor", "dist", "__pycache__", "build",
               ".venv", "venv", ".vectorai_db", ".codelens_index", "out",
               ".mypy_cache", ".pytest_cache", ".tox", "target", ".next"}

SUPPORTED_EXTENSIONS = set(LANGUAGES.keys()) | set(TEXT_LANGUAGES.keys())

IGNORE_FILES = (".gitignore", ".codelensignore")

#: Bytes inspected for the binary and minified checks.
_SNIFF_BYTES = 64 * 1024


class SkipReason:
    UNSUPPORTED = "unsupported"
    IGNORED_DIR = "ignored_dir"
    GITIGNORED = "gitignored"
    TOO_LARGE = "too_large"
    BINARY = "binary"
    MINIFIED = "minified"
    UNREADABLE = "unreadable"


def looks_minified(sample: str) -> bool:
    """
    Heuristic for generated or minified text.

    Hand-written code almost never averages more than a few dozen characters
    per line. Minified JavaScript and CSS are typically a handful of lines of
    tens of thousands of characters each.
    """
    lines = sample.splitlines()
    if not lines:
        return False
    longest = max(len(ln) for ln in lines)
    average = sum(len(ln) for ln in lines) / len(lines)
    return average > Settings.MINIFIED_AVG_LINE or longest > Settings.MINIFIED_MAX_LINE


class FileFilter:
    """
    Decides whether a path inside one repository should be indexed.

    Ignore files are parsed lazily per directory and cached. invalidate() drops
    the cache; the watcher calls it when an ignore file changes.
    """

    def __init__(self, repo_root: str):
        self.root = os.path.realpath(repo_root)
        self._specs: Dict[str, Optional[pathspec.GitIgnoreSpec]] = {}
        self._lock = threading.Lock()

    # -- ignore files ------------------------------------------------------

    def invalidate(self) -> None:
        with self._lock:
            self._specs.clear()

    def _spec_for_dir(self, rel_dir: str) -> Optional[pathspec.GitIgnoreSpec]:
        """Combined spec of the ignore files declared in one directory."""
        with self._lock:
            if rel_dir in self._specs:
                return self._specs[rel_dir]
        lines: List[str] = []
        directory = os.path.join(self.root, rel_dir) if rel_dir else self.root
        for name in IGNORE_FILES:
            path = os.path.join(directory, name)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    lines.extend(fh.read().splitlines())
            except OSError:
                continue
        spec = pathspec.GitIgnoreSpec.from_lines(lines) if lines else None
        with self._lock:
            self._specs[rel_dir] = spec
        return spec

    def _rel(self, path: str) -> Optional[str]:
        """Repository-relative path with forward slashes, or None if outside."""
        try:
            rel = os.path.relpath(os.path.realpath(path), self.root)
        except ValueError:  # different drive on Windows
            return None
        if rel == ".":
            return ""
        if rel.startswith(".."):
            return None
        return rel.replace(os.sep, "/")

    def is_gitignored(self, rel_path: str, is_dir: bool = False) -> bool:
        """
        Apply every ignore file from the root down to the path's directory.

        The deepest file with an opinion wins, which is how git resolves a
        pattern in a/.gitignore overriding one in the root .gitignore.
        """
        parts = rel_path.split("/")
        verdict: Optional[bool] = None
        for depth in range(len(parts)):
            rel_dir = "/".join(parts[:depth])
            spec = self._spec_for_dir(rel_dir)
            if spec is None:
                continue
            sub = "/".join(parts[depth:]) + ("/" if is_dir else "")
            result = spec.check_file(sub)
            if result.include is not None:
                verdict = result.include
        return bool(verdict)

    # -- the predicate -----------------------------------------------------

    def skip_dir(self, rel_dir: str, name: str) -> bool:
        """Should the walk prune this directory?"""
        if name in IGNORE_DIRS:
            return True
        rel = f"{rel_dir}/{name}" if rel_dir else name
        return self.is_gitignored(rel, is_dir=True)

    def check_path(self, path: str) -> Optional[str]:
        """
        The checks that need only the path, not the file's contents.

        Used for delete and move events, where the file no longer exists and
        cannot be sized or sniffed.
        """
        ext = os.path.splitext(path)[1].lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return SkipReason.UNSUPPORTED
        rel = self._rel(path)
        if not rel:
            return SkipReason.IGNORED_DIR
        if any(part in IGNORE_DIRS for part in rel.split("/")[:-1]):
            return SkipReason.IGNORED_DIR
        if self.is_gitignored(rel):
            return SkipReason.GITIGNORED
        return None

    def check(self, path: str, stat_size: Optional[int] = None) -> Optional[str]:
        """
        Return None if the file should be indexed, otherwise the SkipReason.

        Reads at most _SNIFF_BYTES of the file.
        """
        reason = self.check_path(path)
        if reason is not None:
            return reason

        try:
            size = stat_size if stat_size is not None else os.path.getsize(path)
        except OSError:
            return SkipReason.UNREADABLE
        if size > Settings.MAX_FILE_BYTES:
            return SkipReason.TOO_LARGE

        try:
            with open(path, "rb") as fh:
                head = fh.read(_SNIFF_BYTES)
        except OSError:
            return SkipReason.UNREADABLE
        if b"\x00" in head[:8192]:
            return SkipReason.BINARY
        if looks_minified(head.decode("utf-8", errors="replace")):
            return SkipReason.MINIFIED
        return None

    def should_index(self, path: str) -> bool:
        return self.check(path) is None

    def walk(self) -> Tuple[List[str], Dict[str, int]]:
        """
        Every indexable file under the root, plus counts of what was skipped
        and why - so a user who wonders why a file is missing can be told.
        """
        found: List[str] = []
        skipped: Dict[str, int] = {}
        for current, dirs, files in os.walk(self.root):
            rel_dir = os.path.relpath(current, self.root)
            rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            kept = []
            for d in dirs:
                if self.skip_dir(rel_dir, d):
                    skipped[SkipReason.IGNORED_DIR] = skipped.get(SkipReason.IGNORED_DIR, 0) + 1
                else:
                    kept.append(d)
            dirs[:] = sorted(kept)
            for name in sorted(files):
                path = os.path.join(current, name)
                reason = self.check(path)
                if reason is None:
                    found.append(path)
                elif reason != SkipReason.UNSUPPORTED:
                    skipped[reason] = skipped.get(reason, 0) + 1
        return found, skipped
