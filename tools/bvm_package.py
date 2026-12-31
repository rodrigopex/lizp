"""Independent host analysis for v1 and opted-in fixed-machine v2–v6.

This is analysis only. It does not execute packages, provision firmware
bindings, or make a deployment admission decision. The caller supplies the
trusted firmware contract and inclusive resource limits explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import hashlib
from typing import Mapping


class Type(IntEnum):
    BOOL = 0
    I32 = 1
    U32 = 2


class Profile(IntEnum):
    THREAD = 0
    INLINE = 1


class Effect(IntEnum):
    NONBLOCKING = 0
    MAY_BLOCK = 1
    INLINE_SAFE = 2


class Representation(IntEnum):
    OBJECT = 0
    BOOL = 1
    I32 = 2
    U32 = 3
    U16 = 4

    @property
    def scalar_type(self) -> Type:
        return Type.U32 if self is Representation.U16 else Type(self - 1)


READ, WRITE, RW = 1, 2, 3
MAX_LOCATION_DEPTH = 4


class Outcome(IntEnum):
    ACCEPT = 0
    PACKAGE_CAPACITY = 1
    FORMAT = 2
    VERSION = 3
    INTERFACE = 4
    CAPABILITY = 5
    DATA_CAPACITY = 6
    BINDING_CAPACITY = 7
    STACK_CAPACITY = 8
    FUEL_CAPACITY = 9
    CODE = 10
    VERIFY_SCRATCH = 11
    CONTROL_FLOW = 12
    PROFILE = 13
    STACK_SHAPE = 14
    STACK_CLAIM = 15
    FUEL_CLAIM = 16
    LOCATION_CAPACITY = 17
    LIFETIME = 18


class AnalysisError(ValueError):
    """Deterministic package outcome, optionally associated with an entry/PC."""

    def __init__(self, outcome: Outcome, detail: str, entry_id: int | None = None,
                 offset: int | None = None):
        super().__init__(detail)
        self.outcome = outcome
        self.entry_id = entry_id
        self.offset = offset


class ConfigurationError(ValueError):
    """Invalid trusted provisioning; not a package rejection outcome."""


@dataclass(frozen=True)
class Signature:
    args: tuple[Type, ...] = ()
    results: tuple[Type, ...] = ()


@dataclass(frozen=True)
class EntryContract:
    id: int
    profile: Profile
    signature: Signature
    fuel_limit: int


@dataclass(frozen=True)
class NativeContract:
    id: int
    effects: Effect
    signature: Signature
    callable: bool = True


MSLEEP_NATIVE_ID = 0x5A4D0001
TYPED_PACKAGE_VERSION = 3
LOCATION_PACKAGE_VERSION = 4
LIFETIME_PACKAGE_VERSION = 5
INDEXED_PACKAGE_VERSION = 6
TYPED_ENTRY_ID = 1
ENTER, LEAVE = 8, 9  # Lifetime packages only; not part of the raw assembler.
BORROWED, LOCAL, PERSISTENT = 0, 1, 2


@dataclass(frozen=True)
class ObjectParameter:
    position: int
    rights: int
    authority_id: int
    type_id: int


@dataclass(frozen=True, order=True)
class Place:
    authority_id: int
    path: tuple[tuple[int, int], ...]  # (member ID, child type ID or zero on the leaf)
    representation: Representation
    origin: int = BORROWED
    index: int = 0
    selection: int = 0  # One-based index cell, or zero.
    array_step: int = 0  # One-based path step, or zero.
    extent: int = 0

    def wire_key(self):
        return (*self.root_key(), self.selection, tuple(member for member, _ in self.path))

    def root_key(self):
        return self.origin, self.authority_id, self.index

    def array_key(self):
        return self.root_key(), self.path[:self.array_step]


@dataclass(frozen=True)
class MemberGrant:
    rights: int
    representation: Representation
    child_type_id: int = 0
    extent: int = 0


@dataclass(frozen=True)
class LocationPolicy:
    objects: tuple[ObjectParameter, ...]
    types: Mapping[int, Mapping[int, MemberGrant]]
    capacity: int
    lifetime: LifetimePolicy | None = None
    selection_capacity: int | None = None  # None preserves v4/v5.
    text: TextPolicy | None = None


@dataclass(frozen=True)
class TextPolicy:
    capacity: int
    scope_capacity: int
    natives: frozenset[int]


TEXT_FORMAT, TEXT_VIEW, TEXT_LITERAL = 1, 2, 3
TEXT_SENTINEL = 65535


@dataclass(frozen=True)
class TextSite:
    kind: int
    ref: int = 0
    data: bytes = b""


@dataclass(frozen=True)
class TextPlans:
    buffers: tuple[tuple[int, int], ...]
    sites: Mapping[int, TextSite]

    def encode(self) -> bytes:
        if not self.buffers and not self.sites:
            return b""
        rows, data = bytearray(), bytearray()
        for pc, site in sorted(self.sites.items()):
            if len(site.data) > 65535 or len(data) + len(site.data) > 65535:
                raise ValueError("ASCII extension exceeds 65535 bytes")
            rows.extend(_words(pc) + bytes((site.kind,)) +
                        _words(site.ref, len(data), len(site.data)))
            data.extend(site.data)
        if 5 + 4 * len(self.buffers) + len(rows) + len(data) > 65535:
            raise ValueError("ASCII extension exceeds 65535 bytes")
        return (b"\x01" + _words(len(self.buffers), len(self.sites)) +
                b"".join(_words(*b) for b in self.buffers) + bytes(rows) + bytes(data))


def _words(*values):
    return b"".join(v.to_bytes(2, "little") for v in values)


@dataclass(frozen=True)
class ObjectOperand:
    position: int
    type_id: int
    rights: int


@dataclass(frozen=True)
class LifetimePolicy:
    # By type ID: (local count, persistent count).
    registers: Mapping[int, tuple[int, int]]
    copy_types: frozenset[int]
    natives: Mapping[int, tuple[ObjectOperand, ...]]
    scope_capacity: int


@dataclass(frozen=True)
class LifetimePlans:
    enters: tuple[tuple[int, int], ...]
    defaults: tuple[tuple[int, int], ...]
    calls: Mapping[int, tuple[tuple[int, int, int], ...]]
    text: TextPlans | None = None

    def encode(self) -> bytes:
        def u16(n):
            return n.to_bytes(2, "little")

        count = sum(map(len, self.calls.values()))
        if max(len(self.enters), len(self.defaults), len(self.calls), count) > 65535:
            raise ValueError("lifetime plan table exceeds wire count")
        rows, args = bytearray(), bytearray()
        for pc, operands in sorted(self.calls.items()):
            rows.extend(u16(pc) + u16(len(args) // 4) + bytes((len(operands),)))
            for place, position, rights in operands:
                args.extend(u16(place) + bytes((position, rights)))
        return (b"".join(u16(n) for n in (len(self.enters), len(self.defaults), len(self.calls), count))
                + b"".join(u16(dst) + u16(src) for dst, src in self.enters)
                + b"".join(u16(dst) + bits.to_bytes(4, "little") for dst, bits in self.defaults)
                + bytes(rows) + bytes(args))


@dataclass(frozen=True)
class SleepContract:
    """Host projection of immutable fixed-machine authority, not target validation."""

    sleep_native_id: int
    max_call_ms: int
    max_invocation_ms: int


def validate_sleep_contract(sleep: SleepContract) -> None:
    _config(type(sleep) is SleepContract, "msleep contract has the wrong type")
    _config(type(sleep.sleep_native_id) is int and
            sleep.sleep_native_id == MSLEEP_NATIVE_ID, "wrong msleep native ID")
    _config(_uint(sleep.max_call_ms, 0x7FFFFFFF) and sleep.max_call_ms > 0,
            "max-call-ms must be in 1..INT32_MAX")
    _config(_uint(sleep.max_invocation_ms, 0xFFFFFFFF) and
            sleep.max_invocation_ms >= sleep.max_call_ms,
            "max-invocation-ms must be in max-call-ms..UINT32_MAX")


@dataclass(frozen=True)
class Provisioning:
    interface_id: int
    entries: tuple[EntryContract, ...]
    natives: Mapping[int, NativeContract]
    grants: frozenset[int]
    package_bytes: int
    stack_cells: int
    data_cells: int
    binding_slots: int
    verifier_scratch_bytes: int


@dataclass(frozen=True)
class EntryAnalysis:
    id: int
    code_offset: int
    code_length: int
    instruction_count: int
    stack_cells: int
    fuel: int
    scratch_bytes: int


@dataclass(frozen=True)
class CodeResources:
    instruction_count: int
    stack_cells: int
    fuel: int
    scratch_bytes: int
    sleep_calls: int = 0
    sleep_reservation_ms: int = 0


@dataclass(frozen=True)
class Analysis:
    interface_id: int
    entries: tuple[EntryAnalysis, ...]
    slot_types: tuple[Type, ...]
    imports: tuple[int, ...]
    fingerprint: bytes
    sleep_calls: int = 0
    sleep_reservation_ms: int = 0
    location_slots: int = 0


@dataclass(frozen=True)
class _Entry:
    id: int
    length: int
    stack_claim: int
    fuel_claim: int
    profile: Profile
    signature: Signature


@dataclass(frozen=True)
class _Native:
    id: int
    effects: Effect
    signature: Signature


@dataclass(frozen=True)
class _Instruction:
    pc: int
    op: int
    end: int
    arg: int = 0
    typ: Type | None = None


def _fail(outcome: Outcome, detail: str, entry: int | None = None,
          offset: int | None = None) -> None:
    raise AnalysisError(outcome, detail, entry, offset)


def _config(condition: bool, detail: str) -> None:
    if not condition:
        raise ConfigurationError(detail)


def _uint(value: object, maximum: int | None = None) -> bool:
    return (type(value) is int and value >= 0 and
            (maximum is None or value <= maximum))


def _validate_signature(signature: object, owner: str) -> None:
    _config(isinstance(signature, Signature), f"{owner} signature is not a Signature")
    assert isinstance(signature, Signature)
    for label, types in (("arguments", signature.args), ("results", signature.results)):
        _config(isinstance(types, tuple), f"{owner} {label} must be an ordered tuple")
        _config(len(types) <= 255, f"{owner} {label} exceed the wire count")
        _config(all(type(typ) is Type for typ in types),
                f"{owner} {label} contain an unsupported type")


def _validate_provisioning(provisioning: Provisioning) -> tuple[EntryContract, ...]:
    """Validate trusted inputs before inspecting package bytes."""
    _config(isinstance(provisioning, Provisioning), "provisioning has the wrong type")
    _config(_uint(provisioning.interface_id, 0xFFFFFFFF) and
            provisioning.interface_id != 0, "interface ID must be a nonzero u32")
    for name in ("package_bytes", "stack_cells", "data_cells", "binding_slots",
                 "verifier_scratch_bytes"):
        value = getattr(provisioning, name)
        _config(_uint(value), f"{name} must be a nonnegative integer")

    try:
        entries = tuple(provisioning.entries)
    except (TypeError, AttributeError):
        raise ConfigurationError("entries must be an iterable of entry descriptors") from None
    _config(bool(entries), "trusted interface must declare at least one entry")
    entry_ids: set[int] = set()
    for entry in entries:
        _config(isinstance(entry, EntryContract), "entry descriptor has the wrong type")
        _config(_uint(entry.id, 0xFFFFFFFF), "entry ID must be a u32")
        _config(entry.id not in entry_ids, f"duplicate expected entry ID {entry.id}")
        entry_ids.add(entry.id)
        _config(type(entry.profile) is Profile, f"entry {entry.id} has an invalid profile")
        _config(_uint(entry.fuel_limit), f"entry {entry.id} fuel limit must be nonnegative")
        _validate_signature(entry.signature, f"entry {entry.id}")
        _config(entry.id != 0 or not entry.signature.args,
                "default entry must not declare arguments")

    _config(isinstance(provisioning.natives, Mapping),
            "native registry must be a mapping")
    for key, native in provisioning.natives.items():
        _config(_uint(key, 0xFFFFFFFF) and key != 0,
                "native registry keys must be nonzero u32 IDs")
        _config(isinstance(native, NativeContract),
                f"native registry row {key} has the wrong descriptor type")
        _config(_uint(native.id, 0xFFFFFFFF) and native.id != 0,
                f"native descriptor {key} ID must be a nonzero u32")
        _config(key == native.id,
                f"native registry key {key} disagrees with descriptor ID {native.id}")
        _config(type(native.effects) is Effect,
                f"native {key} has an invalid effects value")
        _config(type(native.callable) is bool,
                f"native {key} callable marker must be bool")
        _validate_signature(native.signature, f"native {key}")

    try:
        grants = tuple(provisioning.grants)
    except (TypeError, AttributeError):
        raise ConfigurationError("grants must be an iterable of native IDs") from None
    for native_id in grants:
        _config(_uint(native_id, 0xFFFFFFFF) and native_id != 0,
                "grant IDs must be nonzero u32 values")
        _config(native_id in provisioning.natives,
                f"grant {native_id} is absent from the trusted native registry")
    return tuple(sorted(entries, key=lambda entry: entry.id))


def _u16(data: bytes, at: int) -> int:
    return int.from_bytes(data[at:at + 2], "little")


def _u32(data: bytes, at: int) -> int:
    return int.from_bytes(data[at:at + 4], "little")


def _types(data: bytes, at: int, argc: int, resultc: int) -> tuple[Type, ...]:
    try:
        return tuple(Type(t) for t in data[at:at + argc + resultc])
    except ValueError:
        _fail(Outcome.FORMAT, "unknown scalar type")
    raise AssertionError("unreachable")


def _signature_bytes(sig: Signature) -> bytes:
    return bytes((len(sig.args), len(sig.results), *(int(t) for t in sig.args + sig.results)))


def location_section(objects: tuple[ObjectParameter, ...],
                     places: Mapping[Place, int], *, lifetime: LifetimePlans | None = None,
                     indexed=False) -> bytes:
    """Encode the bounded location section; policy validation is separate."""
    if indexed and lifetime is None:
        raise ValueError("indexed locations require lifetime plans")
    result = bytearray((len(objects),))
    for obj in objects:
        result.extend((obj.position, obj.rights))
        result.extend(obj.authority_id.to_bytes(4, "little"))
        result.extend(obj.type_id.to_bytes(4, "little"))
    result.extend(len(places).to_bytes(2, "little"))
    ordered = sorted(places, key=Place.wire_key)
    rows = bytearray()
    for place in ordered:
        rows.extend(place.authority_id.to_bytes(4, "little"))
        rows.extend((place.representation, places[place], len(place.path)))
        if lifetime is not None:
            rows.extend((place.origin,))
            rows.extend(place.index.to_bytes(2, "little"))
        elif place.origin != BORROWED or place.index != 0:
            raise ValueError("owned locations require package v5")
        if indexed:
            rows.extend((place.array_step,))
            rows.extend(place.extent.to_bytes(2, "little"))
        elif place.selection or place.array_step or place.extent:
            raise ValueError("indexed locations require package v6")
        for member, child in place.path:
            rows.extend(member.to_bytes(4, "little"))
            rows.extend(child.to_bytes(4, "little"))
    if indexed:
        result.extend(len(rows).to_bytes(4, "little"))
    result.extend(rows)
    if indexed:
        for place in ordered:
            result.extend(place.selection.to_bytes(2, "little"))
    extension = lifetime.text.encode() if lifetime is not None and lifetime.text is not None else b""
    if extension and not indexed:
        raise ValueError("ASCII extension requires package v6")
    return (bytes(result) + (lifetime.encode() if lifetime is not None else b"") +
            (len(extension).to_bytes(4, "little") + extension if indexed else b""))


def interface_fingerprint(interface_id: int, entries: tuple[EntryContract, ...],
                          imports: tuple[NativeContract, ...], *,
                          package_version: int = 1,
                          sleep: SleepContract | None = None, locations: bytes = b"") -> bytes:
    """Return the canonical versioned interface fingerprint (v1 by default).

    Descriptor rows are validated and sorted by stable ID before encoding.
    Duplicate IDs and out-of-wire-range values are rejected.
    """
    if not _uint(interface_id, 0xFFFFFFFF) or interface_id == 0:
        raise ValueError("interface ID must be a nonzero u32")
    if type(entries) is not tuple or type(imports) is not tuple:
        raise ValueError("entry and import descriptors must be tuples")
    if not 1 <= len(entries) <= 0xFFFF or len(imports) > 0xFFFF:
        raise ValueError("entry/import descriptor count exceeds wire range")
    checked_entries = []
    for entry in entries:
        if type(entry) is not EntryContract:
            raise ValueError("entry descriptor has the wrong type")
        if not _uint(entry.id, 0xFFFFFFFF):
            raise ValueError("entry ID must be a u32")
        if type(entry.profile) is not Profile:
            raise ValueError(f"entry {entry.id} has an invalid profile")
        _validate_signature(entry.signature, f"entry {entry.id}")
        checked_entries.append(entry)
    checked_imports = []
    for native in imports:
        if type(native) is not NativeContract:
            raise ValueError("native descriptor has the wrong type")
        if not _uint(native.id, 0xFFFFFFFF) or native.id == 0:
            raise ValueError("native ID must be a nonzero u32")
        if type(native.effects) is not Effect:
            raise ValueError(f"native {native.id} has an invalid effects value")
        _validate_signature(native.signature, f"native {native.id}")
        checked_imports.append(native)
    checked_entries.sort(key=lambda item: item.id)
    checked_imports.sort(key=lambda item: item.id)
    if len({entry.id for entry in checked_entries}) != len(checked_entries):
        raise ValueError("duplicate entry ID")
    if len({native.id for native in checked_imports}) != len(checked_imports):
        raise ValueError("duplicate native ID")
    if type(package_version) is not int or package_version not in (
            1, 2, TYPED_PACKAGE_VERSION, LOCATION_PACKAGE_VERSION, LIFETIME_PACKAGE_VERSION,
            INDEXED_PACKAGE_VERSION):
        raise ValueError("unsupported package version")
    if package_version == 2:
        validate_sleep_contract(sleep)
    if package_version == TYPED_PACKAGE_VERSION and sleep is not None:
        raise ValueError("package v3 does not support sleep")
    if package_version >= LOCATION_PACKAGE_VERSION:
        if not locations or sleep is not None:
            raise ValueError(f"package v{package_version} requires a location section and no sleep")
    elif locations:
        raise ValueError("only packages v4 and later have a location section")
    preimage = bytearray(f"BVM-IFACE-v{package_version}\0".encode("ascii"))
    preimage.extend((0).to_bytes(1, "little"))
    preimage.extend(interface_id.to_bytes(4, "little"))
    preimage.extend(len(checked_entries).to_bytes(2, "little"))
    for entry in checked_entries:
        preimage.extend(entry.id.to_bytes(4, "little"))
        preimage.append(int(entry.profile))
        preimage.extend(_signature_bytes(entry.signature))
    preimage.extend(len(checked_imports).to_bytes(2, "little"))
    for native in checked_imports:
        preimage.extend(native.id.to_bytes(4, "little"))
        preimage.append(int(native.effects))
        preimage.extend(_signature_bytes(native.signature))
    if package_version == 2:
        for value in (sleep.sleep_native_id, sleep.max_call_ms, sleep.max_invocation_ms):
            preimage.extend(value.to_bytes(4, "little"))
    preimage.extend(locations)
    return hashlib.sha256(preimage).digest()


def _sleep_profile(imports, entry_id, profile, signature, decoded, sleep):
    """Run only after decode, forward edges and reachability succeed."""
    if sleep is not None and any(
            native.id == sleep.sleep_native_id and
            (native.effects != Effect.MAY_BLOCK or
             native.signature != Signature((Type.I32,), (Type.I32,)))
            for native in imports):
        _fail(Outcome.INTERFACE, "msleep import must match the exact descriptor", entry_id)
    for native in imports:
        if native.effects == Effect.MAY_BLOCK and not (
                sleep is not None and native.id == sleep.sleep_native_id and
                native.signature == Signature((Type.I32,), (Type.I32,))):
            _fail(Outcome.PROFILE, "MAY_BLOCK import is disallowed", entry_id)
    if sleep is None:
        return 0
    if (entry_id != 1 or profile != Profile.THREAD or
            signature != Signature((Type.U32,), (Type.U32,))):
        _fail(Outcome.PROFILE, "v2 requires fixed THREAD entry 1, u32 -> u32", entry_id)
    limit = sleep.max_invocation_ms // sleep.max_call_ms
    count = 0
    for item in decoded.values():
        if item.op == 7 and imports[item.arg].id == sleep.sleep_native_id:
            count += 1
            if count > limit:
                _fail(Outcome.PROFILE, "msleep reservation exceeds max-invocation-ms",
                      entry_id, item.pc)
    return count


def analyze_code_resources(code: bytes, slots: tuple[Type, ...],
                           imports: tuple[NativeContract, ...], entry_id: int,
                           profile: Profile, signature: Signature, *,
                           sleep: SleepContract | None = None, typed: bool = False,
                           location_rights: tuple[int, ...] = (),
                           places: tuple[Place, ...] = (),
                           lifetime: LifetimePlans | None = None) -> CodeResources:
    """Analyze one trusted-host code slice using the package verifier's rules."""
    if type(code) is not bytes or not 1 <= len(code) <= 0xFFFF:
        raise ValueError("code slice length must be in 1..65535 bytes")
    if lifetime is not None and lifetime.text is not None and (not typed or profile != Profile.THREAD or sleep):
        _fail(Outcome.PROFILE, "ASCII extension requires a typed THREAD entry without sleep", entry_id)
    if sleep is not None:
        validate_sleep_contract(sleep)
    elif any(native.effects == Effect.MAY_BLOCK for native in imports):
        # Preserve the legacy trusted-host emitter's v1 diagnostic precedence.
        raise AnalysisError(Outcome.PROFILE, "MAY_BLOCK import is disallowed", entry_id)
    internal_imports = tuple(_Native(n.id, n.effects, n.signature) for n in imports)
    read_only = len(signature.args) if typed else 0
    decoded = _decode(code, slots, internal_imports, entry_id, read_only, location_rights, lifetime, places)
    edges = _edges(decoded, entry_id)
    _reachable(decoded, edges, entry_id)
    count = _sleep_profile(internal_imports, entry_id, profile, signature, decoded, sleep)
    if profile == Profile.INLINE and any(
            item.op == 7 and internal_imports[item.arg].effects != Effect.INLINE_SAFE
            for item in decoded.values()):
        raise AnalysisError(Outcome.PROFILE,
                            "INLINE entry calls a non-INLINE_SAFE native", entry_id)
    peak, fuel = _flow(
        _Entry(entry_id, len(code), 0xFFFF, 0xFFFF, profile, signature),
        decoded, edges, slots, internal_imports, typed=typed, lifetime=lifetime)
    scratch = 2 * len(code) + len(decoded) * (4 + peak) + peak
    return CodeResources(len(decoded), peak, fuel, scratch, count,
                         count * sleep.max_call_ms if sleep else 0)


def _decode(code: bytes, slots: tuple[Type, ...], imports: tuple[_Native, ...],
            entry_id: int, read_only: int = 0,
            location_rights: tuple[int, ...] = (),
            lifetime: LifetimePlans | None = None,
            places: tuple[Place, ...] = ()) -> dict[int, _Instruction]:
    ins: dict[int, _Instruction] = {}
    pc = 0
    while pc < len(code):
        op = code[pc]
        width = {0: 1, 1: 6, 2: 3, 3: 3, 4: 1, 5: 3, 6: 3, 7: 3}.get(op)
        if lifetime is not None and op in (ENTER, LEAVE):
            width = 3 if op == ENTER else 1
        if width is None or pc + width > len(code):
            _fail(Outcome.CODE, "unknown or truncated instruction", entry_id, pc)
        end = pc + width
        arg = 0
        typ = None
        if op == 1:
            try:
                typ = Type(code[pc + 1])
            except ValueError:
                _fail(Outcome.CODE, "unknown PUSH type", entry_id, pc)
            bits = _u32(code, pc + 2)
            if typ == Type.BOOL and bits > 1:
                _fail(Outcome.CODE, "noncanonical bool literal", entry_id, pc)
        elif op in (2, 3, 5, 6, 7, ENTER):
            arg = _u16(code, pc + 1)
            if op in (2, 3) and arg >= len(slots):
                _fail(Outcome.CODE, "slot ordinal out of range", entry_id, pc)
            if op == 3 and arg < read_only:
                _fail(Outcome.CODE, "STORE to read-only argument slot", entry_id, pc)
            location = arg - (len(slots) - len(location_rights))
            if op in (2, 3) and location >= 0 and not (
                    location_rights[location] & (READ if op == 2 else WRITE)):
                _fail(Outcome.CODE, "location lacks instruction permission", entry_id, pc)
            site = lifetime.text.sites.get(pc) if lifetime and lifetime.text else None
            if op == 7 and arg >= len(imports) and not (
                    arg == TEXT_SENTINEL and site and site.kind == TEXT_FORMAT):
                _fail(Outcome.CODE, "import ordinal out of range", entry_id, pc)
            if op == ENTER and arg >= len(lifetime.enters):
                _fail(Outcome.CODE, "ENTER plan ordinal out of range", entry_id, pc)
            if op == ENTER:
                dest = lifetime.enters[arg][0]
                if dest != TEXT_SENTINEL and places and places[dest].selection:
                    typ = Type.U32
        ins[pc] = _Instruction(pc, op, end, arg, typ)
        pc = end
    return ins


def _edges(ins: dict[int, _Instruction], entry_id: int
           ) -> dict[int, tuple[int, ...]]:
    starts = set(ins)
    edges: dict[int, tuple[int, ...]] = {}
    for item in ins.values():
        if item.op in (5, 6):
            if item.arg < item.end or item.arg not in starts:
                _fail(Outcome.CONTROL_FLOW, "branch target is not a forward instruction start",
                      entry_id, item.pc)
            if item.op == 6 and item.end not in starts:
                _fail(Outcome.CONTROL_FLOW, "JZ has no fallthrough instruction",
                      entry_id, item.pc)
            edges[item.pc] = (item.arg,) if item.op == 5 else (item.end, item.arg)
        elif item.op != 0:
            if item.end not in starts:
                _fail(Outcome.CONTROL_FLOW, "instruction has no fallthrough", entry_id, item.pc)
            edges[item.pc] = (item.end,)
        else:
            edges[item.pc] = ()
    return edges


def _reachable(ins: dict[int, _Instruction], edges: dict[int, tuple[int, ...]],
               entry_id: int) -> None:
    seen: set[int] = set()
    todo = [0]
    while todo:
        here = todo.pop()
        if here not in seen:
            seen.add(here)
            todo.extend(edges[here])
    if len(seen) != len(ins):
        first = next(pc for pc in ins if pc not in seen)
        _fail(Outcome.CONTROL_FLOW, "unreachable instruction", entry_id, first)


def _flow(entry: _Entry, ins: dict[int, _Instruction],
          edges: dict[int, tuple[int, ...]], slots: tuple[Type, ...],
          imports: tuple[_Native, ...], *, typed: bool = False,
          lifetime: LifetimePlans | None = None) -> tuple[int, int]:
    initial = () if typed else entry.signature.args
    shapes: dict[int, tuple[Type, ...]] = {0: initial}
    if len(initial) > entry.stack_claim:
        _fail(Outcome.STACK_CLAIM, "arguments exceed stack claim", entry.id, 0)
    peak = len(initial)
    longest: dict[int, int] = {}
    for pc in sorted(ins):
        item = ins[pc]
        # The CFG is forward-only, so all predecessors have already propagated.
        incoming = shapes.pop(pc, None)
        if incoming is None:
            continue
        stack = list(incoming)
        peak = max(peak, len(stack))
        if item.op == 1:
            assert item.typ is not None
            stack.append(item.typ)
        elif item.op == 2:
            stack.append(slots[item.arg])
        elif item.op == 3:
            if not stack or stack[-1] != slots[item.arg]:
                _fail(Outcome.STACK_SHAPE, "STORE underflow or type mismatch", entry.id, pc)
            stack.pop()
        elif item.op == 4:
            if not stack:
                _fail(Outcome.STACK_SHAPE, "DROP underflow", entry.id, pc)
            stack.pop()
        elif item.op == 6:
            if not stack or stack[-1] != Type.BOOL:
                _fail(Outcome.STACK_SHAPE, "JZ requires bool", entry.id, pc)
            stack.pop()
        elif item.op == ENTER and item.typ is not None:
            if not stack or stack[-1] != Type.U32:
                _fail(Outcome.STACK_SHAPE, "selection ENTER requires a u32 index", entry.id, pc)
            stack.pop()
        elif item.op == 7:
            if item.arg == TEXT_SENTINEL:
                data = lifetime.text.sites[pc].data
                sig = Signature(tuple(Type(t) for t in data[1:1 + data[0]]), (Type.BOOL,))
            else:
                sig = imports[item.arg].signature
            if sig.args and (len(stack) < len(sig.args) or
                             tuple(stack[-len(sig.args):]) != sig.args):
                _fail(Outcome.STACK_SHAPE, "NATIVE argument underflow or type mismatch",
                      entry.id, pc)
            if sig.args:
                del stack[-len(sig.args):]
            stack.extend(sig.results)
        elif item.op == 0 and tuple(stack) != entry.signature.results:
            _fail(Outcome.STACK_SHAPE, "HALT result shape mismatch", entry.id, pc)
        peak = max(peak, len(stack))
        if len(stack) > entry.stack_claim:
            _fail(Outcome.STACK_CLAIM, "transfer output exceeds stack claim", entry.id, pc)
        for successor in edges[pc]:
            shape = tuple(stack)
            previous = shapes.get(successor)
            if previous is None:
                shapes[successor] = shape
            elif previous != shape:
                _fail(Outcome.STACK_SHAPE, "incompatible incoming stack shapes",
                      entry.id, successor)
    for pc in reversed(sorted(ins)):
        item = ins[pc]
        longest[pc] = 1 + max((longest[n] for n in edges[pc]), default=0)
    return peak, longest[0]


def analyze(package: bytes, provisioning: Provisioning) -> Analysis:
    """Analyze package bytes against an explicitly supplied trusted fixture.

    Raise :class:`AnalysisError` with the first frozen-spec outcome on
    rejection. This does not execute code or establish target suitability.
    """
    return _analyze(package, provisioning)


def _validate_location_policy(policy: LocationPolicy, scalar_count: int) -> None:
    _config(type(policy) is LocationPolicy and isinstance(policy.objects, tuple) and
            isinstance(policy.types, Mapping), "invalid location policy")
    argc = scalar_count + len(policy.objects)
    indexed = policy.selection_capacity is not None
    _config(not indexed or (policy.lifetime is not None and _uint(policy.selection_capacity, 65535)),
            "invalid indexed location capacity")
    _config((bool(policy.objects) or policy.lifetime is not None) and argc <= 255 and
            _uint(policy.capacity, 65535) and
            len(policy.types) <= 65535 and (policy.types or policy.text is not None),
            "invalid location counts/capacity")
    for type_id, members in policy.types.items():
        _config(_uint(type_id, 0xFFFFFFFF) and type_id != 0 and
                isinstance(members, Mapping) and 0 < len(members) <= 65535,
                "invalid location type descriptor")
        for member_id, member in members.items():
            _config(_uint(member_id, 0xFFFFFFFF) and member_id != 0 and type(member) is MemberGrant
                    and type(member.rights) is int and member.rights in ((READ, WRITE, RW) if indexed else (READ, RW))
                    and type(member.representation) is Representation
                    and _uint(member.child_type_id, 0xFFFFFFFF) and _uint(member.extent, 65535)
                    and (indexed or member.extent == 0), "invalid location member grant")
            _config(member.child_type_id in policy.types if member.representation is Representation.OBJECT
                    else member.child_type_id == 0, "invalid location member child type")
    previous, authorities = -1, set()
    for obj in policy.objects:
        _config(type(obj) is ObjectParameter and _uint(obj.position, argc - 1)
                and obj.position > previous and type(obj.rights) is int and obj.rights in (READ, RW)
                and _uint(obj.authority_id, 0xFFFFFFFF) and obj.authority_id != 0
                and obj.authority_id not in authorities and _uint(obj.type_id, 0xFFFFFFFF)
                and obj.type_id in policy.types, "invalid object parameter")
        previous = obj.position
        authorities.add(obj.authority_id)
    if (life := policy.lifetime) is not None:
        _config(type(life) is LifetimePolicy and _uint(life.scope_capacity, 65535) and
                isinstance(life.registers, Mapping) and isinstance(life.natives, Mapping) and
                type(life.copy_types) is frozenset,
                "invalid lifetime policy")
        _config(all(_uint(typ, 0xFFFFFFFF) and typ in policy.types and type(counts) is tuple and len(counts) == 2
                    and all(_uint(count, 65535) for count in counts)
                    for typ, counts in life.registers.items()) and
                sum(map(sum, life.registers.values())) + len(policy.objects) <= 65535 and
                all(_uint(typ, 0xFFFFFFFF) and typ in policy.types for typ in life.copy_types),
                "invalid owned register grants")


def analyze_fixed(package: bytes, provisioning: Provisioning, *,
                  sleep: SleepContract | None = None, typed: bool = False,
                  locations: LocationPolicy | None = None) -> Analysis:
    """Host fixed-machine analysis; does not validate C wrapper/user identity."""
    entries = _validate_provisioning(provisioning)
    if typed or locations is not None:
        _config(sleep is None and len(entries) == 1 and entries[0].id == TYPED_ENTRY_ID
                and entries[0].profile == Profile.THREAD and len(entries[0].signature.results) <= 1,
                "typed machine requires thread body 1 with at most one result and no sleep")
        if locations is not None:
            _validate_location_policy(locations, len(entries[0].signature.args))
            if (life := locations.lifetime) is not None:
                for ident, args in life.natives.items():
                    _config(_uint(ident, 0xFFFFFFFF) and type(args) is tuple,
                            "invalid object native grant")
                    n = provisioning.natives.get(ident)
                    _config(n is not None and 0 < len(args) <= 255 - len(n.signature.args) and
                            all(type(a) is ObjectOperand and
                                _uint(a.position, len(args) + len(n.signature.args) - 1) and
                                _uint(a.type_id, 0xFFFFFFFF) and a.type_id in locations.types and
                                type(a.rights) is int and a.rights in (READ, RW)
                                for a in args) and
                            all(x.position < y.position for x, y in zip(args, args[1:])),
                            "invalid object native grant")
            if (text := locations.text) is not None:
                _config(type(text) is TextPolicy and locations.selection_capacity is not None and
                        _uint(text.capacity, 65535) and _uint(text.scope_capacity, life.scope_capacity)
                        and type(text.natives) is frozenset and len(text.natives) <= 65535 and
                        all(_uint(id_, 0xFFFFFFFF) and id_ in provisioning.natives and
                            not provisioning.natives[id_].signature.args and
                            len(provisioning.natives[id_].signature.results) <= 1 and id_ not in life.natives
                            for id_ in text.natives), "invalid text authority")
        return _analyze(package, provisioning, fixed=True, typed=True, locations=locations)
    _config(len(entries) == 1 and
            entries[0].signature == Signature((Type.U32,), (Type.U32,)),
            "fixed machine requires one u32 -> u32 signature")
    if sleep is not None:
        validate_sleep_contract(sleep)
        native = provisioning.natives.get(sleep.sleep_native_id)
        _config(native is not None and native.callable and
                native.effects == Effect.MAY_BLOCK and
                native.signature == Signature((Type.I32,), (Type.I32,)),
                "msleep authority must expose the exact callable descriptor")
    return _analyze(package, provisioning, fixed=True, sleep=sleep)


def _location_records(data: bytes, slot_count: int, scalar_count: int):
    objects, places, _ = location_records(data, slot_count, scalar_count)
    return objects, places


def location_records(data: bytes, slot_count: int, scalar_count: int, *, lifetime=False, indexed=False):
    lifetime = lifetime or indexed
    if (len(data) < 3 or not int(not lifetime) <= data[0] <= 255 - scalar_count or
            3 + 10 * data[0] > len(data)):
        _fail(Outcome.FORMAT, "invalid object parameter count")
    objects = []
    pos = 1
    for _ in range(data[0]):
        obj = ObjectParameter(*data[pos:pos + 2], _u32(data, pos + 2), _u32(data, pos + 6))
        if ((objects and obj.position <= objects[-1].position) or obj.rights not in (READ, RW)
                or not obj.authority_id or not obj.type_id):
            _fail(Outcome.FORMAT, "invalid object parameter record")
        objects.append(obj)
        pos += 10
    count = _u16(data, pos)
    if count + slot_count > 65535:
        _fail(Outcome.FORMAT, "location ordinals overflow")
    pos += 2
    place_end = len(data)
    if indexed:
        if len(data) - pos < 4:
            _fail(Outcome.FORMAT, "missing v6 place table length")
        place_end = pos + 4 + _u32(data, pos)
        pos += 4
        if place_end + 2 * count > len(data):
            _fail(Outcome.FORMAT, "truncated v6 place or selection table")
    places = {}
    previous = None
    prefix = 13 if indexed else 10 if lifetime else 7
    for ordinal in range(count):
        if pos + prefix > place_end:
            _fail(Outcome.FORMAT, "truncated location descriptor")
        root = _u32(data, pos)
        repr_id, rights, depth = data[pos + 4:pos + 7]
        origin, index = (data[pos + 7], _u16(data, pos + 8)) if lifetime else (0, 0)
        selection, step, extent = (_u16(data, place_end + 2 * ordinal), data[pos + 10],
                                   _u16(data, pos + 11)) if indexed else (0, 0, 0)
        pos += prefix
        if (not root or not int(not lifetime) <= repr_id <= Representation.U16 or
                rights > RW or (not rights and (not selection or step != depth)) or
                (not (1 <= step <= depth and extent) if selection else bool(step or extent)) or
                (depth == 0 and repr_id != Representation.OBJECT) or
                depth > MAX_LOCATION_DEPTH or pos + 8 * depth > place_end or
                origin not in (BORROWED, LOCAL, PERSISTENT) or (origin == BORROWED and index)):
            _fail(Outcome.FORMAT, "invalid location descriptor")
        path = tuple((_u32(data, pos + 8 * j), _u32(data, pos + 8 * j + 4)) for j in range(depth))
        place = Place(root, path, Representation(repr_id), origin, index, selection, step, extent)
        key = place.wire_key()
        if (any(not member or (child == 0) != (j + 1 == depth and repr_id != Representation.OBJECT)
                for j, (member, child) in enumerate(path)) or
                (previous is not None and key <= previous)):
            _fail(Outcome.FORMAT, "invalid or duplicate location path")
        previous = key
        places[place] = rights
        pos += 8 * depth
    if indexed:
        if pos != place_end:
            _fail(Outcome.FORMAT, "unclaimed v6 place table bytes")
        pos += 2 * count
    if lifetime:
        return tuple(objects), places, _lifetime_records(data[pos:], indexed=indexed)
    if pos != len(data):
        _fail(Outcome.FORMAT, "trailing location bytes")
    return tuple(objects), places, None


def _ascii(data):
    return all(0 < byte < 128 for byte in data)


def _format_record(data):
    if not data or 1 + data[0] > len(data):
        return False
    pos = 1 + data[0]
    if any(t not in (Type.I32, Type.U32) for t in data[1:pos]):
        return False
    for _ in range(data[0] + 1):
        if pos + 2 > len(data):
            return False
        end = pos + 2 + _u16(data, pos)
        if end > len(data) or not _ascii(data[pos + 2:end]):
            return False
        pos = end
    return pos == len(data)


def _text_records(trailer):
    def malformed():
        _fail(Outcome.FORMAT, "malformed v6 ASCII extension")

    if len(trailer) < 4 or _u32(trailer, 0) != len(trailer) - 4 or len(trailer) - 4 > 65535:
        malformed()
    data = trailer[4:]
    if not data:
        return None
    if len(data) < 5 or data[0] != 1:
        malformed()
    buffers, count = _u16(data, 1), _u16(data, 3)
    first = 5 + 4 * buffers
    payload = first + 9 * count
    if not (buffers or count) or payload > len(data):
        malformed()
    ranges = tuple((_u16(data, i), _u16(data, i + 2)) for i in range(5, first, 4))
    if any(not capacity for _, capacity in ranges):
        malformed()
    sites, prior, used = {}, -1, 0
    for row in range(first, payload, 9):
        pc, kind, ref, offset, size = (_u16(data, row), data[row + 2], _u16(data, row + 3),
                                       _u16(data, row + 5), _u16(data, row + 7))
        if pc <= prior or offset != used or payload + used + size > len(data):
            malformed()
        value = data[payload + used:payload + used + size]
        if not ((kind == TEXT_FORMAT and ref < buffers and _format_record(value)) or
                (kind == TEXT_VIEW and ref < buffers and not size) or
                (kind == TEXT_LITERAL and ref == 0 and value.endswith(b"\x00") and _ascii(value[:-1]))):
            malformed()
        sites[pc], prior, used = TextSite(kind, ref, value), pc, used + size
    if payload + used != len(data):
        malformed()
    return TextPlans(ranges, sites)


def _lifetime_records(data, *, indexed=False):
    if len(data) < 8:
        _fail(Outcome.FORMAT, "truncated lifetime plan header")
    nenter, ndefault, ncall, nargs = (_u16(data, offset) for offset in range(0, 8, 2))
    d, c = 8 + 4 * nenter, 8 + 4 * nenter + 6 * ndefault
    a = c + 5 * ncall
    end = a + 4 * nargs
    if not indexed and end != len(data):
        _fail(Outcome.FORMAT, "invalid lifetime plan section extent")
    text = _text_records(data[end:]) if indexed else None
    enters = tuple((_u16(data, i), _u16(data, i + 2)) for i in range(8, d, 4))
    defaults = tuple((_u16(data, i), _u32(data, i + 2)) for i in range(d, c, 6))
    if any(x[0] >= y[0] for x, y in zip(defaults, defaults[1:])):
        _fail(Outcome.FORMAT, "unordered or duplicate persistent default")
    calls, used, prior = {}, 0, -1
    for i in range(c, a, 5):
        pc, first, count = _u16(data, i), _u16(data, i + 2), data[i + 4]
        if pc <= prior or first != used or not 1 <= count <= nargs - used:
            _fail(Outcome.FORMAT, "invalid object call row ordering or extent")
        calls[pc] = tuple((_u16(data, j), data[j + 2], data[j + 3])
                          for j in range(a + 4 * used, a + 4 * (used + count), 4))
        used, prior = used + count, pc
    if used != nargs:
        _fail(Outcome.FORMAT, "unclaimed object operands")
    return LifetimePlans(enters, defaults, calls, text)


def _bind_places(places: Mapping[Place, int], locations: LocationPolicy):
    objects = {obj.authority_id: obj for obj in locations.objects}
    bound = []
    for place, rights in places.items():
        if place.selection and place.selection > locations.selection_capacity:
            _fail(Outcome.LOCATION_CAPACITY, "insufficient selection cells")
        if place.origin == BORROWED:
            root = objects.get(place.authority_id)
            if root is None:
                _fail(Outcome.CAPABILITY, "unknown location root")
            type_id, effective = root.type_id, root.rights
        else:
            counts = locations.lifetime.registers.get(place.authority_id, (0, 0))
            if place.index >= counts[place.origin - 1]:
                _fail(Outcome.CAPABILITY, "owned location exceeds register grant")
            type_id, effective = place.authority_id, RW
        for i, (member_id, child_id) in enumerate(place.path):
            member = locations.types.get(type_id, {}).get(member_id)
            expected = place.representation if i + 1 == len(place.path) else Representation.OBJECT
            if (member is None or member.representation != expected or member.child_type_id != child_id or
                    member.extent != (place.extent if i + 1 == place.array_step else 0)):
                _fail(Outcome.CAPABILITY, "location path or representation mismatch")
            type_id = member.child_type_id
            effective &= member.rights
        if not effective or rights & effective != rights:
            _fail(Outcome.CAPABILITY, "location exceeds effective rights")
        bound.append(type_id)
    return tuple(bound)


def _check_plans(plans, places, bound, policy):
    ordered, rights = tuple(places), tuple(places.values())
    for dest, src in plans.enters:
        if dest == TEXT_SENTINEL and plans.text is not None and src < len(plans.text.buffers):
            continue
        if dest >= len(ordered):
            _fail(Outcome.CAPABILITY, "ENTER destination is out of range")
        place = ordered[dest]
        if place.selection:
            if place.array_step != len(place.path) or src != 65535:
                _fail(Outcome.CAPABILITY, "selection ENTER must end at the array step and cannot copy")
            continue
        if place.origin != LOCAL or place.path or not rights[dest] & WRITE:
            _fail(Outcome.CAPABILITY, "ENTER requires writable owned local root")
        if src != 65535 and (src >= len(ordered) or not rights[src] & READ or
                             bound[src] != bound[dest] or bound[dest] not in policy.copy_types):
            _fail(Outcome.CAPABILITY, "ENTER copy lacks an exact readable value grant")
    for dest, bits in plans.defaults:
        if (dest >= len(ordered) or ordered[dest].origin != PERSISTENT or ordered[dest].selection or
                not rights[dest] & WRITE or ordered[dest].representation is Representation.OBJECT or
                (ordered[dest].representation is Representation.U16 and bits > 65535) or
                (ordered[dest].representation is Representation.BOOL and bits > 1)):
            _fail(Outcome.CAPABILITY, "persistent default is not an authorized field value")


def places_overlap(a: Place, b: Place) -> bool:
    # Distinct dynamic indices cannot prove disjointness, but diverging
    # embedded members cannot overlap even if the indices coincide.
    depth = min(len(a.path), len(b.path))
    return a.root_key() == b.root_key() and a.path[:depth] == b.path[:depth]


def _check_calls(entry, ins, imports, plans, places, bound, policy, text_policy):
    sites = plans.text.sites if plans.text else {}
    if not (plans.calls.keys() | sites.keys()) <= ins.keys():
        _fail(Outcome.CODE, "call row is not at an instruction", entry.id)
    ordered, rights = tuple(places), tuple(places.values())
    for pc, item in ins.items():
        operands = plans.calls.get(pc, ())
        ordinary = item.op == 7 and item.arg != TEXT_SENTINEL
        id_ = imports[item.arg].id if ordinary else None
        site = sites.get(pc)
        granted = ordinary and text_policy is not None and id_ in text_policy.natives
        if ordinary:
            if bool(site) != granted or (site and site.kind == TEXT_FORMAT):
                _fail(Outcome.CAPABILITY, "text call plan does not match native grant", entry.id, pc)
        elif site and item.op != 7:
            _fail(Outcome.CAPABILITY, "text call plan is not on NATIVE", entry.id, pc)
        expected = policy.natives.get(id_, ())
        if len(operands) != len(expected):
            _fail(Outcome.CAPABILITY, "object call plan does not match native grant", entry.id, pc)
        for i, ((arg, position, mode), grant) in enumerate(zip(operands, expected)):
            if (arg >= len(ordered) or (position, mode, bound[arg]) !=
                    (grant.position, grant.rights, grant.type_id) or rights[arg] & mode != mode):
                _fail(Outcome.CAPABILITY, "object call operand does not match grant", entry.id, pc)
            if any((mode == RW or prior_mode == RW) and places_overlap(ordered[arg], ordered[prior])
                   for prior, _, prior_mode in operands[:i]):
                _fail(Outcome.CAPABILITY, "overlapping writable object operands", entry.id, pc)


def _lifetime_flow(entry, ins, edges, plans, places, slot_count, capacity, text_policy):
    places = tuple(places)
    states = {0: ()}
    for pc, item in ins.items():
        origins = states.pop(pc)
        live_buffers = tuple(active for _, active in origins if isinstance(active, int))

        def root_live(place):
            return place.origin != LOCAL or any(
                isinstance(active, Place) and not active.selection and active.root_key() == place.root_key()
                for _, active in origins)

        def selection(place):
            return next((active for _, active in origins
                         if isinstance(active, Place) and active.selection == place.selection), None)

        def live(index):
            place = places[index]
            if not place.selection:
                return root_live(place)
            active = selection(place)
            return active is not None and active.array_key() == place.array_key()

        def reject(detail):
            _fail(Outcome.LIFETIME, detail, entry.id, pc)

        if item.op == ENTER:
            dest, src = plans.enters[item.arg]
            if len(origins) == capacity:
                reject("ENTER exceeds scope capacity")
            if dest == TEXT_SENTINEL:
                offset, size = plans.text.buffers[src]
                if len(live_buffers) == text_policy.scope_capacity or any(
                        offset < other + extent and other < offset + size
                        for other, extent in (plans.text.buffers[i] for i in live_buffers)):
                    reject("ENTER exceeds text scope capacity or overlaps live text storage")
                active = src
            else:
                active = places[dest]
                bad_dest = (not root_live(active) or selection(active) is not None) if active.selection else root_live(active)
                if bad_dest or (src != 65535 and not live(src)):
                    reject("ENTER reuses live storage or uses a dead source")
            origins += ((pc, active),)
        elif item.op == LEAVE:
            if not origins:
                reject("LEAVE without owning ENTER")
            origins = origins[:-1]
        elif item.op == 0 and origins:
            reject("HALT with live owned scopes")
        elif item.op in (2, 3) and item.arg >= slot_count and not live(item.arg - slot_count):
            reject("access to an inactive owned register")
        elif item.op == 7 and any(not live(arg) for arg, _, _ in plans.calls.get(pc, ())):
            reject("native call from an inactive owned register")
        if plans.text and (site := plans.text.sites.get(pc)) and site.kind != TEXT_LITERAL:
            if site.ref not in live_buffers:
                reject("text site references an inactive buffer")
        for successor in edges[pc]:
            if states.setdefault(successor, origins) != origins:
                _fail(Outcome.LIFETIME, "incompatible owning ENTER origins at join", entry.id, successor)


def _analyze(package, provisioning, *, fixed=False, sleep=None, typed=False, locations=None):
    expected_entries = _validate_provisioning(provisioning)
    if len(package) > provisioning.package_bytes:
        _fail(Outcome.PACKAGE_CAPACITY, "package exceeds provisioned byte limit")
    if len(package) < 50 or package[:4] != b"BVMP":
        _fail(Outcome.FORMAT, "short header or wrong magic")
    version = package[4]
    life_policy = locations.lifetime if locations is not None else None
    indexed = locations is not None and locations.selection_capacity is not None
    versions = ((INDEXED_PACKAGE_VERSION if indexed else LIFETIME_PACKAGE_VERSION if life_policy is not None else
                 LOCATION_PACKAGE_VERSION,) if locations is not None else
                (TYPED_PACKAGE_VERSION,) if typed else ((1, 2) if sleep is not None else (1,)))
    if version not in versions or package[5] != 0:
        _fail(Outcome.VERSION, "unsupported package or ISA version")
    entry_count, slot_count, import_count, code_bytes = (
        _u16(package, 6), _u16(package, 8), _u16(package, 10), _u16(package, 12))
    interface_id = _u32(package, 14)
    fingerprint = package[18:50]
    if not entry_count or not code_bytes or not interface_id:
        _fail(Outcome.FORMAT, "zero entry count, code length, or interface ID")
    if code_bytes > len(package) - 50:
        _fail(Outcome.FORMAT, "declared code exceeds package span")
    metadata_end = len(package) - code_bytes
    pos = 50
    entries: list[_Entry] = []
    previous_id = -1
    for _ in range(entry_count):
        if pos + 13 > metadata_end:
            _fail(Outcome.FORMAT, "truncated entry prefix")
        ident, length, stack, fuel = _u32(package, pos), _u16(package, pos + 4), _u16(package, pos + 6), _u16(package, pos + 8)
        profile, argc, resultc = package[pos + 10:pos + 13]
        if ident <= previous_id or not length or not fuel or stack > 65534 or (ident == 0 and argc):
            _fail(Outcome.FORMAT, "invalid entry ordering or field")
        try:
            prof = Profile(profile)
        except ValueError:
            _fail(Outcome.FORMAT, "unknown entry profile")
        if pos + 13 + argc + resultc > metadata_end:
            _fail(Outcome.FORMAT, "truncated entry type vector")
        all_types = _types(package, pos + 13, argc, resultc)
        entries.append(_Entry(ident, length, stack, fuel, prof,
                              Signature(all_types[:argc], all_types[argc:])))
        previous_id, pos = ident, pos + 13 + argc + resultc
    slot_types: list[Type] = []
    slot_bits: list[int] = []
    for _ in range(slot_count):
        if pos + 5 > metadata_end:
            _fail(Outcome.FORMAT, "truncated slot")
        try:
            typ = Type(package[pos])
        except ValueError:
            _fail(Outcome.FORMAT, "unknown slot type")
        bits = _u32(package, pos + 1)
        if typ == Type.BOOL and bits > 1:
            _fail(Outcome.FORMAT, "noncanonical bool slot initializer")
        slot_types.append(typ)
        if typed:
            slot_bits.append(bits)
        pos += 5
    imports: list[_Native] = []
    previous_id = 0
    for _ in range(import_count):
        if pos + 7 > metadata_end:
            _fail(Outcome.FORMAT, "truncated native prefix")
        ident = _u32(package, pos)
        effects, argc, resultc = package[pos + 4:pos + 7]
        if ident == 0 or ident <= previous_id or effects not in (0, 1, 2):
            _fail(Outcome.FORMAT, "invalid native identity, ordering, or effects")
        if pos + 7 + argc + resultc > metadata_end:
            _fail(Outcome.FORMAT, "truncated native type vector")
        all_types = _types(package, pos + 7, argc, resultc)
        imports.append(_Native(ident, Effect(effects),
                               Signature(all_types[:argc], all_types[argc:])))
        previous_id, pos = ident, pos + 7 + argc + resultc
    if sum(e.length for e in entries) != code_bytes:
        _fail(Outcome.FORMAT, "metadata or code slices do not partition package")
    section, places, plans = b"", {}, None
    if locations is not None:
        section = package[pos:metadata_end]
        objects, places, plans = location_records(section, slot_count, len(entries[0].signature.args),
                                                  lifetime=life_policy is not None, indexed=indexed)
    elif pos != metadata_end:
        _fail(Outcome.FORMAT, "metadata or code slices do not partition package")

    if fixed and len(entries) == 1 and len(expected_entries) == 1:
        # The wire profile is checked after structure; v3 fixes the ID too.
        expected_id = TYPED_ENTRY_ID if typed else entries[0].id
        expected_entries = (EntryContract(expected_id, entries[0].profile,
                            expected_entries[0].signature, expected_entries[0].fuel_limit),)
    if (interface_id != provisioning.interface_id or
            tuple((e.id, e.profile, e.signature) for e in entries) !=
            tuple((e.id, e.profile, e.signature) for e in expected_entries)):
        _fail(Outcome.INTERFACE, "interface or exact entry contract mismatch")
    trusted_imports: list[NativeContract] = []
    for native in imports:
        desc = provisioning.natives.get(native.id)
        if desc is None or not desc.callable or desc.effects != native.effects or desc.signature != native.signature:
            _fail(Outcome.INTERFACE, f"native {native.id} does not match callable firmware descriptor")
        trusted_imports.append(desc)
    if interface_fingerprint(interface_id, expected_entries, tuple(trusted_imports),
                             package_version=version, sleep=sleep, locations=section) != fingerprint:
        _fail(Outcome.INTERFACE, "compatibility fingerprint mismatch")
    if not fixed and any(n.id not in provisioning.grants for n in imports):
        _fail(Outcome.CAPABILITY, "native import is not granted")
    read_only = len(entries[0].signature.args) if typed else 0
    if typed and (tuple(slot_types[:read_only]) != entries[0].signature.args or
                  any(slot_bits[:read_only])):
        _fail(Outcome.FORMAT, "missing or invalid argument slot prefix")
    if len(slot_types) > provisioning.data_cells:
        _fail(Outcome.DATA_CAPACITY, "insufficient persistent data cells")
    if len(imports) > provisioning.binding_slots:
        _fail(Outcome.BINDING_CAPACITY, "insufficient resolved binding slots")
    if any(e.stack_claim > provisioning.stack_cells for e in entries):
        _fail(Outcome.STACK_CAPACITY, "entry stack claim exceeds provisioned stack")
    limits = {e.id: e.fuel_limit for e in expected_entries}
    if any(e.fuel_claim > limits[e.id] for e in entries):
        _fail(Outcome.FUEL_CAPACITY, "entry fuel claim exceeds firmware ceiling")
    if locations is not None:
        if objects != locations.objects:
            _fail(Outcome.INTERFACE, "object signature mismatch")
        if len(places) > locations.capacity:
            _fail(Outcome.LOCATION_CAPACITY, "insufficient resolved location slots")
        bound = _bind_places(places, locations)
        if plans is not None:
            if plans.text:
                if locations.text is None:
                    _fail(Outcome.CAPABILITY, "ASCII extension is not granted")
                if any(offset + size > locations.text.capacity for offset, size in plans.text.buffers):
                    _fail(Outcome.LOCATION_CAPACITY, "insufficient ASCII buffer bytes")
            _check_plans(plans, places, bound, life_policy)
    all_slots = (*slot_types, *(p.representation.scalar_type if p.representation else Type.BOOL
                               for p in places))
    location_rights = tuple(rights if p.representation else 0 for p, rights in places.items())

    slices: list[tuple[_Entry, int, bytes, dict[int, _Instruction], dict[int, tuple[int, ...]], int]] = []
    code_start = metadata_end
    offset = code_start
    for entry in entries:
        code = package[offset:offset + entry.length]
        decoded = _decode(code, all_slots, tuple(imports), entry.id, read_only, location_rights,
                          plans, tuple(places))
        if plans is not None:
            _check_calls(entry, decoded, imports, plans, places, bound, life_policy, locations.text)
        # Quota is checked before structural analysis and using arbitrary precision.
        quota = 2 * entry.length + len(decoded) * (4 + entry.stack_claim) + entry.stack_claim
        slices.append((entry, offset, code, decoded, {}, quota))
        offset += entry.length
    if max(s[5] for s in slices) > provisioning.verifier_scratch_bytes:
        _fail(Outcome.VERIFY_SCRATCH, "verifier scratch quota does not fit")
    for index, (entry, start, code, decoded, _old_edges, quota) in enumerate(slices):
        edges = _edges(decoded, entry.id)
        slices[index] = (entry, start, code, decoded, edges, quota)
    for entry, _start, _code, decoded, edges, _quota in slices:
        _reachable(decoded, edges, entry.id)
    # Structural checks for every entry are complete before any profile check.
    sleep_calls = 0
    for entry, _start, _code, decoded, _edges_for_entry, _quota in slices:
        sleep_calls += _sleep_profile(imports, entry.id, entry.profile, entry.signature,
                                      decoded, sleep if version == 2 else None)
        if version == 2 and len(entries) != 1:
            _fail(Outcome.PROFILE, "v2 requires one fixed entry")
        if fixed and entry.profile != Profile.THREAD:
            _fail(Outcome.PROFILE, "fixed machine requires THREAD entry", entry.id)
        if entry.profile == Profile.INLINE:
            if any(i.op == 7 and imports[i.arg].effects != Effect.INLINE_SAFE
                   for i in decoded.values()):
                _fail(Outcome.PROFILE, "INLINE entry calls a non-INLINE_SAFE native",
                      entry.id)
    reports: list[EntryAnalysis] = []
    for entry, start, _code, decoded, edges, quota in slices:
        peak, fuel = _flow(entry, decoded, edges, all_slots, tuple(imports), typed=typed, lifetime=plans)
        if entry.stack_claim != peak:
            _fail(Outcome.STACK_CLAIM, "stack claim differs from computed peak", entry.id)
        if entry.fuel_claim != fuel:
            _fail(Outcome.FUEL_CLAIM, "fuel claim differs from longest path", entry.id)
        if plans is not None:
            _lifetime_flow(entry, decoded, edges, plans, places, slot_count, life_policy.scope_capacity,
                           locations.text)
        reports.append(EntryAnalysis(entry.id, start, entry.length, len(decoded),
                                     peak, fuel, quota))
    return Analysis(interface_id, tuple(reports), tuple(slot_types),
                    tuple(n.id for n in imports), fingerprint, sleep_calls,
                    sleep_calls * sleep.max_call_ms if version == 2 else 0, len(places))
