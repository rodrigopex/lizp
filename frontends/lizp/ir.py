"""The scalar Lizp -> package v1 boundary (no serialization)."""
from dataclasses import dataclass
from enum import Enum, IntEnum, auto

from tools.bvm_package import ObjectOperand, Place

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
    object_args: tuple[ObjectOperand, ...] = ()
    text_arg: bool = False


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
    ENTER = auto()
    LEAVE = auto()


@dataclass(frozen=True)
class Enter:
    destination: Place
    source: Place | None = None


@dataclass(frozen=True)
class ObjectCall:
    native: Native
    places: tuple[Place, ...]


@dataclass(frozen=True)
class TextEnter:
    offset: int
    capacity: int


@dataclass(frozen=True)
class TextCall:
    native: Native
    operand: bytes | int  # Literal bytes or a text-buffer ordinal.


@dataclass(frozen=True)
class FormatCall:
    buffer: int
    types: tuple[Scalar, ...]
    chunks: tuple[bytes, ...]


@dataclass(frozen=True)
class Instruction:
    op: Op
    operand: Cell | Native | Place | Enter | ObjectCall | TextEnter | TextCall | FormatCall | int | None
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
    native_defaults: tuple[tuple[Place, Cell], ...] = ()
    persistent_registers: tuple[tuple[int, int], ...] = ()
    scope_depth: int = 0
    selection_slots: int = 0
    text_scopes: int = 0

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
