"""Declarations and values for immutable, macro-evaluator-only records."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from itertools import islice
from typing import Literal

from .static_diagnostics import duplicate_definition
from .static_syntax import _Syntax
from .reader import Diagnostic, ListNode, Literal as Atom, Span, Symbol, node_size


@dataclass(frozen=True, slots=True)
class Slot:
    name: str
    initform: _Syntax
    type: Literal["symbol", "list"] | None
    read_only: bool
    visible_through: int
    span: Span


@dataclass(frozen=True, slots=True, eq=False)
class Structure:
    name: str
    parent: "Structure | None"
    slots: tuple[Slot, ...]
    span: Span


@dataclass(frozen=True, slots=True)
class Operation:
    owner: Structure
    kind: Literal["make", "predicate", "copy", "access"]
    order: int
    index: int = -1

    @property
    def inherited_slot(self) -> Slot | None:
        inherited = len(self.owner.parent.slots) if self.owner.parent is not None else 0
        return self.owner.slots[self.index] if self.kind == "access" and self.index < inherited else None

    @property
    def span(self) -> Span:
        if self.kind == "access" and self.inherited_slot is None:
            return self.owner.slots[self.index].span
        return self.owner.span


@dataclass(frozen=True, slots=True, eq=False)
class Record:
    type: Structure
    values: "tuple[_Syntax | Record, ...]"
    span: Span


def _name(node: _Syntax) -> Symbol:
    if not isinstance(node, Symbol) or node.name.startswith((":", "&")) or "." in node.name:
        raise Diagnostic("structure-definition: expected unqualified identifier", node.span)
    return node


def _slot(node: _Syntax, visible_through: int) -> Slot:
    if not isinstance(node, ListNode):
        name = _name(node)
        return Slot(name.name, Atom(False, name.span), None, False, visible_through, name.span)
    if not node.items:
        raise Diagnostic("structure-definition: expected slot name", node.span)
    name = _name(node.items[0])
    initform = node.items[1] if len(node.items) > 1 else Atom(False, name.span)
    slot_type, read_only = None, False
    seen = {}
    for i in range(2, len(node.items), 2):
        key = node.items[i]
        if not isinstance(key, Symbol) or key.name not in (":type", ":read-only"):
            raise Diagnostic("structure-definition: unsupported slot option", key.span)
        if key.name in seen:
            raise duplicate_definition(f"structure-definition: duplicate slot option {key.name}",
                                       key.span, seen[key.name], "First slot option")
        if i + 1 == len(node.items):
            raise Diagnostic("structure-definition: missing operand for slot option", key.span)
        seen[key.name] = key.span
        value = node.items[i + 1]
        if key.name == ":type":
            if not isinstance(value, Symbol) or value.name not in ("symbol", "list"):
                raise Diagnostic("structure-definition: expected slot type symbol or list", value.span)
            slot_type = value.name
        else:
            if not isinstance(value, Atom) or type(value.value) is not bool:
                raise Diagnostic("structure-definition: :read-only expects literal t or nil", value.span)
            read_only = value.value
    return Slot(name.name, initform, slot_type, read_only, visible_through, name.span)


def parse_structure(form: ListNode, types: dict[str, Structure], visible_through: int,
                    charge_work: Callable[[int, Span], None]) -> Structure:
    charge_work(node_size(form), form.span)
    if len(form.items) < 2:
        raise Diagnostic("structure-definition: expected (defstruct name slots...)", form.span)
    header = form.items[1]
    parent = None
    if isinstance(header, ListNode):
        if len(header.items) != 2:
            raise Diagnostic("structure-definition: expected (name (:include earlier-type ...))",
                             header.span)
        name = _name(header.items[0])
        include = header.items[1]
        if (not isinstance(include, ListNode) or len(include.items) < 2
                or not isinstance(include.items[0], Symbol) or include.items[0].name != ":include"):
            raise Diagnostic("structure-definition: expected one :include", include.span)
        parent_name = _name(include.items[1])
        parent = types.get(parent_name.name)
        if parent is None:
            raise Diagnostic(f"structure-definition: unknown included structure {parent_name.name}",
                             parent_name.span)
    else:
        name = _name(header)
    count = (len(parent.slots) if parent is not None else 0) + len(form.items) - 2
    # Reserve for the flattened slot layout, type name and entire operation family.
    charge_work(2 * count + 4, name.span)
    slots = list(parent.slots) if parent is not None else []
    indices = {slot.name: i for i, slot in enumerate(slots)}
    if parent is not None:
        overridden = {}
        for override in islice(include.items, 2, None):
            if not isinstance(override, ListNode) or len(override.items) != 2:
                raise Diagnostic("structure-definition: expected (inherited-slot initform)", override.span)
            key = _name(override.items[0])
            if key.name not in indices:
                raise Diagnostic(f"structure-definition: unknown inherited slot {key.name}", key.span)
            if key.name in overridden:
                raise duplicate_definition(f"structure-definition: duplicate override {key.name}",
                                           key.span, overridden[key.name], "First slot override")
            overridden[key.name] = key.span
            index = indices[key.name]
            slots[index] = replace(slots[index], initform=override.items[1],
                                   visible_through=visible_through)
    for node in islice(form.items, 2, None):
        slot = _slot(node, visible_through)
        if slot.name in indices:
            first = slots[indices[slot.name]].span
            raise duplicate_definition(f"structure-definition: duplicate slot {slot.name}",
                                       slot.span, first, "First slot definition")
        indices[slot.name] = len(slots)
        slots.append(slot)
    return Structure(name.name, parent, tuple(slots), name.span)


def operations(structure: Structure, order: int) -> Iterator[tuple[str, Operation]]:
    name = structure.name
    yield f"make-{name}", Operation(structure, "make", order)
    yield f"{name}-p", Operation(structure, "predicate", order)
    yield f"copy-{name}", Operation(structure, "copy", order)
    for index, slot in enumerate(structure.slots):
        yield f"{name}-{slot.name}", Operation(structure, "access", order, index)
