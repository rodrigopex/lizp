"""Bounded diagnostic text for static values and assertion failures."""

from dataclasses import dataclass

from .reader import Diagnostic, Span
from .scalar import Scalar
from .static_values import StaticType


@dataclass(frozen=True, slots=True)
class _StaticWarning:
    """Defer trace formatting until semantic evaluation keeps the warning."""

    message: str
    span: Span
    related: tuple[tuple[Span, str], ...] = ()


def bounded_text(text: str, limit: int, *, quoted: bool = False) -> str:
    """Escape control characters and truncate without splitting an escape or scalar."""
    marker = "… [truncated]"
    marker_bytes = len(marker.encode("utf-8"))
    escapes = {"\n": r"\n", "\r": r"\r", "\t": r"\t", "\\": r"\\"}
    quote = '"' if quoted else ""
    if quoted:
        escapes['"'] = r'\"'
    pieces = []
    size = 2 * len(quote)
    for char in text:
        # Match the string reader's definition of control characters.
        code = ord(char)
        piece = escapes.get(char)
        if piece is None:
            # OS paths may contain surrogate escapes for non-UTF-8 filenames.
            piece = f"\\u{{{code:X}}}" if code < 32 or 127 <= code <= 159 or 0xD800 <= code <= 0xDFFF else char
        count = len(piece.encode("utf-8"))
        if size + count > limit:
            while size + marker_bytes > limit:
                _, removed = pieces.pop()
                size -= removed
            return quote + "".join(part for part, _ in pieces) + marker + quote
        pieces.append((piece, count))
        size += count
    return quote + "".join(part for part, _ in pieces) + quote


def location(span: Span) -> str:
    return f"{bounded_text(span.source, 256)}:{span.line}:{span.column}"


def duplicate_definition(message: str, span: Span, first: Span, label: str) -> Diagnostic:
    """Show the first definition in CLI text and as an editor location."""
    first = first.call_origin or first
    return Diagnostic(f"{message} (first at {location(first)})", span,
                      related=((first, label),))


def bool_text(value: int) -> str:
    return "t" if value else "nil"


class AssertionOperands:
    """Retain only the diagnostic prefix, not every evaluated operand."""

    limit = 8

    def __init__(self):
        self.details: list[str] = []
        self.related: list[tuple[Span, str]] = []
        self.omitted = 0

    def add(self, span: Span, value: int | str | None, typ: StaticType | None,
            provenance: str | None = None, *, pending_integer: bool = False,
            target: Span | None = None):
        if len(self.details) == self.limit:
            self.omitted += 1
            return
        if isinstance(value, str):
            text = bounded_text(value, 256, quoted=True)
        elif typ is Scalar.BOOL:
            text = bool_text(value)
        else:
            text = str(value) if value is not None else "no value"
        detail = f"operand at {location(span)} [offsets {span.start}..{span.end}): {text}"
        if typ is not None:
            detail += f" ({typ.value})"
        elif pending_integer:
            detail += " (type.i32/type.u32, pending)"
        if provenance is not None:
            detail += f"; {provenance}"
        self.details.append(detail)
        self.related.append((span, "Evaluated condition operand"))
        if target is not None:
            self.related.append((target, "Operand declaration"))

    def failure(self, span: Span) -> Diagnostic:
        lines = ["static assertion failed: condition evaluated to nil (type.bool)", *self.details]
        if self.omitted:
            lines.append(f"{self.omitted} more evaluated operand(s) omitted")
        return Diagnostic("\n  ".join(lines), span, related=self.related)


def assertion_message(primary: Diagnostic, message: str) -> Diagnostic:
    return Diagnostic(f"{primary.message}\n  message: {bounded_text(message, 1024)}",
                      primary.span, related=primary.related)


def assertion_message_error(primary: Diagnostic, cause: Diagnostic, fallback: Span) -> Diagnostic:
    where = location(cause.span or fallback)
    detail = bounded_text(cause.message, 1024)
    return Diagnostic(f"{primary.message}\n  could not evaluate assertion message at {where}: {detail}",
                      primary.span, related=(*primary.related,
                                             (cause.span or fallback, "Assertion message failed here"),
                                             *cause.related))
