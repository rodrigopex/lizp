"""Bounded Lizp reader with explicit syntax nodes and source spans."""
from dataclasses import dataclass, field, replace
import re
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .static_kconfig import KconfigOrigin


@dataclass(frozen=True)
class Span:
    source: str
    start: int
    end: int
    line: int
    column: int
    trace: tuple["Span", ...] = field(default=(), compare=False, repr=False)
    call_origin: "Span | None" = field(default=None, compare=False, repr=False)
    kconfig: "KconfigOrigin | None" = field(default=None, compare=False, repr=False)
    fragment: int | None = field(default=None, compare=False, repr=False)

    def in_expansion(self, enclosing: tuple["Span", ...]) -> "Span":
        trace = merge_traces(enclosing, self.trace)
        return self if trace == self.trace else replace(self, trace=trace)


def merge_traces(enclosing: tuple[Span, ...], attached: tuple[Span, ...], *,
                 before_join=None) -> tuple[Span, ...]:
    """Keep both lineages, counting only their common prefix once."""
    shared = 0
    for outer_frame, attached_frame in zip(enclosing, attached):
        if outer_frame != attached_frame:
            break
        shared += 1
    if shared == len(enclosing):
        return attached
    if shared == len(attached):
        return enclosing
    if before_join is not None:
        before_join(len(enclosing) + len(attached) - shared)
    return enclosing + attached[shared:]


class Diagnostic(ValueError):
    def __init__(self, message, span=None, trace=(), *, code=None, related=()):
        trace = tuple(trace)
        span = span.in_expansion(trace) if span is not None else None
        self.message, self.span = message, span
        self.code = code
        self.trace = span.trace if span is not None else trace
        self.related: tuple[tuple[Span, str], ...] = tuple(related)
        where = f"{span.source}:{span.line}:{span.column}: " if span else ""
        trail = "".join(f"\n  expanded from {x.source}:{x.line}:{x.column}" for x in self.trace)
        super().__init__(where + (f"{code}: " if code else "") + message + trail)

    def in_expansion(self, enclosing: tuple[Span, ...], fallback: Span | None = None) -> "Diagnostic":
        if self.span is not None:
            span = self.span.in_expansion(enclosing)
            return self if span is self.span else Diagnostic(
                self.message, span, code=self.code, related=self.related)
        trace = merge_traces(enclosing, self.trace)
        return self if trace == self.trace else Diagnostic(
            self.message, fallback, trace, code=self.code, related=self.related)


@dataclass(frozen=True)
class Symbol:
    name: str
    span: Span
    spelling: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Literal:
    value: object
    span: Span


@dataclass(frozen=True)
class ListNode:
    items: tuple
    span: Span
    nodes: int = 0
    height: int = 0
    string_span: Span | None = field(init=False, compare=False, repr=False)

    def __post_init__(self):
        nodes, height, string_span = 1, 0, None
        for child in self.items:
            nodes += node_size(child)
            height = max(height, node_height(child))
            if string_span is None:
                string_span = node_string_span(child)
        object.__setattr__(self, "nodes", nodes)
        object.__setattr__(self, "height", height + 1)
        object.__setattr__(self, "string_span", string_span)


class FreshIdentity:
    """Stable identity of one generated identifier, shared by its occurrences."""

    __slots__ = ()


@dataclass(frozen=True, eq=False)
class Fresh:
    span: Span
    identity: FreshIdentity = field(default_factory=FreshIdentity, repr=False)


@dataclass(frozen=True)
class Limits:
    rewrites: int = 128
    depth: int = 128
    evaluator_work: int = 10000
    evaluator_recursion: int = 64
    ast_nodes: int = 100000
    value_nodes: int = 10000
    dotimes: int = 16
    source_bytes: int = 1_000_000
    integer_bits: int = 256


INTEGER = re.compile(r"[+-]?[0-9]+\Z")
RADIX = {
    "#x": (16, re.compile(r"[+-]?[0-9a-fA-F]+\Z")),
    "#b": (2, re.compile(r"[+-]?[01]+\Z")),
    "#o": (8, re.compile(r"[+-]?[0-7]+\Z")),
}
FLOAT = re.compile(r"[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
                   r"|[+-]?[0-9]+[eE][+-]?[0-9]+")
SYMBOL = re.compile(r":?[A-Za-z_&$+*/<>=!?-][A-Za-z0-9_.$+*/<>=!?&-]*\Z")
PREFIX = {"'": "quote", "`": "quasiquote", ",": "unquote", ",@": "splice"}
HOST_RECURSION_DEPTH_LIMIT = 128

def node_size(value):
    return value.nodes if isinstance(value, ListNode) else 1

def node_height(value):
    return value.height if isinstance(value, ListNode) else 1


def node_string_span(value) -> Span | None:
    """First quoted literal in the original syntax, without an AST traversal."""
    if isinstance(value, ListNode):
        return value.string_span
    return value.span if isinstance(value, Literal) and type(value.value) is str else None


TOKEN_LENGTH_LIMIT = 256
STRING_TOKEN_BYTES = 4096
STRING_VALUE_BYTES = 768
DELIMITERS = "()'`,"
_ATOM_END = DELIMITERS + '"; \t\r\n'
_STRING_ESCAPES = {'"': '"', "\\": "\\", "n": "\n", "r": "\r", "t": "\t"}
_HEX = frozenset("0123456789abcdefABCDEF")
STATIC_STRINGS_ONLY = "string literals are only supported by the static backend"


@dataclass(frozen=True)
class Token:
    """One lexical token, including string and invalid-string tokens.

    Offsets in ``span`` count Unicode code points, as Python string indices do.
    An overlong token keeps no text; its span covers the first 257 characters.
    """

    kind: str
    text: str
    span: Span
    value: str | None = None
    error: Diagnostic | None = None


def invalid_utf8(source: str, error: UnicodeDecodeError | UnicodeEncodeError,
                 message="reader source is not valid UTF-8"):
    """Locate the first invalid sequence after its valid code-point prefix."""
    prefix = error.object[:error.start]
    if isinstance(prefix, bytes):
        prefix = prefix.decode("utf-8")
    span = Span(source, len(prefix), len(prefix) + 1, prefix.count("\n") + 1,
                len(prefix) - prefix.rfind("\n"))
    return Diagnostic(message, span)


def _string_token(text, opening):
    start = opening.start
    index = start + 1
    source_bytes, value_bytes = 1, 0
    decoded = []
    escaped = False

    def span(first, end):
        return Span(opening.source, first, end, opening.line, opening.column + first - start)

    def take():
        nonlocal index, source_bytes
        char = text[index]
        try:
            source_bytes += len(char.encode("utf-8"))
        except UnicodeEncodeError:
            raise Diagnostic("reader source is not valid UTF-8", span(index, index + 1)) from None
        if source_bytes > STRING_TOKEN_BYTES:
            raise Diagnostic(f"reader string token exceeds {STRING_TOKEN_BYTES} source UTF-8 bytes", opening)
        index += 1
        return char

    try:
        while index < len(text) and text[index] not in "\r\n":
            first = index
            char = take()
            if char == '"':
                return Token("string", text[start:index], span(start, index), "".join(decoded)), index
            if char == "\\":
                if index == len(text):
                    break
                if text[index] in "\r\n":
                    raise Diagnostic("line continuation is not a string escape", span(first, index))
                escaped = True
                escape = take()
                escaped = False
                if escape in _STRING_ESCAPES:
                    char = _STRING_ESCAPES[escape]
                elif escape == "u":
                    if index == len(text) or text[index] != "{":
                        raise Diagnostic("expected '{' in Unicode string escape", span(first, index))
                    take()
                    digits = index
                    while index < len(text) and text[index] in _HEX and index - digits < 6:
                        take()
                    if digits == index or index == len(text) or text[index] != "}":
                        raise Diagnostic("Unicode string escape requires one to six ASCII hex digits and '}'",
                                         span(first, index))
                    code = int(text[digits:index], 16)
                    take()
                    if code == 0:
                        raise Diagnostic("NUL is not allowed in a string", span(first, index))
                    if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                        raise Diagnostic("Unicode string escape does not denote a scalar", span(first, index))
                    char = chr(code)
                else:
                    raise Diagnostic("unknown string escape", span(first, index))
            elif ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F:
                raise Diagnostic("raw control character is not allowed in a string", span(first, index))
            value_bytes += len(char.encode("utf-8"))
            if value_bytes > STRING_VALUE_BYTES:
                raise Diagnostic(f"reader string value exceeds {STRING_VALUE_BYTES} decoded UTF-8 bytes",
                                 opening)
            decoded.append(char)
        raise Diagnostic("unterminated string literal", opening)
    except Diagnostic as error:
        # The tolerant scanner still returns one token; its payload is never
        # extended after failure. Recover at a quote or the next physical line.
        if escaped:
            index += 1
        while index < len(text) and text[index] not in "\r\n":
            char = text[index]
            index += 1
            if char == '"':
                break
            if char == "\\" and index < len(text) and text[index] not in "\r\n":
                index += 1
        return Token("invalid-string", "", span(start, index), error=error), index


def scan(text, source="<string>", *, comments=False):
    """Yield every token without raising, for the reader and editor tooling."""
    index, line, column = 0, 1, 1
    while index < len(text):
        char = text[index]
        if char in " \t\r\n":
            if char == "\n":
                line, column = line + 1, 1
            else:
                column += 1
            index += 1
            continue
        start, start_line, start_column = index, line, column
        if char == ";":
            while index < len(text) and text[index] != "\n":
                index += 1
                column += 1
            if comments:
                yield Token("comment", text[start:index],
                            Span(source, start, index, start_line, start_column))
            continue
        if char == '"':
            opening = Span(source, start, start + 1, start_line, start_column)
            token, index = _string_token(text, opening)
            column += index - start
            yield token
            continue
        if text.startswith(",@", index):
            index += 2
            kind = "prefix"
        elif char in DELIMITERS:
            index += 1
            kind = {"(": "open", ")": "close"}.get(char, "prefix")
        else:
            kind = "atom"
            while index < len(text) and text[index] not in _ATOM_END:
                index += 1
                if index - start > TOKEN_LENGTH_LIMIT:
                    kind = "overlong"
                    overlong = Span(source, start, index, start_line, start_column)
                    while index < len(text) and text[index] not in _ATOM_END:
                        index += 1
                    break
        column += index - start
        if kind == "overlong":
            yield Token(kind, "", overlong)
        else:
            yield Token(kind, text[start:index], Span(source, start, index, start_line, start_column))


def read(text, source="<string>", limits=Limits(), *, allow_strings=True, fragment=None):
    if len(text) > limits.source_bytes:
        raise Diagnostic("reader source size limit exceeded")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise invalid_utf8(source, error) from error
    if size > limits.source_bytes:
        raise Diagnostic("reader source size limit exceeded")
    # Stream tokens, track locations once, and cap token length before storing
    # token text or converting arbitrary precision integers.
    def tokens():
        for token in scan(text, source):
            if token.kind == "overlong":
                raise Diagnostic("reader token length limit exceeded", token.span)
            if token.error is not None:
                raise token.error
            yield token
    stream=iter(tokens())
    made=0
    max_depth=min(limits.depth,HOST_RECURSION_DEPTH_LIMIT)
    def parse(token, depth=0):
        nonlocal made
        tok, sp = token.text, token.span
        if fragment is not None:
            sp = replace(sp, fragment=fragment)
        made+=1
        if made>limits.ast_nodes: raise Diagnostic("AST node limit exceeded",sp)
        if depth>max_depth: raise Diagnostic("reader depth limit exceeded",sp)
        if token.kind == "string":
            if not allow_strings:
                raise Diagnostic(STATIC_STRINGS_ONLY, sp)
            return Literal(token.value, sp)
        if token.kind == "open":
            items = []
            item_nodes=1
            while True:
                nxt=next(stream,None)
                if nxt is None: raise Diagnostic("reader: unclosed list",sp)
                if nxt.kind == "close":
                    return ListNode(tuple(items), replace(sp, end=nxt.span.end))
                child=parse(nxt,depth+1)
                item_nodes+=node_size(child)
                if item_nodes>limits.ast_nodes: raise Diagnostic("AST node limit exceeded",child.span)
                items.append(child)
        if token.kind == "close": raise Diagnostic("reader: unexpected close parenthesis",sp)
        if token.kind == "prefix":
            made += 1
            if made > limits.ast_nodes: raise Diagnostic("AST node limit exceeded",sp)
            nxt=next(stream,None)
            if nxt is None: raise Diagnostic("reader: missing prefix operand",sp)
            operand=parse(nxt,depth+1)
            return ListNode((Symbol(PREFIX[tok], sp), operand), replace(sp, end=operand.span.end))
        radix = RADIX.get(tok[:2].lower())
        if radix or INTEGER.fullmatch(tok):
            base, digits = 10, tok
            if radix:
                base, pattern = radix
                digits = tok[2:]
                if not pattern.fullmatch(digits):
                    raise Diagnostic(f"reader: invalid radix integer {tok!r}", sp)
            value = int(digits, base)
            if value.bit_length()>limits.integer_bits: raise Diagnostic("reader integer literal limit exceeded",sp)
            return Literal(value, sp)
        if FLOAT.fullmatch(tok):
            raise Diagnostic("reader: floating-point literals are not supported", sp)
        if SYMBOL.fullmatch(tok):
            word = tok.lower()
            if word in ("t", "nil"):
                return Literal(word == "t", sp)
            return Symbol(word, sp, spelling=tok if word != tok else None)
        raise Diagnostic(f"reader: invalid token {tok!r}", sp)
    forms = []
    for token in stream: forms.append(parse(token))
    return tuple(forms)
