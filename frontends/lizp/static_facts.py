"""Optional observations from the static compiler, never inputs to evaluation."""

from dataclasses import dataclass, field

from .reader import Span
from .static_values import StaticType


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
        site = span, span.fragment, name, kind
        fact = StaticReference(span, name, kind, typ if isinstance(typ, StaticType) else None,
                               value, target, instance, indices)
        if value is None and instance is None and not indices:
            self.checked[site] = fact
        else:
            # Memoized values can be reached through several dependency paths.
            origin = instance, instance.fragment if instance is not None else None, indices
            found = self.evaluated.setdefault(site, {})
            if value is not None or origin not in found:
                found[origin] = fact

    def freeze(self) -> tuple[StaticReference, ...]:
        return tuple(fact for site in dict.fromkeys((*self.checked, *self.evaluated))
                     for fact in (self.evaluated[site].values() if site in self.evaluated
                                  else (self.checked[site],)))
