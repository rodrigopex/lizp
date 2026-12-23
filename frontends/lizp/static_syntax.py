"""Syntax shared by static declaration parsing and editor tooling."""

from collections.abc import Callable, Iterable, Iterator
from enum import Enum, auto
from itertools import islice
from typing import TYPE_CHECKING

from .reader import Fresh, ListNode, Literal, Symbol, node_size
from .scalar import ARITHMETIC, COMPARISONS

if TYPE_CHECKING:
    from .static_eval import _Budget


SCHEMA_INCLUDE = ":include"
PUBLIC_SCHEMA = "deffeature"
SCHEMA_PRIMITIVE = "$deffeature"
REFINE_PROPERTY = "$refineprop"
SCHEMA_FORMS = frozenset((SCHEMA_PRIMITIVE,))
SCHEMA_SYNTAX = SCHEMA_FORMS | {PUBLIC_SCHEMA}
PROPERTY_FORMS = frozenset(("defprop", REFINE_PROPERTY))
_Syntax = ListNode | Literal | Symbol | Fresh
DeclarationSite = tuple[_Syntax, int]  # syntax and its written depth


def operator_display(head: Symbol) -> str:
    """Use the public spelling retained by transparent schema lowering."""
    if head.name == SCHEMA_PRIMITIVE and head.spelling == PUBLIC_SCHEMA:
        return PUBLIC_SCHEMA
    return head.name


class Site(Enum):
    TOP = auto()
    SCHEMA = auto()
    NODE = auto()
    CONTROL = auto()
    EXPRESSION = auto()


_SCALARS = frozenset(("and", "or", "not", "i32", "u32", *ARITHMETIC, *COMPARISONS))
STATIC_OPERATORS = _SCALARS | SCHEMA_FORMS | PROPERTY_FORMS | {
    "progn", "when", "if", "let", "dotimes", "assert", "format", "setf", "defvar",
    "defconst", "feature", "feature-group",
}
_PROPERTY_VALUES = frozenset((":default", ":min", ":max"))
_NODE_NON_VALUES = frozenset((":compatible", ":label", ":status"))


def keyword(node: _Syntax) -> bool:
    return isinstance(node, Symbol) and node.name.startswith(":")


def property_value_positions(items: tuple, start: int, *, strict: bool) -> Iterator[int]:
    for index in range(start, len(items) - 1, 2):
        if strict and (not keyword(items[index]) or keyword(items[index + 1])):
            break
        if isinstance(items[index], Symbol) and items[index].name in _PROPERTY_VALUES:
            yield index + 1


def map_operands(node: ListNode, site: Site,
                 visit: Callable[[_Syntax, Site, int], _Syntax], *,
                 check_bound: Callable[[_Syntax], None] | None = None,
                 fixed_nodes: Callable[[int], None] | None = None,
                 stop_at_bad_options: bool = False) -> ListNode:
    """Visit static operand slots in source order; leave literal slots alone.

    This is classification, not grammar validation. The backend still checks
    malformed forms and declaration placement in its original order.
    Only a top-level declaration `progn` propagates the definition site.
    For expansion and completion, stop at a malformed option boundary so
    a shifted option does not turn its literal operand into an expression.
    Kconfig substitution retains the established diagnostics for malformed
    input.
    """
    items = node.items
    if not items or not isinstance(items[0], Symbol):
        return node
    op, count = items[0].name, len(items)
    operands: list[tuple[int, Site]] = []
    bindings: list[tuple[int, ListNode]] = []

    def operand(index: int, child_site: Site = Site.EXPRESSION):
        operands.append((index, child_site))

    body, body_site = count, Site.EXPRESSION
    if op == "progn":
        body, body_site = 1, site
    elif op in ("if", "when"):
        if count > 1:
            operand(1)
        body = 2
        body_site = Site.CONTROL if site in (Site.TOP, Site.NODE, Site.CONTROL) else Site.EXPRESSION
    elif op in _SCALARS:
        body = 1
    elif op in ("setf", "defconst", "defvar") and count > 2:
        operand(2)
    elif op == "assert" and count > 1:
        operand(1)
        if count > 3 and isinstance(items[2], Symbol) and items[2].name == ":message":
            operand(3)
    elif op == "format":
        body = 2
    elif op in SCHEMA_SYNTAX:
        body, body_site = 2, Site.SCHEMA
        if count > 1 and keyword(items[1]):
            # An option in the missing name slot does not start a body.
            body = count
        elif count > 2 and keyword(items[2]):
            if items[2].name != SCHEMA_INCLUDE or (count > 3 and keyword(items[3])):
                body = count  # invalid header; do not visit its operands as a body
            else:
                body = 4
    elif op in PROPERTY_FORMS:
        for index in property_value_positions(items, 3, strict=stop_at_bad_options):
            operand(index)
    elif op in ("feature", "feature-group"):
        body, body_site = 2, Site.NODE
        while body < count and keyword(items[body]):
            key = items[body].name
            if stop_at_bad_options and (body + 1 == count or keyword(items[body + 1])):
                body = count  # missing operand; do not start a body inside the header
                break
            if body + 1 < count and (key == ":enabled" or
                                     (op == "feature" and key not in _NODE_NON_VALUES)):
                operand(body + 1)
            body += 2
    elif op in ("let", "dotimes") and count > 1 and isinstance(items[1], ListNode):
        body = 2
        body_site = Site.CONTROL if site in (Site.TOP, Site.NODE, Site.CONTROL) else Site.EXPRESSION
        binder = items[1]
        if op == "dotimes":
            if check_bound is not None and len(binder.items) == 2:
                check_bound(binder.items[1])
        else:
            for index, row in enumerate(binder.items):
                if isinstance(row, ListNode) and len(row.items) == 2:
                    bindings.append((index, row))

    for index in range(body, count):
        if (body_site is Site.SCHEMA or (stop_at_bad_options and body_site is Site.NODE)) and keyword(items[index]):
            # A misplaced/repeated option is not a Kconfig lookup on a
            # purported parent name.
            break
        operand(index, Site.EXPRESSION if op == "if" and index > 3 else body_site)

    if fixed_nodes is not None:
        # Account for the retained list and non-operand syntax. The operands
        # charge their own final nodes only after any macro expansion.
        visited = sum(node_size(items[i]) for i, _ in operands)
        visited += sum(node_size(row.items[1]) for _, row in bindings)
        fixed_nodes(node.nodes - visited)
    changes: dict[int, _Syntax] = {}
    rows = {}
    for index, row in bindings:
        value = visit(row.items[1], Site.EXPRESSION, 3)
        if value is not row.items[1]:
            rows[index] = ListNode((row.items[0], value), row.span)
    if rows:
        binder = items[1]
        changes[1] = ListNode(tuple(rows.get(i, row) for i, row in enumerate(binder.items)), binder.span)
    for index, child_site in operands:
        child = items[index]
        updated = visit(child, child_site, 1)
        if updated is not child:
            changes[index] = updated
    if not changes:
        return node
    return ListNode(tuple(changes.get(i, child) for i, child in enumerate(items)), node.span)


def declaration_sequence(forms: Iterable[_Syntax], budget: "_Budget", depth: int, *,
                         check_head_depth: bool = False,
                         on_group: Callable[[ListNode, int], None] | None = None
                         ) -> Iterator[DeclarationSite]:
    """Splice only direct declaration sequences, never control or value slots."""
    stack = [iter(forms)]
    while stack:
        form = next(stack[-1], None)
        if form is None:
            stack.pop()
        else:
            level = depth + len(stack) - 1
            if (isinstance(form, ListNode) and form.items and
                    isinstance(form.items[0], Symbol) and form.items[0].name == "progn"):
                # No lowered record; the group still costs written work and
                # depth. Schema and node context scans also check list heads.
                budget.visit(form.span, level)
                if check_head_depth:
                    budget.visit(form.items[0].span, level + 1)
                else:
                    budget.step(form.items[0].span)
                if on_group is not None:
                    on_group(form, level)
                stack.append(islice(form.items, 1, None))
            else:
                yield form, level
