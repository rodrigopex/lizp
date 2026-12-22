"""Optional observations from the static compiler, never inputs to evaluation."""

from dataclasses import dataclass, field

from .reader import Span
from .static_values import StaticType


def placement(span: Span | None) -> tuple:
    if span is None:
        return ()
    # Source spans compare by physical coordinates. Expanded occurrences
    # additionally carry a distinct object for each placement in the AST.
    return span, span.fragment, id(span) if span.trace else None


@dataclass(frozen=True, slots=True)
class StaticReference:
    span: Span
    name: str
    kind: str
    type: StaticType | None
    value: int | str | None = field(default=None, repr=False)
    target: Span | None = None
    instance: Span | None = None
    indices: tuple[int, ...] = ()


class StaticFacts:
    def __init__(self):
        self.checked = {}
        self.evaluated = {}

    def add(self, span, name, kind, typ, *, value=None, target=None, instance=None, indices=()):
        site = placement(span), name, kind
        fact = StaticReference(span, name, kind, typ if isinstance(typ, StaticType) else None,
                               value, target, instance, indices)
        if value is None and instance is None and not indices:
            self.checked[site] = fact
        else:
            # Memoized values can be reached through several dependency paths.
            origin = placement(instance), indices
            found = self.evaluated.setdefault(site, {})
            if value is not None or origin not in found:
                found[origin] = fact

    def freeze(self) -> tuple[StaticReference, ...]:
        return tuple(fact for site in dict.fromkeys((*self.checked, *self.evaluated))
                     for fact in (self.evaluated[site].values() if site in self.evaluated
                                  else (self.checked[site],)))
