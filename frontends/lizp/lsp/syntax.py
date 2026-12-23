"""Editor syntax features from the compiler's own scanner and name tables.

Everything here tolerates incomplete text: unbalanced lists end at the end of
the file and nothing raises. Offsets count code points, as in ``reader.Span``.
LSP lines end at ``\\n``, ``\\r\\n`` or ``\\r`` only.
"""

from bisect import bisect_right
from dataclasses import dataclass

from ..reader import FLOAT, INTEGER, RADIX, SYMBOL, Limits, Token, scan
from ..resolve import ARITHMETIC, COMPARISONS, CORE, DEFERRED_TYPES, TYPE_NAMES
from ..static_syntax import SCHEMA_SYNTAX, SCHEMA_INCLUDE

TOKEN_TYPES = ("comment", "keyword", "type", "number", "operator", "function",
               "variable", "property", "namespace", "macro")
OPERATORS = frozenset(ARITHMETIC) | COMPARISONS.keys() | {"and", "or", "not"}
TYPES = frozenset(TYPE_NAMES) | DEFERRED_TYPES
# Declaration and binding forms whose second item names something.
DECLARATIONS = {
    "behavior": "behavior", "vm": "vm", "vm-trait": "trait",
    "defnative": "native", "native": "native", "defmacro": "macro",
    "defentry": "entry", "defentry-default": "entry", "on": "event",
    "defvar": "variable", "defconst": "constant", "defun": "function",
    "import": "import", "interface": "interface", "entry-abi": "entry",
}


class Lines:
    """Map code point offsets to LSP lines and back."""

    def __init__(self, text: str):
        self.text = text
        starts, index = [0], 0
        while index < len(text):
            char = text[index]
            index += 1
            if char == "\r" and index < len(text) and text[index] == "\n":
                index += 1
                starts.append(index)
            elif char in "\r\n":
                starts.append(index)
        self.starts = starts

    def line_col(self, offset: int) -> tuple[int, str]:
        """Return the zero-based line and the text before ``offset`` on that line."""
        offset = max(0, min(offset, len(self.text)))
        line = bisect_right(self.starts, offset) - 1
        return line, self.text[self.starts[line]:offset]


@dataclass(frozen=True)
class Node:
    """A list or token in a tolerant tree; an unclosed list ends at ``end``."""

    start: int
    end: int
    token: Token | None = None
    children: tuple["Node", ...] = ()
    closed: bool = True

    def head(self) -> str | None:
        if self.token is None and self.children and self.children[0].token is not None \
                and self.children[0].token.kind == "atom":
            return self.children[0].token.text.lower()
        return None


def tree(text: str) -> tuple[Node, ...]:
    """Group scanned tokens by parentheses without raising; comments are omitted."""
    stack: list[tuple[int, list]] = [(0, [])]
    for token in scan(text):
        if token.kind == "open":
            stack.append((token.span.start, []))
        elif token.kind == "close":
            if len(stack) > 1:
                start, children = stack.pop()
                stack[-1][1].append(Node(start, token.span.end, children=tuple(children)))
        else:
            stack[-1][1].append(Node(token.span.start, token.span.end, token=token))
    while len(stack) > 1:
        start, children = stack.pop()
        stack[-1][1].append(Node(start, len(text), children=tuple(children), closed=False))
    return tuple(stack[0][1])


def schema_include_completion(text: str, offset: int) -> tuple[int, int] | None:
    """Range for the canonical option in an unfinished schema header."""
    limit = Limits().source_bytes
    if not 0 < offset <= limit:
        return None
    prefix = text[:offset]
    last = None
    for token in scan(prefix, comments=True):
        last = token
    if last is not None and last.kind == "comment" and last.span.end == offset:
        return None

    nodes = tree(prefix)
    while nodes:
        node = nodes[-1]
        if node.closed or (len(nodes) > 1 and (prev := nodes[-2].token) is not None
                           and prev.kind == "prefix"):
            return None
        if node.head() != "progn":
            break
        nodes = node.children[1:]
    else:
        return None

    if node.head() not in SCHEMA_SYNTAX or len(node.children) not in (2, 3):
        return None
    name = node.children[1].token
    if name is None or name.kind != "atom" or name.text.startswith(":") or name.span.end == offset:
        return None
    if len(node.children) == 2:
        # Do not insert another keyword immediately before an existing one.
        following = next(scan(text[offset:limit]), None)
        if following is not None and following.kind == "atom":
            return None
        return offset, offset
    option = node.children[2].token
    if option is None or option.kind != "atom" or option.span.end != offset:
        return None
    whole = next(scan(text[option.span.start:limit]))
    if not option.text.startswith(":") or not SCHEMA_INCLUDE.startswith(option.text.lower()):
        return None
    if not SCHEMA_INCLUDE.startswith(whole.text.lower()):
        return None
    return option.span.start, option.span.start + whole.span.end


def classify(token: Token, head: bool) -> str | None:
    """Return the semantic token type for one scanned token, or None."""
    if token.kind == "comment":
        return "comment"
    if token.kind == "prefix":
        return "macro"
    if token.kind != "atom":
        return None
    word = token.text.lower()
    if INTEGER.fullmatch(word) or (word[:2] in RADIX and RADIX[word[:2]][1].fullmatch(word[2:])):
        return "number"
    if FLOAT.fullmatch(word) or not SYMBOL.fullmatch(token.text):
        return None
    if word in ("t", "nil"):
        return "keyword"
    if word.startswith(":"):
        return "property"
    if word.startswith("&"):
        return "variable"
    if word in OPERATORS:
        return "operator"
    if word in TYPES or word.split(".")[0] in TYPES:
        return "type"
    if head:
        return "keyword" if word in CORE or word in DECLARATIONS else "function"
    if "." in word:
        return "function"
    return None


def semantic_tokens(text: str) -> list[tuple[int, int, str]]:
    """Return (start, end, type) for every classified token, in source order."""
    heads = set()

    def mark(nodes):
        for node in nodes:
            if node.token is None:
                if node.children and node.children[0].token is not None:
                    heads.add(node.children[0].start)
                mark(node.children)
    mark(tree(text))
    result = []
    for token in scan(text, comments=True):
        kind = classify(token, token.span.start in heads)
        if kind is not None:
            result.append((token.span.start, token.span.end, kind))
    return result


def folding_ranges(text: str) -> list[tuple[int, int]]:
    """Return (start line, end line) for every list that spans several lines."""
    lines = Lines(text)
    result = []

    def walk(nodes):
        for node in nodes:
            if node.token is None:
                first, last = lines.line_col(node.start)[0], lines.line_col(node.end)[0]
                if last > first:
                    result.append((first, last))
                walk(node.children)
    walk(tree(text))
    return sorted(result)


@dataclass(frozen=True)
class Symbol:
    """One outline entry: the whole form's range, its name's range and its children."""

    name: str
    kind: str
    start: int
    end: int
    name_start: int
    name_end: int
    children: tuple["Symbol", ...] = ()


def outline(text: str) -> tuple[Symbol, ...]:
    """Return declarations and their nested entries, variables and natives."""
    def symbols(nodes, depth):
        result = []
        for node in nodes:
            kind = DECLARATIONS.get(node.head() or "")
            if kind is None or depth > 2:
                continue
            items = node.children[1:]
            if node.head() == "defentry-default":
                name_node, name = node.children[0], "default"
            elif node.head() == "entry-abi" and items and items[0].token is not None \
                    and items[0].token.text.lower() == ":default":
                name_node, name = items[0], "default"
            elif items and items[0].token is not None and items[0].token.kind == "atom":
                name_node, name = items[0], items[0].token.text.lower()
            else:
                continue
            nested = symbols(node.children, depth + 1) if kind in ("behavior", "trait") else ()
            result.append(Symbol(name, kind, node.start, node.end,
                                 name_node.start, name_node.end, tuple(nested)))
        return result
    return tuple(symbols(tree(text), 0))
