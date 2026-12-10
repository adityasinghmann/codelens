"""The query language (phase 2.4): filters in the query string, live search."""

import pytest

from backend.indexer import Indexer
from backend.query import parse_query, run_query

FILES = {
    "api/auth.ts": "export function validateToken(t: string) { return t.length > 0; }\n",
    "api/routes.py": "def auth_route(req):\n    \"\"\"auth handler\"\"\"\n    return req\n",
    "src/api/client.go": "package api\n\nfunc AuthClient() string { return \"auth\" }\n",
    "tests/test_auth.py": "def test_auth():\n    assert True\n",
    "apikeys/store.py": "def auth_keys():\n    return []\n",
    "docs/guide.md": "# Auth\n\nHow auth works.\n",
}


def test_filters_are_split_from_the_text():
    plan = parse_query("retry logic in:backend -in:tests lang:py kind:function")
    assert plan.text == "retry logic"
    assert plan.filters.include_paths == ["backend"]
    assert plan.filters.exclude_paths == ["tests"]
    assert plan.filters.languages == ["python"]
    assert plan.filters.kinds == ["function"]


def test_aliases_expand():
    assert parse_query("x lang:ts").filters.languages == ["typescript", "tsx"]
    assert parse_query("x lang:cu").filters.languages == ["cuda"]
    assert parse_query("x kind:fn kind:class").filters.kinds == ["function", "class"]


@pytest.mark.parametrize("partial", ["lang:pyth", "lang:", "kind:", "in:", "kind:funct"])
def test_unfinished_filters_are_dropped_not_searched(partial):
    plan = parse_query(f"retry {partial}")
    assert plan.text == "retry"
    assert plan.filters.languages == [] and plan.filters.kinds == []
    assert plan.filters.include_paths == []


@pytest.mark.parametrize("text", ["http://example.com", "meet at 12:30", "foo:bar", "xin:abc"])
def test_unknown_keys_stay_text(text):
    plan = parse_query(text)
    assert plan.text == text
    assert plan.filters.is_empty()


def test_quoted_paths_may_contain_spaces():
    plan = parse_query('x in:"my dir/sub"')
    assert plan.filters.include_paths == ["my dir/sub"]


async def _index(store, make_repo, index_repo):
    repo = make_repo(FILES)
    indexer = Indexer(repo)
    indexer.embedding_enabled = False  # keyword path is enough here
    await index_repo(indexer, repo)
    return indexer


def files(data):
    return sorted({r["file_path"] for r in data["results"]})


async def test_in_matches_directories_at_any_depth_not_name_prefixes(store, make_repo, index_repo):
    indexer = await _index(store, make_repo, index_repo)
    data = await run_query("auth in:api", repo_id=indexer.repo_id, top_k=20)
    # api/ and src/api/ match; apikeys/ does NOT - in: names a directory.
    assert files(data) == ["api/auth.ts", "api/routes.py", "src/api/client.go"]
    data = await run_query("auth in:api/", repo_id=indexer.repo_id, top_k=20)
    assert files(data) == ["api/auth.ts", "api/routes.py", "src/api/client.go"]


async def test_in_also_names_a_file_with_or_without_extension(store, make_repo, index_repo):
    indexer = await _index(store, make_repo, index_repo)
    for spelling in ("api/routes.py", "api/routes", "routes"):
        data = await run_query(f"auth in:{spelling}", repo_id=indexer.repo_id, top_k=20)
        assert files(data) == ["api/routes.py"], spelling


async def test_the_brief_example(store, make_repo, index_repo):
    indexer = await _index(store, make_repo, index_repo)
    data = await run_query("auth in:api -in:tests lang:ts", repo_id=indexer.repo_id, top_k=20)
    assert files(data) == ["api/auth.ts"]
    assert data["filters"] == {"in": ["api"], "not_in": ["tests"],
                               "lang": ["typescript", "tsx"], "kind": []}


async def test_filter_only_query_lists_matching_chunks(store, make_repo, index_repo):
    indexer = await _index(store, make_repo, index_repo)
    data = await run_query("kind:section", repo_id=indexer.repo_id)
    assert data["mode"] == "filter"
    assert [r["symbol_name"] for r in data["results"]] == ["Auth"]
    assert all(r["match"] == "filter" for r in data["results"])


async def test_query_string_and_structured_fields_combine(store, make_repo, index_repo):
    indexer = await _index(store, make_repo, index_repo)
    data = await run_query("auth lang:py", repo_id=indexer.repo_id, path_prefix="tests", top_k=20)
    assert files(data) == ["tests/test_auth.py"]


async def test_like_metacharacters_in_paths_are_literal(store, make_repo, index_repo):
    indexer = await _index(store, make_repo, index_repo)
    data = await run_query("auth in:%", repo_id=indexer.repo_id, top_k=20)
    assert data["results"] == []


async def test_live_search_matches_the_unfinished_last_word(store, make_repo, index_repo):
    indexer = await _index(store, make_repo, index_repo)
    typing = await run_query("valida", repo_id=indexer.repo_id, live=True)
    assert typing["results"] and typing["results"][0]["symbol_name"] == "validateToken"
    # Without live, "valida" is a whole word and matches nothing.
    done = await run_query("valida", repo_id=indexer.repo_id, live=False)
    assert done["results"] == []
