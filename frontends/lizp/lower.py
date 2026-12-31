"""Resolve and lower the expanded scalar language to typed stack IR."""
from collections import ChainMap
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Mapping

from tools.bvm_package import (
    LOCAL, MAX_LOCATION_DEPTH, PERSISTENT, Place, READ, RW, Representation, WRITE, places_overlap,
)

from . import facts as _facts
from . import static_eval
from .ir import (
    Behavior, Effects, Enter, Entry, FormatCall, Instruction, Lowered, Native, ObjectCall,
    Op, Profile, Slot, TextCall, TextEnter,
)
from .macros import Expander, head, sym
from .reader import Diagnostic, Fresh, FreshIdentity, Limits, ListNode, Literal, Span, Symbol, read
from .resolve import (
    CORE, DEFERRED_TYPES, LIMITS, RESERVED_NAMES, TYPE_NAMES, Catalog, EntryBinding,
    FileScope, FixtureExports, FixtureInterface, builtin, valid_id,
)
from .scalar import (
    ARITHMETIC, COMPARISONS, DEFAULT_INTEGER_TYPE, INTEGER_TYPES, Cell, Scalar,
    check_divisor, integer_binary, integer_cast, literal, literal_types, representable_integer_types,
)


_SCALARS = frozenset(Scalar)
_RESULTS = _SCALARS | {None}
_DEPTH = 128
_INLINE_DEPTH = 32
_WORK = 100_000


class _Annotation(Enum):
    INFER = auto()


_INFER = _Annotation.INFER


class _Type:
    """Equality constraints for this four-result language, not numeric promotion."""

    def __init__(self, choices=_RESULTS, *, representable=None, parameter=False):
        self.parent = self
        self.rank = 0
        self.choices = choices
        self.representable = representable
        self.parameter = parameter

    def root(self):
        node = self
        while node.parent is not node:
            node.parent = node.parent.parent
            node = node.parent
        return node

    @staticmethod
    def _describe(choices):
        return "/".join(sorted(t.value if t else "type.void" for t in choices))

    def require(self, allowed, span):
        root = self.root()
        choices = root.choices & allowed
        if not choices:
            raise Diagnostic(f"type mismatch: expected {self._describe(allowed)}, "
                             f"got {self._describe(root.choices)}", span)
        root.choices = choices

    def equal(self, other, span):
        a, b = self.root(), other.root()
        if a is b:
            return
        self.require(b.choices, span)
        choices = a.choices
        if a.rank < b.rank:
            a, b = b, a
        b.parent = a
        a.choices = choices
        if a.representable is None:
            a.representable = b.representable
        elif b.representable is not None:
            a.representable &= b.representable
        a.parameter |= b.parameter
        if a.rank == b.rank:
            a.rank += 1

    def default(self):
        root = self.root()
        if root.representable is not None and not root.parameter and DEFAULT_INTEGER_TYPE in root.choices:
            root.choices = frozenset((DEFAULT_INTEGER_TYPE,))

    def concrete(self, span):
        self.default()
        root = self.root()
        choices = root.choices
        if len(choices) > 1 and root.parameter and root.representable is not None:
            # A parameter has no literal default. A literal that fits only one
            # signedness is evidence about it, regardless of operand order.
            choices &= root.representable
            if not choices:
                raise Diagnostic("no parameter type can represent all linked integer literals", span)
        if len(choices) != 1:
            raise Diagnostic("ambiguous type; add a parameter or :returns annotation", span)
        root.choices = choices
        return next(iter(choices))


def _fixed(typ):
    return _Type(frozenset((typ,)))


@dataclass(eq=False)
class _Binding:
    name: str | FreshIdentity
    type: _Type
    span: Span
    read_only: bool = False


@dataclass(frozen=True)
class _Selection:
    place: Place
    child: str | None
    rights: int
    extent: int = 0  # Unselected array, not a scalar or object operand.
    enter: "_Expr | None" = None  # Pending check for a direct aref expression.


@dataclass(frozen=True)
class _Borrow:
    selection: _Selection
    span: Span


@dataclass(eq=False)
class _Text:
    value: bytes | int  # Literal bytes or a private buffer size including NUL.
    span: Span


_TEXT_FORMS = {"make-string-buffer", "format"}


def _ascii_literal(node, span):
    if not isinstance(node, Literal) or type(node.value) is not str:
        raise Diagnostic("expected an ASCII string literal", span)
    if not node.value.isascii() or "\0" in node.value:
        raise Diagnostic("runtime text must be ASCII without NUL", node.span)
    return node.value.encode("ascii")


def _format_chunks(node, span):
    template = _ascii_literal(node, span)
    chunks = [bytearray()]
    at = 0
    while at < len(template):
        byte = template[at]
        at += 1
        if byte != ord("~"):
            chunks[-1].append(byte)
        elif template[at:at + 1] == b"~":
            chunks[-1].append(byte)
            at += 1
        elif template[at:at + 1] == b"a":
            chunks.append(bytearray())
            at += 1
        else:
            raise Diagnostic("format directives must be ~a or ~~", node.span)
    return tuple(map(bytes, chunks))


@dataclass(frozen=True)
class _Owned:
    root: Place
    source: Place | None
    fields: tuple[Place, ...]


@dataclass
class _Expr:
    op: str
    type: _Type
    span: Span
    args: tuple["_Expr", ...] = ()
    data: object = None
    known: int | None = None
    pure: bool = False
    concrete: Scalar | None = None


@dataclass
class _Routine:
    params: tuple[_Binding, ...]
    annotation: Scalar | None | _Annotation
    forms: tuple
    span: Span
    body: _Expr | None = None
    active: bool = False


def _record_local(node, binding) -> None:
    recorder = _facts.active()
    if recorder is not None and isinstance(node, Symbol):
        recorder.reference(node.span, "local", node.name, binding.span)


def _record_export(span, export) -> None:
    recorder = _facts.active()
    if recorder is None:
        return
    if isinstance(export, Native):
        fact = recorder.natives.get(export.name)
        recorder.reference(span, "native", export.name, fact.name_span if fact else None)
    else:
        target = export.span if isinstance(export, static_eval.ConstantExport) else None
        recorder.reference(span, "constant", export.name, target,
                           f"{export.cell.type.value.removeprefix('type.')} = {export.cell.value}")


def _record_scope(filename, scope, expander) -> None:
    recorder = _facts.active()
    if recorder is None:
        return
    recorder.scopes[filename] = _facts.ScopeFact(
        set(scope.imports), dict(scope.aliases), dict(scope.alias_spans),
        {short: tuple(sorted(names)) for short, names in scope.exposed.items()})
    for name, span in expander.macro_definitions():
        recorder.macros.setdefault(name, span)


def _span(node, enclosing=None):
    # The expander does not walk declaration metadata. A diagnostic there
    # still has the enclosing expansion's provenance.
    span = node.span
    return span.in_expansion(enclosing.trace) if enclosing is not None else span


def _local_name(node, enclosing=None) -> str | FreshIdentity:
    if isinstance(node, Fresh):
        return node.identity
    if (isinstance(node, Symbol) and "." not in node.name and
            not node.name.startswith(("&", ":")) and
            node.name not in RESERVED_NAMES):
        return node.name
    raise Diagnostic("expected an unqualified non-reserved binding name", _span(node, enclosing))


def _decl_name(node, enclosing=None) -> str:
    name = _local_name(node, enclosing)
    if isinstance(name, FreshIdentity):
        raise Diagnostic("expected a source identifier for declaration", _span(node, enclosing))
    return name


def split_behavior_constants(forms):
    """Keep literal declarations ahead of all behaviors, even before selection."""
    constants, remaining = [], []
    seen_behavior = False
    for form in forms:
        op = head(form)
        if op == "defconst":
            if seen_behavior:
                raise Diagnostic("defconst must precede all behavior declarations", form.span)
            # lower_forms may receive a tree already passed through expansion.
            # A rewritten initializer can have provenance even when the outer
            # declaration does not; do not accept that tree as literal syntax.
            pending = [form]
            while pending:
                node = pending.pop()
                if node.span.trace:
                    raise Diagnostic("defconst requires unexpanded reader syntax", node.span)
                if isinstance(node, ListNode):
                    pending.extend(reversed(node.items))
            constants.append(form)
        else:
            seen_behavior |= op == "behavior"
            remaining.append(form)
    return constants, remaining


def _type_name(node, enclosing, package_label):
    span = _span(node, enclosing)
    if isinstance(node, Symbol):
        key = builtin(node.name)
        if key in TYPE_NAMES:
            return TYPE_NAMES[key]
        if key and key.split(".")[0] in DEFERRED_TYPES:
            raise Diagnostic(f"type {node.name} is unsupported in {package_label}", span)
    raise Diagnostic(f"expected {package_label} type: bool, i32, u32, or void result", span)


def _routine(params, forms, span, package_label, *, read_only=False):
    params_span = _span(params, span)
    if not isinstance(params, ListNode):
        raise Diagnostic("expected a parameter list", params_span)
    if len(params.items) > 255:
        raise Diagnostic("too many parameters (limit 255)", params_span)
    bindings = {}
    for row in params.items:
        row_span = _span(row, params_span)
        if isinstance(row, ListNode):
            if len(row.items) != 2:
                raise Diagnostic("expected (parameter type)", row_span)
            node, annotation = row.items
            typ = _type_name(annotation, row_span, package_label)
            if typ is None:
                raise Diagnostic("void is not a parameter type", _span(annotation, row_span))
            inferred = _fixed(typ)
        else:
            node, inferred = row, _Type(_SCALARS, parameter=True)
        name = _local_name(node, row_span)
        name_span = _span(node, row_span)
        if name in bindings:
            raise Diagnostic("duplicate parameter", name_span)
        bindings[name] = _Binding(name, inferred, name_span, read_only)
    annotation = _INFER
    if forms and sym(forms[0], ":returns"):
        if len(forms) < 2:
            raise Diagnostic("missing :returns type", _span(forms[0], span))
        annotation, forms = _type_name(forms[1], span, package_label), forms[2:]
    return _Routine(tuple(bindings.values()), annotation, forms, span)


class _Compiler:
    def __init__(self, scope, interface, warnings, constants):
        self.scope = scope
        self.interface = interface
        self.lifetimes = interface.locations if interface.locations and interface.locations.lifetime else None
        self.indexed = self.lifetimes is not None and self.lifetimes.indexed
        self.text = self.indexed and self.lifetimes.text
        self.package_label = (f"package v{interface.locations.package_version}" if interface.locations else
                              "package v3" if interface.argument_slots else "package v1")
        self.warnings = warnings
        self.constants: Mapping[str, static_eval.ConstantExport] = constants
        self.state: dict[str, _Binding | _Borrow] = {}
        self.state_names: set[str] = set()
        self.functions: dict[str, _Routine] = {}
        self.slots: list[Slot] = []
        self.state_indices: dict[_Binding, int] = {}
        self.argument_indices: dict[_Binding, int] = {}
        self.depth = 0
        self.emitted = 0
        self.lowering_work = 0
        self.owned_id = 0  # Symbolic site identities, assigned physical slots during emission.
        self.persistent_registers: dict[int, int] = {}
        self.native_defaults: list[tuple[Place, Cell]] = []
        self.scope_depth = 0
        self.selection_slots = 0
        self.selection_id = 0
        self.text_scopes = 0

    def behavior(self, form):
        defaults, named, implicit, variables = None, {}, [], []
        names = set()
        for decl in form.items[2:]:
            op = head(decl)
            if op == "on":
                raise Diagnostic(f"event entries and structured fields are unsupported in "
                                 f"{self.package_label}", decl.span)
            if op in ("defvar", "defun", "defentry"):
                if len(decl.items) < 3:
                    raise Diagnostic(f"malformed {op} declaration", decl.span)
                name = _decl_name(decl.items[1], decl.span)
                if self.interface.locations and op == "defun" and name == "field":
                    raise Diagnostic("field is a reserved native location form", decl.items[1].span)
                if self.indexed and op == "defun" and name in ("aref", "with-slots"):
                    raise Diagnostic(f"{name} is a reserved indexed location form", decl.items[1].span)
                if self.text and op == "defun" and name in _TEXT_FORMS:
                    raise Diagnostic(f"{name} is a reserved ASCII text form", decl.items[1].span)
                if op == "defun" and self._own_form(name):
                    raise Diagnostic(f"{name} is a reserved native lifetime form", decl.items[1].span)
                if name in names:
                    raise Diagnostic(f"duplicate behavior declaration: {name}",
                                     _span(decl.items[1], decl.span))
                names.add(name)
                if op == "defvar":
                    self.state_names.add(name)
                    variables.append((name, decl))
                else:
                    table = self.functions if op == "defun" else named
                    table[name] = _routine(decl.items[2], decl.items[3:], decl.span, self.package_label,
                                           read_only=op == "defentry" and
                                           self.interface.argument_slots)
            elif op == "defentry-default":
                if defaults is not None:
                    raise Diagnostic("duplicate default entry", decl.span)
                if len(decl.items) < 2:
                    raise Diagnostic("expected default entry parameter list", decl.span)
                defaults = _routine(decl.items[1], decl.items[2:], decl.span, self.package_label)
                if defaults.params:
                    raise Diagnostic("default entry cannot take arguments", decl.span)
            else:
                implicit.append(decl)
        if implicit:
            if defaults is not None:
                raise Diagnostic("cannot mix explicit and implicit default entries", implicit[0].span)
            # The implicit routine encloses every expression in the behavior.
            # A sibling's expansion frames are not part of that scope.
            defaults = _Routine((), _INFER, tuple(implicit), form.span)
        routines = {**named, **({None: defaults} if defaults is not None else {})}
        if not routines:
            raise Diagnostic("behavior has no entries", form.span)
        bindings = {entry.name: entry for entry in self.interface.entries}
        missing = routines.keys() - bindings.keys()
        extra = bindings.keys() - routines.keys()
        if missing or extra:
            show = lambda names: ", ".join(sorted(n if n is not None else "<default>" for n in names))
            raise Diagnostic(f"fixture entry bindings differ: missing [{show(missing)}], "
                             f"extra [{show(extra)}]", form.span)
        if self.interface.argument_slots:
            if len(named) != 1 or defaults is not None:
                raise Diagnostic("argument slots require one named body", form.span)
            for param in next(iter(named.values())).params:
                typ = param.type.concrete(param.span)
                self.argument_indices[param] = self.slot(Cell(typ, 0), None, param.span)
        for name, decl in variables:
            self._state_slot(name, decl)
        # Validate private definitions even when they are never called.
        for routine in self.functions.values():
            self._check_routine(routine, routine.span)
        entries, imports = [], {}
        roots = {node.name: _Borrow(
            _Selection(Place(param.wire.authority_id, (), Representation.OBJECT),
                       param.type_name, param.wire.rights), node.span)
                 for node, param in self.interface.object_names}
        for binding in sorted(self.interface.entries, key=lambda e: e.id):
            routine = routines[binding.name]
            self._check_routine(routine, routine.span, roots)
            emitter = _Emitter(self, binding)
            entries.append(emitter.entry(routine))
            imports.update(emitter.imports)
        return Behavior(self.interface.behavior, self.interface.id, tuple(entries),
                        tuple(self.slots), tuple(imports[key] for key in sorted(imports)),
                        tuple(self.native_defaults), tuple(sorted(self.persistent_registers.items())),
                        self.scope_depth, self.selection_slots, self.text_scopes)

    def _state_slot(self, name, decl):
        args = decl.items
        if len(args) not in (3, 5) or (len(args) == 5 and not sym(args[3], ":type")):
            raise Diagnostic("expected (defvar name initializer [:type type])", decl.span)
        if self._own_form(head(args[2])):
            selection, value = self._owned(args[2], ChainMap(), decl.span, persistent=True)
            if len(args) == 5 and not sym(args[4], selection.child):
                raise Diagnostic(f"native initializer requires :type {selection.child}", args[4].span)
            self._finish(value)
            for place, expr in zip(value.data.fields, value.args):
                if not expr.pure or expr.known is None:
                    raise Diagnostic("persistent native defaults must be constant scalars", expr.span)
                self.native_defaults.append((place, Cell(expr.concrete, expr.known)))
            self.state[name] = _Borrow(selection, _span(args[1], decl.span))
            return
        allowed = _SCALARS
        if len(args) == 5:
            typ = _type_name(args[4], decl.span, self.package_label)
            if typ is None:
                raise Diagnostic("void is not a persistent cell type", _span(args[4], decl.span))
            allowed = frozenset((typ,))
        expr = self._expr(args[2], ChainMap(), initializer=True, enclosing=decl.span)
        expr.type.require(allowed, expr.span)
        self._finish(expr)
        if not expr.pure or expr.known is None:
            raise Diagnostic("persistent initializer must be a constant scalar expression", expr.span)
        binding = _Binding(name, _fixed(expr.concrete), _span(args[1], decl.span))
        self.state[name] = binding
        self.state_indices[binding] = self.slot(Cell(expr.concrete, expr.known), name, decl.span)

    def slot(self, cell, name, span):
        if len(self.slots) >= 65535:
            raise Diagnostic(f"{self.package_label} slot count exceeded", span)
        self.slots.append(Slot(cell, name, span))
        return len(self.slots) - 1

    def _check_routine(self, routine, span, roots=None):
        if routine.body is not None:
            return
        if routine.active:
            raise Diagnostic("recursive defun calls are not supported", span)
        routine.active = True
        env = ChainMap({**(roots or {}), **{b.name: b for b in routine.params}}, self.state)
        expr = self._seq(routine.forms, env, routine.span, routine.annotation is None, False)
        if routine.annotation is not _INFER:
            expr.type.require(frozenset((routine.annotation,)), expr.span)
        # Resolve parameters before defaulting any literals that depend on them.
        for param in routine.params:
            param.type.concrete(param.span)
        self._finish(expr)
        routine.body = expr
        routine.active = False

    def _seq(self, forms, env, span, discard, initializer):
        children = tuple(self._expr(form, env, discard or i + 1 < len(forms), initializer, span)
                         for i, form in enumerate(forms))
        typ = children[-1].type if children and not discard else _fixed(None)
        return _Expr("seq", typ, span, children)

    def _expr(self, node, env, discard=False, initializer=False, enclosing=None):
        span = _span(node, enclosing)
        self.depth += 1
        if self.depth > _DEPTH:
            raise Diagnostic("scalar expression/declaration depth limit exceeded", span)
        try:
            expr = self._expression(node, env, discard, initializer, span)
        finally:
            self.depth -= 1
        if discard and expr.op not in ("seq", "let", "if"):
            return _Expr("discard", _fixed(None), expr.span, (expr,))
        return expr

    def _select(self, node, env, span, *, required=False, allow_index=True):
        if self.interface.locations is None:
            return None
        members, origin = [], node
        while head(origin) == "field":
            if len(origin.items) != 3:
                raise Diagnostic("expected (field object member)", _span(origin, span))
            members.append(origin.items[2])
            if len(members) > MAX_LOCATION_DEPTH:
                raise Diagnostic(f"field path exceeds depth {MAX_LOCATION_DEPTH}", _span(node, span))
            origin = origin.items[1]
        if self.indexed and head(origin) == "aref":
            if not allow_index:
                raise Diagnostic("a native path can select only one array edge", _span(origin, span))
            selection = self._aref(origin, env, _span(origin, span))
        else:
            name = (origin.name if isinstance(origin, Symbol) else
                    origin.identity if isinstance(origin, Fresh) else None)
            borrow = env.get(name)
            if not isinstance(borrow, _Borrow):
                if required or members:
                    label = "a native object binding or lexical alias" if self.lifetimes else \
                            "a borrowed object or lexical alias"
                    raise Diagnostic(f"field origin must be {label}", _span(origin, span))
                return None
            _record_local(origin, borrow)
            selection = borrow.selection
        for member_node in reversed(members):
            selection = self._member(selection, member_node, span)
        return selection

    def _member(self, selection, member_node, span):
        where = _span(member_node, span)
        if selection.extent:
            raise Diagnostic("native array requires aref before member selection", where)
        if selection.child is None:
            raise Diagnostic("scalar field cannot have a member", where)
        typ = self.interface.locations.types[selection.child]
        member = typ.members.get(member_node.name) if isinstance(member_node, Symbol) else None
        if member is None:
            raise Diagnostic(f"unknown member of {selection.child}", where)
        path = selection.place.path
        if len(path) == MAX_LOCATION_DEPTH:
            raise Diagnostic(f"field path exceeds depth {MAX_LOCATION_DEPTH}", where)
        child_id = self.interface.locations.types[member.child].id if member.child else 0
        place = replace(selection.place, path=(*path, (member.id, child_id)),
                        representation=member.representation)
        return _Selection(place, member.child, selection.rights & member.rights,
                          member.extent, selection.enter)

    def _aref(self, node, env, span):
        if len(node.items) != 3:
            raise Diagnostic("expected (aref native-array index)", span)
        array = self._select(node.items[1], env, span, required=True, allow_index=False)
        if not array.extent:
            raise Diagnostic("aref requires a declared native array member", node.items[1].span)
        if array.place.selection:
            raise Diagnostic("a native path can select only one array edge", node.items[1].span)
        if not array.rights:
            raise Diagnostic("array path has no effective access rights", node.items[1].span)
        index = self._expr(node.items[2], env, enclosing=span)
        index.type.require(frozenset((Scalar.U32,)), index.span)
        self.selection_id += 1
        place = replace(array.place, selection=-self.selection_id,
                        array_step=len(array.place.path), extent=array.extent)
        return replace(array, place=place, extent=0,
                       enter=_Expr("select", _fixed(None), span, (index,), place))

    @staticmethod
    def _using_selection(selection, body):
        if selection.enter is None:
            return body
        return _Expr("selected", body.type, body.span, (selection.enter, body))

    def _with_slots(self, args, env, span, discard):
        if len(args) < 2 or not isinstance(args[0], ListNode):
            raise Diagnostic("expected (with-slots (name (alias member) ...) object body ...)", span)
        obj = self._select(args[1], env, span, required=True)
        if obj.extent or obj.child is None:
            raise Diagnostic("with-slots requires a native record", args[1].span)
        bindings = {}
        for row in args[0].items:
            if isinstance(row, ListNode):
                if len(row.items) != 2:
                    raise Diagnostic("expected (alias member) in with-slots", _span(row, span))
                alias, member = row.items
            else:
                alias = member = row
            name = _local_name(alias, span)
            if name in bindings:
                raise Diagnostic("duplicate with-slots binding", _span(alias, span))
            selected = self._member(replace(obj, enter=None), member, span)
            bindings[name] = _Borrow(selected, _span(alias, span))
        body = self._seq(args[2:], env.new_child(bindings), span, discard, False)
        return self._using_selection(obj, body)

    def _own_form(self, op):
        return self.lifetimes is not None and op is not None and (
            op == "copy-structure" or (op.startswith("make-") and op[5:] in self.lifetimes.types))

    def _owned(self, node, env, span, *, persistent=False):
        where = _span(node, span)
        op, args = head(node), node.items[1:]
        source = None
        if op == "copy-structure":
            if persistent:
                raise Diagnostic("persistent native state cannot copy an invocation object", where)
            if len(args) != 1:
                raise Diagnostic("copy-structure requires one native object", where)
            selection = self._select(args[0], env, where, required=True)
            if selection.child is None or selection.extent:
                raise Diagnostic("copy-structure requires a native structure, not a scalar field", where)
            if selection.enter is not None:
                raise Diagnostic("bind the indexed record before copying it", where)
            if not selection.rights & READ:
                raise Diagnostic("copy-structure requires a readable object path", where)
            name, source = selection.child, selection.place
        else:
            name = op[5:]
        typ = self.lifetimes.types[name]
        if typ.value is None or (source is not None and typ.value != "copy"):
            raise Diagnostic(f"{name} lacks a reviewed {'copy' if source else 'construction'} grant", where)
        if persistent:
            index = self.persistent_registers.get(typ.id, 0)
            self.persistent_registers[typ.id] = index + 1
        else:
            self.owned_id += 1
            index = -self.owned_id
        root = Place(typ.id, (), Representation.OBJECT, PERSISTENT if persistent else LOCAL, index)
        fields, values, seen = [], [], set()
        if source is None:
            if len(args) % 2:
                raise Diagnostic(f"{op} requires :member value pairs", where)
            for key, value in zip(args[::2], args[1::2]):
                ident = key.name[1:] if isinstance(key, Symbol) and key.name.startswith(":") else ""
                member = typ.members.get(ident)
                if member is None or member.child or member.extent or not member.rights & WRITE or ident in seen:
                    raise Diagnostic(f"expected a unique writable scalar member of {name}", _span(key, where))
                seen.add(ident)
                place = replace(root, path=((member.id, 0),), representation=member.representation)
                expr = self._expr(value, env, initializer=persistent, enclosing=where)
                expr.type.require(frozenset((Scalar[member.representation.scalar_type.name],)), expr.span)
                fields.append(place)
                values.append(expr)
        return (_Selection(root, name, RW),
                _Expr("own", _fixed(None), where, tuple(values), _Owned(root, source, tuple(fields))))

    @staticmethod
    def _read_place(selection, span):
        if selection.extent:
            raise Diagnostic("native arrays require aref; they are not scalar values", span)
        if selection.child is not None:
            raise Diagnostic("borrowed objects are not scalar values; select a field", span)
        if not selection.rights & READ:
            raise Diagnostic("cannot read through a write-only native field path", span)
        typ = Scalar[selection.place.representation.scalar_type.name]
        return _Compiler._using_selection(
            selection, _Expr("load-place", _fixed(typ), span, data=selection.place))

    def _write_place(self, selection, target, node, lower_value, span, discard):
        if selection.child is not None or selection.extent:
            raise Diagnostic("cannot assign to a borrowed aggregate", target)
        if not selection.rights & WRITE:
            raise Diagnostic("cannot store through a read-only native field path", target)
        typ = Scalar[selection.place.representation.scalar_type.name]
        value = lower_value(node)
        value.type.require(frozenset((typ,)), value.span)
        return self._using_selection(selection, _Expr(
            "store-place", _fixed(None if self.indexed and discard else typ), span,
            (value,), (selection.place, target)))

    def _text_operand(self, node, env, span):
        if isinstance(node, Literal) and type(node.value) is str:
            return _Text(_ascii_literal(node, span), node.span)
        name = node.name if isinstance(node, Symbol) else node.identity if isinstance(node, Fresh) else None
        binding = env.get(name)
        if not isinstance(binding, _Text):
            raise Diagnostic("expected an ASCII literal or lexical text binding", _span(node, span))
        _record_local(node, binding)
        return binding

    def _expression(self, node, env, discard, initializer, span):
        if isinstance(node, Literal):
            if type(node.value) is str:
                raise Diagnostic("text is not a scalar value", span)
            choices = literal_types(node.value)
            representable = representable_integer_types(node.value) if choices == INTEGER_TYPES else None
            return _Expr("literal", _Type(choices, representable=representable), span, data=node.value)
        if isinstance(node, (Symbol, Fresh)):
            name = node.name if isinstance(node, Symbol) else node.identity
            if isinstance(name, str) and name.startswith("&"):
                raise Diagnostic(f"runtime references/handles are unsupported in {self.package_label}",
                                 span)
            if initializer and name in self.state_names and name not in env:
                raise Diagnostic("state reads are not allowed in a persistent initializer", span)
            if name in env:
                binding = env[name]
                _record_local(node, binding)
                if isinstance(binding, _Borrow):
                    return self._read_place(binding.selection, span)
                if isinstance(binding, _Text):
                    raise Diagnostic("text is not a scalar value", span)
                return _Expr("load", binding.type, span, data=binding)
            if isinstance(name, FreshIdentity):
                raise Diagnostic("unbound fresh identifier", span)
            key = builtin(name)
            if key in LIMITS:
                cell = LIMITS[key].cell
            elif key is not None:
                raise Diagnostic(f"not a supported scalar value: {name}", span)
            else:
                export = self.constants.get(name)
                if export is None:
                    export = self.scope.resolve(name, span)
                _record_export(node.span, export)
                if isinstance(export, Native):
                    raise Diagnostic(f"native export is not a scalar value: {export.name}", span)
                cell = export.cell
            return _Expr("constant", _fixed(cell.type), span, data=cell.value)
        op, args = head(node), node.items[1:]

        def arity(count):
            if len(args) != count:
                raise Diagnostic(f"{op} expects {count} operand(s)", span)

        def child(arg, effect=False):
            return self._expr(arg, env, effect, initializer, span)

        if op is None:
            raise Diagnostic("expected scalar expression or named call", span)
        if self.text and op == "make-string-buffer":
            raise Diagnostic("make-string-buffer requires an owning let binding", span)
        if self.text and op == "format":
            if initializer or len(args) < 2:
                raise Diagnostic("expected (format buffer \"template\" arguments ...)", span)
            target = self._text_operand(args[0], env, span)
            if type(target.value) is not int:
                raise Diagnostic("format requires a mutable string buffer", _span(args[0], span))
            chunks = _format_chunks(args[1], _span(args[1], span))
            if len(chunks) - 1 != len(args) - 2 or len(args) - 2 > 255:
                raise Diagnostic("format requires a matching operand for each ~a, at most 255", span)
            values = tuple(child(arg) for arg in args[2:])
            for value in values:
                value.type.require(INTEGER_TYPES, value.span)
            return _Expr("format", _fixed(Scalar.BOOL), span, values, (target, chunks))
        if self._own_form(op):
            raise Diagnostic("native constructors and copies require an owning let, defvar or native operand",
                             span)
        if (op == "field" and self.interface.locations is not None) or (op == "aref" and self.indexed):
            if initializer:
                raise Diagnostic("field access is not allowed in a persistent initializer", span)
            return self._read_place(self._select(node, env, span, required=True), span)
        if self.indexed and op == "with-slots":
            if initializer:
                raise Diagnostic("with-slots is not allowed in a persistent initializer", span)
            return self._with_slots(args, env, span, discard)
        if op == "progn":
            return self._seq(args, env, span, discard, initializer)
        if op == "let":
            if not args or not isinstance(args[0], ListNode):
                raise Diagnostic("expected (let ((name initializer) ...) body ...)", span)
            bindings, stored, values = {}, [], []
            for row in args[0].items:
                row_span = _span(row, span)
                if not isinstance(row, ListNode) or len(row.items) != 2:
                    raise Diagnostic("expected (name initializer) binding", row_span)
                name = _local_name(row.items[0], row_span)
                name_span = _span(row.items[0], row_span)
                if name in bindings:
                    raise Diagnostic("duplicate let binding", name_span)
                rhs = row.items[1]
                if self.text and not initializer and head(rhs) == "make-string-buffer":
                    if (len(rhs.items) != 2 or not isinstance(rhs.items[1], Literal) or
                            type(rhs.items[1].value) is not int or not 1 <= rhs.items[1].value <= 65535):
                        raise Diagnostic("make-string-buffer requires a literal capacity in 1..65535", rhs.span)
                    binding = _Text(rhs.items[1].value, name_span)
                    bindings[name] = binding
                    stored.append(None)
                    values.append(_Expr("text-enter", _fixed(None), rhs.span, data=binding))
                    continue
                if self.text and not initializer and isinstance(rhs, Literal) and type(rhs.value) is str:
                    bindings[name] = _Text(_ascii_literal(rhs, rhs.span), name_span)
                    continue
                if not initializer and self._own_form(head(row.items[1])):
                    selection, value = self._owned(row.items[1], env, row_span)
                    bindings[name] = _Borrow(selection, name_span)
                    stored.append(None)
                    values.append(value)
                    continue
                selection = (None if initializer else self._select(row.items[1], env, row_span))
                if selection is not None and (selection.child is not None or selection.extent):
                    bindings[name] = _Borrow(replace(selection, enter=None), name_span)
                    if selection.enter is not None:
                        stored.append(None)
                        values.append(selection.enter)
                    continue
                value = (self._read_place(selection, _span(row.items[1], row_span))
                         if selection is not None else child(row.items[1]))
                value.type.require(_SCALARS, value.span)
                value.type.default()  # fixed at declaration, not by subsequent reads
                binding = _Binding(name, value.type, name_span)
                bindings[name] = binding
                stored.append(binding)
                values.append(value)
            body = self._seq(args[1:], env.new_child(bindings), span, discard, initializer)
            return _Expr("let", body.type, span, (*values, body), tuple(stored))
        if op == "setf":
            arity(2)
            if initializer:
                raise Diagnostic("assignment is not allowed in a persistent initializer", span)
            if ((self.interface.locations is not None and head(args[0]) == "field") or
                    (self.indexed and head(args[0]) == "aref")):
                target = _span(args[0], span)
                selection = self._select(args[0], env, span, required=True)
                return self._write_place(selection, target, args[1], child, span, discard)
            name = _local_name(args[0], span)
            target_span = _span(args[0], span)
            if name not in env:
                if name in self.constants:
                    raise Diagnostic(f"cannot assign to immutable constant: {name}", target_span)
                raise Diagnostic("unknown assignment target", target_span)
            binding = env[name]
            _record_local(args[0], binding)
            if isinstance(binding, _Text):
                raise Diagnostic("cannot rebind text; use format on a mutable string buffer", target_span)
            if isinstance(binding, _Borrow):
                if self.indexed and binding.selection.child is None and not binding.selection.extent:
                    return self._write_place(binding.selection, target_span, args[1], child, span, discard)
                raise Diagnostic("cannot rebind a borrowed object", target_span)
            if binding.read_only:
                raise Diagnostic(f"cannot assign to read-only machine argument: {name}", target_span)
            value = child(args[1])
            value.type.equal(binding.type, value.span)
            return _Expr("setf", binding.type, span, (value,), (binding, target_span))
        if op == "if":
            if len(args) not in (2, 3):
                raise Diagnostic("if expects a test, then branch, and optional else", span)
            test = child(args[0])
            test.type.require(frozenset((Scalar.BOOL,)), test.span)
            if len(args) == 2:
                return _Expr("if", _fixed(None), span,
                             (test, child(args[1], True), _Expr("seq", _fixed(None), span)))
            yes, no = child(args[1], discard), child(args[2], discard)
            no.type.equal(yes.type, no.span)
            return _Expr("if", yes.type, span, (test, yes, no))
        if op in ("and", "or", "not"):
            if op == "not":
                arity(1)
            values = tuple(child(arg) for arg in args)
            for value in values:
                value.type.require(frozenset((Scalar.BOOL,)), value.span)
            return _Expr(op, _fixed(Scalar.BOOL), span, values)
        if op in ARITHMETIC or op in COMPARISONS:
            arity(2)
            left, right = (child(arg) for arg in args)
            left.type.require(INTEGER_TYPES, left.span)
            right.type.require(INTEGER_TYPES, right.span)
            right.type.equal(left.type, right.span)
            return _Expr("numeric", left.type if op in ARITHMETIC else _fixed(Scalar.BOOL),
                         span, (left, right), op)
        key = builtin(op)
        if key in ("i32", "u32"):
            arity(1)
            typ = TYPE_NAMES[key]
            if isinstance(args[0], Literal) and type(args[0].value) is int:
                # Direct casts of mathematical literals are allowed to truncate.
                return _Expr("cast-literal", _fixed(typ), span, data=args[0].value)
            value = child(args[0])
            value.type.require(INTEGER_TYPES, value.span)
            return _Expr("cast", _fixed(typ), span, (value,), key)
        if key is not None:
            raise Diagnostic(f"unsupported scalar operation or type: {op}", span)
        if op == "defconst":
            raise Diagnostic("defconst is allowed only as a direct top-level behavior constant", span)
        if op in CORE:
            raise Diagnostic(f"{op} is unsupported here in the scalar frontend", span)
        if op.startswith("&"):
            raise Diagnostic(f"runtime references/handles are unsupported in {self.package_label}",
                             span)
        if initializer:
            raise Diagnostic("calls are not allowed in a persistent initializer", span)
        if op in self.functions:
            function = self.functions[op]
            recorder = _facts.active()
            if recorder is not None:
                recorder.reference(node.items[0].span, "function", op, function.span)
            arity(len(function.params))
            self._check_routine(function, span)
            values = tuple(child(arg) for arg in args)
            for value, param in zip(values, function.params):
                value.type.require(param.type.root().choices, value.span)
            return _Expr("inline", _fixed(function.body.concrete), span, values, function)
        export = self.scope.resolve(op, span)
        _record_export(node.items[0].span, export)
        if not isinstance(export, Native):
            raise Diagnostic(f"fixture constant is not callable: {export.name}", span)
        if export.text_arg:
            arity(1)
            return _Expr("text-call", _fixed(export.result), span,
                         data=(export, self._text_operand(args[0], env, span)))
        if export.object_args:
            arity(len(export.args) + len(export.object_args))
            values, places, shape = [], [], []
            scalars = iter(export.args)
            objects = iter(export.object_args)
            expected = next(objects, None)
            for i, arg in enumerate(args):
                if expected is None or expected.position != i:
                    value = child(arg)
                    value.type.require(frozenset((next(scalars),)), value.span)
                    values.append(value)
                    shape.append(True)
                    continue
                if self._own_form(head(arg)):
                    selection, value = self._owned(arg, env, span)
                    values.append(value)
                    shape.append(False)
                else:
                    selection = self._select(arg, env, span, required=True)
                    if selection.enter is not None:
                        values.append(selection.enter)
                        shape.append(False)
                if (selection.child is None or selection.extent or
                    self.lifetimes.types[selection.child].id != expected.type_id or
                    selection.rights & expected.rights != expected.rights):
                    raise Diagnostic(f"native {export.name} object operand has wrong type or rights",
                                     _span(arg, span))
                if any((grant.rights == RW or expected.rights == RW) and
                       places_overlap(place, selection.place) for place, grant in
                       zip(places, export.object_args)):
                    raise Diagnostic("native object operands overlap with a writable view", _span(arg, span))
                places.append(selection.place)
                expected = next(objects, None)
            return _Expr("object-call", _fixed(export.result), span, tuple(values),
                         (ObjectCall(export, tuple(places)), tuple(shape)))
        arity(len(export.args))
        values = tuple(child(arg) for arg in args)
        for value, typ in zip(values, export.args):
            value.type.require(frozenset((typ,)), value.span)
        return _Expr("native", _fixed(export.result), span, values, export)

    def _finish(self, expr):
        for child in expr.args:
            self._finish(child)
        expr.concrete = typ = expr.type.concrete(expr.span)
        op, args = expr.op, expr.args
        expr.pure = op not in ("load", "setf", "load-place", "store-place", "native", "inline",
                              "own", "select", "object-call", "text-enter", "text-call", "format") and all(
            a.pure for a in args)
        if op == "literal":
            expr.known = literal(expr.data, expr.span, expected=typ).value
        elif op == "constant":
            expr.known = expr.data
        elif op in ("cast", "cast-literal"):
            if op == "cast-literal":
                result, warning = integer_cast(typ, expr.data, expr.span)
            else:
                result, warning = integer_cast(typ, args[0].known, expr.span, source=args[0].concrete)
            if warning is not None:
                self.warnings.append(warning)
            if result is not None:
                expr.known = result.value
        elif op == "numeric":
            left, right = args
            x, y, operator = left.known, right.known, expr.data
            if x is not None and y is not None:
                expr.known = integer_binary(operator, Cell(left.concrete, x), Cell(right.concrete, y),
                                            expr.span, right_span=right.span).value
            elif operator == "/" and y is not None:
                check_divisor(y, right.span)
        elif op == "not" and args[0].known is not None:
            expr.known = int(not args[0].known)
        elif op in ("and", "or"):
            stop = int(op == "or")
            # If an earlier operand short-circuits, it yields the same
            # absorbing value. Knowing the result does not make operands pure.
            if any(value.known == stop for value in args):
                expr.known = stop
            elif all(value.known is not None for value in args):
                expr.known = 1 - stop
        elif op == "if":
            test, yes, no = args
            if test.known is not None:
                expr.known = (yes if test.known else no).known
            elif yes.known == no.known:
                expr.known = yes.known
        elif op in ("let", "seq", "setf") and args:
            expr.known = args[-1].known
        if op == "own":
            for place, expr in zip(expr.data.fields, args):
                if place.representation is Representation.U16 and expr.known is not None and expr.known > 65535:
                    raise Diagnostic("native u16 default exceeds 65535", expr.span)


class _Emitter:
    def __init__(self, compiler: _Compiler, binding: EntryBinding):
        self.compiler = compiler
        self.binding = binding
        self.code: list[Instruction] = []
        self.imports: dict[int, Native] = {}
        self.labels = 0
        self.depth = 0
        self.inline: tuple[Span, ...] = ()
        self.live: dict[int, int] = {}
        self.local_counts: dict[int, int] = {}
        self.selections: dict[int, int] = {}
        self.text_live: dict[_Text, int] = {}
        self.text_count = self.text_top = 0
        self.assignment_temp: dict[Scalar, int] = {}

    def entry(self, routine):
        if self.compiler.interface.argument_slots:
            locals_ = self.compiler.argument_indices
        else:
            locals_ = self._locals(routine.params)
            # Legacy entry arguments already occupy the stack, bottom to top.
            for param in reversed(routine.params):
                self._emit(Op.STORE, param.span, locals_[param])
        self._expr(routine.body, ChainMap(locals_))
        self._emit(Op.HALT, routine.span)
        signature = tuple(param.type.concrete(param.span) for param in routine.params)
        return Entry(self.binding.name, self.binding.id, self.binding.profile,
                     signature, routine.body.concrete, tuple(self.code))

    def _locals(self, bindings):
        result = {}
        for binding in bindings:
            typ = binding.type.concrete(binding.span)
            assert typ is not None
            result[binding] = self.compiler.slot(Cell(typ, 0), None, binding.span)
        return result

    def _emit(self, op, span, operand=None):
        self.compiler.emitted += 1
        if self.compiler.emitted > _WORK:
            raise Diagnostic("scalar IR instruction limit exceeded", span)
        self.code.append(Instruction(op, operand, span, self.inline))

    def _label(self):
        label = self.labels
        self.labels += 1
        return label

    def _index(self, binding, locals_):
        if binding in self.compiler.state_indices:
            return self.compiler.state_indices[binding]
        # Only parameters and let-bindings with preceding stores are
        # published in locals_. Caller locals cannot enter a callee scope.
        assert binding in locals_, "private slot is not definitely initialized"
        return locals_[binding]

    def _place(self, place):
        if place.origin == LOCAL:
            place = replace(place, index=self.live[place.index])
        if place.selection:
            place = replace(place, selection=self.selections[place.selection])
        return place

    def _enter(self, expr, locals_):
        if expr.op == "text-enter":
            binding = expr.data
            cap = binding.value
            if cap > 65535 - self.text_top:
                raise Diagnostic("simultaneous string buffer storage exceeds 65535 bytes", expr.span)
            self.text_live[binding] = self.text_count
            self.text_count += 1
            self._emit(Op.ENTER, expr.span, TextEnter(self.text_top, cap))
            self.text_top += cap
            self.compiler.text_scopes = max(self.compiler.text_scopes, len(self.text_live))
            self._scope_peak()
            return binding
        if expr.op == "select":
            root = expr.data
            self._expr(expr.args[0], locals_)
            self.selections[root.selection] = len(self.selections) + 1
            self.compiler.selection_slots = max(self.compiler.selection_slots, len(self.selections))
            self._scope_peak()
            self._emit(Op.ENTER, expr.span, Enter(self._place(root)))
            return root
        plan = expr.data
        key, typ = plan.root.index, plan.root.authority_id
        index = self.local_counts.get(typ, 0)
        self.local_counts[typ] = index + 1
        self.live[key] = index
        self._scope_peak()
        self._emit(Op.ENTER, expr.span, Enter(self._place(plan.root),
                                             self._place(plan.source) if plan.source else None))
        for value, field in zip(expr.args, plan.fields):
            self._expr(value, locals_)
            self._emit(Op.STORE, value.span, self._place(field))
        return plan.root

    def _scope_peak(self):
        self.compiler.scope_depth = max(self.compiler.scope_depth,
                                        len(self.live) + len(self.selections) + len(self.text_live))

    def _leave(self, root, span):
        self._emit(Op.LEAVE, span)
        if isinstance(root, _Text):
            del self.text_live[root]
            self.text_top -= root.value
        elif root.selection:
            del self.selections[root.selection]
        else:
            del self.live[root.index]
            self.local_counts[root.authority_id] -= 1

    def _expr(self, expr, locals_):
        self.compiler.lowering_work += 1
        if self.compiler.lowering_work > _WORK:
            raise Diagnostic("scalar lowering work limit exceeded", expr.span)
        self.depth += 1
        if self.depth > _DEPTH:
            raise Diagnostic("scalar inlined expression depth limit exceeded", expr.span)
        try:
            self._expression(expr, locals_)
        finally:
            self.depth -= 1

    def _expression(self, expr, locals_):
        op, args, span, typ = expr.op, expr.args, expr.span, expr.concrete
        if typ is not None and expr.known is not None and expr.pure:
            self._emit(Op.PUSH, span, Cell(typ, expr.known))
        elif op == "seq":
            for child in args:
                self._expr(child, locals_)
        elif op == "discard":
            self._expr(args[0], locals_)
            if args[0].concrete is not None:
                self._emit(Op.DROP, span)
        elif op == "load":
            self._emit(Op.LOAD, span, self._index(expr.data, locals_))
        elif op == "load-place":
            self._emit(Op.LOAD, span, self._place(expr.data))
        elif op == "store-place":
            self._expr(args[0], locals_)
            place, target = expr.data
            place = self._place(place)
            if self.compiler.indexed and typ is not None:
                # Preserve the assigned scalar without requiring read authority
                # on the destination. No nested work remains before its reuse.
                if typ not in self.assignment_temp:
                    self.assignment_temp[typ] = self.compiler.slot(Cell(typ, 0), None, target)
                temp = self.assignment_temp[typ]
                self._emit(Op.STORE, target, temp)
                self._emit(Op.LOAD, target, temp)
            self._emit(Op.STORE, target, place)
            if typ is not None:
                self._emit(Op.LOAD, target, temp if self.compiler.indexed else place)
        elif op == "setf":
            self._expr(args[0], locals_)
            binding, target_span = expr.data
            slot = self._index(binding, locals_)
            self._emit(Op.STORE, target_span, slot)
            self._emit(Op.LOAD, target_span, slot)
        elif op == "selected":
            root = self._enter(args[0], locals_)
            self._expr(args[1], locals_)
            self._leave(root, span)
        elif op == "let":
            new = self._locals(b for b in expr.data if b is not None)
            entered = []
            # Per initializer, the RHS sees only the *outer* environment.
            for value, binding in zip(args[:-1], expr.data):
                if binding is None:
                    entered.append(self._enter(value, locals_))
                else:
                    self._expr(value, locals_)
                    self._emit(Op.STORE, binding.span, new[binding])
            self._expr(args[-1], locals_.new_child(new))
            for root in reversed(entered):
                self._leave(root, span)
        elif op == "inline":
            if len(self.inline) >= _INLINE_DEPTH:
                raise Diagnostic("defun inline depth limit exceeded", span)
            routine = expr.data
            new = self._locals(routine.params)
            # Don't substitute expressions. Evaluate once (even if unused),
            # in caller scope, and store before executing any callee code.
            for value, slot in zip(args, new.values()):
                self._expr(value, locals_)
                self._emit(Op.STORE, value.span, slot)
            previous = self.inline
            self.inline = (*previous, span)
            try:
                self._expr(routine.body, ChainMap(new))
            finally:
                self.inline = previous
        elif op == "if":
            no, end = self._label(), self._label()
            self._expr(args[0], locals_)
            self._emit(Op.JZ, span, no)
            self._expr(args[1], locals_)
            self._emit(Op.JMP, span, end)
            self._emit(Op.LABEL, span, no)
            self._expr(args[2], locals_)
            self._emit(Op.LABEL, span, end)
        elif op == "not":
            yes, end = self._label(), self._label()
            self._expr(args[0], locals_)
            self._emit(Op.JZ, span, yes)
            self._emit(Op.PUSH, span, Cell(Scalar.BOOL, 0))
            self._emit(Op.JMP, span, end)
            self._emit(Op.LABEL, span, yes)
            self._emit(Op.PUSH, span, Cell(Scalar.BOOL, 1))
            self._emit(Op.LABEL, span, end)
        elif op in ("and", "or"):
            self._short_circuit(expr, locals_)
        elif op == "native":
            for arg in args:
                self._expr(arg, locals_)
            self._native(expr.data, span)
        elif op == "object-call":
            call, shape = expr.data
            entered = []
            for arg, scalar in zip(args, shape):
                if scalar:
                    self._expr(arg, locals_)
                else:
                    entered.append(self._enter(arg, locals_))
            self._native(call.native, span, replace(call, places=tuple(self._place(p) for p in call.places)))
            for root in reversed(entered):
                self._leave(root, span)
        elif op == "text-call":
            native, binding = expr.data
            value = self.text_live[binding] if type(binding.value) is int else binding.value
            self._native(native, span, TextCall(native, value))
        elif op == "format":
            binding, chunks = expr.data
            for arg in args:
                self._expr(arg, locals_)
            self._emit(Op.NATIVE, span,
                       FormatCall(self.text_live[binding], tuple(a.concrete for a in args), chunks))
        elif op in ("numeric", "cast"):
            for arg in args:
                self._expr(arg, locals_)
            if op == "cast" and args[0].concrete is typ:
                return  # representation and type both unchanged
            if expr.known is not None:
                # Known result with effectful operands: preserve their order
                # and evaluation, but no wrapper is needed to compute bits.
                for _ in args:
                    self._emit(Op.DROP, span)
                self._emit(Op.PUSH, span, Cell(typ, expr.known))
            else:
                native = self.compiler.scope.require_intrinsic(expr.data, args[0].concrete, span)
                self._native(native, span)
        else:
            raise AssertionError(f"unhandled scalar expression: {op}")

    def _short_circuit(self, expr, locals_):
        args, span = expr.args, expr.span
        # Empty and/or are pure constants, handled before reaching this method.
        if len(args) == 1:
            self._expr(args[0], locals_)
            return
        short, end = self._label(), self._label()
        is_or = expr.op == "or"
        for arg in args[:-1]:
            self._expr(arg, locals_)
            if is_or:
                next_arg = self._label()
                self._emit(Op.JZ, span, next_arg)
                self._emit(Op.JMP, span, short)
                self._emit(Op.LABEL, span, next_arg)
            else:
                self._emit(Op.JZ, span, short)
        self._expr(args[-1], locals_)
        self._emit(Op.JMP, span, end)
        self._emit(Op.LABEL, span, short)
        self._emit(Op.PUSH, span, Cell(Scalar.BOOL, int(is_or)))
        self._emit(Op.LABEL, span, end)

    def _native(self, native, span, call=None):
        sleep = native == self.compiler.interface.sleep_native
        if (native.effects is Effects.MAY_BLOCK and not sleep) or (
                self.binding.profile is Profile.INLINE and native.effects is not Effects.INLINE_SAFE):
            version = 2 if self.compiler.interface.sleep_native is not None else 1
            raise Diagnostic(f"native {native.name} is not permitted for "
                             f"{self.binding.profile.name} package v{version} entry", span)
        if sleep:
            primary = span.call_origin or span
            trace = tuple(frame for frame in span.trace if frame != primary)
            if span.call_origin is not None and span != primary:
                trace = (*trace, span)
            self.compiler.warnings.append(Diagnostic(
                "`zephyr.msleep` suspends the calling thread; the VM remains busy until the "
                "invocation returns. The caller must serialize VM use.",
                replace(primary, trace=()), trace,
                code="W_ZEPHYR_MSLEEP"))
        self.imports[native.id] = native
        self._emit(Op.NATIVE, span, native if call is None else call)


def lower_sources(sources: Mapping[str, str], *, fixtures: FixtureExports,
                  interfaces: tuple[FixtureInterface, ...], tier: str = "builtins",
                  limits: Limits = Limits()) -> Lowered:
    """Compile named source texts; no files, manifests, bytes or C are produced."""
    text = any(row.locations and row.locations.text for row in interfaces)
    files = ((name, read(sources[name], name, limits, allow_strings=text)) for name in sorted(sources))
    return _lower_files(files, fixtures, interfaces, tier, limits)


def lower_forms(sources: Mapping[str, tuple], *, fixtures: FixtureExports,
                interfaces: tuple[FixtureInterface, ...], tier: str = "builtins",
                limits: Limits = Limits()) -> Lowered:
    """Lower unexpanded reader syntax, retaining original spans in generated sections."""
    return _lower_files(((name, sources[name]) for name in sorted(sources)),
                        fixtures, interfaces, tier, limits)


def _lower_files(files, fixtures, interfaces, tier, limits):
    """Share per-file lowering; the text reader stays lazy and filename-ordered."""
    catalog = Catalog(fixtures)
    by_name = {}
    interface_ids = set()
    for descriptor in interfaces:
        if descriptor.behavior in by_name or not valid_id(descriptor.id):
            raise ValueError(f"invalid or duplicate fixture interface: {descriptor.behavior}")
        if descriptor.id in interface_ids:
            raise ValueError(f"duplicate fixture interface ID: {descriptor.id}")
        interface_ids.add(descriptor.id)
        by_name[descriptor.behavior] = descriptor
        ids, names = set(), set()
        for entry in descriptor.entries:
            if (not valid_id(entry.id, default=True) or entry.id in ids or entry.name in names
                    or (entry.id == 0) != (entry.name is None)
                    or not isinstance(entry.profile, Profile)):
                raise ValueError(f"invalid or duplicate fixture entry: {entry.name}")
            ids.add(entry.id)
            names.add(entry.name)
    behaviors, warnings, defined = [], [], set()
    reserved = RESERVED_NAMES | {"field"} if any(row.locations for row in interfaces) else RESERVED_NAMES
    if any(row.locations and row.locations.indexed for row in interfaces):
        reserved |= {"aref", "with-slots"}
    text = any(row.locations and row.locations.text for row in interfaces)
    if text:
        reserved |= _TEXT_FORMS
    for filename, source_forms in files:
        expander = Expander(tier, limits, reserved=reserved, allow_qualified_macros=False, allow_strings=text)
        # Keep the original syntax and placement: expansion can neither turn
        # an initializer into a valid scalar nor produce a shared declaration.
        declarations, forms = split_behavior_constants(
            expander.expand(source_forms, opaque_top_level=("defconst",)))
        for declaration in declarations:
            if len(declaration.items) > 1:
                binder = declaration.items[1]
                if sym(binder) and binder.name in RESERVED_NAMES:
                    raise Diagnostic(f"reserved behavior constant name: {binder.name}", binder.span)
        evaluated = static_eval.evaluate_constants(declarations)
        constants = {export.name: export for export in evaluated.exports}
        warnings.extend(evaluated.warnings)
        scope = FileScope(catalog, (f for f in forms if head(f) in ("import", "use")))
        scope.check_macro_names(expander.macro_definitions())
        _record_scope(filename, scope, expander)
        for form in forms:
            if head(form) in ("import", "use"):
                continue
            if head(form) != "behavior" or len(form.items) < 2:
                raise Diagnostic("expected (behavior name ...) or file-scoped import/use; "
                                 "static configuration is not supported", form.span)
            name = _decl_name(form.items[1], form.span)
            if name in defined:
                raise Diagnostic(f"duplicate behavior: {name}", form.span)
            if name not in by_name:
                raise Diagnostic(f"missing fixture interface for behavior: {name}", form.span)
            defined.add(name)
            behaviors.append(_Compiler(scope, by_name[name], warnings, constants).behavior(form))
    if by_name.keys() - defined:
        raise Diagnostic(f"missing source behavior: {', '.join(sorted(by_name.keys() - defined))}")
    return Lowered(tuple(behaviors), tuple(warnings))
