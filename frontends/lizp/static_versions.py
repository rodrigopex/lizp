"""Link checked static expressions to immutable versions, then demand selected edges.

Type edges are separate: a write uses its binding's initializer type, not the
old value. Restricted demand computes mathematical values without following
pending type edges. Ordinary demand validates those same cached values.
"""

from dataclasses import dataclass
from enum import Enum, IntEnum, auto

from .reader import Diagnostic, Span
from .scalar import (
    Cell, DEFAULT_INTEGER_TYPE, INTEGER_TYPES, Scalar, check_integer_result, integer_cast_value,
    integer_cast_warning, integer_math, literal, representable_integer_types,
)
from .static_eval import _DEFERRED_INT, _INT, _PENDING_TYPES, _Expr, _InstanceValue, _type_name
from .static_nodes import NodeOccurrence


_PENDING = object()
_MISSING = {"absent": "absent property", "unavailable constant": "unavailable schema constant",
            "unavailable variable": "unavailable schema variable"}


class _Mode(Enum):
    RESTRICTED = auto()
    ORDINARY = auto()
    TEMPLATE = auto()
    TYPE = auto()
    CHECK = auto()  # finish a type obligation after its value edges were visited
    READY_CHECK = auto()  # a type selector uses the test with only decidable checks


class _Types(IntEnum):
    CACHED = 0       # no lookahead during actual value computation
    DECLARATIONS = 1  # use present member declarations, without unseen value tests
    SELECTED = 2      # a completed root can finish type-only selections


@dataclass(eq=False, slots=True)
class _Value:
    span: Span
    op: str
    args: tuple["_Value", ...]
    data: object
    name: str | None
    origin: NodeOccurrence | None
    raw: "Scalar | _Value | None"
    typ: "Scalar | _Value | None"
    context: "Scalar | _Value | None" = None
    target: "_Value | None" = None  # cached public lookup, shared by value and type demand
    result: object = _PENDING
    checked: bool = False
    active: int | None = None
    pending: list["_Value"] | None = None  # selected dependencies with unfinished checks
    check_pending: bool = False
    waiting_for: "tuple[_Value, str, _Types] | None" = None
    check_stamp: int = -1
    check_access: _Types = _Types.CACHED
    result_waited_on: bool = False
    target_waited_on: bool = False


@dataclass(frozen=True, slots=True)
class _TypeWait:
    """An active type edge, not an active value edge.

    A join may find a fixed anchor in its other operand. Until then, keep a
    link to the outstanding type rather than either guessing or retrying.
    """

    anchor: _Value


class _UnresolvedType(Exception):
    def __init__(self, wait, span):
        self.wait = wait
        self.span = span

    def diagnostic(self):
        anchor = self.wait.anchor
        data = anchor.data
        name = f" of {data}" if isinstance(data, str) else ""
        return Diagnostic(f"cannot establish fixed type{name} (cyclic type obligation at "
                          f"{_location(anchor.span)})", self.span)


class _ContextPending(Exception):
    """A contextual check must not look ahead to a later operand's value path."""


class _NeedValue(Exception):
    """A type edge needs a lookup or test not yet reached by value demand."""

    def __init__(self, value, field, access):
        self.dependency = value, field, access
        if field == "target":
            value.target_waited_on = True
        else:
            value.result_waited_on = True


def _location(span):
    return f"{span.source}:{span.line}:{span.column}"


def _occurrence_text(node):
    decl = node.declaration
    loop = f", loop indices {node.loop_indices}" if node.loop_indices else ""
    kind = f"schema {decl.compatible.name}, feature" if decl.compatible else "feature-group"
    return f"{kind} {decl.name.name} at {_location(decl.name.span)}{loop}"


def _at_occurrence(error, node):
    return Diagnostic(f"{error.message} ({_occurrence_text(node)})", error.span, code=error.code)


class _Demand:
    def __init__(self, budget, lookup, visit_node):
        self.budget = budget
        self.lookup = lookup
        self.visit_node = visit_node
        self.origin = None
        self.warnings = []
        self.progress = 0  # advance only when a blocked type edge can make progress

    def make(self, span, op, args=(), *, data=None, name=None, raw=None, fixed=False,
             result=_PENDING):
        self.budget.reserve(span, 1 + len(args) + (isinstance(raw, _Value)))
        value = _Value(span, op, args, data, name, self.origin, raw, raw, result=result)
        if isinstance(data, _Expr) and data.expected is not None:
            self.context(value, data.expected)
        if not fixed and (raw is _INT or isinstance(raw, _Value)):
            # This reference is followed only for types, never to compute a value.
            self.budget.reserve(span, 2)
            value.typ = _Value(span, "concrete", (value,), None, None, self.origin, None, None)
        return value

    def context(self, value, typ):
        if typ is not None:
            self.budget.reserve(value.span)
            value.context = typ

    def alias(self, target, source):
        self.budget.reserve(target.span)
        target.op, target.args = "read", (source,)

    def _target(self, value, *, if_present=False):
        if value.target is None:
            target = self.lookup(value.data, value.span, if_present=if_present)
            if target is not None:
                self.budget.reserve(value.span)
                value.target = target
                if value.target_waited_on:
                    self.progress += 1
        return value.target

    def _result(self, value, result):
        if value.result is _PENDING and value.result_waited_on and not isinstance(result, _TypeWait):
            self.progress += 1
        value.result = result

    def _type(self, node, template, access):
        op, args = node.op, node.args
        if op == "concrete":
            value = args[0]
            raw = yield value.raw, _Mode.TYPE
            if raw is _INT:
                return (yield value.context, _Mode.TYPE) if value.context else DEFAULT_INTEGER_TYPE
            return raw
        if op == "member-type":
            ref = args[0]
            if template:
                if access is _Types.SELECTED:
                    raise _InstanceValue
                raise _NeedValue(ref, "result", access)
            if access is _Types.CACHED and ref.target is None:
                raise _NeedValue(ref, "target", access)
            target = self._target(ref, if_present=access is _Types.DECLARATIONS)
            if target is None:
                raise _NeedValue(ref, "target", access)
            if target.typ is None:
                if access is not _Types.SELECTED:
                    raise _NeedValue(ref, "result", access)
                raise Diagnostic(f"{_MISSING[target.op]}: {target.name}", node.span)
            return (yield target.typ, _Mode.TYPE)
        if op == "inactive-type":
            target = args[0]
            if access is not _Types.SELECTED:
                raise _NeedValue(target, "result", access)
            raise Diagnostic(f"{_MISSING[target.op]}: {target.name}", node.span)
        if op == "template-type":
            if access is _Types.SELECTED:
                raise _InstanceValue
            raise _NeedValue(node, "result", access)
        if op == "selected-type":
            test = args[0]
            if test.result is _PENDING:
                if access is not _Types.SELECTED:
                    raise _NeedValue(test, "result", access)
                result = yield test, _Mode.TEMPLATE if template else _Mode.ORDINARY
            else:
                result = test.result
            if test.active is None and (test.check_pending or test.pending):
                yield test, _Mode.READY_CHECK
            index = 1 if result else 2
            return (yield args[index].raw, _Mode.TYPE)
        assert op == "operand-type"
        delayed = None
        try:
            left = yield args[0].raw, _Mode.TYPE
        except _NeedValue as error:
            delayed, left = error, None
        # A Boolean operand is rejected at its value use. It cannot give
        # integer context to a different operand that is evaluated earlier.
        if left is Scalar.BOOL:
            left = _INT
        if isinstance(left, Scalar):
            return left
        right = yield args[1].raw, _Mode.TYPE
        if right is Scalar.BOOL:
            right = _INT
        if isinstance(right, Scalar) or left is _INT:
            return right
        if delayed is not None:
            raise delayed
        if isinstance(right, _TypeWait):
            # Prefer an active ancestor that can still supply an anchor over
            # an already closed, unanchored type cycle.
            a, b = left.anchor.active, right.anchor.active
            if b is not None and (a is None or b < a):
                return right
        return left

    def _type_result(self, value, span):
        # Waiting aliases link back to an open ancestor, or to a closed
        # unanchored cycle. Compress the chain so shared types stay cheap.
        result = value.result
        while isinstance(result, _TypeWait):
            self.budget.step(span)
            following = result.anchor.result
            if following is _PENDING or (isinstance(following, _TypeWait)
                                         and following.anchor is result.anchor):
                break
            result = following
        while value.result is not result and isinstance(value.result, _TypeWait):
            self.budget.step(span)
            target = value.result.anchor
            value.result = result
            value = target
        return result

    def _known_type(self, value):
        """Peek at an available type; never select a new edge for a precheck."""
        typ = value.typ
        if value.op == "dotted" and value.target is not None:
            typ = value.target.typ
        if isinstance(typ, _Value) and typ.result is not _PENDING:
            typ = self._type_result(typ, value.span)
        return typ if isinstance(typ, Scalar) else None

    def _value_type(self, value, final):
        typ = value.typ
        if (not final and isinstance(typ, _Value) and typ.result is _PENDING
                and typ.op == "concrete" and typ.args[0] is value):
            raw = yield value.raw, _Mode.TYPE
            context = value.context
            if raw is _INT and isinstance(context, _Value) and context.result is _PENDING:
                # For example, the 1 in (+ 1 (if ...)) does not decide the
                # test on the right. Its range is checked after value demand.
                raise _ContextPending
        return (yield typ, _Mode.TYPE)

    def _operand(self, value, arg, mode, *, require_checked=False):
        result = yield arg, mode
        if mode in (_Mode.ORDINARY, _Mode.TEMPLATE) and (arg.check_pending or arg.pending):
            if require_checked:
                yield arg, _Mode.CHECK
            if arg.check_pending or arg.pending:
                self.budget.reserve(arg.span)
                if value.pending is None:
                    value.pending = []
                value.pending.append(arg)
        return result

    @staticmethod
    def _finish_dependencies(value):
        if value.pending is not None:
            # Compact in place: a type selector blocked by an active value
            # can remain pending while sibling obligations finish.
            count = 0
            for arg in value.pending:
                yield arg, _Mode.CHECK
                if arg.check_pending or arg.pending:
                    value.pending[count] = arg
                    count += 1
            del value.pending[count:]
            if not value.pending:
                value.pending = None

    def _calculate(self, value, mode):
        op, args = value.op, value.args
        if op == "dotted":
            if mode is _Mode.TEMPLATE:
                raise _InstanceValue
            return (yield from self._operand(value, self._target(value), mode))
        if op == "template":
            raise _InstanceValue
        if op in ("read", "write"):
            return (yield from self._operand(value, args[0], mode))
        if op == "if":
            test = yield from self._operand(value, args[0], mode, require_checked=True)
            index = 1 if test else 2
            result = (yield from self._operand(value, args[index], mode)) if index < len(args) else None
            return result if value.raw is not None else None
        if op in ("and", "or"):
            stop = int(op == "or")
            for arg in args:
                test = yield from self._operand(value, arg, mode, require_checked=True)
                if test == stop:
                    return stop
            return 1 - stop
        if op == "seq":
            result = None
            for i, arg in enumerate(args):
                # Only the final expression can take type context from the
                # value of the sequence. Discarded effects finish in order.
                result = yield from self._operand(value, arg, mode, require_checked=i < len(args) - 1)
            return result if value.raw is not None else None
        if op == "ready":
            return value.result
        if op == "literal":
            return value.data

        assert op == "scalar"
        # Revisit only selected edges during ordinary validation of a
        # provisional result. Arithmetic and selected effects are not replayed.
        operands = []
        expr = value.data
        integer_op = mode is not _Mode.RESTRICTED and expr.op in ("arithmetic", "compare")
        for arg in args:
            operands.append((yield from self._operand(value, arg, mode,
                                                      require_checked=integer_op or expr.op == "assert")))
            if integer_op:
                known = self._known_type(arg)
                if known is not None:
                    self._expect(_INT, known, arg.span)
        if integer_op:
            # Both operands have run. Check against any now available type
            # before arithmetic can mask an earlier operand error.
            yield from self._finish_dependencies(value)
            left, right = (self._known_type(arg) for arg in args)
            if left is not None:
                self._expect(_INT, left, args[0].span)
            if right is not None:
                self._expect(left or _INT, right, args[1].span)
        if value.result is not _PENDING:
            return value.result
        if expr.op == "assert":
            if not operands[0]:
                raise Diagnostic("static assertion failed", value.span)
            return None
        if expr.op == "not":
            return int(not operands[0])
        if expr.op in ("arithmetic", "compare"):
            operator = expr.data if expr.op == "arithmetic" else expr.data[0]
            result = integer_math(operator, *operands, args[1].span)
            if expr.op == "arithmetic" and not representable_integer_types(result):
                if isinstance(value.typ, Scalar):
                    check_integer_result(value.typ, result, value.span)
                raise Diagnostic("checked arithmetic overflow (fits neither i32 nor u32)", value.span)
            return result
        assert expr.op in ("cast", "cast-literal")
        return integer_cast_value(expr.type, operands[0] if operands else expr.data)

    @staticmethod
    def _expect(want, got, span):
        if isinstance(want, _TypeWait) or isinstance(got, _TypeWait):
            raise _UnresolvedType(want if isinstance(want, _TypeWait) else got, span)
        if want is not got and not (want is _INT and got in INTEGER_TYPES):
            raise Diagnostic(f"type mismatch: expected {_type_name(want)}, got {_type_name(got)}", span)

    def _check(self, value, *, final):
        op, args = value.op, value.args
        typ = yield from self._value_type(value, final)
        if isinstance(typ, _TypeWait):
            raise _UnresolvedType(typ, value.span)
        if op == "write":
            actual = yield from self._value_type(args[0], final)
            self._expect(typ, actual, args[0].span)
        elif op == "literal":
            literal(value.result, value.span, expected=typ)
        elif op == "scalar":
            expr = value.data
            if expr.op in ("arithmetic", "compare"):
                left = yield from self._value_type(args[0], final)
                self._expect(_INT, left, args[0].span)
                right = yield from self._value_type(args[1], final)
                self._expect(left, right, args[1].span)
            if expr.op == "arithmetic":
                check_integer_result(typ, value.result, value.span)
            elif expr.op in ("cast", "cast-literal"):
                src = (yield from self._value_type(args[0], final)) if args else None
                if args:
                    self._expect(_INT, src, args[0].span)
                original = args[0].result if args else expr.data
                warning = integer_cast_warning(typ, original, value.span, src)
                if warning is not None:
                    self.budget.reserve(value.span)
                    self.warnings.append(_at_occurrence(warning, value.origin) if value.origin else warning)
        elif op == "if" and typ is not None:
            selected = args[1] if args[0].result else args[2]
            actual = yield from self._value_type(selected, final)
            self._expect(typ, actual, selected.span)
        if isinstance(value.data, _Expr):
            if value.data.type is _DEFERRED_INT:
                self._expect(_INT, typ, value.span)
            if value.data.expected is not None:
                self._expect(value.data.expected, typ, value.span)

    def _evaluate(self, value, mode, template, access):
        if mode is _Mode.TYPE:
            return (yield from self._type(value, template, access))
        if mode in (_Mode.CHECK, _Mode.READY_CHECK):
            yield from self._finish_dependencies(value)
            if value.check_pending:
                try:
                    yield from self._check(value, final=True)
                except _NeedValue:
                    return value.result
                except _UnresolvedType as pending:
                    if access is not _Types.SELECTED or pending.wait.anchor.active is not None:
                        return value.result
                    raise pending.diagnostic() from None
                value.check_pending = False
            return value.result
        result = yield from self._calculate(value, mode)
        self._result(value, result)
        if mode in (_Mode.ORDINARY, _Mode.TEMPLATE):
            try:
                yield from self._check(value, final=False)
            except (_UnresolvedType, _ContextPending, _NeedValue):
                # Let selected value reads finish first. A real active value
                # edge must not be replaced by a derivative type error.
                self.budget.reserve(value.span)
                value.check_pending = True
            value.checked = True
        elif (mode is _Mode.RESTRICTED and isinstance(value.typ, Scalar)
              and value.op == "scalar" and value.data.op == "arithmetic"):
            check_integer_result(value.typ, result, value.span)
        return result

    def _chain(self, stack, start, span):
        self.budget.step(span, len(stack) - start)
        return " -> ".join(
            f"{item.name} ({_location(item.span)})"
            for item, _, _, _ in stack[start:] if item.name is not None)

    def _run(self, value, mode, role=None, *, template=False, access=_Types.CACHED):
        """Drive value and type demands on one explicit, bounded stack."""
        stack = []
        root = value
        use = value.span
        template = template or mode is _Mode.TEMPLATE
        suspended = None
        try:
            while True:
                self.budget.step(use)
                ordinary = mode in (_Mode.ORDINARY, _Mode.TEMPLATE)
                validation = mode in (_Mode.CHECK, _Mode.READY_CHECK)
                if mode is _Mode.CHECK:
                    access = max(access, _Types.DECLARATIONS)
                elif mode is _Mode.READY_CHECK:
                    access = _Types.DECLARATIONS
                elif ordinary:
                    access = _Types.CACHED
                if not isinstance(value, _Value):
                    result = value  # a known scalar type (or no type)
                else:
                    if mode is not _Mode.TYPE and value.op in _MISSING:
                        raise Diagnostic(f"{_MISSING[value.op]}: {value.name}", use)
                    if mode is _Mode.RESTRICTED and value.op == "dotted":
                        chain = self._chain(stack, 0, value.span)
                        label, member = value.data
                        path = f"{chain} -> " if chain else ""
                        raise Diagnostic(f"forbidden dotted dependency in {role}: {path}"
                                         f"feat.{label}.{member} ({_location(value.span)})", root.span)
                    ready = value.checked if ordinary else value.result is not _PENDING
                    if validation:
                        # The same deferred child may be reached via many
                        # captures. An unchanged CHECK must not expand that
                        # child's pending edges again along every path.
                        ready = (value.active is not None or (not value.check_pending and not value.pending)
                                 or (value.check_stamp == self.progress and access <= value.check_access))
                    if ready:
                        result = self._type_result(value, use) if mode is _Mode.TYPE else value.result
                        if (isinstance(result, _TypeWait) and result.anchor.result is _PENDING
                                and result.anchor.active is None):
                            value = result.anchor
                            continue
                    elif value.active is not None and mode is _Mode.TYPE:
                        self.budget.reserve(use)
                        value.result_waited_on = True
                        result = _TypeWait(value)
                    elif mode is _Mode.TYPE and self._waiting(value, access):
                        suspended = _NeedValue(*value.waiting_for)
                        result = None
                    else:
                        if value.active is not None:
                            chain = self._chain(stack, value.active, use)
                            closed = stack[value.active:]
                            type_cycle = mode is _Mode.TYPE or any(
                                kind is _Mode.TYPE for _, kind, _, _ in closed)
                            dotted = any(item.op == "dotted" for item, _, _, _ in closed)
                            kind = ("cannot establish fixed type (cyclic type obligation)" if type_cycle
                                    else "static value cycle" if dotted else "local static value cycle")
                            closing = value.name or "read"
                            if stack[-1][0].op in ("if", "and", "or"):
                                # A selector can close the cycle by revisiting
                                # its shared test rather than a second read node.
                                use = value.span
                                for item, _, _, _ in closed:
                                    if item.op == "dotted":
                                        use = item.span
                                        label, member = item.data
                                        closing = f"feat.{label}.{member}"
                                        break
                            raise Diagnostic(f"{kind}: {chain} -> {closing}", use)
                        if len(stack) == self.budget.demand_depth:
                            raise Diagnostic("static value demand depth limit exceeded", use)
                        value.active = len(stack)
                        frame = self._evaluate(value, mode, template, access)
                        stack.append((value, mode, access, frame))
                        result = None
                while stack:
                    current, kind, access, frame = stack[-1]
                    try:
                        if suspended is None:
                            value, mode = frame.send(result)
                        else:
                            error, suspended = suspended, None
                            value, mode = frame.throw(error)
                    except StopIteration as done:
                        result = done.value
                        self._result(current, result)
                        current.active = None
                        current.waiting_for = None
                        if kind in (_Mode.CHECK, _Mode.READY_CHECK):
                            current.check_stamp, current.check_access = self.progress, access
                        stack.pop()
                    except _NeedValue as error:
                        # Suspend only the unfinished type/shape prefix.
                        # Completed dependencies stay memoized.
                        if kind is _Mode.TYPE:
                            self.budget.reserve(current.span)
                            current.waiting_for = error.dependency
                        current.active = None
                        stack.pop()
                        suspended = error
                    else:
                        use = current.span
                        break
                else:
                    if suspended is not None:
                        raise Diagnostic("cannot establish fixed type before selecting a value", use)
                    return result
        except (Diagnostic, _InstanceValue) as error:
            # A template probe can stop at its first instance-dependent read.
            # Always release active marks before probing the next option.
            for current, _, _, _ in stack:
                current.active = None
            if isinstance(error, Diagnostic):
                origin = root.origin if role else (stack[-1][0].origin if stack else root.origin)
                if origin is not None:
                    raise _at_occurrence(error, origin) from error
            raise

    @staticmethod
    def _waiting(value, access):
        if value.waiting_for is None:
            return False
        target, field, tried = value.waiting_for
        if access > tried:
            return False
        return target.target is None if field == "target" else target.result is _PENDING

    def restrict(self, value, role):
        return self._run(value, _Mode.RESTRICTED, role)

    def force(self, value, *, template=False):
        result = self._run(value, _Mode.TEMPLATE if template else _Mode.ORDINARY)
        if value.check_pending or value.pending:
            # The root's selected value work is complete. Only now may
            # a type check look up a type-only member or run a type selector
            # whose test was not already demanded by the root.
            self._run(value, _Mode.CHECK, template=template, access=_Types.SELECTED)
            if value.check_pending or value.pending:
                raise Diagnostic("cannot establish fixed type before validating the value", value.span)
        if result is None:
            return None
        typ = self.type_of(value)
        if not typ.fits(result):
            raise Diagnostic(f"static value out of range for {typ.value}", value.span)
        return Cell(typ, result)

    def type_of(self, value):
        typ = (self._run(value.typ, _Mode.TYPE, access=_Types.SELECTED)
               if isinstance(value.typ, _Value) else value.typ)
        if isinstance(typ, _TypeWait):
            raise _UnresolvedType(typ, value.span).diagnostic()
        return typ


class _Versions:
    """A scope or branch overlay. Only written slots need selectors."""

    def __init__(self, demand, parent=None, *, local=None, template=False):
        self.demand = demand
        self.parent = parent
        self.local = {} if local is None else local
        self.template = template or (parent is not None and parent.template)

    def read(self, slot, span, *, template_type=None):
        scope = self
        while scope is not None:
            self.demand.budget.step(span)
            if slot in scope.local:
                return scope.local[slot]
            scope = scope.parent
        if self.template:
            raw = (self.demand.make(span, "template-type") if template_type in _PENDING_TYPES
                   else template_type)
            return self.demand.make(span, "template", raw=raw, fixed=True)
        raise AssertionError("checked static read has no planned version")

    def write(self, slot, value, span):
        self.demand.budget.step(span)
        self.demand.budget.reserve(span)
        self.local[slot] = value
        return value

    def branch(self, span):
        self.demand.budget.reserve(span)
        return _Versions(self.demand, self)

    def bind(self, entry, *, name=None):
        init = self.plan(entry.initializer)
        raw = entry.slot.type if isinstance(entry.slot.type, Scalar) else init.typ
        value = self.demand.make(entry.slot.span, "read", (init,), name=name or entry.name,
                                 raw=raw, fixed=True)
        return self.write(entry.slot.index, value, entry.span)

    def plan(self, expr, *, indices=()):
        """Link source expressions iteratively, with one suspended frame per syntax level."""
        stack = [self._plan(expr, True, indices)]
        value = None
        while stack:
            try:
                versions, child, selected, nested = stack[-1].send(value)
            except StopIteration as done:
                stack.pop()
                value = done.value
            else:
                stack.append(versions._plan(child, selected, nested))
                value = None
        return value

    def _plan(self, expr, selected, indices):
        span, op, args, data = expr.span, expr.op, expr.args, expr.data
        demand, budget = self.demand, self.demand.budget
        budget.step(span)
        raw = expr.type
        if op in ("literal", "const"):
            return (demand.make(span, "ready", raw=data.type, result=data.value)
                    if isinstance(data, Cell) else demand.make(span, "literal", raw=raw, data=data))
        if op == "node":
            if selected:
                demand.visit_node(expr, self, indices)
            return demand.make(span, "ready", result=None)
        if op == "load":
            target = self.read(data, span, template_type=expr.type)
            raw = target.typ
            if raw is None and target.op in _MISSING:
                raw = demand.make(span, "inactive-type", (target,))
            return demand.make(span, "read", (target,), raw=raw, data=expr, fixed=True)
        if op == "dotted":
            value = demand.make(span, "dotted", data=data)
            raw = demand.make(span, "member-type", (value,))
            budget.reserve(span, 2)
            value.raw = value.typ = raw
            if expr.expected is not None:
                return demand.make(span, "write", (value,), raw=expr.expected)
            return value
        if op == "setf":
            old = self.read(data, span)
            rhs = yield self, args[0], selected, indices
            demand.context(rhs, old.typ)
            value = demand.make(span, "write", (rhs,), raw=old.typ, name=expr.binding_name, fixed=True,
                                data=expr)
            return self.write(data, value, span)
        if op == "if":
            test = yield self, args[0], selected, indices
            if expr.structural and selected:
                demand.restrict(test, "structural guard")
            if args[0].op in ("literal", "const"):
                index = 1 if test.result else 2
                if index >= len(args):
                    return demand.make(span, "seq", (test,))
                arm = yield self, args[index], selected, indices
                value = demand.make(span, "seq", (test, arm),
                                    raw=arm.raw if raw in _PENDING_TYPES else raw, data=expr)
                demand.context(arm, value.typ)
                return value
            yes, no = self.branch(span), self.branch(span)
            yes_selected = selected and (test.result is _PENDING or bool(test.result))
            no_selected = selected and (test.result is _PENDING or not test.result)
            a = yield yes, args[1], yes_selected, indices
            arms = (test, a)
            if len(args) > 2:
                b = yield no, args[2], no_selected, indices
                arms += (b,)
            for branch, other in ((yes, no), (no, yes)):
                for slot, new in branch.local.items():
                    budget.step(span)
                    if branch is no and slot in yes.local:
                        continue
                    alternate = other.local.get(slot)
                    if alternate is None:
                        alternate = self.read(slot, span)
                    choices = (new, alternate) if branch is yes else (alternate, new)
                    self.write(slot, demand.make(span, "if", (test, *choices), raw=new.typ,
                                                 name=new.name, fixed=True), span)
            if raw in _PENDING_TYPES:
                raw = demand.make(span, "selected-type", arms)
            value = demand.make(span, "if", arms, raw=raw, data=expr)
            if value.typ is not None:
                for arm in arms[1:]:
                    demand.context(arm, value.typ)
            return value
        if op in ("and", "or"):
            return (yield from self._logical(expr, selected, indices))
        if op == "let":
            initializers = []
            budget.step(span, len(data))
            for arg in args[:-1]:
                initializers.append((yield self, arg, selected, indices))
            for slot, value, (name, binder) in zip(data, initializers, expr.local_names):
                alias = demand.make(binder, "read", (value,), raw=value.typ, name=name, fixed=True)
                self.write(slot, alias, span)
            body = yield self, args[-1], selected, indices
            for slot in data:
                budget.step(span)
                del self.local[slot]
            value = demand.make(span, "seq", (*initializers, body),
                                raw=body.raw if raw in _PENDING_TYPES else raw, data=expr)
            demand.context(body, value.typ)
            return value
        if op == "dotimes":
            slot, count = data
            results = []
            for index in range(count):
                budget.step(span, 2 + len(indices))
                budget.reserve(span, 1 + len(indices))
                iteration = demand.make(span, "ready", raw=Scalar.I32, result=index)
                self.write(slot, iteration, span)
                results.append((yield self, args[0], selected, (*indices, index)))
                del self.local[slot]
            return demand.make(span, "seq", tuple(results))
        children = []
        for arg in args:
            children.append((yield self, arg, selected, indices))
        children = tuple(children)
        if op == "seq":
            value = demand.make(span, op, children, raw=children[-1].raw if raw in _PENDING_TYPES else raw,
                                data=expr)
            if value.typ is not None:
                demand.context(children[-1], value.typ)
            return value
        if op in ("arithmetic", "compare"):
            operands = raw if op == "arithmetic" else data[1]
            if operands in _PENDING_TYPES:
                operands = demand.make(span, "operand-type", children)
            value = demand.make(span, "scalar", children, raw=operands if op == "arithmetic" else raw,
                                data=expr)
            if op == "arithmetic":
                operand_type = value.typ
            elif isinstance(operands, _Value):
                operand_type = demand.make(span, "context-only", raw=operands).typ
            else:
                operand_type = operands
            for arg in children:
                demand.context(arg, operand_type)
            return value
        return demand.make(span, "scalar", children, raw=raw, data=expr)

    def _logical(self, expr, selected, indices):
        # Each operand sees the versions reached if all earlier ones continue.
        # Incremental prefixes share operand results and gate only actual writes.
        span, op = expr.span, expr.op
        demand, budget = self.demand, self.demand.budget
        running = self.branch(span)
        results = []
        prefix, start = None, 0
        for arg in expr.args:
            branch = running.branch(arg.span)
            result = yield branch, arg, selected, indices
            if branch.local and results:
                budget.step(span, len(results) - start)
                preceding = tuple(results[start:])
                if prefix is not None:
                    preceding = (prefix, *preceding)
                prefix = demand.make(span, op, preceding, raw=Scalar.BOOL)
                start = len(results)
            for slot, new in branch.local.items():
                running.write(slot, new, span)
                if prefix is not None:
                    old = self.read(slot, span)
                    arms = (new, old) if op == "and" else (old, new)
                    new = demand.make(span, "if", (prefix, *arms), raw=new.typ, name=new.name, fixed=True)
                self.write(slot, new, span)
            results.append(result)
            if arg.op in ("literal", "const") and arg.data.value == int(op == "or"):
                break
        return demand.make(span, op, tuple(results), raw=Scalar.BOOL)
