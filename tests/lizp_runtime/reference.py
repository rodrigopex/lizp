"""Independent fixed-width evaluator for the Lizp counter fixture."""

from __future__ import annotations

from dataclasses import dataclass, field

U32_MAX = (1 << 32) - 1
OK = 0
NATIVE_FAULT = 13


class CheckedFault(Exception):
    pass


@dataclass(frozen=True)
class NativeCall:
    native_id: int
    args: tuple[int, ...]


@dataclass(frozen=True)
class Invocation:
    label: str
    status: int
    results: tuple[int, ...] | None
    state: int
    trace: tuple[NativeCall, ...]


@dataclass
class Reference:
    """Source-specific state and checked u32/native semantics."""

    total: int = 3
    calls: list[NativeCall] = field(default_factory=list)

    def add(self, native_id: int, left: int, right: int) -> int:
        self.calls.append(NativeCall(native_id, (left, right)))
        if left > U32_MAX - right:
            raise CheckedFault("u32 addition overflow")
        return left + right

    def invoke(self, label: str, operation: str, argument: int | None = None) -> Invocation:
        self.calls.clear()
        status = OK
        results: tuple[int, ...] | None
        if operation == "default":
            results = (self.total,)
        elif operation == "update":
            if argument is None:
                raise ValueError("update requires an argument")
            try:
                doubled = self.add(100, argument, argument)
                updated = self.add(300, self.total, doubled)
            except CheckedFault:
                status, results = NATIVE_FAULT, None
            else:
                self.total = updated
                results = (self.total,)
        elif operation == "choose":
            if argument is None:
                raise ValueError("choose requires a Boolean argument")
            flag = int(argument != 0)
            self.calls.append(NativeCall(301, (1 if flag else 0,)))
            results = (self.total if flag else 0,)
        elif operation == "short":
            # `and nil ...` returns false without calling app.predicate.
            results = (0,)
        elif operation == "fault":
            self.calls.append(NativeCall(303, ()))
            status, results = NATIVE_FAULT, None
        else:
            raise ValueError(f"unknown fixture operation: {operation}")
        return Invocation(label, status, results, self.total, tuple(self.calls))
