"""Parse and render the static-only subset of Python's format language."""

from dataclasses import dataclass
import re

from .reader import Diagnostic, Span, STRING_VALUE_BYTES
from .scalar import INTEGER_TYPES, Scalar
from .static_diagnostics import bool_text, bounded_text, location
from .static_values import STRING, StaticType


MAX_ARGUMENTS = MAX_FIELDS = 64
# Parse only the documented grammar before invoking Python's scalar formatter.
# The fill/alignment prefix is split out first, so an invalid fill cannot
# backtrack into a different interpretation of the rest of the spec.
_INTEGER = re.compile(r"[+ -]?(?P<prefix>#)?0?(?P<width>[1-9][0-9]*)?(?P<group>[,_])?(?P<base>[dboxX])?")
_TEXT = re.compile(r"(?P<width>[1-9][0-9]*)?(?:\.(?P<precision>0|[1-9][0-9]*))?s?")
_INDEX = re.compile(r"0|[1-9][0-9]?")
_ALIGN = "<>^="


@dataclass(frozen=True, slots=True)
class Field:
    index: int
    spec: str
    integer: bool
    text: bool
    spelling: str


@dataclass(frozen=True, slots=True)
class Template:
    parts: tuple[str | Field, ...]
    span: Span
    arguments: tuple[Span, ...]

    def fields(self):
        return (part for part in self.parts if isinstance(part, Field))

    def validate(self, field: Field, typ: StaticType, arg_span: Span, *, actual: str | None = None):
        if (typ in INTEGER_TYPES and field.integer) or (typ in (Scalar.BOOL, STRING) and field.text):
            return
        expected = "type.i32/type.u32" if field.integer else "type.string/type.bool"
        raise Diagnostic(f"format field {field.spelling} expects {expected}, got {actual or typ.value} "
                         f"(template at {location(self.span)})", arg_span,
                         related=((self.span, "Format template"),))

    def render(self, values: tuple[int | str, ...], types: tuple[StaticType, ...],
               call: Span, step) -> str:
        size, parts = 0, []
        for part in self.parts:
            step(call)
            if isinstance(part, Field):
                value = values[part.index]
                if types[part.index] is Scalar.BOOL:
                    value = bool_text(value)
                # A valid width is at most 768 scalars; the unpadded input is
                # bounded by the static string or 32-bit integer limit.
                text = format(value, part.spec)
            else:
                text = part
            count = len(text.encode("utf-8"))
            if count > STRING_VALUE_BYTES - size:
                field = (f" in field {part.spelling}" if isinstance(part, Field) else "")
                related = ((self.span, "Format template"),)
                if isinstance(part, Field):
                    related += ((self.arguments[part.index], "Format field argument"),)
                raise Diagnostic(f"format result exceeds 768 UTF-8 bytes{field} "
                                 f"(template at {location(self.span)})", call,
                                 related=related)
            step(call, count)
            size += count
            parts.append(text)
        return "".join(parts)


def parse(template: str, span: Span, call: Span, arguments: tuple[Span, ...], budget) -> Template:
    # The decoded template is already a checked static string. Charge even
    # unselected calls, before scanning or constructing pieces of the plan.
    budget.step(span, len(template))
    budget.reserve(span)
    parts, text = [], []
    requirements = {}
    automatic = None
    fields = 0
    i = 0

    def fail(detail: str, at: Span = span):
        raise Diagnostic(f"{detail} (format call at {location(call)})", at,
                         related=((call, "Format call"),) if at == span else ((span, "Format template"),))

    def flush():
        if text:
            budget.reserve(span)
            parts.append("".join(text))
            text.clear()

    while i < len(template):
        char = template[i]
        if char not in "{}":
            text.append(char)
            i += 1
        elif i + 1 < len(template) and template[i + 1] == char:
            text.append(char)
            i += 2
        elif char == "}":
            fail("unmatched '}' in format template")
        else:
            flush()
            end = template.find("}", i + 1)
            if end == -1:
                fail("unmatched '{' in format template")
            raw = template[i + 1:end]
            display = bounded_text("{" + raw + "}", 256)
            if "{" in raw:
                fail(f"nested field in format template: {display}")
            if fields == MAX_FIELDS:
                fail(f"format template exceeds {MAX_FIELDS} fields at {display}")
            name, _, spec = raw.partition(":")
            if name and (_INDEX.fullmatch(name) is None or int(name) >= MAX_ARGUMENTS):
                fail(f"unsupported format field {display}: expected an empty index or 0..63")
            implicit = not name
            if automatic is not None and automatic != implicit:
                fail(f"cannot mix automatic and explicit numbering in format field {display}")
            automatic = implicit
            index = fields if implicit else int(name)
            if index >= len(arguments):
                fail(f"missing format argument {index} for field {display}")
            rest, align = spec, ""
            if len(spec) >= 2 and spec[1] in _ALIGN:
                fill, align, rest = spec[0], spec[1], spec[2:]
                if ord(fill) < 32 or 127 <= ord(fill) <= 159:
                    fail(f"invalid fill in format field {display}")
            elif spec and spec[0] in _ALIGN:
                align, rest = spec[0], spec[1:]
            integer = _INTEGER.fullmatch(rest)
            text_spec = _TEXT.fullmatch(rest) if align != "=" else None
            if integer is not None:
                base = integer["base"] or "d"
                if (integer["prefix"] and base == "d") or (integer["group"] == "," and base != "d"):
                    integer = None
            if integer is None and text_spec is None:
                fail(f"unsupported specifier in format field {display}")
            match = integer if integer is not None else text_spec
            width = match["width"]
            precision = text_spec["precision"] if text_spec is not None else None
            if width and (len(width) > 3 or int(width) > STRING_VALUE_BYTES):
                fail(f"format width exceeds 768 in field {display}")
            if precision and (len(precision) > 3 or int(precision) > STRING_VALUE_BYTES):
                fail(f"format precision exceeds 768 in field {display}")
            field = Field(index, spec, integer is not None, text_spec is not None, display)
            # Even when a dotted argument has no available type, all of its
            # fields must admit at least one common category.
            if index in requirements:
                previous = requirements[index]
                if not ((previous.integer and field.integer) or (previous.text and field.text)):
                    fail(f"incompatible format fields {previous.spelling} and {display} "
                         f"for argument {index} (template at {location(span)})", arguments[index])
            if not (field.integer and field.text) or index not in requirements:
                requirements[index] = field
            budget.reserve(span)
            parts.append(field)
            fields += 1
            i = end + 1
    flush()
    for index, origin in enumerate(arguments):
        if index not in requirements:
            fail(f"unused format argument {index} (template at {location(span)})", origin)
    return Template(tuple(parts), span, arguments)
