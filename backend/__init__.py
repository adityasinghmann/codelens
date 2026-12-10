"""CodeLens backend: local hybrid code search."""

#: Single source of truth for the version. scripts/bump_version.py keeps
#: package.json and pyproject.toml in step with it.
__version__ = "0.5.0"

#: Bumped when the HTTP contract changes incompatibly. The extension checks
#: it before adopting a backend it did not start.
API_VERSION = 2
