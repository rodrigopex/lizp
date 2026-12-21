"""Check and evaluate static reader forms, without behavior lowering."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum, auto
from itertools import chain
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .static_instances import StaticNodeResult

from .reader import (
    FLOAT, INTEGER, SYMBOL, TOKEN_LENGTH_LIMIT, Diagnostic, Limits, ListNode, Literal, Span, Symbol,
)
from .scalar import (
    ARITHMETIC, COMPARISONS, DEFAULT_INTEGER_TYPE, INTEGER_TYPES, LIMIT_VALUES, SCALAR_NAMES,
    Cell, Scalar, integer_binary, integer_cast, literal, representable_integer_types,
)


_MAX_WORK = 1_000_000
_MAX_DEPTH = 128
_MAX_DEMAND_DEPTH = 1024
_MAX_PROBE_DEPTH = 4 * _MAX_DEPTH + 1  # raw reader rows can outnumber expression levels
_MAX_STORAGE = 250_000
_INTEGER_BITS = Limits().integer_bits
_DOTIMES_MAX = 16


@dataclass(frozen=True)
class EvalLimits:
    """Ceilings for one invocation. Callers may lower, but not raise, the caps."""

    work: int = _MAX_WORK
    depth: int = _MAX_DEPTH
    storage: int = _MAX_STORAGE
    demand_depth: int = _MAX_DEMAND_DEPTH

    def __post_init__(self):
        for name, maximum in (("work", _MAX_WORK), ("depth", _MAX_DEPTH), ("storage", _MAX_STORAGE),
                              ("demand_depth", _MAX_DEMAND_DEPTH)):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= maximum:
                raise ValueError(f"static {name} limit must be an integer in 0..{maximum}")


@dataclass(frozen=True)
class Binding:
    """A caller-owned input value; only explicitly writable inputs accept setf."""

    value: Cell
    writable: bool = False


@dataclass(frozen=True)
class EvalResult:
    value: Cell | None
    warnings: tuple[Diagnostic, ...]
    bindings: dict[str, Cell]  # final values of writable inputs only


@dataclass(frozen=True)
class ConstantExport:
    """A constant's canonical Lizp name, typed value and whole declaration span."""

    name: str
    cell: Cell
    span: Span


@dataclass(frozen=True)
class StaticFileResult:
    """Fully checked global exports and host-only instance results."""

    exports: tuple[ConstantExport, ...]
    warnings: tuple[Diagnostic, ...]
    schema_names: tuple[Symbol, ...] = ()
    nodes: tuple["StaticNodeResult", ...] = ()


class _Budget:
    def __init__(self, limits: EvalLimits):
        if type(limits) is not EvalLimits:
            raise ValueError("limits must be an EvalLimits instance")
        self.work = limits.work
        self.depth = limits.depth
        # A caller lowering the original depth limit still bounds demand.
        self.demand_depth = min(limits.demand_depth, limits.depth
                                if limits.depth < _MAX_DEPTH else _MAX_DEMAND_DEPTH)
        self.storage = limits.storage

    def step(self, span: Span, count: int = 1):
        if count > self.work:
            raise Diagnostic("static evaluation work limit exceeded", span)
        self.work -= count

    def reserve(self, span: Span, count: int = 1):
        if count > self.storage:
            raise Diagnostic("static evaluation storage limit exceeded", span)
        self.storage -= count

    def enter(self, span: Span, depth: int):
        self.visit(span, depth)
        self.reserve(span)

    def visit(self, span: Span, depth: int):
        """Charge traversal without reserving a retained plan record."""
        if depth > self.depth:
            raise Diagnostic("static expression depth limit exceeded", span)
        self.step(span)


class _Type(Enum):
    INTEGER = auto()  # contextual, fixed by a surrounding use or defaulted at the boundary
    DEFERRED = auto()  # fixed by a selected public read, not by a later write
    DEFERRED_INTEGER = auto()  # fixed later, but locally known to require an integer


_INT = _Type.INTEGER
_DEFERRED = _Type.DEFERRED
_DEFERRED_INT = _Type.DEFERRED_INTEGER
_PENDING_TYPES = (_DEFERRED, _DEFERRED_INT)
_INTEGER_RESULTS = (*INTEGER_TYPES, _INT, _DEFERRED_INT)
_INTEGER_CHOICES = {typ: frozenset((typ,)) for typ in INTEGER_TYPES}
_ResultType = Scalar | _Type | None
_SYNTAX = Symbol | Literal | ListNode


@dataclass(slots=True)
class _Expr:
    op: str
    span: Span
    type: _ResultType
    args: tuple["_Expr", ...] = ()
    data: object = None
    discard_result: bool = False
    binding_name: str | None = None
    expected: Scalar | None = None
    structural: bool = False
    local_names: tuple[tuple[str, Span], ...] = ()


@dataclass(frozen=True, slots=True)
class _Slot:
    index: int | None  # None for a typed binding that needs a schema instance
    type: Scalar | _Type
    writable: bool
    span: Span


@dataclass(frozen=True, slots=True)
class _Declaration:
    name: str
    span: Span
    slot: _Slot
    initializer: _Expr


def _type_name(typ: _ResultType) -> str:
    if typ in (_INT, _DEFERRED_INT):
        return "type.i32/type.u32"
    if typ is _DEFERRED:
        return "pending scalar type"
    return typ.value if typ is not None else "no value"


def _expect(expr: _Expr, typ: _ResultType):
    if (expr.type is typ or (expr.type is not None and typ is not None
                            and _DEFERRED in (expr.type, typ))
            or (expr.type in (_INT, _DEFERRED_INT) and typ in _INTEGER_RESULTS)
            or (typ in (_INT, _DEFERRED_INT) and expr.type in _INTEGER_RESULTS)):
        return
    raise Diagnostic(f"type mismatch: expected {_type_name(typ)}, got {_type_name(expr.type)}",
                     expr.span)


def _join(left: _Expr, right: _Expr) -> _ResultType:
    # A fixed operand/arm supplies context to a flexible one, in either order.
    _expect(right, left.type)
    if isinstance(left.type, Scalar):
        return left.type
    if isinstance(right.type, Scalar):
        return right.type
    types = (left.type, right.type)
    if _DEFERRED_INT in types or (_DEFERRED in types and _INT in types):
        return _DEFERRED_INT
    return _DEFERRED if _DEFERRED in types else left.type


def _require_value(expr: _Expr):
    if expr.type is None:
        raise Diagnostic("expected a scalar value, got an effects-only form", expr.span)


def _concrete(typ: _ResultType) -> _ResultType:
    return DEFAULT_INTEGER_TYPE if typ is _INT else typ


def _is_name(name: str) -> bool:
    # Some signed numeric tokens also match SYMBOL, but the reader
    # classifies them before trying that pattern.
    return (type(name) is str and len(name) <= TOKEN_LENGTH_LIMIT and name == name.lower()
            and SYMBOL.fullmatch(name) is not None and "." not in name
            and INTEGER.fullmatch(name) is None and FLOAT.fullmatch(name) is None
            and not name.startswith(("&", ":")) and name not in ("feat", "t", "nil"))


def _binding_name(node: _SYNTAX) -> str:
    if not isinstance(node, Symbol) or not _is_name(node.name):
        raise Diagnostic("expected an unqualified non-reserved binding name", node.span)
    return node.name


def _check_literal(value: object, span: Span):
    if type(value) not in (bool, int):
        raise Diagnostic("expected a Boolean or integer literal", span)
    if type(value) is int and value.bit_length() > _INTEGER_BITS:
        raise Diagnostic("static integer literal limit exceeded", span)


class _Checker:
    def __init__(self, budget: _Budget, pure: bool, *, constants_only: bool = False,
                 public_reads: bool = False):
        self.budget = budget
        self.pure = pure
        self.constants_only = constants_only
        self.public_reads = public_reads
        self.graph_probe_exhausted = False
        self.scopes: list[dict[str, _Slot]] = [{}]
        self.slots = 0

    def slot(self, typ: Scalar | _Type, writable: bool, span: Span) -> _Slot:
        self.budget.reserve(span)
        index = self.slots
        self.slots += 1
        return _Slot(index, typ, writable, span)

    def lookup(self, name: str, span: Span) -> _Slot | None:
        for scope in reversed(self.scopes):
            self.budget.step(span)
            if name in scope:
                return scope[name]
        return None

    def node(self, form: ListNode, depth: int) -> _Expr | None:
        return None

    def structural(self, form: ListNode) -> bool:
        return False

    def sequence(self, node, start, discard, depth):
        last = len(node.items) - 1
        args = tuple(self.expr(node.items[i], discard or i < last, depth + 1)
                     for i in range(start, last + 1))
        if self.constants_only and not args:
            raise Diagnostic("expected a scalar value in a shared constant initializer", node.span)
        typ = args[-1].type if args and (not discard or self.constants_only) else None
        return _Expr("seq", node.span, typ, args, discard_result=discard)

    def body(self, node, discard, depth, scope=None):
        # An internal sequence for a control body has its own plan record.
        self.budget.enter(node.span, depth)
        if scope is None:
            return self.sequence(node, 2, discard, depth)
        self.scopes.append(scope)
        try:
            return self.sequence(node, 2, discard, depth)
        finally:
            self.scopes.pop()

    def expr(self, node: _SYNTAX, discard: bool, depth: int, *, entered: bool = False) -> _Expr:
        span = node.span
        if not entered:
            self.budget.enter(span, depth)
        if isinstance(node, Literal):
            _check_literal(node.value, span)
            typ = Scalar.BOOL if type(node.value) is bool else _INT
            return _Expr("literal", span, typ, data=node.value)
        if isinstance(node, Symbol):
            if node.name in LIMIT_VALUES:
                cell = LIMIT_VALUES[node.name]
                return _Expr("const", span, cell.type, data=cell)
            if not _is_name(node.name):
                if (self.public_reads or self.graph_probe_exhausted) and node.name.startswith("feat."):
                    parts = node.name.split(".", 3)
                    if len(parts) == 3 and all(_is_name(part) for part in parts[1:]):
                        if self.graph_probe_exhausted:
                            raise Diagnostic("static evaluation work limit exceeded", span)
                        return _Expr("dotted", span, _DEFERRED, data=(parts[1], parts[2]))
                raise Diagnostic("unsupported static reference", span)
            slot = self.lookup(node.name, span)
            if slot is None:
                raise Diagnostic(f"unknown static name: {node.name}", span)
            return _Expr("load", span, slot.type, data=slot.index)
        if not isinstance(node, ListNode) or not node.items or not isinstance(node.items[0], Symbol):
            raise Diagnostic("expected a scalar expression or a named static form", span)

        head = node.items[0]
        op, count = head.name, len(node.items) - 1
        if op in ("feature", "feature-group"):
            declaration = self.node(node, depth)
            if declaration is not None:
                return declaration
            if self.graph_probe_exhausted:
                raise Diagnostic("static evaluation work limit exceeded", span)

        def arity(*allowed):
            if count not in allowed:
                raise Diagnostic(f"{op} expects {' or '.join(map(str, allowed))} operand(s)", span)

        def child(index, effect=False):
            return self.expr(node.items[index], effect, depth + 1)

        if self.constants_only and (op in ("when", "dotimes") or (op == "if" and count == 2)):
            raise Diagnostic(f"effects-only {op} is not allowed in a shared constant initializer", span)
        if op == "progn":
            return self.sequence(node, 1, discard, depth)
        if op == "let":
            if not count or not isinstance(node.items[1], ListNode):
                raise Diagnostic("expected (let ((name initializer) ...) body ...)", span)
            scope, values = {}, []
            for row in node.items[1].items:
                self.budget.step(row.span)
                if not isinstance(row, ListNode) or len(row.items) != 2:
                    raise Diagnostic("expected (name initializer) binding", row.span)
                binder, initializer = row.items
                name = _binding_name(binder)
                if name in scope:
                    first = scope[name].span
                    raise Diagnostic(f"duplicate let binding: {name} "
                                     f"(first at {first.source}:{first.line}:{first.column})", binder.span)
                value = self.expr(initializer, False, depth + 1)
                _require_value(value)
                scope[name] = self.slot(_concrete(value.type), True, binder.span)
                values.append(value)
            body = self.body(node, discard, depth + 1, scope)
            self.budget.step(span, len(scope))
            names = ()
            if self.public_reads:
                self.budget.step(span, len(scope))
                self.budget.reserve(span, 2 * len(scope))
                names = tuple((name, slot.span) for name, slot in scope.items())
            return _Expr("let", span, body.type, (*values, body),
                         tuple(slot.index for slot in scope.values()), discard_result=discard,
                         local_names=names)
        if op == "setf":
            arity(2)
            if self.pure:
                raise Diagnostic("setf is not allowed in a pure static expression", span)
            target = node.items[1]
            name = _binding_name(target)
            slot = self.lookup(name, target.span)
            if slot is None:
                raise Diagnostic(f"unknown assignment target: {name}", target.span)
            if not slot.writable:
                raise Diagnostic(f"read-only assignment target: {name}", target.span)
            value = child(2)
            _expect(value, slot.type)
            return _Expr(op, span, slot.type, (value,), slot.index, binding_name=name)
        if op == "assert":
            arity(1)
            if self.pure or self.constants_only:
                raise Diagnostic("assert is not allowed in a pure static expression", span)
            self.pure = True
            try:
                test = child(1)
            finally:
                self.pure = False
            _expect(test, Scalar.BOOL)
            return _Expr(op, span, None, (test,))
        if op in ("if", "when"):
            if op == "if":
                arity(2, 3)
            elif not count:
                raise Diagnostic("when expects a test", span)
            structural = self.structural(node)
            if structural:
                was_pure = self.pure
                self.pure = True
                try:
                    test = child(1)
                finally:
                    self.pure = was_pure
            else:
                test = child(1)
            _expect(test, Scalar.BOOL)
            if op == "when":
                return _Expr("if", span, None, (test, self.body(node, True, depth + 1)),
                             structural=structural)
            effect = discard or count == 2
            yes = child(2, effect)
            if count == 2:
                return _Expr(op, span, None, (test, yes), structural=structural)
            no = child(3, effect)
            if effect and not self.constants_only:
                return _Expr(op, span, None, (test, yes, no), structural=structural)
            # Shared initializers must be able to produce a scalar even here.
            # This join checks admissibility; it cannot type discarded arms.
            _require_value(yes)
            _require_value(no)
            return _Expr(op, span, _join(yes, no), (test, yes, no), discard_result=effect)
        if op == "dotimes":
            if not count or not isinstance(node.items[1], ListNode) or len(node.items[1].items) != 2:
                raise Diagnostic("expected (dotimes (name integer-literal) body ...)", span)
            target, bound = node.items[1].items
            name = _binding_name(target)
            if (not isinstance(bound, Literal) or type(bound.value) is not int
                    or not 0 <= bound.value <= _DOTIMES_MAX):
                raise Diagnostic(f"dotimes bound must be an integer literal in 0..{_DOTIMES_MAX}", bound.span)
            slot = self.slot(Scalar.I32, True, target.span)
            return _Expr(op, span, None,
                         (self.body(node, True, depth + 1, {name: slot}),), (slot.index, bound.value))
        if op in ("and", "or", "not"):
            if op == "not":
                arity(1)
            args = []
            for i in range(1, count + 1):
                arg = child(i)
                _expect(arg, Scalar.BOOL)
                args.append(arg)
            self.budget.step(span, len(args))
            return _Expr(op, span, Scalar.BOOL, tuple(args))
        if op in ARITHMETIC or op in COMPARISONS:
            arity(2)
            left, right = child(1), child(2)
            _expect(left, _INT)
            _expect(right, _INT)
            operand_type = _join(left, right)
            if operand_type is _DEFERRED:
                operand_type = _DEFERRED_INT
            if op in ARITHMETIC:
                return _Expr("arithmetic", span, operand_type, (left, right), op)
            return _Expr("compare", span, Scalar.BOOL, (left, right), (op, _concrete(operand_type)))
        if op in ("i32", "u32"):
            arity(1)
            typ = SCALAR_NAMES[op]
            arg = node.items[1]
            if isinstance(arg, Literal) and type(arg.value) is int:
                self.budget.step(arg.span)
                _check_literal(arg.value, arg.span)
                return _Expr("cast-literal", span, typ, data=arg.value)
            value = child(1)
            _expect(value, _INT)
            return _Expr("cast", span, typ, (value,))
        raise Diagnostic(f"unsupported static form: {op}", head.span)


def _complete(expr: _Expr, budget: _Budget, expected: _ResultType = None):
    """Propagate agreed contextual types once, validating each written literal."""
    budget.step(expr.span)
    if expr.discard_result:
        # Do not propagate a type computed solely to check that a discarded
        # control could produce a value. Its children use ordinary static
        # discarded-expression contexts in both file routes.
        expr.type = None
    elif expr.type is _INT and expected not in _PENDING_TYPES:
        expr.type = expected if expected is not None else DEFAULT_INTEGER_TYPE
    elif expr.type in _PENDING_TYPES and isinstance(expected, Scalar):
        expr.expected = expected
    op, args = expr.op, expr.args
    if op == "literal":
        if expr.type is not _INT:
            expr.data = literal(expr.data, expr.span, expected=expr.type)
            return _INTEGER_CHOICES.get(expr.type)
        feasible = representable_integer_types(expr.data)
        if not feasible:
            raise Diagnostic("integer literal out of range for i32 and u32", expr.span)
        return feasible

    operand_type = expr.data[1] if op == "compare" else expr.type
    feasible = _INTEGER_CHOICES.get(operand_type)
    for i, child in enumerate(args):
        context = None
        if op in ("seq", "let") and i == len(args) - 1:
            context = expr.expected or expr.type
        elif op == "setf":
            # The surrounding use constrains the write result, not the
            # binding's fixed type. Only that type gives the RHS context.
            context = expr.type
        elif (op == "if" and i != 0) or op == "arithmetic":
            context = expr.expected or expr.type
        elif op == "compare":
            context = expr.data[1]
        if op in ("assert", "and", "or", "not") or (op == "if" and i == 0):
            context = Scalar.BOOL
        choices = _complete(child, budget, context)
        shares_type = (op in ("arithmetic", "compare", "setf")
                       or (op == "if" and i != 0 and expr.type is not None)
                       or (op in ("seq", "let") and i == len(args) - 1 and expr.type is not None))
        if shares_type and choices is not None:
            feasible = choices if feasible is None else feasible & choices
            if not feasible:
                raise Diagnostic("integer operands or branches have no common type (i32 or u32)", child.span)
    # Feasibility never chooses a type, flows into a new binding, or affects
    # selection. It only checks locally forced equalities between literals.
    return None if op == "compare" else feasible


class _InstanceValue(Exception):
    """A checked expression selected a binding with no value without an instance."""


class _Runner:
    def __init__(self, budget: _Budget, values: list[Cell | None]):
        self.budget = budget
        self.values = values
        self.warnings: list[Diagnostic] = []

    def load(self, expr: _Expr) -> Cell:
        if expr.data is None:
            raise _InstanceValue
        return self.values[expr.data]

    def node(self, expr: _Expr):
        raise AssertionError("node outside instance elaboration")

    def iteration(self, expr: _Expr, index: int):
        self.run(expr.args[0])

    def warn(self, warning: Diagnostic):
        self.budget.reserve(warning.span)
        self.warnings.append(warning)

    def run(self, expr: _Expr) -> Cell | None:
        self.budget.step(expr.span)
        op, args, data = expr.op, expr.args, expr.data
        if op in ("literal", "const"):
            return data
        if op == "load":
            return self.load(expr)
        if op == "node":
            self.node(expr)
            return None
        if op == "setf":
            value = self.run(args[0])
            self.values[data] = value
            return value
        if op == "assert":
            return self.apply(expr, (self.run(args[0]),))
        if op == "seq":
            value = None
            for arg in args:
                value = self.run(arg)
            return value if expr.type is not None else None
        if op == "let":
            # Initializers only refer to outer slots. Writes to new slots are
            # invisible until the body, where those slots can first be read.
            for i, slot in enumerate(data):
                self.values[slot] = self.run(args[i])
            return self.run(args[-1])
        if op == "if":
            index = 1 if self.run(args[0]).value else 2
            value = self.run(args[index]) if index < len(args) else None
            return value if expr.type is not None else None
        if op == "dotimes":
            slot, count = data
            for index in range(count):
                self.budget.step(expr.span)
                self.values[slot] = Cell(Scalar.I32, index)
                self.iteration(expr, index)
            return None
        if op in ("and", "or"):
            stop = int(op == "or")
            for arg in args:
                if self.run(arg).value == stop:
                    return Cell(Scalar.BOOL, stop)
            return Cell(Scalar.BOOL, 1 - stop)
        return self.apply(expr, tuple(self.run(arg) for arg in args))

    def apply(self, expr: _Expr, operands: tuple[Cell, ...]) -> Cell | None:
        """Apply a scalar operation after its operands have been demanded."""
        op, data = expr.op, expr.data
        if op == "assert":
            if not operands[0].value:
                raise Diagnostic("static assertion failed", expr.span)
            return None
        if op == "not":
            return Cell(Scalar.BOOL, int(not operands[0].value))
        if op in ("arithmetic", "compare"):
            operator = data if op == "arithmetic" else data[0]
            return integer_binary(operator, *operands, expr.span, right_span=expr.args[1].span)
        if op == "cast-literal":
            result, warning = integer_cast(expr.type, data, expr.span)
        else:
            assert op == "cast"
            value = operands[0]
            result, warning = integer_cast(expr.type, value.value, expr.span, source=value.type)
        if warning is not None:
            self.warn(warning)
        return result


def _checked_expr(checker: _Checker, form: _SYNTAX, *, expected: Scalar | None = None,
                  effects_only: bool = False, depth: int = 1, entered: bool = False) -> _Expr:
    expr = checker.expr(form, effects_only, depth, entered=entered)
    if not effects_only:
        _require_value(expr)
        if expected is not None:
            _expect(expr, expected)
    _complete(expr, checker.budget, expected)
    return expr


def _prepare(form, expected, effects_only, pure, bindings, limits):
    if expected is not None and not isinstance(expected, Scalar):
        raise ValueError("expected must be a Scalar or None")
    if effects_only and expected is not None:
        raise ValueError("an effects-only evaluation cannot expect a scalar type")
    budget = _Budget(limits)
    checker = _Checker(budget, pure)
    values, writable = [], {}
    if bindings is not None:
        # Reserve a slot and one input/output bookkeeping record per supplied
        # binding before traversing or copying the caller's mapping.
        count = len(bindings)
        budget.step(form.span, count)
        budget.reserve(form.span, 2 * count)
        for index, (name, binding) in enumerate(bindings.items()):
            if index >= count:
                raise ValueError("static binding count changed during evaluation setup")
            if not (_is_name(name) and isinstance(binding, Binding) and type(binding.writable) is bool):
                raise ValueError("expected canonical static binding names and Binding inputs")
            cell = binding.value
            if not (isinstance(cell, Cell) and isinstance(cell.type, Scalar)
                    and type(cell.value) is int and cell.type.fits(cell.value)):
                raise ValueError(f"invalid scalar cell for static binding: {name}")
            slot = _Slot(index, cell.type, binding.writable, form.span)
            checker.scopes[0][name] = slot
            values.append(cell)
            if slot.writable:
                writable[name] = slot.index
        checker.slots = len(values)
    expr = _checked_expr(checker, form, expected=expected, effects_only=effects_only)
    return expr, budget, checker.slots, values, writable


def check(form: _SYNTAX, *, expected: Scalar | None = None, effects_only: bool = False,
          pure: bool = False, bindings: Mapping[str, Binding] | None = None,
          limits: EvalLimits = EvalLimits()) -> Scalar | None:
    """Check all written paths and return the result type without evaluating any path."""
    expr, _, _, _, _ = _prepare(form, expected, effects_only, pure, bindings, limits)
    return None if effects_only else expr.type


def evaluate(form: _SYNTAX, *, expected: Scalar | None = None, effects_only: bool = False,
             pure: bool = False, bindings: Mapping[str, Binding] | None = None,
             limits: EvalLimits = EvalLimits()) -> EvalResult:
    """Check a reader expression, then evaluate only selected paths in private slots."""
    expr, budget, slots, values, writable = _prepare(form, expected, effects_only, pure, bindings, limits)
    new_slots = slots - len(values)
    budget.step(form.span, new_slots)
    values.extend([None] * new_slots)
    runner = _Runner(budget, values)
    value = runner.run(expr)
    budget.step(form.span, len(writable) + len(runner.warnings))
    return EvalResult(None if effects_only else value, tuple(runner.warnings),
                      {name: values[index] for name, index in writable.items()})


def _declared_binding_name(form: ListNode, op: str) -> str:
    if len(form.items) not in (3, 5):
        raise Diagnostic(f"expected ({op} name initializer [:type type])", form.span)
    return _binding_name(form.items[1])


def _scalar_type(node: _SYNTAX) -> Scalar:
    if not isinstance(node, Symbol) or node.name not in SCALAR_NAMES:
        raise Diagnostic("expected a static scalar type (bool, i32 or u32)", node.span)
    return SCALAR_NAMES[node.name]


def _declared_binding_type(form: ListNode, op: str) -> Scalar | None:
    if len(form.items) == 3:
        return None
    option, annotation = form.items[3:]
    if not isinstance(option, Symbol) or option.name != ":type":
        raise Diagnostic(f"expected :type after {op} initializer", option.span)
    return _scalar_type(annotation)


def _declare(checker: _Checker, form: ListNode, op: str, depth: int = 1) -> _Declaration:
    name = _declared_binding_name(form, op)
    binder, initializer = form.items[1:3]
    root = checker.scopes[0]
    if name in root:
        first = root[name].span
        raise Diagnostic(f"duplicate static binding: {name} "
                         f"(first at {first.source}:{first.line}:{first.column})", binder.span)
    expected = _declared_binding_type(form, op)
    checker.pure = True
    expr = _checked_expr(checker, initializer, expected=expected, depth=depth + 1)
    # Fix the type and introduce the name only after checking the initializer.
    slot = checker.slot(expected or expr.type, op == "defvar", binder.span)
    root[name] = slot
    return _Declaration(name, form.span, slot, expr)


def _run_file(plan, checker: _Checker, schema_checks=None) -> StaticFileResult:
    budget = checker.budget
    # Slots, including loop and let locals, are allocated once for this plan
    # and reused on repeated entry. Work for each execution still counts.
    runner = _Runner(budget, [None] * (schema_checks.slots if schema_checks else checker.slots))
    exports = []
    for entry in plan:
        if isinstance(entry, _Declaration):
            budget.step(entry.span)
            cell = runner.run(entry.initializer)
            assert cell is not None
            runner.values[entry.slot.index] = cell
            if not entry.slot.writable:
                budget.reserve(entry.span)
                budget.step(entry.span)  # including the reference copied to the result tuple
                exports.append(ConstantExport(entry.name, cell, entry.span))
        elif isinstance(entry, ListNode):
            assert schema_checks is not None
            schema_checks.run_options(entry, runner)
        else:
            runner.run(entry)
    if schema_checks is not None:
        schema_checks.validate_constraints()
    if runner.warnings:
        budget.step(runner.warnings[-1].span, len(runner.warnings))
    return StaticFileResult(tuple(exports), tuple(runner.warnings),
                            schema_checks.names if schema_checks else ())


def _check_file_form(checker: _Checker, form: _SYNTAX, op: str | None) -> _Expr | _Declaration:
    first_slot = checker.slots
    if op in ("defconst", "defvar"):
        checked = _declare(checker, form, op)
    else:
        checker.pure = False
        checked = _checked_expr(checker, form, effects_only=True, entered=True)
    checker.budget.step(form.span, checker.slots - first_slot)
    return checked


def evaluate_file(forms: Iterable[_SYNTAX], *,
                  limits: EvalLimits = EvalLimits()) -> StaticFileResult:
    """Evaluate one already-read static input with private state and one budget.

    Check all written paths, then elaborate selected instances and scalar
    code. Errors raise located reader.Diagnostic instances.
    """
    budget = _Budget(limits)
    checker = _Checker(budget, pure=False)
    # Reserve each top-level plan entry before buffering it. Replace ordinary
    # source forms in place after indexing; the root charge is not repeated.
    plan: list[_SYNTAX | _Declaration | _Expr] = []
    schema_forms: list[ListNode] = []
    stage_limit = min(budget.work, budget.storage)
    # Keep the scalar/template-only path and its existing limit accounting.
    # Bound lookahead even for caller-built trees. Only graph inputs charge
    # this extra pass; the scalar/template checks visit the same source.
    graph_input = False
    probe_left = budget.work
    for form in forms:
        if not schema_forms and not graph_input and len(plan) == stage_limit:
            # This prefix cannot fit, even with one record per form. Replay
            # only the bounded prefix in the scalar check's charging order
            # to locate the error without reading any further input.
            budget.work += len(plan)
            budget.storage += len(plan)
            checker.graph_probe_exhausted = probe_left == 0
            for item in chain(plan, (form,)):
                budget.enter(item.span, 1)
                _check_file_form(checker, item, _form_name(item))
            raise AssertionError("top-level plan exceeded its reserved budget")
        budget.enter(form.span, 1)
        plan.append(form)
        if _form_name(form) == "deffeature":
            budget.reserve(form.span)
            schema_forms.append(form)
        if not graph_input and probe_left:
            graph_input, probe_left = _probe_graph_sites(form, probe_left)

    if graph_input:
        from .static_instances import elaborate

        budget.step(plan[-1].span, limits.work - probe_left)
        return elaborate(plan, schema_forms, budget)

    # A small caller budget may stop lookahead before the graph syntax. If
    # subsequently encountered, it is not an unsupported static construct.
    checker.graph_probe_exhausted = probe_left == 0
    schema_checks = None
    if schema_forms:
        # The registrar accepts a sequence of schema sites; ordinary forms
        # receive their context checks from the scalar checker below.
        from .static_schema import _SchemaChecks, register_schemas, resolve_schemas

        registry = register_schemas(schema_forms, budget=budget)
        schema_checks = _SchemaChecks(registry, resolve_schemas(registry, budget=budget), budget,
                                     graph_probe_exhausted=checker.graph_probe_exhausted)
    else:
        # Keep scalar-only limit diagnostics at their original check sites.
        # Reuse the reservations above, but consume them in source order.
        budget.work += len(plan)
        budget.storage += len(plan)

    captures = []
    for index, form in enumerate(plan):
        op = _form_name(form)
        if schema_checks is None:
            budget.enter(form.span, 1)
        if op == "deffeature":
            budget.step(form.span)
            budget.reserve(form.span)
            captures.append(checker.slots)
        else:
            plan[index] = _check_file_form(checker, form, op)
    if schema_checks is not None:
        schema_checks.check_bodies(captures, checker.scopes[0], checker.slots)
    return _run_file(plan, checker, schema_checks)


def _form_name(form: _SYNTAX) -> str | None:
    head = form.items[0] if isinstance(form, ListNode) and form.items else None
    return head.name if isinstance(head, Symbol) else None


def _probe_graph_sites(form: _SYNTAX, remaining: int) -> tuple[bool, int]:
    from .static_schema import _Position, _children

    stack = [iter(((form, _Position.FORM),))]
    while stack and remaining:
        entry = next(stack[-1], None)
        if entry is None:
            stack.pop()
            continue
        node, position = entry
        remaining -= 1
        if isinstance(node, Symbol) and node.name.startswith("feat."):
            return True, remaining
        if isinstance(node, ListNode):
            op = _form_name(node) if position is _Position.FORM else None
            if op in ("feature", "feature-group"):
                return True, remaining
            if len(stack) < _MAX_PROBE_DEPTH:
                stack.append(_children(node, op, position))
    return False, remaining


def evaluate_constants(forms: Iterable[_SYNTAX], *,
                       limits: EvalLimits = EvalLimits()) -> StaticFileResult:
    """Evaluate ordered direct defconst forms selected by the behavior caller.

    Non-declarations, mutation, dotted reads (except built-in integer limit
    literals), and effects-only controls are forbidden, even in dead paths.
    The caller must select and validate declaration placement in mixed input.
    """
    budget = _Budget(limits)
    checker = _Checker(budget, pure=True, constants_only=True)
    plan = []
    for form in forms:
        if _form_name(form) != "defconst":
            raise Diagnostic("expected a direct top-level defconst", form.span)
        budget.enter(form.span, 1)
        plan.append(_check_file_form(checker, form, "defconst"))
    return _run_file(plan, checker)
