"""
Tree-sitter multi-language AST parser  (tree-sitter >= 0.22 API)
-----------------------------------------------------------------
Extracts semantic code units (functions, classes, methods) as chunks
for embedding into the local vector store.

Target node types are split into CONTAINERS and LEAVES:

  * a LEAF (function, method, constructor, arrow function, type alias) is
    emitted whole and traversal stops there - its body belongs to it
  * a CONTAINER (class, interface, impl, struct) is emitted as a header-only
    chunk (declaration, docstring and field declarations, with nested leaf
    bodies removed) and traversal continues into it

That split is what stops a class being emitted once as a chunk containing all
its methods and then again as one chunk per method - the same code embedded
twice, competing with itself in the results.

Traversal is iterative and holds a reference to every node it visits. That is
not a style preference: the previous recursive walk dropped references to
intermediate Node objects, and tree-sitter's Python binding frees the
underlying node memory, so reading a child's bytes could hit freed memory. It
reproducibly segfaulted the backend on files in this repository.
"""

import os
import logging
from typing import Optional

from tree_sitter import Language, Parser

import tree_sitter_python
import tree_sitter_typescript
import tree_sitter_javascript
import tree_sitter_go
import tree_sitter_rust
import tree_sitter_java
import tree_sitter_c
import tree_sitter_cpp

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Language registry
# tree-sitter 0.22+ API: Language takes ONE argument (the capsule pointer)
# We store (Language object, explicit name string) because Language.name
# returns None for some grammars in 0.25.x (typescript, java, etc.)
# ---------------------------------------------------------------------------
_LANG_DEFS: dict[str, tuple[Language, str]] = {
    ".py":   (Language(tree_sitter_python.language()),                    "python"),
    ".ts":   (Language(tree_sitter_typescript.language_typescript()),     "typescript"),
    ".tsx":  (Language(tree_sitter_typescript.language_tsx()),            "tsx"),
    ".js":   (Language(tree_sitter_javascript.language()),                "javascript"),
    ".jsx":  (Language(tree_sitter_javascript.language()),                "javascript"),
    ".go":   (Language(tree_sitter_go.language()),                        "go"),
    ".rs":   (Language(tree_sitter_rust.language()),                      "rust"),
    ".java": (Language(tree_sitter_java.language()),                      "java"),
}

# C, C++ and CUDA. CUDA has no maintained Python grammar wheel; it is a C++
# dialect, and the C++ grammar recovers around `__global__`/`__device__` with a
# local ERROR node while still exposing the function_definition and its
# declarator, so .cu/.cuh are parsed as C++ and labelled "cuda" so `lang:cuda`
# can tell them apart. `.h` is ambiguous between C and C++; the C++ grammar is
# a superset for the declarations we extract, so it wins.
_C_LANG = Language(tree_sitter_c.language())
_CPP_LANG = Language(tree_sitter_cpp.language())
_LANG_DEFS.update({
    ".c":   (_C_LANG,   "c"),
    ".cpp": (_CPP_LANG, "cpp"),
    ".cc":  (_CPP_LANG, "cpp"),
    ".cxx": (_CPP_LANG, "cpp"),
    ".hpp": (_CPP_LANG, "cpp"),
    ".hh":  (_CPP_LANG, "cpp"),
    ".h":   (_CPP_LANG, "cpp"),
    ".cu":  (_CPP_LANG, "cuda"),
    ".cuh": (_CPP_LANG, "cuda"),
})

# Non-code files that are still worth searching. They are chunked by
# chunk_text_file() below rather than by a grammar, but they carry a real
# language label instead of "unknown" so they can be filtered with `lang:`.
TEXT_LANGUAGES: dict[str, str] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".rst": "text",
    ".txt": "text",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
}

# Public: just the extension set (for the file walker)
LANGUAGES: dict[str, Language] = {ext: lang for ext, (lang, _) in _LANG_DEFS.items()}


# ---------------------------------------------------------------------------
# Semantic units, split by whether their body belongs to them
# ---------------------------------------------------------------------------

# Emitted whole; traversal does NOT descend past them.
LEAF_NODE_TYPES: dict[str, set[str]] = {
    "python":     {"function_definition", "decorated_definition"},
    "typescript": {"function_declaration", "method_definition", "arrow_function",
                   "type_alias_declaration", "function_signature"},
    "tsx":        {"function_declaration", "method_definition", "arrow_function",
                   "type_alias_declaration"},
    "javascript": {"function_declaration", "method_definition", "arrow_function"},
    "go":         {"function_declaration", "method_declaration"},
    "rust":       {"function_item"},
    "java":       {"method_declaration", "constructor_declaration"},
    "c":          {"function_definition"},
    "cpp":        {"function_definition"},
    "cuda":       {"function_definition"},
}

# Emitted header-only; traversal DOES descend into them.
CONTAINER_NODE_TYPES: dict[str, set[str]] = {
    "python":     {"class_definition"},
    "typescript": {"class_declaration", "interface_declaration"},
    "tsx":        {"class_declaration", "interface_declaration"},
    "javascript": {"class_declaration"},
    "go":         {"type_declaration"},
    "rust":       {"impl_item", "struct_item", "mod_item", "trait_item"},
    "java":       {"class_declaration", "interface_declaration", "enum_declaration"},
    "c":          {"struct_specifier"},
    "cpp":        {"class_specifier", "struct_specifier", "namespace_definition"},
    "cuda":       {"class_specifier", "struct_specifier", "namespace_definition"},
}

# Mapping from AST node type to the symbol_type we report.
_SYMBOL_TYPES: dict[str, str] = {
    "function_definition": "function",
    "function_declaration": "function",
    "function_item": "function",
    "function_signature": "function",
    "arrow_function": "function",
    "decorated_definition": "function",
    "method_definition": "method",
    "method_declaration": "method",
    "constructor_declaration": "constructor",
    "class_definition": "class",
    "class_declaration": "class",
    "class_specifier": "class",
    "interface_declaration": "interface",
    "trait_item": "interface",
    "type_alias_declaration": "type",
    "type_declaration": "type",
    "struct_item": "struct",
    "struct_specifier": "struct",
    "impl_item": "impl",
    "mod_item": "module",
    "namespace_definition": "module",
    "enum_declaration": "enum",
}

_NAME_NODE_TYPES = {"identifier", "name", "type_identifier", "property_identifier",
                    "field_identifier", "constant"}

# Node types that can sit at the bottom of a C/C++ declarator chain.
_DECLARATOR_NAMES = {"identifier", "field_identifier", "qualified_identifier",
                     "destructor_name", "operator_name", "type_identifier",
                     "namespace_identifier"}


def _declarator_name(node, source_bytes: bytes) -> Optional[str]:
    """
    Name of a C/C++ function_definition.

    C and C++ put the name at the bottom of a declarator chain
    (function_definition -> function_declarator -> identifier, possibly through
    pointer_declarator or reference_declarator), and the definition itself has
    no `name` field. Without this, the generic lookup below fell through to the
    `type` field and every C++ function was named after its return type -
    `int`, `void` - which made them unfindable by name.
    """
    current = node
    for _ in range(8):  # declarator chains are shallow; bound it anyway
        try:
            nxt = current.child_by_field_name("declarator")
        except Exception:
            nxt = None
        if nxt is None:
            break
        if nxt.type in _DECLARATOR_NAMES:
            text = _node_text(source_bytes, nxt)
            # ns::Foo::qux -> qux; the qualifier is scope, not the name.
            return text.split("::")[-1]
        current = nxt
    return None


def _node_text(source_bytes: bytes, node) -> str:
    """Decode a node's source range. Byte offsets, so slice the bytes."""
    return source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _get_symbol_name(node, source_bytes: bytes) -> str:
    """
    Extract the declared name from a node.

    Handles Python's decorated_definition, whose direct children are the
    decorators plus the wrapped def/class - there is no identifier among them,
    so the previous implementation fell through and returned the literal string
    "decorated_definition" as the symbol name for every decorated function.
    """
    if node.type == "decorated_definition":
        for child in node.children:
            if child.type in {"function_definition", "class_definition"}:
                return _get_symbol_name(child, source_bytes)

    if node.type == "function_definition" and node.child_by_field_name("body") is not None \
            and node.child_by_field_name("declarator") is not None:
        found = _declarator_name(node, source_bytes)
        if found:
            return found

    if node.type == "type_declaration":  # Go: type Limiter struct {...}
        for child in node.children:
            if child.type in ("type_spec", "type_alias"):
                named = child.child_by_field_name("name")
                if named is not None:
                    return _node_text(source_bytes, named)

    # A `name:` field is the most reliable source when the grammar has one.
    try:
        named = node.child_by_field_name("name")
    except Exception:
        named = None
    if named is not None:
        return _node_text(source_bytes, named)

    for child in node.children:
        if child.type in _NAME_NODE_TYPES:
            return _node_text(source_bytes, child)

    # Arrow function assigned to a variable takes the variable's name.
    if node.type == "arrow_function":
        parent = node.parent
        if parent is not None and parent.type == "variable_declarator":
            for child in parent.children:
                if child.type == "identifier":
                    return _node_text(source_bytes, child)

    # Rust `impl Foo for Bar` has a type, not a name.
    try:
        type_node = node.child_by_field_name("type")
        if type_node is not None:
            return _node_text(source_bytes, type_node)
    except Exception:
        pass

    return node.type


_COMMENT_TYPES = {"comment", "line_comment", "block_comment"}

# Wrappers whose previous sibling is where a declaration's doc comment lives:
# `/** doc */ export function f` puts the comment beside export_statement,
# and `// doc` above `const f = () => ...` sits beside lexical_declaration.
_DOC_ANCHORS = {"export_statement", "lexical_declaration", "variable_declarator",
                "variable_declaration", "decorated_definition"}


def _leading_comments(node, source_bytes: bytes):
    """
    The comment block directly above a declaration, as (text, first_row).

    In Go, Rust, Java, C, C++ and TypeScript a doc comment is a SIBLING that
    precedes the declaration, not part of it, so a chunk built from the
    declaration node alone loses the one sentence that says what the code is
    for. Comments are collected upwards while each is on the line directly
    above the previous one, so a comment separated by a blank line - usually
    about something else - is not attached.
    """
    anchor = node
    while anchor.parent is not None and anchor.parent.type in _DOC_ANCHORS:
        anchor = anchor.parent
    pieces = []
    expected_row = anchor.start_point.row - 1
    sibling = anchor.prev_sibling
    first_row = None
    while sibling is not None and sibling.type in _COMMENT_TYPES \
            and sibling.end_point.row >= expected_row:
        pieces.append(_node_text(source_bytes, sibling))
        first_row = sibling.start_point.row
        expected_row = sibling.start_point.row - 1
        sibling = sibling.prev_sibling
    if not pieces:
        return "", None
    return "\n".join(reversed(pieces)), first_row


def _go_receiver(node, source_bytes: bytes) -> Optional[str]:
    """`func (l *Limiter) Allow()` -> "Limiter": Go methods belong to their receiver type."""
    if node.type != "method_declaration":
        return None
    try:
        receiver = node.child_by_field_name("receiver")
    except Exception:
        receiver = None
    if receiver is None:
        return None
    stack = [receiver]
    while stack:
        current = stack.pop()
        if current.type == "type_identifier":
            return _node_text(source_bytes, current)
        stack.extend(reversed(current.children))
    return None


def _effective_node(node):
    """The declaration a decorated_definition actually wraps."""
    if node.type == "decorated_definition":
        for child in node.children:
            if child.type in {"function_definition", "class_definition"}:
                return child
    return node


def _symbol_type_for(node, parent_symbol: Optional[str]) -> str:
    inner = _effective_node(node)
    symbol_type = _SYMBOL_TYPES.get(inner.type, inner.type)
    # A function declared inside a class is a method, whatever the grammar
    # happens to call the node.
    if symbol_type == "function" and parent_symbol:
        return "method"
    return symbol_type


def _container_header(node, source_bytes: bytes, leaf_types: set[str]) -> str:
    """
    Header-only text for a container: the declaration line, its docstring and
    its field declarations, with nested leaf bodies removed.

    Keeping the signature and docstring preserves what makes the class findable
    semantically; dropping the method bodies is what stops the container chunk
    duplicating every leaf chunk beneath it.
    """
    inner = _effective_node(node)
    pieces: list[str] = []
    cursor = inner.start_byte

    def is_leaf(n) -> bool:
        return _effective_node(n).type in leaf_types or n.type in leaf_types

    # Walk the class body one level deep, skipping the bodies of nested leaves.
    body = None
    try:
        body = inner.child_by_field_name("body")
    except Exception:
        body = None

    if body is None:
        return _node_text(source_bytes, inner)

    for child in list(body.children):
        if is_leaf(child):
            # Keep the signature line, drop the body.
            sig_end = child.start_byte
            inner_child = _effective_node(child)
            try:
                child_body = inner_child.child_by_field_name("body")
            except Exception:
                child_body = None
            if child_body is not None:
                sig_end = child_body.start_byte
            else:
                sig_end = child.end_byte
            pieces.append(source_bytes[cursor:sig_end].decode("utf-8", errors="replace"))
            cursor = child.end_byte

    pieces.append(source_bytes[cursor:inner.end_byte].decode("utf-8", errors="replace"))
    header = "".join(pieces)

    # Collapse the blank space left behind by removed bodies.
    lines = [ln.rstrip() for ln in header.splitlines()]
    return "\n".join(ln for ln in lines if ln.strip()) or _node_text(source_bytes, inner)


def extract_chunks(file_path: str, content: str) -> list[dict]:
    """
    Parse `content` with tree-sitter and return semantic chunk dicts.

    Falls back to a sliding window for unsupported languages, symbol-less
    files, and any parse failure - a malformed file must never raise.
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in _LANG_DEFS:
        return chunk_text_file(file_path, content)

    language, lang_name = _LANG_DEFS[ext]
    source_bytes = content.encode("utf-8")

    try:
        parser = Parser(language)
        tree = parser.parse(source_bytes)
    except Exception as e:
        logger.warning("Parse failed for %s (%s); using sliding window.", file_path, e)
        return _sliding_window(file_path, content, lang_name)

    leaf_types = LEAF_NODE_TYPES.get(lang_name, set())
    container_types = CONTAINER_NODE_TYPES.get(lang_name, set())
    module_name = os.path.splitext(os.path.basename(file_path))[0]

    chunks: list[dict] = []
    # Keyed on (type, start_byte, end_byte). id(node) is NOT usable: the Python
    # binding constructs a fresh Node object on every access, so ids are neither
    # stable nor unique once earlier objects have been collected.
    visited: set[tuple] = set()

    # Explicit stack, and every node stays referenced by it for the duration of
    # the traversal. See the module docstring - this prevents a use-after-free.
    stack: list[tuple] = [(tree.root_node, None)]
    alive = [tree]  # keep the tree alive for the whole walk

    try:
        while stack:
            node, parent_symbol = stack.pop()
            alive.append(node)

            key = (node.type, node.start_byte, node.end_byte)
            if key in visited:
                continue
            visited.add(key)

            inner = _effective_node(node)
            is_leaf = node.type in leaf_types or inner.type in leaf_types
            is_container = node.type in container_types or inner.type in container_types

            # An arrow function only counts when bound to a variable, otherwise
            # every inline callback becomes a chunk.
            if is_leaf and inner.type == "arrow_function":
                parent = node.parent
                is_leaf = parent is not None and parent.type == "variable_declarator"

            if is_leaf or is_container:
                symbol_name = _get_symbol_name(node, source_bytes)
                # Go methods are declared at top level but belong to their
                # receiver type, so qualify them by it: Limiter.Allow.
                owner = parent_symbol or _go_receiver(node, source_bytes)
                symbol_type = "method" if owner and not parent_symbol and lang_name == "go" \
                    else _symbol_type_for(node, parent_symbol)
                qualified = ".".join(
                    p for p in (module_name, owner, symbol_name) if p
                )

                if is_container:
                    chunk_text = _container_header(node, source_bytes, leaf_types)
                else:
                    chunk_text = _node_text(source_bytes, node)

                doc, doc_row = _leading_comments(node, source_bytes)
                start_row = node.start_point.row
                if doc:
                    chunk_text = f"{doc}\n{chunk_text}"
                    start_row = doc_row

                chunks.append({
                    "file_path":      file_path,
                    "start_line":     start_row + 1,
                    "end_line":       node.end_point.row + 1,
                    "symbol_name":    symbol_name,
                    "qualified_name": qualified,
                    "symbol_type":    symbol_type,
                    "parent_symbol":  owner,
                    "language":       lang_name,
                    "chunk_text":     chunk_text,
                })

                if is_leaf:
                    # The body belongs to this chunk; do not emit it again.
                    continue

                # Container: descend, and nested symbols are qualified by it.
                child_scope = ".".join(p for p in (parent_symbol, symbol_name) if p)
                for child in reversed(list(node.children)):
                    stack.append((child, child_scope))
                continue

            for child in reversed(list(node.children)):
                stack.append((child, parent_symbol))
    except Exception as e:
        logger.warning("Chunking failed for %s (%s); using sliding window.", file_path, e)
        return _sliding_window(file_path, content, lang_name)

    if not chunks and content.strip():
        return _sliding_window(file_path, content, lang_name)

    chunks.sort(key=lambda c: (c["start_line"], c["end_line"]))
    return chunks


def _sliding_window(file_path: str, content: str, lang_name: str,
                    window: int = 40, overlap: int = 10) -> list[dict]:
    """Line-based sliding-window fallback."""
    lines = content.splitlines()
    step = max(1, window - overlap)
    module_name = os.path.splitext(os.path.basename(file_path))[0]
    chunks = []
    for i in range(0, len(lines), step):
        chunk_lines = lines[i: i + window]
        text = "\n".join(chunk_lines).strip()
        if not text:
            continue
        symbol = f"lines_{i+1}_{i+len(chunk_lines)}"
        chunks.append({
            "file_path":      file_path,
            "start_line":     i + 1,
            "end_line":       i + len(chunk_lines),
            "symbol_name":    symbol,
            "qualified_name": f"{module_name}.{symbol}" if module_name else symbol,
            "symbol_type":    "window",
            "parent_symbol":  None,
            "language":       lang_name,
            "chunk_text":     text,
        })
    return chunks


# ---------------------------------------------------------------------------
# Non-code files
# ---------------------------------------------------------------------------

_HEADING_PREFIX = "#"
#: A Markdown section longer than this is split into windows, so one huge
#: section cannot become a single chunk that drowns the embedding.
MAX_SECTION_LINES = 80


def _markdown_sections(file_path: str, content: str) -> list[dict]:
    """
    Split Markdown at ATX headings (`#`, `##`, ...).

    A section is the heading plus everything up to the next heading of any
    level, named after the heading text and qualified by its parent headings
    (`README.Setup.Windows`), so a search for "windows setup" can land on the
    exact section rather than on a 40-line window that happens to contain it.
    Fenced code blocks are respected: a `#` comment inside ``` is not a heading.
    """
    module_name = os.path.splitext(os.path.basename(file_path))[0]
    lines = content.splitlines()
    sections: list[tuple[int, int, str, list[str]]] = []  # (start, level, title, path)
    stack: list[tuple[int, str]] = []
    in_fence = False

    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped.startswith(_HEADING_PREFIX):
            continue
        hashes = len(stripped) - len(stripped.lstrip("#"))
        if hashes > 6 or (len(stripped) > hashes and stripped[hashes] != " "):
            continue
        title = stripped[hashes:].strip().strip("#").strip()
        if not title:
            continue
        while stack and stack[-1][0] >= hashes:
            stack.pop()
        parents = [t for _, t in stack]
        stack.append((hashes, title))
        sections.append((i, hashes, title, parents))

    if not sections:
        return _sliding_window(file_path, content, "markdown")

    chunks: list[dict] = []
    # Preamble before the first heading, if it has any content.
    if sections[0][0] > 0 and "\n".join(lines[:sections[0][0]]).strip():
        chunks.extend(_sliding_window(file_path, "\n".join(lines[:sections[0][0]]), "markdown"))

    for idx, (start, _level, title, parents) in enumerate(sections):
        end = sections[idx + 1][0] if idx + 1 < len(sections) else len(lines)
        body = lines[start:end]
        text = "\n".join(body).strip()
        if not text:
            continue
        qualified = ".".join([module_name, *parents, title])
        parent = ".".join(parents) or None
        if len(body) <= MAX_SECTION_LINES:
            chunks.append({
                "file_path": file_path,
                "start_line": start + 1,
                "end_line": end,
                "symbol_name": title,
                "qualified_name": qualified,
                "symbol_type": "section",
                "parent_symbol": parent,
                "language": "markdown",
                "chunk_text": text,
            })
            continue
        # Oversized section: window it, but keep the heading in every window
        # so each piece stays attributable to its section.
        for piece in _sliding_window(file_path, "\n".join(body), "markdown"):
            piece["start_line"] += start
            piece["end_line"] += start
            piece["symbol_name"] = f"{title} ({piece['start_line']}-{piece['end_line']})"
            piece["qualified_name"] = f"{qualified}.{piece['start_line']}"
            piece["symbol_type"] = "section"
            piece["parent_symbol"] = parent
            if not piece["chunk_text"].lstrip().startswith("#"):
                piece["chunk_text"] = f"{'#' * _level} {title}\n{piece['chunk_text']}"
            chunks.append(piece)
    return chunks


def chunk_text_file(file_path: str, content: str) -> list[dict]:
    """
    Chunk a non-code file: Markdown by section, everything else by window.

    Always labelled with a real language (markdown, yaml, toml, text) taken
    from TEXT_LANGUAGES, never "unknown".
    """
    ext = os.path.splitext(file_path)[1].lower()
    lang = TEXT_LANGUAGES.get(ext, "text")
    if lang == "markdown":
        return _markdown_sections(file_path, content)
    return _sliding_window(file_path, content, lang)
