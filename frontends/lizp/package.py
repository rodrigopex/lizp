"""Deterministic package emitter, including typed slots and native locations."""

from __future__ import annotations

from dataclasses import dataclass, replace
from tools import bvm_asm, bvm_package

from .ir import Behavior, Cell, Effects, Entry, Instruction, Native, Op, Profile, Scalar, Slot
from .reader import Diagnostic
from .reloads import drop_discarded_reloads


@dataclass(frozen=True)
class EntryReport:
    id: int
    code_bytes: int
    instruction_count: int
    stack_cells: int
    fuel: int


@dataclass(frozen=True)
class ResourceReport:
    package_bytes: int
    stack_cells: int
    data_cells: int
    binding_slots: int
    verifier_scratch_bytes: int
    persistent_cells: int
    private_cells: int
    entries: tuple[EntryReport, ...]
    sleep: bvm_package.SleepContract | None = None
    sleep_calls: int = 0
    sleep_reservation_ms: int = 0
    argument_cells: int | None = None
    location_slots: int | None = None
    object_arguments: int = 0


@dataclass(frozen=True)
class CompiledPackage:
    data: bytes
    report: ResourceReport


def _uint(value: object, bits: int, label: str, *, minimum: int = 0) -> int:
    maximum = (1 << bits) - 1
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer in {minimum}..{maximum}")
    return value


def _typ(value: object, label: str) -> bvm_package.Type:
    if type(value) is not Scalar or value not in (Scalar.BOOL, Scalar.I32, Scalar.U32):
        raise ValueError(f"{label} has unsupported scalar type {value!r}")
    return bvm_package.Type((Scalar.BOOL, Scalar.I32, Scalar.U32).index(value))


def _signature(args: tuple[Scalar, ...], result: Scalar | None, owner: str
               ) -> bvm_package.Signature:
    if type(args) is not tuple:
        raise ValueError(f"{owner} arguments must be a tuple")
    if len(args) > 255:
        raise ValueError(f"{owner} signature exceeds wire count")
    results = () if result is None else (result,)
    return bvm_package.Signature(
        tuple(_typ(t, f"{owner} argument") for t in args),
        tuple(_typ(t, f"{owner} result") for t in results))


def _native_descriptor(native: object, owner: str) -> bvm_package.NativeContract:
    if type(native) is not Native:
        raise ValueError(f"{owner} must be a Native descriptor")
    ident = _uint(native.id, 32, f"{owner} ID", minimum=1)
    if type(native.name) is not str:
        raise ValueError(f"{owner} name must be a string")
    if type(native.effects) is not Effects:
        raise ValueError(f"{owner} has an invalid effects value")
    signature = _signature(native.args, native.result, owner)
    return bvm_package.NativeContract(
        ident, bvm_package.Effect[native.effects.name], signature)


def _entry_code(instructions: tuple[Instruction, ...], imports: dict[int, int],
                native_descriptors: dict[int, Native], slot_count: int,
                place_ordinals: dict[bvm_package.Place, int]) -> bytes:
    labels: dict[int, int] = {}
    offsets: list[int] = []
    at = 0
    for ins in instructions:
        if type(ins) is not Instruction or type(ins.op) is not Op:
            raise ValueError("entry code contains an invalid instruction or operation")
        if ins.op is Op.LABEL:
            label = _uint(ins.operand, 32, "label")
            if label in labels:
                raise ValueError(f"duplicate label {label}")
            labels[label] = at
            continue
        offsets.append(at)
        opcode = bvm_asm.BY_NAME.get(ins.op.name)
        if opcode is None:
            raise ValueError(f"unsupported IR operation {ins.op!r}")
        at += opcode.width
        if at > 0xFFFF:
            raise ValueError("entry code exceeds u16 byte length")
    if not offsets:
        raise ValueError("entry code must contain instructions")
    result = bytearray()
    offset_iter = iter(offsets)
    for ins in instructions:
        op, operand = ins.op, ins.operand
        if op is Op.LABEL:
            continue
        pc = next(offset_iter)
        opcode = bvm_asm.BY_NAME.get(op.name)
        if opcode is None:
            raise ValueError(f"unsupported IR operation {op!r}")
        result.append(opcode.code)
        if op is Op.PUSH:
            if type(operand) is not Cell:
                raise ValueError("PUSH operand must be a Cell")
            typ = _typ(operand.type, "PUSH")
            if type(operand.value) is not int or not operand.type.fits(operand.value):
                raise ValueError(f"{operand.type.value} literal is out of range")
            result.append(int(typ))
            result.extend(operand.bits.to_bytes(4, "little"))
        elif op in (Op.LOAD, Op.STORE):
            if isinstance(operand, bvm_package.Place) and operand in place_ordinals:
                slot = place_ordinals[operand]
            else:
                slot = _uint(operand, 16, f"{op.name} slot")
                if slot >= slot_count:
                    raise ValueError(f"{op.name} slot {slot} is out of range")
            result.extend(slot.to_bytes(2, "little"))
        elif op in (Op.JMP, Op.JZ):
            label = _uint(operand, 32, f"{op.name} label")
            if label not in labels:
                raise ValueError(f"{op.name} references unknown label {label}")
            target = labels[label]
            if target < pc + opcode.width or target >= at:
                raise ValueError(f"{op.name} target must be a forward instruction start")
            result.extend(target.to_bytes(2, "little"))
        elif op is Op.NATIVE:
            if type(operand) is not Native:
                raise ValueError("NATIVE operand must be a Native descriptor")
            _native_descriptor(operand, "NATIVE operand")
            if operand.id not in imports or operand != native_descriptors[operand.id]:
                raise ValueError("NATIVE operand is not a declared import")
            result.extend(imports[operand.id].to_bytes(2, "little"))
        elif op in (Op.DROP, Op.HALT):
            if operand is not None:
                raise ValueError(f"{op.name} takes no operand")
        else:
            raise ValueError(f"unsupported IR operation {op!r}")
    return bytes(result)


def emit_package(behavior: Behavior, *, package_version: int = 1,
                 sleep: bvm_package.SleepContract | None = None,
                 trim_discarded_reloads: bool = False,
                 objects: tuple[bvm_package.ObjectParameter, ...] = ()) -> CompiledPackage:
    """Emit deterministic bytes and resources; v1 remains the unchanged default."""
    if type(behavior) is not Behavior:
        raise TypeError("behavior must be an ir.Behavior")
    mapped = package_version == bvm_package.LOCATION_PACKAGE_VERSION
    typed = package_version == bvm_package.TYPED_PACKAGE_VERSION or mapped
    if type(package_version) is not int or package_version not in (
            1, 2, bvm_package.TYPED_PACKAGE_VERSION, bvm_package.LOCATION_PACKAGE_VERSION):
        raise ValueError("unsupported package version")
    if mapped != bool(objects):
        raise ValueError("object signature is required for v4 and forbidden in older packages")
    if trim_discarded_reloads:
        if package_version != 1 or sleep is not None:
            raise ValueError("discarded reload optimization requires package v1")
        # Validate the original too: trimming must not hide invalid IR.
        original = emit_package(behavior)
        entries = tuple(replace(entry, code=drop_discarded_reloads(entry.code))
                        for entry in behavior.entries)
        if entries == behavior.entries:
            return original
        return emit_package(replace(behavior, entries=entries))
    if package_version == 2:
        bvm_package.validate_sleep_contract(sleep)
        if len(behavior.entries) != 1:
            raise ValueError("v2 requires one fixed entry")
    interface_id = _uint(behavior.interface_id, 32, "interface ID", minimum=1)
    if type(behavior.entries) is not tuple or not behavior.entries:
        raise ValueError("behavior must have at least one entry")
    if type(behavior.slots) is not tuple or type(behavior.imports) is not tuple:
        raise ValueError("behavior slots and imports must be tuples")
    if any(type(entry) is not Entry for entry in behavior.entries):
        raise ValueError("entries must contain IR Entry descriptors")
    for entry in behavior.entries:
        _uint(entry.id, 32, "entry ID")
        if type(entry.profile) is not Profile:
            raise ValueError(f"entry {entry.id} has an invalid profile")
        if type(entry.code) is not tuple:
            raise ValueError(f"entry {entry.id} code must be a tuple")
        if type(entry.name) is not str and entry.name is not None:
            raise ValueError(f"entry {entry.id} name must be a string or None")
        _signature(entry.args, entry.result, f"entry {entry.id}")
    entries = tuple(sorted(behavior.entries, key=lambda e: e.id))
    if typed and (len(entries) != 1 or entries[0].id != bvm_package.TYPED_ENTRY_ID or
                  entries[0].profile is not Profile.THREAD or sleep is not None):
        raise ValueError(f"package v{package_version} requires one thread body at wire ID 1 and no sleep")
    if len(entries) > 0xFFFF or len(behavior.slots) > 0xFFFF or len(behavior.imports) > 0xFFFF:
        raise ValueError("entry, slot, or import count exceeds u16 wire count")
    entry_ids = [_uint(e.id, 32, "entry ID") for e in entries]
    if len(set(entry_ids)) != len(entry_ids):
        raise ValueError("duplicate entry ID")
    if any(type(native) is not Native for native in behavior.imports):
        raise ValueError("imports must contain Native descriptors")
    native_contracts_by_id = {
        native.id: _native_descriptor(native, "native import")
        for native in behavior.imports
    }
    imports = tuple(sorted(behavior.imports, key=lambda n: n.id))
    import_ids = [native.id for native in imports]
    if len(set(import_ids)) != len(import_ids):
        raise ValueError("duplicate native ID")
    native_contracts = tuple(native_contracts_by_id[native.id] for native in imports)
    import_ordinals = {native.id: i for i, native in enumerate(imports)}
    native_descriptors = {native.id: native for native in imports}
    slots = []
    for slot in behavior.slots:
        if type(slot) is not Slot or type(slot.initial) is not Cell:
            raise ValueError("slots must contain typed IR Slot and Cell values")
        if type(slot.persistent_name) is not str and slot.persistent_name is not None:
            raise ValueError("slot persistent name must be a string or None")
        typ = _typ(slot.initial.type, "slot")
        if type(slot.initial.value) is not int or not slot.initial.type.fits(slot.initial.value):
            raise ValueError(f"{slot.initial.type.value} slot initializer is out of range")
        slots.append((typ, slot.initial.bits))
    argument_cells = len(entries[0].args) if typed else 0
    if typed and (slots[:argument_cells] != [(_typ(t, "argument"), 0) for t in entries[0].args]
                  or any(slot.persistent_name is not None for slot in behavior.slots[:argument_cells])):
        raise ValueError("missing or invalid argument slot prefix")

    places = {}
    if mapped:
        for instruction in entries[0].code:
            place = instruction.operand
            if instruction.op in (Op.LOAD, Op.STORE) and isinstance(place, bvm_package.Place):
                right = bvm_package.READ if instruction.op is Op.LOAD else bvm_package.WRITE
                places[place] = places.get(place, 0) | right
        if len(slots) + len(places) > 0xFFFF:
            raise ValueError("scalar and location slot ordinals exceed combined count")
    ordered_places = sorted(places)
    ordinals = {place: len(slots) + i for i, place in enumerate(ordered_places)}
    section = bvm_package.location_section(objects, places) if mapped else b""
    if mapped:
        # Validate the encoded object/descriptor framing even for callers
        # supplying IR without the source analyzer.
        framed_objects, _ = bvm_package._location_records(section, len(slots), argument_cells)
        root_ids = {p.authority_id for p in framed_objects}
        if (any(p.position >= argument_cells + len(objects) for p in framed_objects) or
                len(root_ids) != len(objects) or
                any(p.authority_id not in root_ids for p in places)):
            raise ValueError("invalid object signature or location root")

    contracts = []
    codes = []
    for entry in entries:
        if entry.id == 0 and entry.args:
            raise ValueError("default entry must not have arguments")
        signature = _signature(entry.args, entry.result, f"entry {entry.id}")
        profile = bvm_package.Profile[entry.profile.name]
        code = _entry_code(entry.code, import_ordinals, native_descriptors, len(slots), ordinals)
        contracts.append((entry, signature, profile))
        codes.append(code)
    fingerprint_entries = tuple(
        bvm_package.EntryContract(e.id, p, s, 0xFFFF) for e, s, p in contracts)
    fingerprint = bvm_package.interface_fingerprint(
        interface_id, fingerprint_entries, tuple(native_contracts),
        package_version=package_version, sleep=sleep, locations=section)
    slot_types = (*(t for t, _ in slots), *(p.representation.scalar_type for p in ordered_places))
    reports = []
    scratch_requirements = []
    sleep_calls = 0
    for (entry, signature, profile), code in zip(contracts, codes):
        try:
            resources = bvm_package.analyze_code_resources(
                code, slot_types, tuple(native_contracts), entry.id, profile, signature,
                sleep=sleep if package_version == 2 else None, typed=typed,
                location_rights=tuple(places[p] for p in ordered_places))
        except bvm_package.AnalysisError as exc:
            if package_version != 1 and exc.offset is not None:
                pc = 0
                for instruction in entry.code:
                    if instruction.op is Op.LABEL:
                        continue
                    if pc == exc.offset:
                        raise Diagnostic(f"entry {entry.id}: {exc}", instruction.span) from exc
                    pc += bvm_asm.BY_NAME[instruction.op.name].width
            raise ValueError(f"entry {entry.id}: {exc}") from exc
        if resources.stack_cells > 0xFFFE or resources.fuel > 0xFFFF:
            raise ValueError(f"entry {entry.id} resource claim exceeds package wire width")
        reports.append(EntryReport(entry.id, len(code), resources.instruction_count,
                                   resources.stack_cells, resources.fuel))
        scratch_requirements.append(resources.scratch_bytes)
        sleep_calls += resources.sleep_calls
    total_code = sum(len(code) for code in codes)
    if not total_code or total_code > 0xFFFF:
        raise ValueError("total code bytes must fit 1..65535")
    metadata = bytearray()
    for (entry, signature, profile), code, report in zip(contracts, codes, reports):
        if not code or len(code) > 0xFFFF:
            raise ValueError(f"entry {entry.id} code length must fit 1..65535")
        metadata.extend(entry.id.to_bytes(4, "little"))
        metadata.extend(len(code).to_bytes(2, "little"))
        metadata.extend(report.stack_cells.to_bytes(2, "little"))
        metadata.extend(report.fuel.to_bytes(2, "little"))
        metadata.extend((int(profile), len(signature.args), len(signature.results)))
        metadata.extend(bytes((*signature.args, *signature.results)))
    for typ, bits in slots:
        metadata.extend((int(typ),))
        metadata.extend(bits.to_bytes(4, "little"))
    for native, contract in zip(imports, native_contracts):
        sig = contract.signature
        metadata.extend(native.id.to_bytes(4, "little"))
        metadata.extend((int(contract.effects), len(sig.args), len(sig.results)))
        metadata.extend(bytes((*sig.args, *sig.results)))
    header = (b"BVMP" + bytes((package_version, 0)) + len(entries).to_bytes(2, "little") +
              len(slots).to_bytes(2, "little") + len(imports).to_bytes(2, "little") +
              total_code.to_bytes(2, "little") + interface_id.to_bytes(4, "little") +
              fingerprint)
    data = header + bytes(metadata) + section + b"".join(codes)
    scratch = max(scratch_requirements)
    report = ResourceReport(
        len(data), max(r.stack_cells for r in reports), len(slots), len(imports),
        scratch, behavior.persistent_cells, behavior.private_cells - argument_cells, tuple(reports),
        sleep if package_version == 2 else None, sleep_calls,
        sleep_calls * sleep.max_call_ms if package_version == 2 else 0,
        argument_cells if typed else None, len(places) if mapped else None, len(objects))
    return CompiledPackage(data, report)
