"""Validate and consume a portable Kconfig snapshot; no Zephyr dependencies."""

import json
import os
import re
import stat
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType

from .reader import (
    STRING_VALUE_BYTES, Diagnostic, Limits, ListNode, Literal, Span, Symbol, read, scan,
)
from .macros import MACRO_TIERS
from .scalar import Cell, Scalar
from .static_expand import STATIC_LIMITS, at_macro_use, expand_static
from .static_prelude import PreludeOptions
from .static_syntax import PUBLIC_SCHEMA, SCHEMA_INCLUDE, Site, _Syntax, keyword, map_operands, property_value_positions
from .static_values import STRING, StaticType, StaticValue, StringValue


MAX_BYTES = 8_388_608
MAX_SYMBOLS = 32_768
_KEY = re.compile(r"[A-Za-z0-9_]{1,248}", re.ASCII)
_JSON_PUNCTUATION = re.compile(r'["\\{}\[\],]')
_TYPES = {"bool": Scalar.BOOL, "int": Scalar.I32, "hex": Scalar.U32, "string": STRING}
_ROOT_FIELDS = {"version", "symbols", "configuration"}
_RECORD_FIELDS = {"type", "state", "value", "reason"}
_UNAVAILABLE = {
    "inactive": frozenset(("int", "hex", "string")),
    "out-of-range": frozenset(("int", "hex")),
    "invalid-string": frozenset(("string",)),
    "redacted": frozenset(_TYPES),
}


@dataclass(frozen=True, slots=True)
class SnapshotSymbol:
    declared_type: str
    state: str
    value: StaticValue | None = field(default=None, repr=False)
    reason: str | None = None

    @property
    def mapped_type(self) -> StaticType | None:
        return _TYPES.get(self.declared_type)


@dataclass(frozen=True, slots=True)
class Snapshot:
    path: Path
    board: str | None = field(repr=False)
    symbols: Mapping[str, SnapshotSymbol] = field(repr=False)


class _Malformed(ValueError):
    """Value-free validation detail safe to include in a diagnostic."""


@dataclass(frozen=True, slots=True)
class _Duplicate:
    key: str = field(repr=False)
    ordinal: int


@dataclass(frozen=True, slots=True)
class _InvalidNumber:
    detail: str


def _snapshot_bytes(path: Path) -> bytes:
    # Reject known special files before opening. A nonblocking open also
    # prevents a concurrently substituted FIFO from blocking on POSIX.
    if not stat.S_ISREG(path.stat().st_mode):
        raise _Malformed("expected a readable regular file")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise _Malformed("expected a readable regular file")
        if info.st_size > MAX_BYTES:
            raise _Malformed(f"file exceeds {MAX_BYTES} bytes")
        data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise _Malformed(f"file exceeds {MAX_BYTES} bytes")
        return data


def _preflight_json(text: str) -> None:
    """Bound the JSON decoder's nesting and object sizes before entering it."""
    counts: list[int] = []
    quoted = False
    escaped = -1
    for token in _JSON_PUNCTUATION.finditer(text):
        pos, char = token.start(), token[0]
        if quoted:
            if pos == escaped:
                continue
            if char == "\\":
                escaped = pos + 1
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "{":
            if len(counts) == 3:
                raise _Malformed(f"object depth exceeds 3 at character {pos + 1}")
            counts.append(1)
        elif char in "[]":
            raise _Malformed(f"arrays are not allowed at character {pos + 1}")
        elif char == "}":
            if not counts:
                raise _Malformed(f"invalid JSON at character {pos + 1}")
            counts.pop()
        elif char == "," and counts:
            counts[-1] += 1
            limit = MAX_SYMBOLS if len(counts) == 2 else 3
            if counts[-1] > limit:
                raise _Malformed(f"object exceeds {limit} members at character {pos + 1}")


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object] | _Duplicate:
    result: dict[str, object] = {}
    for ordinal, (key, value) in enumerate(pairs, 1):
        if key in result:
            return _Duplicate(key, ordinal)
        result[key] = value
    return result


def _integer(token: str) -> int | _InvalidNumber:
    if len(token) > 11:
        return _InvalidNumber("JSON integer exceeds 11 characters")
    return int(token)


def _not_integer(_: str) -> _InvalidNumber:
    return _InvalidNumber("non-integer JSON number")


def _valid_key(key: str) -> bool:
    return _KEY.fullmatch(key) is not None and not key.startswith("CONFIG_")


def _decoded(value, location: str, *, fields=(), symbol_keys: bool = False):
    # Decoder hooks lack the enclosing field or record. Report the error here
    # with that context, including the offending key only if it is legitimate.
    if isinstance(value, _Duplicate):
        key = value.key
        suffix = f" {key}" if key in fields or (symbol_keys and _valid_key(key)) else ""
        if not suffix:
            suffix = f" at member {value.ordinal}"
        raise _Malformed(f"{location}: duplicate JSON object key{suffix}")
    if isinstance(value, _InvalidNumber):
        raise _Malformed(f"{location}: {value.detail}")
    return value


def _valid_string(value: object, limit: int, *, nonempty: bool = False) -> bool:
    if type(value) is not str or len(value) > limit or "\0" in value or (nonempty and not value):
        return False
    try:
        return len(value.encode("utf-8")) <= limit
    except UnicodeEncodeError:
        return False


def _symbol(key: str, row: object) -> SnapshotSymbol:
    location = f"symbol {key}"

    def invalid(detail: str):
        raise _Malformed(f"{location}: {detail}")

    row = _decoded(row, location, fields=_RECORD_FIELDS)
    if not isinstance(row, dict):
        invalid("expected an object")
    kind = _decoded(row.get("type"), f"{location}.type")
    state = _decoded(row.get("state"), f"{location}.state")
    if type(kind) is not str or type(state) is not str:
        invalid("expected declared type and state")
    if state == "resolved" and kind in _TYPES:
        if row.keys() != {"type", "state", "value"}:
            invalid("a resolved record requires exactly type, state and value")
        value = _decoded(row["value"], f"{location}.value")
        typ = _TYPES[kind]
        if typ is STRING:
            if not _valid_string(value, STRING_VALUE_BYTES):
                invalid(f"expected a scalar string of at most {STRING_VALUE_BYTES} UTF-8 bytes without NUL")
            cell = StringValue(value)
        elif typ is Scalar.BOOL:
            if type(value) is not bool:
                invalid("expected a JSON Boolean")
            cell = Cell(typ, int(value))
        else:
            if type(value) is not int or not typ.fits(value):
                invalid(f"expected a JSON integer in {typ.bounds[0]}..{typ.bounds[1]}")
            cell = Cell(typ, value)
        return SnapshotSymbol(kind, state, cell)
    if state == "unavailable":
        if row.keys() != {"type", "state", "reason"}:
            invalid("an unavailable record requires exactly type, state and reason")
        reason = _decoded(row["reason"], f"{location}.reason")
        if type(reason) is not str or kind not in _UNAVAILABLE.get(reason, ()):
            invalid("unavailable reason is not allowed for the declared type")
        return SnapshotSymbol(kind, state, reason=reason)
    if state == "unsupported" and kind in ("tristate", "other"):
        if row.keys() != {"type", "state"}:
            invalid("an unsupported record requires exactly type and state")
        return SnapshotSymbol(kind, state)
    invalid("invalid declared type or state")


@dataclass(frozen=True, slots=True)
class SnapshotInput:
    """One bounded file read. Editor refresh compares bytes, never log them."""
    path: Path
    data: bytes | None = field(default=None, repr=False)
    error: str | None = None


def read_snapshot_input(file: str | Path) -> SnapshotInput:
    path = Path(file)
    try:
        path = path.resolve(strict=True)
        return SnapshotInput(path, _snapshot_bytes(path))
    except _Malformed as exc:
        return SnapshotInput(path, error=str(exc))
    except (OSError, RuntimeError, ValueError):
        return SnapshotInput(path, error="cannot read a regular snapshot file")


def load_snapshot(file: str | Path | SnapshotInput) -> Snapshot:
    """Load one immutable v1 snapshot, validating every record before use."""
    source = file if isinstance(file, SnapshotInput) else read_snapshot_input(file)
    path = source.path
    try:
        if source.error is not None:
            raise _Malformed(source.error)
        text = source.data.decode("utf-8")
        if text.startswith("\ufeff"):
            raise _Malformed("UTF-8 BOM is not allowed")
        _preflight_json(text)
        raw = _decoded(json.loads(text, object_pairs_hook=_pairs, parse_int=_integer,
                                  parse_float=_not_integer, parse_constant=_not_integer),
                       "root object", fields=_ROOT_FIELDS)
        if not isinstance(raw, dict) or raw.keys() not in ({"version", "symbols"}, _ROOT_FIELDS):
            raise _Malformed("expected version and symbols, with optional configuration")
        version = _decoded(raw["version"], "version")
        if type(version) is not int or version != 1:
            raise _Malformed("version must be JSON integer 1")
        board = None
        if "configuration" in raw:
            config = _decoded(raw["configuration"], "configuration", fields={"board"})
            if not isinstance(config, dict) or config.keys() != {"board"}:
                raise _Malformed("configuration requires exactly the board field")
            board = _decoded(config["board"], "configuration.board")
            if not _valid_string(board, 256, nonempty=True):
                raise _Malformed("configuration requires a nonempty scalar board string of at most 256 UTF-8 bytes without NUL")
        symbols = _decoded(raw["symbols"], "symbols", symbol_keys=True)
        if not isinstance(symbols, dict) or len(symbols) > MAX_SYMBOLS:
            raise _Malformed(f"symbols must be an object with at most {MAX_SYMBOLS} records")
        records = {}
        for index, (key, row) in enumerate(symbols.items(), 1):
            if not _valid_key(key):
                raise _Malformed(f"invalid key at symbol record {index}")
            records[key] = _symbol(key, row)
        return Snapshot(path, board, MappingProxyType(records))
    except UnicodeDecodeError as exc:
        detail = f"invalid UTF-8 at byte {exc.start + 1}"
    except json.JSONDecodeError as exc:
        detail = f"invalid JSON at line {exc.lineno}, column {exc.colno}"
    except _Malformed as exc:
        detail = str(exc)
    except (OSError, RuntimeError, ValueError):
        detail = "cannot read a regular snapshot file"
    raise Diagnostic(f"Kconfig snapshot {path}: {detail}")


@dataclass(frozen=True, slots=True)
class KconfigOrigin:
    path: Path
    key: str
    board: str | None = field(repr=False)
    symbol: SnapshotSymbol

    def describe(self) -> str:
        return f"Kconfig CONFIG_{self.key} (declared {self.symbol.declared_type}, snapshot {self.path})"


@dataclass(frozen=True)
class KconfigLiteral(Literal):
    """A fixed typed value, distinct from all written literal syntax."""

    value: StaticValue = field(repr=False)


_PREFIX = "kconfig."


def _is_reference(node: _Syntax) -> bool:
    return isinstance(node, Symbol) and node.name.startswith(_PREFIX)


@dataclass(frozen=True, slots=True)
class KconfigReference:
    span: Span
    key: str
    origin: KconfigOrigin | None


def _reference(node: Symbol, snapshot: Snapshot | None,
               observe: Callable[[KconfigReference], None] | None,
               reject: Callable[[str, Span], None]) -> KconfigLiteral | None:
    key = (node.spelling or node.name)[len(_PREFIX):]
    record = snapshot.symbols.get(key) if snapshot is not None else None
    origin = KconfigOrigin(snapshot.path, key, snapshot.board, record) if record is not None else None
    if observe is not None:
        observe(KconfigReference(node.span, key, origin))
    if key.startswith("CONFIG_"):
        reject("Kconfig reference must omit the CONFIG_ prefix", node.span)
        return None
    if not _KEY.fullmatch(key):
        reject("invalid Kconfig reference key", node.span)
        return None
    if snapshot is None:
        reject(f"Kconfig configuration unavailable for {key}; supply --kconfig", node.span)
        return None
    if record is None:
        reject(f"unknown Kconfig symbol {key} in snapshot {snapshot.path}", node.span)
        return None
    span = replace(node.span, kconfig=origin)
    if record.state == "unsupported":
        reject(f"{origin.describe()} has an unsupported type", span)
        return None
    if record.state == "unavailable":
        reject(f"{origin.describe()} is unavailable ({record.reason})", span)
        return None
    assert record.value is not None
    return KconfigLiteral(record.value, span)


@dataclass(frozen=True, slots=True)
class Substitution:
    forms: tuple[_Syntax, ...]
    references: tuple[KconfigLiteral, ...]  # source order, retaining repeated fragments
    snapshot: Snapshot | None


def substitute_kconfig(forms: Iterable[_Syntax], snapshot: Snapshot | None = None, *,
                       observe: Callable[[KconfigReference], None] | None = None,
                       stop_at_bad_options: bool = False,
                       complete_prelude: bool = False) -> Substitution:
    """Visit expression slots in bounded reader trees before semantic analysis.

    The evaluator remains responsible for checking grammar. Nothing in a name,
    keyword, or written-literal slot is interpreted as a reference.
    """
    references: list[KconfigLiteral] = []
    first_error = None

    def reject(message: str, span: Span):
        nonlocal first_error
        # Editor observations continue after the first error. Do not format
        # full traceback text for errors we will not retain or report.
        if first_error is None:
            first_error = Diagnostic(message, span)
            if observe is None:
                raise first_error

    def visit(node: _Syntax, site: Site = Site.TOP, _levels: int = 0) -> _Syntax:
        if isinstance(node, Symbol) and _is_reference(node):
            ref = _reference(node, snapshot, observe, reject)
            if ref is None:
                return node
            references.append(ref)
            return ref
        if not isinstance(node, ListNode) or not node.items or not isinstance(node.items[0], Symbol):
            return node

        items = node.items
        head = items[0]
        op, count = head.name, len(items)
        if _is_reference(head):
            reject("a Kconfig reference cannot be used as an operator", head.span)
        if op == "setf" and count > 1 and _is_reference(items[1]):
            reject("cannot assign to an immutable Kconfig input", items[1].span)
        if op == "format" and count > 1 and _is_reference(items[1]):
            reject("format requires a written string literal template", items[1].span)
        if complete_prelude and site is Site.SCHEMA and op == "defproperties":
            # Only classify the known public surface for completion. Do not
            # execute an incomplete macro or substitute in any literal slot.
            for row in items[1:]:
                if isinstance(row, ListNode):
                    for index in property_value_positions(row.items, 2, strict=True):
                        visit(row.items[index], Site.EXPRESSION)
            return node

        if (site is Site.TOP and op == PUBLIC_SCHEMA
                and count > 3 and isinstance(items[1], Symbol) and not keyword(items[1])
                and isinstance(items[2], Symbol) and items[2].name == SCHEMA_INCLUDE
                and isinstance(parent := items[3], ListNode) and parent.items
                and isinstance(parent.items[0], Symbol) and not keyword(parent.items[0])):
            for row in parent.items[1:]:
                if isinstance(row, ListNode):
                    for index in property_value_positions(row.items, 2, strict=True):
                        visit(row.items[index], Site.EXPRESSION)

        return map_operands(node, site, visit, check_bound=check_bound,
                            stop_at_bad_options=stop_at_bad_options)

    def check_bound(node: _Syntax):
        if _is_reference(node):
            reject("dotimes bound must be a written integer literal", node.span)

    substituted = tuple(map(visit, forms))
    if first_error is not None:
        raise first_error
    return Substitution(substituted, tuple(references), snapshot)


def prepare_static_forms(forms: Iterable[_Syntax], kconfig: str | Path | Snapshot | None, *,
                         tier: str = MACRO_TIERS[0], limits: Limits = STATIC_LIMITS,
                         prelude: PreludeOptions = PreludeOptions(),
                         observe: Callable[[KconfigReference], None] | None = None) -> Substitution:
    """Expand one ordered input, then substitute typed Kconfig values.

    If expansion fails, recover written reference observations for the editor
    without executing macros or replacing the expansion diagnostic.
    """
    snapshot = kconfig if kconfig is None or isinstance(kconfig, Snapshot) else load_snapshot(kconfig)

    def recover(written: Iterable[_Syntax]) -> None:
        try:
            substitute_kconfig(written, snapshot, observe=observe,
                               stop_at_bad_options=True, complete_prelude=prelude.enabled)
        except Diagnostic:
            pass  # Recovery is for observations, not diagnostics.

    try:
        expanded = tuple(expand_static(forms, tier, limits, prelude,
                                       on_source_error=recover if observe is not None else None))
        return substitute_kconfig(expanded, snapshot, observe=observe)
    except Diagnostic as error:
        mapped = at_macro_use(error)
        if mapped is error:
            raise
        raise mapped from error


def completion_prefix(text: str, offset: int, *, prelude: bool = False) -> tuple[str, int] | None:
    """Exact key prefix and token end, if the cursor is in a reference slot.

    Parse only through the cursor, closing unfinished lists. The substitution
    walk classifies the position without a snapshot or semantic evaluation.
    """
    limits = Limits()
    if not 0 < offset <= limits.source_bytes:
        return None
    depth, last = 0, None
    for token in scan(text[:offset], comments=True):
        last = token
        depth += (token.kind == "open") - (token.kind == "close")
        if not 0 <= depth <= limits.depth:
            return None
    if last is None or last.kind != "atom" or last.span.end != offset:
        return None
    if not last.text.lower().startswith(_PREFIX):
        return None
    key = last.text[len(_PREFIX):]
    if key and not _KEY.fullmatch(key):
        return None
    try:
        forms = read(text[:offset] + ")" * depth)
    except Diagnostic:
        return None
    refs = []
    try:
        substitute_kconfig(forms, observe=refs.append, stop_at_bad_options=True, complete_prelude=prelude)
    except Diagnostic:
        pass
    if not any(ref.span.start == last.span.start for ref in refs):
        return None
    token = next(scan(text[last.span.start:limits.source_bytes]))
    return key, last.span.start + token.span.end if token.kind == "atom" else offset
