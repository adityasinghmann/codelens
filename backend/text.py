"""
Tokenisation for keyword search.

Code identifiers hide words. `parseHTTPRequest`, `parse_http_request` and
`ParseHttpRequest` all mean "parse http request", but SQLite's FTS5 tokenizer
sees one opaque token in the camel-case forms. These helpers split identifiers
into sub-words at index time (stored in chunks.search_terms) and at query time,
so a search for "http request" finds all three spellings.

The approach - indexing identifier sub-words alongside the text and quoting
every query token - follows Nikhil Mourya's CodeLens (MIT); the code is
written for this codebase.
"""

import re
from typing import Dict, List, Optional

_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_WORD = re.compile(r"[A-Za-z0-9_$]+")
# Acronym followed by a word (HTTPRequest -> HTTP, Request), then ordinary
# capitalised or lower words, then bare acronyms, then digit runs.
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

#: Words that carry no meaning in a code-search question ("where is the ... handled").
STOPWORDS = frozenset("""
a an and are as at be by can do does for from how i in into is it its me my of on or our
show that the their them there these this to was we what when where which who why will with
you your all any find get code function functions method methods file files handle handles
handled happen happens
""".split())

#: Cap on sub-words stored per chunk, so one huge chunk cannot bloat the index.
MAX_TERMS = 400


def split_identifier(ident: str) -> List[str]:
    """`parseHTTPConfig_v2` -> ['parse', 'http', 'config', 'v', '2']"""
    parts: List[str] = []
    for piece in ident.replace("$", "_").split("_"):
        parts.extend(p.lower() for p in _CAMEL.findall(piece))
    return parts


def symbol_key(name: str) -> str:
    """
    Case- and punctuation-folded form of a symbol name, per dotted segment.

    validate_token, validateToken and ValidateToken all key to
    "validatetoken", so an exact-name lookup matches whichever naming style
    the code uses. Dots are kept so qualified names keep their boundaries.
    """
    return ".".join("".join(ch for ch in part.casefold() if ch.isalnum())
                    for part in name.split("."))


def index_terms(*texts: str) -> str:
    """
    Space-joined sub-words of the compound identifiers in `texts`.

    Only compounds contribute: a plain word is already a token in the FTS
    index, so repeating it would only inflate its term frequency.
    """
    seen: Dict[str, None] = {}
    for text in texts:
        for ident in _IDENT.findall(text or ""):
            parts = split_identifier(ident)
            if len(parts) < 2:
                continue
            for part in parts:
                if len(part) > 1 and part not in seen:
                    seen[part] = None
                    if len(seen) >= MAX_TERMS:
                        return " ".join(seen)
    return " ".join(seen)


def query_tokens(text: str) -> List[str]:
    """Lower-cased query tokens: stopwords removed, compounds also split."""
    tokens: Dict[str, None] = {}
    for word in _WORD.findall(text):
        lowered = word.lower()
        if lowered in STOPWORDS:
            continue
        tokens[lowered] = None
        parts = split_identifier(word)
        if len(parts) > 1:
            for part in parts:
                if len(part) > 1 and part not in STOPWORDS:
                    tokens[part] = None
    return list(tokens)


def fts_match_expression(text: str, prefix_last: bool = False) -> Optional[str]:
    """
    An FTS5 MATCH expression for a free-text query, or None if nothing is left.

    Every token is double-quoted, so user input is always literal: `c++`,
    `NOT`, `OR` and unbalanced quotes cannot be interpreted as FTS syntax or
    raise a syntax error. Tokens are ORed; BM25 then rewards chunks matching
    more of them.

    With prefix_last, the final word is matched as a prefix (`"retr"*`) for
    search-as-you-type, where the last word is usually still being typed.
    """
    tokens = query_tokens(text)
    if not tokens:
        return None
    quoted = ['"' + tok.replace('"', '""') + '"' for tok in tokens]
    words = _WORD.findall(text)
    last = words[-1].lower() if words else ""
    if prefix_last and len(last) >= 2 and last in tokens and not text.endswith(" "):
        index = tokens.index(last)
        quoted[index] += "*"
    return " OR ".join(quoted)
