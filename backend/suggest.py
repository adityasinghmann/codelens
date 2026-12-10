"""
Query suggestions built from the indexed repository itself.

Fixed examples ("where do we handle authentication?") are useless in a repo
of CUDA kernels. Instead, the sidebar's empty state is filled from the
repository's own symbols:

  1. two plain-language phrases made from characteristic multi-word symbol
     names ("retry with backoff"), which show off meaning-based search
  2. a common domain word with a `kind:` filter
  3. a filter-only query over the largest top-level folder

No model is involved - one bounded scan plus word counting - so it is instant
and works without Ollama. (Idea from Nikhil Mourya's CodeLens; this is an
independent implementation.)
"""

from collections import Counter
from typing import Any, Dict, List, Optional

from backend.text import STOPWORDS, split_identifier
from backend.vector_store import VectorStore

#: Upper bound on rows read, so a huge repository stays instant.
SCAN_LIMIT = 50_000

CODE_KINDS = {"function", "method", "class", "interface", "type", "struct", "impl",
              "module", "enum", "constructor"}

#: Short `lang:` spelling for each stored language label.
LANG_SHORT = {"python": "py", "typescript": "ts", "tsx": "tsx", "javascript": "js",
              "go": "go", "rust": "rs", "java": "java", "c": "c", "cpp": "cpp",
              "cuda": "cuda", "markdown": "md", "yaml": "yaml", "toml": "toml", "text": "txt"}

TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "testing"}

#: Words that appear in names everywhere and say nothing about one repository.
NOISE = STOPWORDS | frozenset("""
get set init new main run self this cls test tests setup teardown impl func fn helper helpers
util utils wrapper inner tmp temp foo bar baz args kwargs val value values obj item items data
str int bool list dict map arr len num count idx index key keys res result results ret out
input output default base type types make create update call build handler handle on is has
constructor lines window section
""".split())


def _is_test(path: str) -> bool:
    parts = path.lower().split("/")
    name = parts[-1]
    return (any(p in TEST_DIRS for p in parts[:-1]) or name.startswith("test_")
            or ".test." in name or ".spec." in name or name.endswith("_test.go"))


def _words(symbol: str) -> List[str]:
    return [w for w in split_identifier(symbol.split(".")[-1])
            if len(w) >= 3 and not w.isdigit() and w not in NOISE]


def suggest(db: VectorStore, repo_id: str, n: int = 4) -> Dict[str, Any]:
    """Suggested queries plus the languages and kinds present (for filter hints)."""
    rows = db.symbol_names(repo_id, SCAN_LIMIT)
    languages: Counter = Counter()
    kinds: Counter = Counter()
    word_freq: Counter = Counter()
    folders: Counter = Counter()
    phrases: List[tuple] = []

    for name, kind, lang, path in rows:
        if lang:
            languages[lang] += 1
        if kind:
            kinds[kind] += 1
        top = path.split("/", 1)[0] if "/" in path else ""
        if top and not _is_test(path):
            folders[top] += 1
        if kind not in CODE_KINDS or _is_test(path):
            continue
        words = _words(name)
        word_freq.update(set(words))
        if 2 <= len(words) <= 4:
            phrases.append((words, kind, lang))

    suggestions: List[Dict[str, str]] = []
    seen: set = set()

    # 1. Distinctive phrases: prefer names whose words are uncommon here, so
    #    the suggestion is characteristic of this repository.
    def rarity(item: tuple) -> float:
        return sum(1.0 / word_freq[w] for w in item[0]) / len(item[0])

    for words, _kind, _lang in sorted(phrases, key=rarity, reverse=True):
        text = " ".join(words)
        if text in seen:
            continue
        seen.add(text)
        suggestions.append({"query": text, "why": "describe what the code does"})
        if len(suggestions) >= 2:
            break

    # 2. A common domain word with a kind filter.
    common_kind = next((k for k, _ in kinds.most_common() if k in CODE_KINDS), None)
    common_word = next((w for w, c in word_freq.most_common() if c >= 2 and w not in seen), None)
    if common_word and common_kind:
        suggestions.append({"query": f"{common_word} kind:{common_kind}",
                            "why": "narrow by symbol kind"})

    # 3. A filter-only listing over the largest folder, in its main language.
    if folders:
        folder = folders.most_common(1)[0][0]
        lang = next((LANG_SHORT[l] for l, _ in languages.most_common() if l in LANG_SHORT), None)
        query = f"in:{folder}" + (f" lang:{lang}" if lang else "")
        suggestions.append({"query": query, "why": "browse by folder and language"})

    return {
        "suggestions": suggestions[:n],
        "languages": [l for l, _ in languages.most_common()],
        "kinds": [k for k, _ in kinds.most_common()],
    }


def describe_language(label: Optional[str]) -> str:
    return LANG_SHORT.get(label or "", label or "")
