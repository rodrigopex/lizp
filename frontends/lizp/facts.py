"""Record what the compiler resolves, for editor tooling.

Compiler stages call ``active()`` and, only when a recording is active, note
declarations, file scopes and resolved references. Outside ``recording()``
nothing is stored and compiler output is unaffected. Facts accumulate as
compilation proceeds, so those found before an error survive it.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from .reader import Span


@dataclass
class NativeFact:
    name: str
    id: int
    args: tuple[str, ...]
    result: str | None
    effects: str
    binding: str | None = None
    c_function: str | None = None
    library: str | None = None
    declaration: Span | None = None  # The whole declaring form.
    name_span: Span | None = None


@dataclass
class ScopeFact:
    imports: set[str] = field(default_factory=set)
    aliases: dict[str, str] = field(default_factory=dict)
    alias_spans: dict[str, Span] = field(default_factory=dict)
    exposed: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class ReferenceFact:
    """One resolved name occurrence: what it names and where that is declared."""

    span: Span
    kind: str  # native, constant, local, function
    name: str
    target: Span | None = None
    detail: str | None = None


@dataclass
class Facts:
    natives: dict[str, NativeFact] = field(default_factory=dict)
    namespaces: set[str] = field(default_factory=set)
    scopes: dict[str, ScopeFact] = field(default_factory=dict)
    references: list[ReferenceFact] = field(default_factory=list)
    macros: dict[str, Span] = field(default_factory=dict)
    traits: dict[str, Span] = field(default_factory=dict)

    def native(self, descriptor, declaration: Span | None = None,
               name_span: Span | None = None) -> None:
        native = descriptor.native if hasattr(descriptor, "native") else descriptor
        fact = self.natives.get(native.name)
        if fact is None:
            args = ("text",) if native.text_arg else tuple(arg.value.removeprefix("type.") for arg in native.args)
            fact = NativeFact(native.name, native.id, args,
                              native.result.value.removeprefix("type.") if native.result else None,
                              native.effects.name.lower().replace("_", "-"))
            self.natives[native.name] = fact
        if native.id:
            fact.id = native.id
        if hasattr(descriptor, "binding_kind"):
            fact.binding = descriptor.binding_kind
            fact.c_function = descriptor.symbol
        if hasattr(descriptor, "library"):
            fact.library = descriptor.library
        if declaration is not None:
            fact.declaration, fact.name_span = declaration, name_span

    def reference(self, span: Span | None, kind: str, name: str,
                  target: Span | None = None, detail: str | None = None) -> None:
        if span is not None:
            self.references.append(ReferenceFact(span, kind, name, target, detail))


_FACTS: ContextVar[Facts | None] = ContextVar("lizp_facts", default=None)


def active() -> Facts | None:
    return _FACTS.get()


@contextmanager
def recording() -> Iterator[Facts]:
    facts = Facts()
    token = _FACTS.set(facts)
    try:
        yield facts
    finally:
        _FACTS.reset(token)
