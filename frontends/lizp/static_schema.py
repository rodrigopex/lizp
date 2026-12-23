"""Register, resolve and validate static schema templates without creating instances."""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from itertools import islice
from types import MappingProxyType
from typing import TypeVar

from .reader import TOKEN_LENGTH_LIMIT, Diagnostic, ListNode, Literal, Span, Symbol
from .scalar import INTEGER_TYPES
from .static_eval import (
    _Budget, _Checker, _Declaration, _Expr, _InstanceValue, _Runner, _Slot, _SYNTAX,
    _binding_name, _checked_expr, _declared_binding_name, _declared_binding_type, _is_name,
    _static_type,
)
from .static_syntax import (
    DeclarationSite, PROPERTY_FORMS, REFINE_PROPERTY, SCHEMA_FORMS, SCHEMA_INCLUDE,
    declaration_sequence, operator_display,
)
from .static_values import StaticType, StaticValue


_BINDINGS = frozenset(("defvar", "defconst"))
_MEMBERS = _BINDINGS | PROPERTY_FORMS
_DECLARATIONS = _MEMBERS | SCHEMA_FORMS
_NODES = frozenset(("feature", "feature-group"))
_OTHER_DECLARATIONS = frozenset((
    "behavior", "vm", "vm-trait", "native", "defnative", "import", "use",
    "interface", "entry-abi", "defentry", "defentry-default", "defun", "defmacro", "on",
))
_RESERVED_PUBLIC = frozenset(("compatible", "label", "enabled", "status"))
_PROPERTY_OPTIONS = frozenset((":required", ":default", ":min", ":max"))


@dataclass(frozen=True, slots=True)
class PropertyOption:
    keyword: Symbol
    operand: _SYNTAX


@dataclass(frozen=True, slots=True)
class PropertyDecl:
    name: str
    type: StaticType
    options: tuple[PropertyOption, ...]
    form: ListNode
    explicit_refinement: bool


@dataclass(frozen=True, slots=True)
class BindingDecl:
    name: str
    public: bool  # defconst; defvar is private and mutable
    type: StaticType | None  # explicit annotation, not the inferred binding type
    initializer: _SYNTAX
    form: ListNode


_Member = PropertyDecl | BindingDecl


@dataclass(frozen=True, slots=True)
class SchemaDecl:
    name: Symbol
    parent: Symbol | None
    form: ListNode
    capture_index: int  # index in the ordered input to schema registration
    body: tuple[tuple[_Member | _SYNTAX, int], ...]
    members: Mapping[str, _Member]


@dataclass(frozen=True, slots=True)
class SchemaRegistry:
    forms: tuple[_SYNTAX, ...]
    schemas: Mapping[str, SchemaDecl]  # insertion order is definition order


@dataclass(frozen=True, slots=True)
class ScopedPropertyOption:
    scope: SchemaDecl
    option: PropertyOption


@dataclass(frozen=True, slots=True, eq=False)
class ResolvedProperty:
    # Follow previous for every written refinement, including replaced defaults
    # (check locally only) and superseded bounds (validate each refinement).
    scope: SchemaDecl
    declaration: PropertyDecl
    origin: PropertyDecl
    previous: "ResolvedProperty | None" = field(repr=False)
    required: ScopedPropertyOption | None
    default: ScopedPropertyOption | None
    minimum: ScopedPropertyOption | None
    maximum: ScopedPropertyOption | None


@dataclass(frozen=True, slots=True)
class SchemaConstant:
    scope: SchemaDecl
    declaration: BindingDecl


_PublicMember = ResolvedProperty | SchemaConstant


@dataclass(frozen=True, slots=True, eq=False)
class ResolvedSchema:
    # The original body (including local defvar) and capture_index belong to
    # this level only. Use parent links for base-to-derived body scheduling.
    declaration: SchemaDecl
    parent: "ResolvedSchema | None" = field(repr=False)
    depth: int
    members: Mapping[str, _PublicMember] = field(repr=False)
    # For cross-level public/private conflicts only; never a lexical lookup.
    _private_names: Mapping[str, Span] = field(repr=False)


class DuplicateDeclaration(Diagnostic):
    def __init__(self, description: str, span: Span, first_span: Span):
        self.first_span = first_span
        first = first_span.call_origin or first_span
        super().__init__(f"duplicate {description} "
                         f"(first at {first.source}:{first.line}:{first.column})", span,
                         related=((first, "First declaration"),)
                         if span.trace or first_span.trace else ())


class InheritanceConflict(Diagnostic):
    def __init__(self, message: str, span: Span, inherited_span: Span):
        self.inherited_span = inherited_span
        super().__init__(f"{message} (inherited declaration at {inherited_span.source}:"
                         f"{inherited_span.line}:{inherited_span.column})", span,
                         related=((inherited_span, "Inherited declaration"),))


class InheritanceCycle(Diagnostic):
    def __init__(self, edge: Symbol, chain: tuple[Symbol, ...]):
        self.chain = chain  # declaration sites, in edge order, without repeating the start
        path = " -> ".join(site.name for site in chain)
        locations = ", ".join(f"{site.name} at {site.span.source}:{site.span.line}:{site.span.column}"
                              for site in chain)
        super().__init__(f"schema inheritance cycle: {path} -> {chain[0].name} ({locations})",
                         edge.span)


def _head(node: _SYNTAX) -> Symbol | None:
    if isinstance(node, ListNode) and node.items and isinstance(node.items[0], Symbol):
        return node.items[0]
    return None


def _keyword(node: _SYNTAX) -> bool:
    return isinstance(node, Symbol) and node.name.startswith(":")


def _schema_name(node: _SYNTAX) -> Symbol:
    if (not isinstance(node, Symbol) or len(node.name) > TOKEN_LENGTH_LIMIT
            or not all(_is_name(part) for part in node.name.split("."))):
        raise Diagnostic("expected a literal simple or qualified schema name", node.span)
    return node


class _Position(Enum):
    FORM = auto()
    LET_ROWS = auto()
    BINDING_ROW = auto()


def _children(node: ListNode, op: str | None, position: _Position
              ) -> Iterator[tuple[_SYNTAX, _Position]]:
    for index, child in enumerate(node.items):
        if position is _Position.LET_ROWS:
            yield child, _Position.BINDING_ROW
        elif index == 1 and op == "let":
            yield child, _Position.LET_ROWS
        elif index == 1 and op == "dotimes":
            yield child, _Position.BINDING_ROW
        else:
            yield child, _Position.FORM


def _check_context(form: _SYNTAX, budget: _Budget, depth: int, direct: frozenset[str]) -> None:
    """Only check declaration placement, even inside unselected expressions.

    A let row or dotimes binder is not a call, even if its name is a
    declaration word. Keep only one child iterator per nesting level;
    a wide control body does not create a wide traversal stack.
    """
    stack = [iter(((form, _Position.FORM),))]
    while stack:
        entry = next(stack[-1], None)
        if entry is None:
            stack.pop()
            continue
        node, position = entry
        budget.visit(node.span, depth + len(stack) - 1)
        if not isinstance(node, ListNode):
            continue
        head = _head(node) if position is _Position.FORM else None
        op = head.name if head is not None else None
        if op in _NODES:
            raise Diagnostic(f"{op} is not supported in static schema registration", head.span)
        if op in _OTHER_DECLARATIONS:
            raise Diagnostic(f"{op} is not permitted in static source", head.span)
        if op in _DECLARATIONS and not (len(stack) == 1 and op in direct):
            expected = "top-level" if op in SCHEMA_FORMS else (
                "schema member" if op in PROPERTY_FORMS else "top-level or schema member")
            raise Diagnostic(f"{operator_display(head)} must be a direct {expected} declaration", head.span)
        if node.items:
            stack.append(_children(node, op, position))


def _check_public_name(name: str, span: Span) -> None:
    if name in _RESERVED_PUBLIC:
        raise Diagnostic(f"reserved public member name: {name}", span)


def _binding(form: ListNode, op: str) -> BindingDecl:
    # S2 reports surplus operands as an arity error. For schema members,
    # identify a repeated annotation before delegating to that grammar.
    if len(form.items) > 5:
        first, repeated = form.items[3], form.items[5]
        if (isinstance(first, Symbol) and first.name == ":type"
                and isinstance(repeated, Symbol) and repeated.name == ":type"):
            raise DuplicateDeclaration("binding option: :type", repeated.span, first.span)
    name = _declared_binding_name(form, op)
    public = op == "defconst"
    if public:
        _check_public_name(name, form.items[1].span)
    return BindingDecl(name, public, _declared_binding_type(form, op), form.items[2], form)


def _property(form: ListNode, op: str, budget: _Budget) -> PropertyDecl:
    if len(form.items) < 3:
        span = form.items[1].span if op == REFINE_PROPERTY and len(form.items) == 2 else form.span
        raise Diagnostic(f"expected ({op} name type [options ...])", span)
    binder, annotation = form.items[1:3]
    name = _binding_name(binder)
    _check_public_name(name, binder.span)
    typ = _static_type(annotation)
    options: dict[str, PropertyOption] = {}
    for index in range(3, len(form.items), 2):
        keyword = form.items[index]
        if not _keyword(keyword):
            raise Diagnostic("expected a property option keyword", keyword.span)
        key = keyword.name
        if key not in _PROPERTY_OPTIONS:
            raise Diagnostic(f"unknown property option: {key}", keyword.span)
        if key in options:
            raise DuplicateDeclaration(f"property option: {key}", keyword.span, options[key].keyword.span)
        if index + 1 == len(form.items) or _keyword(form.items[index + 1]):
            raise Diagnostic(f"missing operand for property option {key}", keyword.span)
        operand = form.items[index + 1]
        if key == ":required" and not (isinstance(operand, Literal) and operand.value is True):
            raise Diagnostic(":required takes literal t", operand.span)
        if (key == ":required" and ":default" in options) or (key == ":default" and ":required" in options):
            raise Diagnostic(":required and :default are mutually exclusive", keyword.span)
        budget.reserve(keyword.span)
        options[key] = PropertyOption(keyword, operand)
    budget.step(form.span, len(options))  # copy option references to the result
    if budget.facts is not None:
        budget.facts.add(binder.span, name, "member", typ)
    return PropertyDecl(name, typ, tuple(options.values()), form, op == REFINE_PROPERTY)


def _unknown_schema_option(keyword: Symbol) -> Diagnostic:
    hint = "; use :include" if keyword.name == ":extends" else ""
    return Diagnostic(f"unknown schema option: {keyword.name}{hint}", keyword.span)


def _schema(form: ListNode, op: str, capture_index: int, schemas: Mapping[str, SchemaDecl],
            budget: _Budget, depth: int) -> SchemaDecl:
    budget.visit(form.span, depth)
    depth += 1
    budget.visit(form.items[0].span, depth)
    if len(form.items) < 2:
        raise Diagnostic(f"expected ({op} name [:include parent] ...)", form.span)
    budget.visit(form.items[1].span, depth)
    name = _schema_name(form.items[1])
    if name.name in schemas:
        raise DuplicateDeclaration(f"schema: {name.name}", name.span, schemas[name.name].name.span)

    start, parent = 2, None
    if len(form.items) > 2 and _keyword(form.items[2]):
        keyword = form.items[2]
        budget.visit(keyword.span, depth)
        if keyword.name != SCHEMA_INCLUDE:
            raise _unknown_schema_option(keyword)
        if len(form.items) == 3 or _keyword(form.items[3]):
            raise Diagnostic(f"missing literal parent name after {keyword.name}", keyword.span)
        budget.visit(form.items[3].span, depth)
        parent = _schema_name(form.items[3])
        start = 4

    budget.reserve(name.span, 2)  # schema and registry index
    body: list[tuple[_Member | _SYNTAX, int]] = []
    members: dict[str, _Member] = {}
    for child, level in declaration_sequence(islice(form.items, start, None), budget, depth,
                                              check_head_depth=True):
        _check_context(child, budget, level, _MEMBERS)
        if _keyword(child):
            if child.name == SCHEMA_INCLUDE:
                if parent is not None:
                    raise DuplicateDeclaration(f"schema inclusion option: {SCHEMA_INCLUDE}",
                                               child.span, form.items[2].span)
                raise Diagnostic(f"{child.name} must immediately follow the schema name", child.span)
            raise _unknown_schema_option(child)
        budget.reserve(child.span)
        head = _head(child)
        op = head.name if head is not None else None
        if op not in _MEMBERS:
            body.append((child, level))
            continue
        budget.reserve(child.span, 2)  # member and member index
        if op in PROPERTY_FORMS:
            member = _property(child, op, budget)
        else:
            member = _binding(child, op)
        first = members.get(member.name)
        if first is not None:
            raise DuplicateDeclaration(f"schema member: {member.name}", child.items[1].span,
                                       first.form.items[1].span)
        members[member.name] = member
        body.append((member, level))
    budget.step(form.span, len(body))
    return SchemaDecl(name, parent, form, capture_index, tuple(body), MappingProxyType(members))


def register_schemas(forms: Iterable[_SYNTAX], *, budget: _Budget) -> SchemaRegistry:
    """Index a declaration sequence that has not yet been spliced."""
    return register_schema_sites(declaration_sequence(forms, budget, 1), budget=budget)


def register_schema_sites(sites: Iterable[DeclarationSite], *, budget: _Budget) -> SchemaRegistry:
    """Index already-spliced forms using the invocation's shared budget.

    Parent names are unresolved. Body expressions and original top-level
    forms are retained for later checking; this registry is not validation
    for evaluation or emission. Capture indices mark sites, not values.
    """
    top: list[_SYNTAX] = []
    schemas: dict[str, SchemaDecl] = {}
    for form, depth in sites:
        budget.reserve(form.span)
        head = _head(form)
        if head is not None and head.name in SCHEMA_FORMS:
            schema = _schema(form, head.name, len(top), schemas, budget, depth)
            schemas[schema.name.name] = schema
        else:
            _check_context(form, budget, depth, _BINDINGS)
        top.append(form)
    if top:
        budget.step(top[-1].span, len(top))
    return SchemaRegistry(tuple(top), MappingProxyType(schemas))


def _resolve_property(scope: SchemaDecl, decl: PropertyDecl, previous: ResolvedProperty | None,
                      budget: _Budget) -> ResolvedProperty:
    if previous is not None and decl.type is not previous.declaration.type:
        raise InheritanceConflict(f"cannot change type of inherited property: {decl.name}",
                                  decl.form.items[2].span, previous.origin.form.items[2].span)
    required = previous.required if previous is not None else None
    default = previous.default if previous is not None else None
    minimum = previous.minimum if previous is not None else None
    maximum = previous.maximum if previous is not None else None
    for option in decl.options:
        span = option.keyword.span
        budget.step(span)
        if option.keyword.name == ":default" and required is not None:
            raise InheritanceConflict(f"cannot default required property: {decl.name}",
                                      span, required.option.keyword.span)
        budget.reserve(span)
        attribute = ScopedPropertyOption(scope, option)
        if option.keyword.name == ":required":
            required, default = attribute, None
        elif option.keyword.name == ":default":
            default = attribute
        elif option.keyword.name == ":min":
            minimum = attribute
        else:  # :max; registration already checked option names
            maximum = attribute
    budget.reserve(decl.form.span)
    return ResolvedProperty(scope, decl, decl if previous is None else previous.origin,
                            previous, required, default, minimum, maximum)


_Entry = TypeVar("_Entry")


def _copy_index(index: Mapping[str, _Entry], span: Span, budget: _Budget) -> dict[str, _Entry]:
    budget.step(span, len(index))
    budget.reserve(span, len(index))
    return dict(index)


def _resolve_schema(decl: SchemaDecl, parent: ResolvedSchema | None, budget: _Budget) -> ResolvedSchema:
    budget.step(decl.name.span)
    budget.reserve(decl.name.span, 2)  # resolved schema and result index entry
    public: Mapping[str, _PublicMember] = parent.members if parent is not None else MappingProxyType({})
    private: Mapping[str, Span] = parent._private_names if parent is not None else MappingProxyType({})
    new_public: dict[str, _PublicMember] | None = None
    new_private: dict[str, Span] | None = None
    for name, member in decl.members.items():
        span = member.form.items[1].span
        budget.step(span)
        inherited = public.get(name)
        inherited_decl = inherited.origin if isinstance(inherited, ResolvedProperty) else (
            inherited.declaration if inherited is not None else None)
        if isinstance(member, BindingDecl) and not member.public:
            if inherited_decl is not None:
                raise InheritanceConflict(f"private variable conflicts with inherited public member: {name}",
                                          span, inherited_decl.form.items[1].span)
            if name not in private:
                if new_private is None:
                    new_private = _copy_index(private, span, budget)
                budget.reserve(span)
                new_private[name] = span
            continue

        if name in private:
            raise InheritanceConflict(f"public member conflicts with inherited private variable: {name}",
                                      span, private[name])
        if inherited_decl is not None:
            if isinstance(member, PropertyDecl) != isinstance(inherited_decl, PropertyDecl):
                raise InheritanceConflict(f"cannot change kind of inherited member: {name}",
                                          span, inherited_decl.form.items[1].span)
            if isinstance(inherited_decl, BindingDecl):
                raise InheritanceConflict(f"cannot override inherited constant: {name}",
                                          span, inherited_decl.form.items[1].span)

        resolved: _PublicMember
        if isinstance(member, PropertyDecl):
            previous = inherited if isinstance(inherited, ResolvedProperty) else None
            if member.explicit_refinement and previous is None:
                raise Diagnostic(f"cannot refine unknown inherited property: {name}", span)
            resolved = _resolve_property(decl, member, previous, budget)
        else:
            budget.reserve(span)
            resolved = SchemaConstant(decl, member)
        if new_public is None:
            new_public = _copy_index(public, span, budget)
        if inherited is None:
            budget.reserve(span)
        new_public[name] = resolved  # replacing a refinement keeps the original position
    return ResolvedSchema(decl, parent, 1 if parent is None else parent.depth + 1,
                          public if new_public is None else MappingProxyType(new_public),
                          private if new_private is None else MappingProxyType(new_private))


def resolve_schemas(registry: SchemaRegistry, *, budget: _Budget) -> Mapping[str, ResolvedSchema]:
    """Resolve every registered schema, returning an immutable parent-first index.

    Start chains in registration order and finish each level in declaration order.
    The caller continues to use the same budget as registration. The registry
    remains the source-order index and no schema calculations are run here.
    """
    resolved: dict[str, ResolvedSchema] = {}
    for start in registry.schemas.values():
        budget.step(start.name.span)
        if start.name.name in resolved:
            continue
        if budget.depth == 0:
            raise Diagnostic("static schema inheritance depth limit exceeded", start.name.span)
        pending: list[SchemaDecl] = []
        active: dict[str, int] = {}
        current = start
        while True:
            budget.step(current.name.span)
            budget.reserve(current.name.span, 2)  # pending stack and active index entries
            active[current.name.name] = len(pending)
            pending.append(current)
            edge = current.parent
            if edge is None:
                parent = None
                break
            budget.step(edge.span)
            target = registry.schemas.get(edge.name)
            if target is None:
                raise Diagnostic(f"unknown parent schema: {edge.name} (extended by {current.name.name})",
                                 edge.span)
            if edge.name in active:
                index = active[edge.name]
                length = len(pending) - index
                budget.step(edge.span, 3 * length)  # collect sites and format path and locations
                budget.reserve(edge.span, length)
                raise InheritanceCycle(edge, tuple(pending[i].name for i in range(index, len(pending))))
            parent = resolved.get(edge.name)
            # A cached suffix still counts toward the full inheritance depth.
            if len(pending) + (parent.depth if parent is not None else 1) > budget.depth:
                raise Diagnostic("static schema inheritance depth limit exceeded", edge.span)
            if parent is not None:
                break
            current = target
        for decl in reversed(pending):
            parent = _resolve_schema(decl, parent, budget)
            resolved[decl.name.name] = parent
    return MappingProxyType(resolved)


class _SchemaChecker(_Checker):
    def __init__(self, budget: _Budget, schema: ResolvedSchema, globals_: Mapping[str, _Slot],
                 visible_slots: int, constants: Mapping[int, _Slot],
                 properties: Mapping[int, _Slot] | None):
        super().__init__(budget, pure=False, public_reads=properties is not None)
        self.schema = schema
        self.globals = globals_
        self.visible_slots = visible_slots
        self.constants = constants
        self.properties = properties

    def lookup(self, name: str, span: Span) -> _Slot | None:
        local = super().lookup(name, span)
        if local is not None:
            return local
        self.budget.step(span)
        member = self.schema.members.get(name)
        if isinstance(member, ResolvedProperty):
            if self.properties is not None:
                return self.properties[id(member.origin)]
            return _Slot(None, member.declaration.type, False, member.origin.form.items[1].span)
        if isinstance(member, SchemaConstant) and member.scope is not self.schema.declaration:
            return self.constants[id(member.declaration)]
        self.budget.step(span)
        captured = self.globals.get(name)
        if captured is not None:
            assert captured.index is not None
            if captured.index < self.visible_slots:
                return _Slot(captured.index, captured.type, False, captured.span)
        return None


_KnownOption = tuple[int, Span]


def _refined_bounds(prop: ResolvedProperty, old_min: _KnownOption | None,
                    old_max: _KnownOption | None, new_min: _KnownOption | None,
                    new_max: _KnownOption | None) -> tuple[_KnownOption | None, _KnownOption | None]:
    name = prop.declaration.name
    if new_min is not None and old_min is not None and new_min[0] < old_min[0]:
        raise InheritanceConflict(f"cannot weaken inherited :min for property: {name}",
                                  new_min[1], old_min[1])
    if new_max is not None and old_max is not None and new_max[0] > old_max[0]:
        raise InheritanceConflict(f"cannot weaken inherited :max for property: {name}",
                                  new_max[1], old_max[1])

    # In a template some bounds may not be decidable yet. Keep known
    # ancestor constraints for detecting impossible refinements or defaults.
    minimum = new_min if new_min is not None else old_min
    maximum = new_max if new_max is not None else old_max
    if minimum is not None and maximum is not None and minimum[0] > maximum[0]:
        previous = prop.previous
        changed_min = previous is not None and new_min is not None and prop.minimum is not previous.minimum
        location, other = (minimum[1], maximum[1]) if changed_min else (maximum[1], minimum[1])
        raise Diagnostic(f"empty bounds for property: {name} (:min exceeds :max; "
                         f"other bound at {other.source}:{other.line}:{other.column})", location,
                         related=((other, "Other property bound"),))
    return minimum, maximum


class _SchemaChecks:
    """Check schema bodies once; only property options can have template-time values."""

    def __init__(self, registry: SchemaRegistry, resolved: Mapping[str, ResolvedSchema], budget: _Budget,
                 *, instances: bool = False, graph_probe_exhausted: bool = False):
        self.budget = budget
        self.resolved = resolved
        self.graph_probe_exhausted = graph_probe_exhausted
        if registry.forms:
            budget.step(registry.forms[-1].span, len(registry.schemas))
            budget.reserve(registry.forms[-1].span, len(registry.schemas))
        self.names = tuple(decl.name for decl in registry.schemas.values())
        self.options: dict[int, list[tuple[PropertyOption, _Expr]]] = {}
        self.properties: list[ResolvedProperty] = []
        self.values: dict[int, StaticValue] = {}
        self.property_slots: dict[int, _Slot] | None = {} if instances else None
        self.constant_slots: dict[int, _Slot] = {}
        self.bodies: dict[int, list[_Declaration | _Expr | tuple[PropertyOption, _Expr]]] = {}

    def check_bodies(self, captures: list[int], globals_: Mapping[str, _Slot], global_slots: int) -> None:
        budget = self.budget
        self.slots = global_slots
        instances = self.property_slots is not None

        for schema in self.resolved.values():
            decl = schema.declaration
            budget.step(decl.name.span)
            budget.reserve(decl.name.span)
            options = self.options[id(decl.form)] = []
            # The registry input is the sequence of schema sites. The slot
            # boundary hides all later globals without copying their map.
            checker = _SchemaChecker(budget, schema, globals_, captures[decl.capture_index],
                                     self.constant_slots, self.property_slots)
            checker.graph_probe_exhausted = self.graph_probe_exhausted
            if instances:
                budget.reserve(decl.name.span)
                body = self.bodies[id(decl.form)] = []
                checker.slots = self.slots
                # Every property at this level is visible before its first
                # declaration. A refinement keeps the original slot.
                for member in decl.members.values():
                    budget.step(member.form.span)
                    if isinstance(member, PropertyDecl):
                        prop = schema.members[member.name]
                        if prop.origin is member:
                            budget.reserve(member.form.span)
                            self.property_slots[id(member)] = checker.slot(
                                member.type, False, member.form.items[1].span)
            for member, depth in decl.body:
                # Earlier schema declarations have types, not runtime slots.
                # Any local slots for option expressions can be reused.
                if not instances:
                    checker.slots = global_slots
                if isinstance(member, PropertyDecl):
                    budget.step(member.form.span)
                    budget.reserve(member.form.span)
                    prop = schema.members[member.name]
                    assert isinstance(prop, ResolvedProperty)
                    self.properties.append(prop)
                    for option in member.options:
                        key, operand = option.keyword.name, option.operand
                        budget.step(option.keyword.span)
                        if key == ":required":
                            continue
                        if key in (":min", ":max") and member.type not in INTEGER_TYPES:
                            raise Diagnostic(f"{key} requires an integer property: {member.name}",
                                             option.keyword.span)
                        checker.pure = True
                        if not instances:
                            checker.slots = global_slots
                        expr = _checked_expr(checker, operand, expected=member.type,
                                             origin=member.form.items[2].span, depth=depth + 1)
                        if not instances and checker.slots > self.slots:
                            budget.step(operand.span, checker.slots - self.slots)
                            self.slots = checker.slots
                        budget.reserve(operand.span)
                        entry = (option, expr)
                        options.append(entry)
                        if instances:
                            budget.reserve(operand.span)
                            body.append(entry)
                elif isinstance(member, BindingDecl):
                    budget.enter(member.form.span, depth)
                    checker.pure = True
                    expr = _checked_expr(
                        checker, member.initializer, expected=member.type, depth=depth + 1,
                        origin=member.form.items[4].span if member.type is not None else None)
                    binder = member.form.items[1]
                    budget.reserve(binder.span, 2 if member.public else 1)
                    if instances:
                        budget.reserve(binder.span)
                        slot = checker.slot(member.type or expr.type, not member.public, binder.span)
                        body.append(_Declaration(member.name, member.form.span, slot, expr))
                    else:
                        slot = _Slot(None, expr.type, not member.public, binder.span)
                    if budget.facts is not None:
                        budget.facts.add(binder.span, member.name, "binding", slot.type)
                    checker.scopes[0][member.name] = slot
                    if member.public:
                        self.constant_slots[id(member)] = slot
                else:
                    checker.pure = False
                    expr = _checked_expr(checker, member, effects_only=True, depth=depth)
                    if instances:
                        budget.reserve(member.span)
                        body.append(expr)
            if instances:
                self.slots = checker.slots

    def run_options(self, form: ListNode, runner: _Runner, selected: set[int] | None = None) -> None:
        # Evaluate pure options at their own definition site, with the
        # global state at that point. Never execute any of the schema body.
        self.budget.step(form.span)
        for option, expr in self.options[id(form)]:
            if selected is not None:
                self.budget.step(expr.span)
                if id(option) not in selected:
                    continue
            warnings_start = len(runner.warnings)
            try:
                cell = runner.run(expr)
            except _InstanceValue:
                # A selected instance read defers this whole value, including
                # cast warnings from any prefix evaluated before the read.
                self.budget.step(expr.span, len(runner.warnings) - warnings_start)
                del runner.warnings[warnings_start:]
            else:
                assert cell is not None
                self.budget.reserve(expr.span)
                self.values[id(option)] = cell

    def _known(self, attribute: ScopedPropertyOption | None) -> _KnownOption | None:
        if attribute is None:
            return None
        # Each option is evaluated once using its own scope, even when
        # inherited by many schemas. Index by identity, not expression shape.
        option = attribute.option
        self.budget.step(option.operand.span)
        cell = self.values.get(id(option))
        return (cell.value, option.operand.span) if cell is not None else None

    def validate_constraints(self, with_defaults: set[ResolvedProperty] | None = None) -> None:
        known_bounds: dict[ResolvedProperty, tuple[_KnownOption | None, _KnownOption | None]] = {}
        for prop in self.properties:  # parent-first, one entry per written property
            decl = prop.declaration
            span = decl.form.items[1].span
            self.budget.step(span)
            previous = prop.previous
            if previous is not None:
                self.budget.step(span)
            old_min, old_max = known_bounds[previous] if previous is not None else (None, None)
            new_min, new_max = self._known(prop.minimum), self._known(prop.maximum)
            minimum, maximum = _refined_bounds(prop, old_min, old_max, new_min, new_max)
            default = (self._known(prop.default)
                       if (minimum is not None or maximum is not None)
                       and (with_defaults is None or prop in with_defaults) else None)
            if default is not None:
                if minimum is not None and default[0] < minimum[0]:
                    self._invalid_default(prop, default[1], ":min", minimum[1])
                if maximum is not None and default[0] > maximum[0]:
                    self._invalid_default(prop, default[1], ":max", maximum[1])
            self.budget.reserve(span)
            known_bounds[prop] = minimum, maximum

    @staticmethod
    def _invalid_default(prop: ResolvedProperty, default: Span, kind: str, bound: Span) -> None:
        primary, other = (default, bound) if prop.default.scope is prop.scope else (bound, default)
        raise Diagnostic(f"default for property {prop.declaration.name} violates {kind} "
                         f"(other operand at {other.source}:{other.line}:{other.column})", primary,
                         related=((other, "Other property operand"),))
