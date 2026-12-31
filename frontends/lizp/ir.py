"""The scalar Lizp -> package v1 boundary (no serialization)."""
from dataclasses import dataclass
from enum import Enum, IntEnum, auto

from tools.bvm_package import Place

from .reader import Diagnostic, Span
from .scalar import Cell as Cell, Scalar as Scalar


class Profile(IntEnum):
    THREAD = 0
    INLINE = 1


class Effects(IntEnum):
    NONBLOCKING = 0
    MAY_BLOCK = 1
    INLINE_SAFE = 2


@dataclass(frozen=True)
class Native:
    name: str
    id: int
    args: tuple[Scalar, ...]
    result: Scalar | None
    effects: Effects


@dataclass(frozen=True)
class Slot:
    initial: Cell
    persistent_name: str | None  # None means compiler-private backing cell
    span: Span


class Op(Enum):
    LABEL = auto()
    PUSH = auto()
    LOAD = auto()
    STORE = auto()
    DROP = auto()
    JMP = auto()
    JZ = auto()
    NATIVE = auto()
    HALT = auto()


@dataclass(frozen=True)
class Instruction:
    op: Op
    operand: Cell | Native | Place | int | None
    span: Span
    inlined_from: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Entry:
    name: str | None
    id: int
    profile: Profile
    args: tuple[Scalar, ...]
    result: Scalar | None
    code: tuple[Instruction, ...]


@dataclass(frozen=True)
class Behavior:
    name: str
    interface_id: int
    entries: tuple[Entry, ...]
    slots: tuple[Slot, ...]
    imports: tuple[Native, ...]

    @property
    def persistent_cells(self) -> int:
        return sum(slot.persistent_name is not None for slot in self.slots)

    @property
    def private_cells(self) -> int:
        return len(self.slots) - self.persistent_cells


@dataclass(frozen=True)
class Lowered:
    behaviors: tuple[Behavior, ...]
    warnings: tuple[Diagnostic, ...]
