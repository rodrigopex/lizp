"""Check written static node declarations and index selected occurrences.

The syntax index is not a tree of instances. The elaborator checks scalar
operands and bodies at their lexical sites, then registers a node only when
execution reaches its declaration. Neither index evaluates source expressions.
"""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum, auto
from types import MappingProxyType

from .reader import Diagnostic, ListNode, Span, Symbol
from .static_eval import _Budget, _SYNTAX, _is_name
from .static_schema import (
    DuplicateDeclaration, PropertyOption, ResolvedSchema, SchemaConstant,
    _BINDINGS, _NODES, _OTHER_DECLARATIONS, _Position, _children, _head, _keyword,
    _schema_name,
)
from .static_syntax import DeclarationSite, PROPERTY_FORMS, SCHEMA_FORMS, declaration_sequence, operator_display


_MAX_NODES = 4096
_CONTROL_BODY_START = {"progn": 1, "if": 2, "when": 2, "let": 2, "dotimes": 2}


@dataclass(frozen=True, slots=True, eq=False)
class NodeDecl:
    form: ListNode
    name: Symbol
    compatible: Symbol | None
    schema: ResolvedSchema | None  # None for feature-group
    label: Symbol | None
    enabled: _SYNTAX | None  # None means omitted, not an evaluated flag
    assignments: Mapping[str, PropertyOption]  # canonical property names, in option order
    body: tuple[_SYNTAX, ...]  # written sequence, retained for context and evaluator checks


def _literal_name(node: _SYNTAX, role: str) -> Symbol:
    if not isinstance(node, Symbol) or not _is_name(node.name):
        raise Diagnostic(f"expected a literal unqualified {role}", node.span)
    return node


def _parse_node(form: ListNode, head: Symbol, schemas: Mapping[str, ResolvedSchema],
                budget: _Budget, depth: int) -> tuple[NodeDecl, dict[str, PropertyOption]]:
    budget.visit(head.span, depth + 1)
    if len(form.items) < 2:
        raise Diagnostic(f"{head.name} requires a name", form.span)
    binder = form.items[1]
    budget.visit(binder.span, depth + 1)
    name = _literal_name(binder, "node name")
    group = head.name == "feature-group"
    options: dict[str, PropertyOption] = {}
    start = 2
    while start < len(form.items) and _keyword(form.items[start]):
        keyword = form.items[start]
        budget.visit(keyword.span, depth + 1)
        key = keyword.name
        first = options.get(key)
        if first is not None:
            raise DuplicateDeclaration(f"node option: {key}", keyword.span, first.keyword.span)
        if group and key not in (":label", ":enabled"):
            raise Diagnostic(f"option is not allowed on a feature-group: {key}", keyword.span)
        if key == ":status":
            raise Diagnostic("unsupported node option: :status", keyword.span)
        if start + 1 == len(form.items) or _keyword(form.items[start + 1]):
            raise Diagnostic(f"missing operand for node option {key}", keyword.span)
        budget.reserve(keyword.span, 2)  # option and option index entry
        options[key] = PropertyOption(keyword, form.items[start + 1])
        start += 2

    if not group and ":compatible" not in options:
        raise Diagnostic("feature requires a literal :compatible schema", name.span)
    compatible, schema, label, enabled = None, None, None, None
    assignments: dict[str, PropertyOption] = {}
    if not group:
        operand = options[":compatible"].operand
        budget.step(operand.span)
        compatible = _schema_name(operand)
        schema = schemas.get(compatible.name)
        if schema is None:
            raise Diagnostic(f"unknown compatible schema: {compatible.name}", compatible.span)
    for key, option in options.items():
        operand = option.operand
        budget.visit(operand.span, depth + 1)
        if key == ":compatible":
            continue
        if key == ":label":
            label = _literal_name(operand, "label")
        elif key == ":enabled":
            enabled = operand
        else:
            assert schema is not None  # groups permit no assignments
            prop = key[1:]
            member = schema.members.get(prop)
            if member is None:
                raise Diagnostic(f"unknown property assignment: {key}", option.keyword.span)
            if isinstance(member, SchemaConstant):
                raise Diagnostic(f"cannot assign to schema constant: {key}", option.keyword.span)
            budget.reserve(option.keyword.span)
            assignments[prop] = option
    size = len(form.items) - start
    budget.step(form.span, size)
    budget.reserve(form.span, 1 + size)  # declaration and retained body entries
    return (NodeDecl(form, name, compatible, schema, label, enabled,
                     MappingProxyType(assignments), form.items[start:]), options)


class _Site(Enum):
    TOP = auto()
    NODE = auto()
    CONTROL = auto()
    EXPRESSION = auto()


@dataclass(frozen=True, slots=True)
class NodeSyntax:
    _declarations: Mapping[int, NodeDecl]
    _structural: Mapping[int, ListNode]  # retain identities even for streamed input forms
    _budget: _Budget

    def declaration(self, form: _SYNTAX) -> NodeDecl | None:
        self._budget.step(form.span)
        return self._declarations.get(id(form))

    def is_structural(self, form: _SYNTAX) -> bool:
        """Whether a written control encloses a node, irrespective of selection."""
        self._budget.step(form.span)
        return id(form) in self._structural


def index_node_syntax(sites: Iterable[DeclarationSite], schemas: Mapping[str, ResolvedSchema], *,
                      budget: _Budget, removed_head: tuple[int, Span] | None = None) -> NodeSyntax:
    """Index original source sites after indexing and resolving all schemas.

    The caller supplies the same invocation budget used for schema setup.
    Top-level groups have already been spliced and registered schema
    bodies have already received their placement check. ``removed_head``
    gives the position and span of the first removed top-level group head
    that exceeds this syntax index's depth limit, if any.
    All other scopes are visited, even zero-trip and unselected control
    bodies. The scalar checker still owns scalar grammar, names and types.
    """
    declarations: dict[int, NodeDecl] = {}
    structural: dict[int, ListNode] = {}

    def visit(form: _SYNTAX, depth: int, site: _Site, position: _Position = _Position.FORM) -> bool:
        budget.visit(form.span, depth)
        if not isinstance(form, ListNode):
            return False
        head = _head(form) if position is _Position.FORM else None
        op = head.name if head is not None else None
        if op in _NODES:
            if site is _Site.EXPRESSION:
                raise Diagnostic(f"{op} is only allowed in a static declaration body or its controls",
                                 head.span)
            decl, options = _parse_node(form, head, schemas, budget, depth)
            budget.reserve(form.span)
            declarations[id(form)] = decl
            for key, option in options.items():
                if key not in (":compatible", ":label"):
                    visit(option.operand, depth + 1, _Site.EXPRESSION)
            for child, level in declaration_sequence(decl.body, budget, depth + 1, check_head_depth=True):
                if _keyword(child):
                    raise Diagnostic("node options must precede the body", child.span)
                visit(child, level, _Site.NODE)
            return True
        if op in SCHEMA_FORMS:
            if site is not _Site.TOP:
                raise Diagnostic(f"{operator_display(head)} must be a direct top-level declaration", head.span)
            # Skip only a known, already checked schema site, not just any
            # declaration that happens to have a matching name.
            name = form.items[1] if len(form.items) > 1 else None
            schema = schemas.get(name.name) if isinstance(name, Symbol) else None
            if schema is None or schema.declaration.form is not form:
                raise Diagnostic("expected a registered top-level schema declaration", form.span)
            return False
        if op in PROPERTY_FORMS:
            raise Diagnostic(f"{op} must be a direct schema member declaration", head.span)
        if op in _OTHER_DECLARATIONS:
            raise Diagnostic(f"{op} is not permitted in static source", head.span)
        if op in _BINDINGS and site not in (_Site.TOP, _Site.NODE):
            raise Diagnostic(f"{op} must be a direct top-level, schema or node declaration", head.span)

        start = _CONTROL_BODY_START.get(op) if site is not _Site.EXPRESSION else None
        contains_node = False
        for index, (child, child_position) in enumerate(_children(form, op, position)):
            # if has at most two body slots, even in a malformed call.
            body_slot = start is not None and index >= start and (op != "if" or index <= 3)
            child_site = _Site.CONTROL if body_slot else _Site.EXPRESSION
            if visit(child, depth + 1, child_site, child_position):
                contains_node = True
        if contains_node:
            budget.reserve(form.span)
            structural[id(form)] = form
        return contains_node

    def check_removed_head(index):
        if removed_head is not None and removed_head[0] == index:
            budget.visit(removed_head[1], budget.depth + 1)

    count = 0
    for form, depth in sites:
        check_removed_head(count)
        visit(form, depth, _Site.TOP)
        count += 1
    check_removed_head(count)
    return NodeSyntax(MappingProxyType(declarations), MappingProxyType(structural), budget)


@dataclass(frozen=True, slots=True, eq=False)
class NodeOccurrence:
    declaration: NodeDecl
    parent: "NodeOccurrence | None"
    depth: int
    loop_indices: tuple[int, ...]  # optional provenance, outermost loop first


class NodeTree:
    """Selected identity, independent of enablement and scalar values."""

    def __init__(self, budget: _Budget):
        self._budget = budget
        self._children: dict[NodeOccurrence | None, dict[str, NodeOccurrence]] = {None: {}}
        self._labels: dict[str, NodeOccurrence] = {}

    def add(self, decl: NodeDecl, parent: NodeOccurrence | None = None, *,
            loop_indices: tuple[int, ...] = ()) -> NodeOccurrence:
        """Register one selected visit; a repeated visit is not idempotent.

        Attach the caller's capture to the returned occurrence, not to the
        written declaration. Optional zero-based loop indices distinguish
        repeated visits to the same source span in diagnostics. The caller
        accounts for their creation; this tree keeps the original tuple.
        """
        siblings = self._children.get(parent)
        if siblings is None:
            raise ValueError("parent is not an occurrence in this tree")
        name, label = decl.name, decl.label
        depth = 1 if parent is None else parent.depth + 1
        budget = self._budget
        budget.step(name.span, 2 + (label is not None))
        if len(self._children) - 1 == _MAX_NODES:
            raise Diagnostic("static existing node limit exceeded (4096)", name.span)
        if max(depth, len(loop_indices)) > budget.depth:
            raise Diagnostic("static node depth limit exceeded", name.span)
        first = siblings.get(name.name)
        if first is not None:
            self._duplicate("sibling node name", name, first.declaration.name, loop_indices, first)
        if label is not None:
            first = self._labels.get(label.name)
            if first is not None:
                first_label = first.declaration.label
                assert first_label is not None
                self._duplicate("node label", label, first_label, loop_indices, first)
        # Reserve the occurrence, parent-to-children index and sibling entry,
        # plus the optional label index entry, before mutating any index.
        budget.reserve(name.span, 3 + (label is not None))
        node = NodeOccurrence(decl, parent, depth, loop_indices)
        self._children[node] = {}
        siblings[name.name] = node
        if label is not None:
            self._labels[label.name] = node
        return node

    def _duplicate(self, kind: str, use: Symbol, first_use: Symbol, indices: tuple[int, ...],
                   first: NodeOccurrence) -> None:
        description = f"{kind}: {use.name}"
        if indices or first.loop_indices:
            self._budget.step(use.span, len(indices) + len(first.loop_indices))
            description += f" (loop indices {indices}; first loop indices {first.loop_indices})"
        raise DuplicateDeclaration(description, use.span, first_use.span)

    def by_label(self, name: str, span: Span) -> NodeOccurrence | None:
        """Look up a canonical explicit label (not a name or a path)."""
        self._budget.step(span)
        return self._labels.get(name)

    def by_path(self, names: Iterable[str], span: Span) -> NodeOccurrence | None:
        """Look up successive canonical sibling names, starting at the root."""
        parent = None
        for name in names:
            self._budget.step(span)
            parent = self._children[parent].get(name)
            if parent is None:
                return None
        return parent

    def children(self, parent: NodeOccurrence | None = None) -> Iterator[NodeOccurrence]:
        """Iterate a scope's selected children after registering them all."""
        for child in self._children[parent].values():
            self._budget.step(child.declaration.name.span)
            yield child

    def preorder(self) -> Iterator[NodeOccurrence]:
        """Visit the completed tree in depth-first sibling encounter order."""
        stack = [self.children()]
        while stack:
            node = next(stack[-1], None)
            if node is None:
                stack.pop()
                continue
            yield node
            if self._children[node]:
                stack.append(self.children(node))
