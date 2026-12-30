"""Independent host analysis for v1 and opted-in fixed-machine v2/v3.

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
TYPED_ENTRY_ID = 1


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


def interface_fingerprint(interface_id: int, entries: tuple[EntryContract, ...],
                          imports: tuple[NativeContract, ...], *,
                          package_version: int = 1,
                          sleep: SleepContract | None = None) -> bytes:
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
    if type(package_version) is not int or package_version not in (1, 2, TYPED_PACKAGE_VERSION):
        raise ValueError("unsupported package version")
    if package_version == 2:
        validate_sleep_contract(sleep)
    if package_version == TYPED_PACKAGE_VERSION and sleep is not None:
        raise ValueError("package v3 does not support sleep")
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
                           sleep: SleepContract | None = None, typed: bool = False) -> CodeResources:
    """Analyze one trusted-host code slice using the package verifier's rules."""
    if type(code) is not bytes or not 1 <= len(code) <= 0xFFFF:
        raise ValueError("code slice length must be in 1..65535 bytes")
    if sleep is not None:
        validate_sleep_contract(sleep)
    elif any(native.effects == Effect.MAY_BLOCK for native in imports):
        # Preserve the legacy trusted-host emitter's v1 diagnostic precedence.
        raise AnalysisError(Outcome.PROFILE, "MAY_BLOCK import is disallowed", entry_id)
    internal_imports = tuple(_Native(n.id, n.effects, n.signature) for n in imports)
    read_only = len(signature.args) if typed else 0
    decoded = _decode(code, slots, internal_imports, entry_id, read_only)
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
        decoded, edges, slots, internal_imports, typed=typed)
    scratch = 2 * len(code) + len(decoded) * (4 + peak) + peak
    return CodeResources(len(decoded), peak, fuel, scratch, count,
                         count * sleep.max_call_ms if sleep else 0)


def _decode(code: bytes, slots: tuple[Type, ...], imports: tuple[_Native, ...],
            entry_id: int, read_only: int = 0) -> dict[int, _Instruction]:
    ins: dict[int, _Instruction] = {}
    pc = 0
    while pc < len(code):
        op = code[pc]
        width = {0: 1, 1: 6, 2: 3, 3: 3, 4: 1, 5: 3, 6: 3, 7: 3}.get(op)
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
        elif op in (2, 3, 5, 6, 7):
            arg = _u16(code, pc + 1)
            if op in (2, 3) and arg >= len(slots):
                _fail(Outcome.CODE, "slot ordinal out of range", entry_id, pc)
            if op == 3 and arg < read_only:
                _fail(Outcome.CODE, "STORE to read-only argument slot", entry_id, pc)
            if op == 7 and arg >= len(imports):
                _fail(Outcome.CODE, "import ordinal out of range", entry_id, pc)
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
          imports: tuple[_Native, ...], *, typed: bool = False) -> tuple[int, int]:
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
        elif item.op == 7:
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


def analyze_fixed(package: bytes, provisioning: Provisioning, *,
                  sleep: SleepContract | None = None, typed: bool = False) -> Analysis:
    """Host fixed-machine analysis; does not validate C wrapper/user identity."""
    entries = _validate_provisioning(provisioning)
    if typed:
        _config(sleep is None and len(entries) == 1 and entries[0].id == TYPED_ENTRY_ID
                and entries[0].profile == Profile.THREAD and len(entries[0].signature.results) <= 1,
                "typed machine requires thread body 1 with at most one result and no sleep")
        return _analyze(package, provisioning, fixed=True, typed=True)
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


def _analyze(package, provisioning, *, fixed=False, sleep=None, typed=False):
    expected_entries = _validate_provisioning(provisioning)
    if len(package) > provisioning.package_bytes:
        _fail(Outcome.PACKAGE_CAPACITY, "package exceeds provisioned byte limit")
    if len(package) < 50 or package[:4] != b"BVMP":
        _fail(Outcome.FORMAT, "short header or wrong magic")
    version = package[4]
    versions = (TYPED_PACKAGE_VERSION,) if typed else ((1, 2) if sleep is not None else (1,))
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
    if pos != metadata_end or sum(e.length for e in entries) != code_bytes:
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
                             package_version=version, sleep=sleep) != fingerprint:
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

    slices: list[tuple[_Entry, int, bytes, dict[int, _Instruction], dict[int, tuple[int, ...]], int]] = []
    code_start = metadata_end
    offset = code_start
    for entry in entries:
        code = package[offset:offset + entry.length]
        decoded = _decode(code, tuple(slot_types), tuple(imports), entry.id, read_only)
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
        peak, fuel = _flow(entry, decoded, edges, tuple(slot_types), tuple(imports), typed=typed)
        if entry.stack_claim != peak:
            _fail(Outcome.STACK_CLAIM, "stack claim differs from computed peak", entry.id)
        if entry.fuel_claim != fuel:
            _fail(Outcome.FUEL_CLAIM, "fuel claim differs from longest path", entry.id)
        reports.append(EntryAnalysis(entry.id, start, entry.length, len(decoded),
                                     peak, fuel, quota))
    return Analysis(interface_id, tuple(reports), tuple(slot_types),
                    tuple(n.id for n in imports), fingerprint, sleep_calls,
                    sleep_calls * sleep.max_call_ms if version == 2 else 0)
