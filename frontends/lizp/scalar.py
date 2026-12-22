"""Concrete Lizp scalar values and operations, independent of any backend."""
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from operator import add, eq, ge, gt, le, lt, mul, ne, sub
from typing import TypeVar

from .reader import Diagnostic, Span


_U32_MAX = (1 << 32) - 1
_Warning = TypeVar("_Warning")


class Scalar(Enum):
    BOOL = "type.bool"
    I32 = "type.i32"
    U32 = "type.u32"

    @property
    def bounds(self) -> tuple[int, int]:
        if self is Scalar.BOOL:
            return (0, 1)
        if self is Scalar.I32:
            return (-(1 << 31), (1 << 31) - 1)
        return (0, _U32_MAX)

    def fits(self, value: int) -> bool:
        """Check magnitude only; this does not convert between scalar types."""
        low, high = self.bounds
        return low <= value <= high


@dataclass(frozen=True)
class Cell:
    """A typed mathematical value; bool payloads are canonically 0 or 1."""

    type: Scalar
    value: int

    @property
    def bits(self) -> int:
        return self.value & _U32_MAX


SCALAR_NAMES = {"bool": Scalar.BOOL, "i32": Scalar.I32, "u32": Scalar.U32}
INTEGER_TYPES = frozenset((Scalar.I32, Scalar.U32))
DEFAULT_INTEGER_TYPE = Scalar.I32
LIMIT_VALUES = {
    f"{typ.value[5:]}.{limit}": Cell(typ, value)
    for typ in (Scalar.I32, Scalar.U32)
    for limit, value in zip(("min", "max"), typ.bounds)
}


def literal_types(value: bool | int) -> frozenset[Scalar]:
    """Return the contextual type choices before checking integer ranges."""
    return frozenset((Scalar.BOOL,)) if type(value) is bool else INTEGER_TYPES


def representable_integer_types(value: int) -> frozenset[Scalar]:
    """Return the integer types that can hold a mathematical integer."""
    return frozenset(typ for typ in INTEGER_TYPES if typ.fits(value))


def _type_mismatch(expected: frozenset[Scalar], actual: frozenset[Scalar],
                   span: Span) -> Diagnostic:
    want = "/".join(sorted(typ.value for typ in expected))
    got = "/".join(sorted(typ.value for typ in actual))
    return Diagnostic(f"type mismatch: expected {want}, got {got}", span)


def literal(value: bool | int, span: Span, *, expected: Scalar | None = None) -> Cell:
    """Validate a reader literal against its context, or apply its default type."""
    choices = literal_types(value)
    if expected is not None and expected not in choices:
        raise _type_mismatch(frozenset((expected,)), choices, span)
    typ = expected if expected is not None else (
        Scalar.BOOL if type(value) is bool else DEFAULT_INTEGER_TYPE)
    if not typ.fits(value):
        raise Diagnostic(f"integer literal out of range for {typ.value}", span)
    return Cell(typ, int(value))


def _quotient(left: int, right: int) -> int:
    magnitude = abs(left) // abs(right)
    return -magnitude if (left < 0) != (right < 0) else magnitude


_ARITHMETIC = {"+": ("add", add), "-": ("sub", sub), "*": ("mul", mul), "/": ("div", _quotient)}
_COMPARISONS = {
    "=": ("eq", eq), "/=": ("ne", ne), "<": ("lt", lt),
    "<=": ("le", le), ">": ("gt", gt), ">=": ("ge", ge),
}
ARITHMETIC = {token: name for token, (name, _) in _ARITHMETIC.items()}
COMPARISONS = {token: name for token, (name, _) in _COMPARISONS.items()}


def _require_integer(typ: Scalar, span: Span) -> None:
    if typ not in INTEGER_TYPES:
        raise _type_mismatch(INTEGER_TYPES, frozenset((typ,)), span)


def check_divisor(value: int, span: Span) -> None:
    """Check a known divisor even when no dividend is available."""
    if value == 0:
        raise Diagnostic("division by zero", span)


def integer_math(operator: str, left: int, right: int, right_span: Span) -> int:
    """Apply the mathematical operation before checking a result's scalar range."""
    if operator in _ARITHMETIC:
        if operator == "/":
            check_divisor(right, right_span)
        return _ARITHMETIC[operator][1](left, right)
    return int(_COMPARISONS[operator][1](left, right))


def check_integer_result(typ: Scalar, value: int, span: Span) -> None:
    if not typ.fits(value):
        raise Diagnostic(f"checked arithmetic overflow for {typ.value}", span)


def integer_binary(operator: str, left: Cell, right: Cell, span: Span, *,
                   right_span: Span | None = None) -> Cell:
    """Compute checked arithmetic or comparison on validated typed operands."""
    rhs_span = right_span if right_span is not None else span
    typ = left.type
    _require_integer(typ, span)
    _require_integer(right.type, rhs_span)
    if right.type is not typ:
        raise _type_mismatch(frozenset((typ,)), frozenset((right.type,)), rhs_span)
    value = integer_math(operator, left.value, right.value, rhs_span)
    if operator in _ARITHMETIC:
        check_integer_result(typ, value, span)
        return Cell(typ, value)
    return Cell(Scalar.BOOL, value)


def integer_cast_value(target: Scalar, value: int) -> int:
    """Retain the low bits of an integer interpreted in the destination type."""
    bits = value & _U32_MAX
    return bits - (_U32_MAX + 1) if target is Scalar.I32 and bits > target.bounds[1] else bits


def integer_cast_warning(target: Scalar, value: int | None, span: Span,
                         source: Scalar | None, *,
                         diagnostic: Callable[[str, Span], _Warning] | None = None) -> Diagnostic | _Warning | None:
    if source is not target and (value is None or not target.fits(value)):
        return (Diagnostic if diagnostic is None else diagnostic)(
            f"potentially lossy explicit cast to {target.value}", span)
    return None


def integer_cast(target: Scalar, value: int | None, span: Span, *,
                 source: Scalar | None = None,
                 warning_diagnostic: Callable[[str, Span], _Warning] | None = None
                 ) -> tuple[Cell | None, Diagnostic | _Warning | None]:
    """Return the converted value and optional warning, located at the cast.

    Omit source for a direct integer literal (before range checking). A
    typed operand with no known value can still produce a warning.
    """
    _require_integer(target, span)
    if source is not None:
        _require_integer(source, span)
    elif value is None:
        raise ValueError("a direct literal cast requires a value")
    if type(value) is bool:
        _require_integer(Scalar.BOOL, span)
    warning = integer_cast_warning(target, value, span, source, diagnostic=warning_diagnostic)
    return (Cell(target, integer_cast_value(target, value)) if value is not None else None), warning
