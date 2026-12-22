"""Check, elaborate and validate one static configuration graph."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from .reader import Diagnostic, ListNode, Span, Symbol
from .scalar import Scalar
from .static_eval import (
    ConstantExport, StaticFileResult, _Budget, _Checker, _Declaration, _Expr, _InstanceValue,
    _Slot, _checked_expr, _declare, _declared_binding_name, _form_name, _format_warnings,
)
from .static_nodes import NodeDecl, NodeOccurrence, NodeSyntax, NodeTree, index_node_syntax
from .static_schema import (
    DuplicateDeclaration, ResolvedProperty, ScopedPropertyOption, _SchemaChecks,
    _check_public_name, _refined_bounds, register_schema_sites, resolve_schemas,
)
from .static_syntax import SCHEMA_FORMS, declaration_sequence
from .static_versions import _Demand, _Value, _Versions, _at_occurrence
from .static_values import StaticType, StaticValue


@dataclass(frozen=True, slots=True)
class StaticMemberResult:
    type: StaticType | None  # None only for an inactive constant without a locally known type
    cell: StaticValue | None  # None means absent property or inactive schema constant
    span: Span         # member declaration


@dataclass(frozen=True, slots=True)
class StaticNodeResult:
    """An existing node, in preorder; parent indexes the same result tuple."""

    name: Symbol
    parent: int | None
    compatible: Symbol | None
    label: Symbol | None
    span: Span
    loop_indices: tuple[int, ...]
    own_enabled: bool
    enabled: bool
    complete: bool
    properties: Mapping[str, StaticMemberResult]
    constants: Mapping[str, StaticMemberResult]


@dataclass(slots=True)
class _NodePlan:
    decl: NodeDecl
    capture: dict[str, _Slot]
    enabled: _Expr | None
    assignments: dict[str, _Expr]
    body: list[_Declaration | _Expr]
    depth: int  # checker depth, including any enclosing control-body sequences


@dataclass(slots=True)
class _SchemaSite:
    form: ListNode
    slots: tuple[int, ...]

    @property
    def span(self) -> Span:
        return self.form.span


class _NodeChecker(_Checker):
    def __init__(self, budget: _Budget, syntax: NodeSyntax, plans: list[_NodePlan]):
        super().__init__(budget, pure=False, public_reads=True)
        self.syntax = syntax
        self.plans = plans
        self.enclosing: Mapping[str, _Slot] = {}

    def lookup(self, name: str, span: Span) -> _Slot | None:
        slot = super().lookup(name, span)
        if slot is not None:
            return slot
        self.budget.step(span)
        return self.enclosing.get(name)

    def structural(self, form: ListNode) -> bool:
        return self.syntax.is_structural(form)

    def node(self, form: ListNode, depth: int) -> _Expr:
        decl = self.syntax.declaration(form)
        assert decl is not None
        budget = self.budget
        capture = {}
        for scope in (self.enclosing, *self.scopes):
            budget.step(form.span, len(scope))
            for name, slot in scope.items():
                budget.reserve(form.span)
                capture[name] = replace(slot, writable=False) if slot.writable else slot
        was_pure = self.pure
        assert not was_pure
        self.pure = True
        try:
            enabled = (None if decl.enabled is None else _checked_expr(
                self, decl.enabled, expected=Scalar.BOOL, depth=depth + 1))
            assignments = {}
            for name, option in decl.assignments.items():
                budget.reserve(option.keyword.span)
                prop = decl.schema.members[name]
                assignments[name] = _checked_expr(
                    self, option.operand, expected=prop.declaration.type,
                    origin=prop.declaration.form.items[2].span, depth=depth + 1)
        finally:
            self.pure = was_pure
        budget.reserve(form.span, 2)
        plan = _NodePlan(decl, capture, enabled, assignments, [], depth)
        self.plans.append(plan)
        return _Expr("node", form.span, None, data=plan)

    def body_form(self, form, depth, node: _NodePlan | None = None):
        op = _form_name(form)
        if op in ("defvar", "defconst"):
            if node is not None and op == "defconst":
                name = _declared_binding_name(form, op)
                binder = form.items[1]
                _check_public_name(name, binder.span)
                schema = node.decl.schema
                if schema is not None:
                    private = schema._private_names.get(name)
                    if private is not None:
                        raise DuplicateDeclaration(f"node member: {name}", binder.span, private)
            return _declare(self, form, op, depth)
        self.pure = False
        return _checked_expr(self, form, effects_only=True, depth=depth, entered=True)


def _public_slot(checks, member):
    if isinstance(member, ResolvedProperty):
        return checks.property_slots[id(member.origin)]
    return checks.constant_slots[id(member.declaration)]


def _check_file(sites, checks, syntax, budget):
    plans = []
    checker = _NodeChecker(budget, syntax, plans)
    top = []
    captures = []
    for form, depth in sites:
        budget.reserve(form.span)
        if _form_name(form) in SCHEMA_FORMS:
            # A cutoff suffices for name resolution; the runtime capture
            # copies only actual direct bindings, not let/loop slots.
            root = checker.scopes[0]
            budget.step(form.span, len(root))
            budget.reserve(form.span, len(root) + 1)
            captures.append(checker.slots)
            top.append(_SchemaSite(form, tuple(slot.index for slot in root.values())))
        else:
            top.append(checker.body_form(form, depth))
    checks.check_bodies(captures, checker.scopes[0], checker.slots)
    checker.slots = checks.slots
    # Node options were checked at their lexical sites. The complete schema
    # type tables now allow body checking, including forward schema uses.
    for plan in plans:
        decl = plan.decl
        root = {}
        if decl.schema is not None:
            for name, member in decl.schema.members.items():
                budget.step(decl.name.span)
                budget.reserve(decl.name.span)
                root[name] = _public_slot(checks, member)
        checker.scopes = [root]
        checker.enclosing = plan.capture
        for child, depth in declaration_sequence(decl.body, budget, plan.depth + 1):
            budget.enter(child.span, depth)
            plan.body.append(checker.body_form(child, depth, plan))
    return top


@dataclass(slots=True)
class _Visit:
    plan: _NodePlan
    capture: _Versions
    flag: _Value | None = None
    own: bool = False
    enabled: bool = False
    missing: str | None = None
    properties: dict[str, "_PropertyValue"] = field(default_factory=dict)
    constants: dict[str, tuple[_Value, Span]] = field(default_factory=dict)
    private: set[str] = field(default_factory=set)
    bounds: dict[int, _Value] = field(default_factory=dict)
    schema_roots: list[_Value] = field(default_factory=list)
    body_roots: list[_Value] = field(default_factory=list)


@dataclass(slots=True)
class _PropertyValue:
    member: ResolvedProperty
    value: _Value
    operand: Span


class _Elaborator:
    def __init__(self, budget: _Budget, checks: _SchemaChecks):
        self.budget = budget
        self.checks = checks
        self.tree = NodeTree(budget)
        self.visits: dict[NodeOccurrence, _Visit] = {}
        self.schema_captures: dict[int, _Versions] = {}
        self.used: set[str] = set()
        self.parent = None
        self.demand = _Demand(budget, self.lookup, self.node)

    def lookup(self, key, span, *, if_present=False):
        label, name = key
        occurrence = self.tree.by_label(label, span)
        if occurrence is None:
            if if_present:
                return None
            raise Diagnostic(f"missing node label: {label} (in feat.{label}.{name})", span)
        visit = self.visits[occurrence]
        self.budget.step(span)
        prop = visit.properties.get(name)
        if prop is not None:
            return prop.value
        const = visit.constants.get(name)
        if const is not None:
            return const[0]
        if if_present:
            return None
        schema = visit.plan.decl.schema
        if name in visit.private or (schema is not None and name in schema._private_names):
            raise Diagnostic(f"private member: feat.{label}.{name}", span)
        raise Diagnostic(f"unknown public member: feat.{label}.{name}", span)

    def capture(self, versions, slots, span):
        self.budget.step(span, len(slots))
        self.budget.reserve(span, 1 + len(slots))
        return _Versions(self.demand, local={slot: versions.read(slot, span) for slot in slots})

    def node(self, expr, versions, indices):
        plan = expr.data
        span, budget = expr.span, self.budget
        budget.step(span, len(plan.capture))
        budget.reserve(span, 2 + len(plan.capture))
        node = self.tree.add(plan.decl, self.parent, loop_indices=indices)
        slots = tuple(slot.index for slot in plan.capture.values())
        self.visits[node] = _Visit(plan, self.capture(versions, slots, span))

    @staticmethod
    def public_name(visit, name):
        label = visit.plan.decl.label
        return f"feat.{label.name}.{name}" if label is not None else name

    def body(self, body, versions, roots, exports, *, visit=None):
        indices = self.parent.loop_indices if self.parent else ()
        for entry in body:
            span = entry.span
            self.budget.step(span)
            if isinstance(entry, _Declaration):
                name = self.public_name(visit, entry.name) if visit and not entry.slot.writable else entry.name
                value = versions.bind(entry, name=name)
                self.budget.reserve(span)
                roots.append(value)
                if not entry.slot.writable:
                    self.budget.reserve(span)
                    exports[entry.name] = value, span
                elif visit is not None:
                    self.budget.reserve(span)
                    visit.private.add(entry.name)
            elif isinstance(entry, _SchemaSite):
                self.budget.reserve(span)
                self.schema_captures[id(entry.form)] = self.capture(versions, entry.slots, span)
            else:
                self.budget.reserve(span)
                roots.append(versions.plan(entry, indices=indices))

    def feature(self, visit, node_versions):
        plan, budget = visit.plan, self.budget
        decl, demand = plan.decl, self.demand
        defaults = {}
        public = {}
        schema = decl.schema
        # Install all final property handles before linking a single schema
        # body. Bounds are independent validation roots, not value edges.
        for name, member in schema.members.items():
            budget.step(decl.name.span)
            if not isinstance(member, ResolvedProperty):
                continue
            slot = _public_slot(self.checks, member)
            assignment = plan.assignments.get(name)
            if assignment is None and member.required is not None and visit.missing is None:
                visit.missing = name
            present = assignment is not None or member.default is not None
            value = demand.make(slot.span, "input" if present else "absent",
                                name=self.public_name(visit, name), raw=slot.type)
            operand = (assignment.span if assignment is not None else
                       member.default.option.operand.span if member.default is not None else slot.span)
            budget.reserve(slot.span, 2)
            public[slot.index] = value
            visit.properties[name] = _PropertyValue(member, value, operand)
            if assignment is not None:
                demand.alias(value, visit.capture.plan(assignment))
            elif member.default is not None:
                budget.reserve(slot.span)
                defaults[id(member.default.option)] = value

        levels = []
        while schema is not None:
            budget.step(schema.declaration.name.span)
            budget.reserve(schema.declaration.name.span)
            levels.append(schema)
            name = schema.declaration.name.name
            if name not in self.used:
                budget.reserve(schema.declaration.name.span)
                self.used.add(name)
            schema = schema.parent

        complete = visit.missing is None
        for level in reversed(levels):
            scope = level.declaration
            budget.reserve(scope.name.span, 2)
            inherited = _Versions(demand, self.schema_captures[id(scope.form)], local=public)
            versions = _Versions(demand, inherited)
            for entry in self.checks.bodies[id(scope.form)]:
                budget.step(scope.name.span)
                if isinstance(entry, tuple):
                    option, expr = entry
                    if option.keyword.name != ":default":
                        budget.reserve(expr.span)
                        visit.bounds[id(option)] = versions.plan(expr)
                    else:
                        target = defaults.get(id(option))
                        if target is not None:
                            demand.alias(target, versions.plan(expr))
                elif isinstance(entry, _Declaration):
                    name = self.public_name(visit, entry.name) if not entry.slot.writable else entry.name
                    if complete:
                        value = versions.bind(entry, name=name)
                    else:
                        kind = "unavailable variable" if entry.slot.writable else "unavailable constant"
                        typ = entry.slot.type if isinstance(entry.slot.type, StaticType) else None
                        value = demand.make(entry.slot.span, kind, name=name, raw=typ)
                        versions.write(entry.slot.index, value, entry.span)
                    if not entry.slot.writable:
                        budget.reserve(entry.span, 2)
                        public[entry.slot.index] = value
                        visit.constants[entry.name] = value, entry.span
                    if complete:
                        budget.reserve(entry.span)
                        visit.schema_roots.append(value)
                elif complete:
                    budget.reserve(entry.span)
                    visit.schema_roots.append(versions.plan(entry))
        for slot, value in public.items():
            node_versions.write(slot, value, value.span)

    def _bounds(self, prop, expressions, cell, operand, occurrence):
        budget = self.budget
        chain = []
        previous = prop
        while previous is not None:
            span = previous.declaration.form.span
            budget.step(span)
            budget.reserve(span)
            chain.append(previous)
            previous = previous.previous
        minimum = maximum = None
        for entry in reversed(chain):
            new_min = self._bound(entry.minimum, expressions)
            new_max = self._bound(entry.maximum, expressions)
            try:
                minimum, maximum = _refined_bounds(entry, minimum, maximum, new_min, new_max)
            except Diagnostic as error:
                raise _at_occurrence(error, occurrence) from error
        if cell is not None:
            for kind, bound in ((":min", minimum), (":max", maximum)):
                if bound and (cell.value < bound[0] if kind == ":min" else cell.value > bound[0]):
                    span = bound[1]
                    raise _at_occurrence(Diagnostic(
                        f"value for property {prop.declaration.name} violates {kind} "
                        f"(bound at {span.source}:{span.line}:{span.column})", operand,
                        related=((span, f"Property {kind} bound"),)), occurrence)

    def _bound(self, attribute: ScopedPropertyOption | None, expressions: Mapping[int, _Value]):
        if attribute is None:
            return None
        option = attribute.option
        cell = self.demand.force(expressions[id(option)])
        return cell.value, option.operand.span

    def unused_templates(self):
        # Preserve S3 checks where a schema is not used by an occurrence.
        # An unused descendant can still need an inherited bound or default.
        checks, budget = self.checks, self.budget
        selected, with_defaults = set(), set()
        for name, schema in checks.resolved.items():
            span = schema.declaration.name.span
            budget.step(span)
            if name not in self.used:
                for member in schema.members.values():
                    budget.step(span)
                    if not isinstance(member, ResolvedProperty):
                        continue
                    if member.default is not None:
                        budget.reserve(span, 2)
                        with_defaults.add(member)
                        selected.add(id(member.default.option))
                    while member is not None:
                        budget.step(span)
                        for bound in (member.minimum, member.maximum):
                            if bound is not None:
                                budget.reserve(span)
                                selected.add(id(bound.option))
                        member = member.previous
        if not selected:
            return
        for name in checks.names:
            form = checks.resolved[name.name].declaration.form
            budget.step(name.span)
            budget.reserve(name.span)
            versions = _Versions(self.demand, self.schema_captures[id(form)], template=True)
            for option, expr in checks.options[id(form)]:
                budget.step(expr.span)
                if id(option) not in selected:
                    continue
                start = len(self.demand.warnings)
                try:
                    cell = self.demand.force(versions.plan(expr), template=True)
                except _InstanceValue:
                    budget.step(expr.span, len(self.demand.warnings) - start)
                    del self.demand.warnings[start:]
                else:
                    budget.reserve(expr.span)
                    checks.values[id(option)] = cell
        checks.validate_constraints(with_defaults)

    def run_file(self, plan):
        budget, demand = self.budget, self.demand
        exports, top_roots = {}, []
        self.body(plan, _Versions(demand), top_roots, exports)
        ordered = []
        # Preorder yields the parent before opening its child iterator. Fill
        # that scope's children in encounter order before advancing.
        for occurrence in self.tree.preorder():
            visit = self.visits[occurrence]
            decl = visit.plan.decl
            budget.step(decl.name.span)
            budget.reserve(decl.name.span, 2)
            ordered.append(occurrence)
            self.parent = demand.origin = occurrence
            if visit.plan.enabled is not None:
                visit.flag = visit.capture.plan(visit.plan.enabled)
            versions = _Versions(demand, visit.capture)
            if decl.schema is not None:
                try:
                    self.feature(visit, versions)
                except Diagnostic as error:
                    raise _at_occurrence(error, occurrence) from error
            self.body(visit.plan.body, versions, visit.body_roots, visit.constants, visit=visit)
        self.parent = demand.origin = None

        # No ordinary dotted lookup has run: all labels and public handles
        # are now available, independent of enablement.
        for occurrence in ordered:
            visit = self.visits[occurrence]
            budget.step(visit.plan.decl.name.span)
            visit.own = visit.flag is not None and bool(demand.restrict(visit.flag, ":enabled"))
            parent = self.visits.get(occurrence.parent)
            visit.enabled = visit.own and (parent is None or parent.enabled)
        for root in top_roots:
            demand.force(root)
        results, indices = [], {}
        for occurrence in ordered:
            visit = self.visits[occurrence]
            decl = visit.plan.decl
            span = decl.name.span
            budget.step(span)
            if visit.flag is not None:
                demand.force(visit.flag)
            if visit.enabled and visit.missing is not None:
                raise _at_occurrence(Diagnostic(f"missing required property: {visit.missing}", span),
                                     occurrence)
            properties, constants = {}, {}
            for name, prop in visit.properties.items():
                value = prop.value
                budget.step(value.span)
                cell = None if value.op == "absent" else demand.force(value)
                self._bounds(prop.member, visit.bounds, cell, prop.operand, occurrence)
                if budget.facts is not None:
                    binder = prop.member.declaration.form.items[1]
                    budget.facts.add(binder.span, name, "member", value.typ,
                                     value=None if cell is None else cell.value,
                                     instance=decl.name.span, indices=occurrence.loop_indices)
                budget.reserve(value.span, 2)
                properties[name] = StaticMemberResult(value.typ, cell, prop.member.declaration.form.span)
            for roots in (visit.schema_roots, visit.body_roots):
                for root in roots:
                    demand.force(root)
            for name, (value, member_span) in visit.constants.items():
                budget.step(member_span)
                budget.reserve(member_span, 2)
                cell = None if value.op == "unavailable constant" else demand.force(value)
                constants[name] = StaticMemberResult(value.typ if cell is None else cell.type,
                                                     cell, member_span)
            budget.reserve(span, 3)
            indices[occurrence] = len(results)
            results.append(StaticNodeResult(
                decl.name, indices.get(occurrence.parent), decl.compatible, decl.label, decl.form.span,
                occurrence.loop_indices, visit.own, visit.enabled, visit.missing is None,
                MappingProxyType(properties), MappingProxyType(constants)))
        self.unused_templates()
        globals_ = []
        for name, (value, span) in exports.items():
            budget.reserve(span, 2)
            globals_.append(ConstantExport(name, demand.force(value), span))
        if plan:
            budget.step(plan[-1].span, len(globals_) + len(results) + len(demand.warnings))
        return StaticFileResult(tuple(globals_), _format_warnings(demand.warnings), self.checks.names, tuple(results))


def elaborate(sites, schema_sites, budget: _Budget,
              removed_head: tuple[int, Span] | None) -> StaticFileResult:
    registry = register_schema_sites(schema_sites, budget=budget)
    schemas = resolve_schemas(registry, budget=budget)
    syntax = index_node_syntax(sites, schemas, budget=budget, removed_head=removed_head)
    checks = _SchemaChecks(registry, schemas, budget, instances=True)
    plan = _check_file(sites, checks, syntax, budget)
    return _Elaborator(budget, checks).run_file(plan)
