"""Generate fixed machine provisioning and C access declarations from Lizp."""

from dataclasses import dataclass, field
import json
import re
from tools.bvm_package import (
    MAX_LOCATION_DEPTH, READ, SleepContract, TYPED_PACKAGE_VERSION,
)

from .macros import head
from .native_build import (
    Manifest, ManifestError, NativeDescriptor, Output, _c_literal_types, _c_type, _declaration_include, _symbol,
    _uint, generate_c, read_source, write_outputs,
)
from .options import (
    ARENA_LIMIT, LOCATION_LIMIT, MEMORY_LIMIT, OWNED_LIMIT, SCOPE_LIMIT, SELECTION_LIMIT, VM_LIMITS as LIMITS, VM_OPTIONS,
    TEXT_BYTES, TEXT_LIMITS, TEXT_SCOPES, vm_limits,
)
from .ir import Scalar
from .package import CompiledPackage
from .reader import Diagnostic, ListNode, Literal, Span, Symbol, read
from .native_locations import LoanParameter, LocationSchema, location_c
from .native_lifetimes import parse_registers, require_registers, scope_capacity
from .vm_memory import MemoryPlan, PrivateArrays, memory_c

def machine_name(node):
    name = _symbol(node, "a machine name")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name, re.ASCII):
        raise Diagnostic("machine name must be a lowercase C identifier", node.span)
    return name


def machine_declaration(path, *, text=None):
    """Read identity only: no trait/preload loading or behavior lowering."""
    forms = read(read_source(path) if text is None else text, str(path), allow_strings=False)
    if not forms or head(forms[0]) != "vm" or len(forms[0].items) < 2:
        raise Diagnostic("expected exactly one (vm NAME ...) declaration",
                         forms[0].span if forms else Span(str(path), 0, 0, 1, 1))
    if len(forms) != 1:
        raise Diagnostic("expected exactly one (vm NAME ...) declaration", forms[1].span)
    vm = forms[0]
    return vm, machine_name(vm.items[1])


def machine_symbol(name):
    # Length-delimited public identity keeps object/helper namespaces disjoint.
    return f"lz_vm_object_{len(name)}_{name}"


def build_access(sources, output_dir):
    write_outputs(output_dir, analyze_access(sources))


def analyze_access(sources) -> tuple[Output, ...]:
    """Run every check of build_access() and return its file without writing it."""
    declarations = {}
    for source in sources:
        vm, name = machine_declaration(source)
        if name in declarations:
            first = declarations[name]
            raise Diagnostic(f"duplicate public VM name {name}; first declaration at "
                             f"{first.source}:{first.line}:{first.column}", vm.span)
        if not any(isinstance(item, Symbol) and item.name == ":implements"
                   for item in vm.items[2:]):
            raise Diagnostic("VM access requires a trait-backed :implements declaration", vm.span)
        declarations[name] = vm.span
    lines = ['#ifndef LZ_VMS_H', '#define LZ_VMS_H', '#include "bvm_vm.h"',
             '#define LZ_VM_GET(name) LZ_VM_ACCESS_##name']
    for name in sorted(declarations):
        symbol = machine_symbol(name)
        lines.extend((f"extern struct bvm_vm {symbol};",
                      f"#define LZ_VM_ACCESS_{name} (&{symbol})"))
    lines.append("#endif")
    return (("lz_vms.h", "\n".join(lines) + "\n", "ascii"),)


def machine_requirements(compiled: CompiledPackage, *, compact=False) -> dict[str, int]:
    report = compiled.report
    requirements = {
        ":stack-cells": report.stack_cells,
        ":data-cells": report.data_cells,
        ":binding-slots": report.binding_slots,
        ":scratch-bytes": report.verifier_scratch_bytes,
        ":package-bytes": report.package_bytes,
        ":fuel": report.entries[0].fuel,
    }
    if compact:
        requirements[ARENA_LIMIT] = report.stack_cells + report.data_cells
        if report.scope_depth is not None:
            requirements[SCOPE_LIMIT] = report.scope_depth
    if report.location_slots is not None:
        requirements[LOCATION_LIMIT] = report.location_slots
    if report.selection_slots is not None:
        requirements[SELECTION_LIMIT] = report.selection_slots
    if report.text_bytes is not None:
        requirements.update({TEXT_BYTES: report.text_bytes, TEXT_SCOPES: report.text_scopes})
    return requirements


@dataclass(frozen=True)
class Machine:
    name: str
    manifest: Manifest[NativeDescriptor]
    limits: dict[str, int]
    sealed: bool
    preload: CompiledPackage | None
    warnings: tuple
    trait_name: str
    span: Span
    sleep: SleepContract | None = None
    typed: bool = False
    locations: LocationSchema | None = None
    registers: dict[int, tuple[int, int]] = field(default_factory=dict)
    memory: MemoryPlan | None = None

    @property
    def scope_slots(self):
        if SCOPE_LIMIT in self.limits:
            return self.limits[SCOPE_LIMIT]
        return scope_capacity(self.registers, self.limits.get(SELECTION_LIMIT, 0),
                              text_scopes=self.limits.get(TEXT_SCOPES, 0))

    @property
    def package_version(self):
        return self.locations.package_version if self.locations else TYPED_PACKAGE_VERSION if self.typed else 1


def _form(span, name, *items):
    return ListNode((Symbol(name, span), *items), span)


def read_machine(path, tier="builtins", *, trait_path=None, behavior_source=None,
                 plan_memory=False, known_behavior_sources=()):
    text = read_source(path)
    vm, name = machine_declaration(path, text=text)
    fields, children = {}, []
    items = vm.items[2:]
    index = 0
    while index < len(items):
        item = items[index]
        if isinstance(item, ListNode):
            children.append(item)
            index += 1
            continue
        key = _symbol(item, "a VM option")
        if key not in VM_OPTIONS or key in fields:
            raise Diagnostic(f"unknown or duplicate VM option: {key}", item.span)
        if index + 1 == len(items):
            raise Diagnostic(f"missing value for {key}", item.span)
        fields[key] = items[index + 1]
        index += 2
    from .trait_build import read_trait
    if ":implements" not in fields:
        raise Diagnostic("VM requires :implements TRAIT", vm.span)
    if trait_path is None:
        raise Diagnostic(":implements requires explicit --trait", fields[":implements"].span)
    trait = read_trait(trait_path)
    if _symbol(fields[":implements"], "trait name") != trait.name:
        raise Diagnostic(f"VM implements {fields[':implements'].name}, supplied trait is "
                         f"{trait.name}", fields[":implements"].span)
    if children:
        raise Diagnostic("trait-backed VM inherits its contract and natives; "
                         "use :preload instead of inline declarations", vm.span)
    allow_msleep = False
    if ":allow-msleep" in fields:
        value = fields[":allow-msleep"]
        if not isinstance(value, Literal) or type(value.value) is not bool:
            raise Diagnostic(":allow-msleep requires t or nil", value.span)
        allow_msleep = value.value
    if allow_msleep != (trait.sleep is not None):
        raise Diagnostic("msleep-enabled trait requires :allow-msleep t; "
                         "opt-in without that trait is forbidden", vm.span)
    sealed = False
    if ":sealed" in fields:
        value = fields[":sealed"]
        if not isinstance(value, Literal) or type(value.value) is not bool:
            raise Diagnostic(":sealed requires t or nil", fields[":sealed"].span)
        sealed = value.value
    manifest = trait.manifest
    compact = False
    if ":compact" in fields:
        value = fields[":compact"]
        if not isinstance(value, Literal) or type(value.value) is not bool:
            raise Diagnostic(":compact requires t or nil", value.span)
        compact = value.value
    planned = compact or plan_memory or bool(known_behavior_sources) or MEMORY_LIMIT in fields
    if planned and trait.sleep is not None:
        raise Diagnostic("planned memory does not support the dedicated msleep machine", vm.span)
    if any(row.symbol == "bvm_init" or
           row.symbol.startswith(("bvm_machine_", "bvm_init_machine_", "lz_vm_", "LZ_VM_"))
           for row in manifest.natives):
        raise ManifestError("native symbol conflicts with generated machine prefix")
    preload, selected, warnings = None, None, ()
    if ":preload" in fields:
        from .trait_build import compile_trait_behavior, _name
        selected = _name(fields[":preload"], "preload name")
        if behavior_source is None:
            raise Diagnostic(":preload requires explicit --behavior-source", fields[":preload"].span)
        preload, warnings = compile_trait_behavior(
            behavior_source, trait, behavior_name=selected, tier=tier)
    elif behavior_source is not None:
        raise Diagnostic("--behavior-source requires :preload NAME", vm.span)
    if sealed and preload is None:
        raise Diagnostic("sealed VM requires a preload", vm.span)
    cap = _uint(fields[MEMORY_LIMIT], 0xFFFFFFFF, MEMORY_LIMIT, 1) if MEMORY_LIMIT in fields else None
    workloads = [(selected, preload)] if preload is not None else []
    if planned and not sealed:
        from .trait_build import compile_known_behaviors
        fuel = _uint(fields[":fuel"], 65535, ":fuel", 1) if ":fuel" in fields else 65535
        for source in dict.fromkeys(known_behavior_sources):
            for known, package, notes in compile_known_behaviors(
                    source, trait, tier=tier, exclude=selected if source == behavior_source else None):
                if package.report.entries[0].fuel <= fuel:
                    workloads.append((known, package))
                    warnings += notes
    if compact and not workloads:
        raise Diagnostic(":compact requires a compatible known workload or preload", vm.span)
    if planned and not workloads and cap is None:
        raise Diagnostic("automatic VM memory requires a compatible known workload or preload; "
                         "use :memory otherwise", vm.span)
    requirements = tuple((name, machine_requirements(pkg, compact=compact)) for name, pkg in workloads)
    inferred = {}
    for _, needs in requirements:
        for key, value in needs.items():
            inferred[key] = max(inferred.get(key, 0), value)
    registers = parse_registers(fields.get(OWNED_LIMIT), trait.locations)
    lifetime = trait.locations is not None and trait.locations.lifetime
    indexed = trait.locations is not None and trait.locations.indexed
    text = trait.locations is not None and trait.locations.text
    if lifetime:
        if planned and OWNED_LIMIT not in fields:
            for _, package in workloads:
                for ident, local, persistent in package.report.owned_registers:
                    old_local, old_persistent = registers.get(ident, (0, 0))
                    registers[ident] = max(local, old_local), max(persistent, old_persistent)
            if sum(map(sum, registers.values())) + len(trait.locations.objects) > 65535:
                raise Diagnostic("inferred owned registers plus borrowed roots must fit 65535", vm.span)
        for _, package in workloads:
            require_registers(package, registers, trait.locations, fields.get(OWNED_LIMIT, vm).span)
    limits = {}
    if LOCATION_LIMIT in fields and trait.locations is None:
        raise Diagnostic(f"{LOCATION_LIMIT} requires a native-location trait", fields[LOCATION_LIMIT].span)
    if SELECTION_LIMIT in fields and not indexed:
        raise Diagnostic(f"{SELECTION_LIMIT} requires a package v6 trait", fields[SELECTION_LIMIT].span)
    for key in TEXT_LIMITS:
        if key in fields and not text:
            raise Diagnostic(f"{key} requires a :text ascii trait", fields[key].span)
    for key, (maximum, minimum) in vm_limits(
            trait.typed, len(manifest.entries[0].args),
            len(trait.locations.objects) if trait.locations else 0, lifetime, indexed, text).items():
        if key in fields:
            limits[key] = _uint(fields[key], maximum, key, minimum)
        elif planned and cap is not None and not sealed and not compact and key == ":binding-slots":
            limits[key] = len(manifest.natives)
        elif key in inferred:
            limits[key] = inferred[key]
        elif key in {SELECTION_LIMIT, *TEXT_LIMITS} or (planned and key != ":fuel"):
            limits[key] = minimum
        else:
            raise Diagnostic(f"empty VM requires explicit {key}", vm.span)
        if limits[key] < inferred.get(key, 0):
            scope = "known workload" if planned else "preload"
            raise Diagnostic(f"{key} does not fit {scope} requirement {inferred[key]}", vm.span)
    if compact:
        limits[ARENA_LIMIT] = inferred[ARENA_LIMIT]
        if lifetime:
            limits[SCOPE_LIMIT] = max(inferred[SCOPE_LIMIT], limits.get(TEXT_SCOPES, 0))
    else:
        scope_capacity(registers, limits.get(SELECTION_LIMIT, 0), fields.get(SELECTION_LIMIT, vm).span,
                       text_scopes=limits.get(TEXT_SCOPES, 0))
    memory = None
    if planned:
        runtime_limits = limits.copy()
        if cap is not None and not sealed and not compact:
            for key, ceiling in ((":stack-cells", 65534), (":data-cells", 65535),
                                 (":package-bytes", max(65535, limits[":package-bytes"]))):
                if key not in fields:
                    runtime_limits[key] = ceiling
        minimum_cells = limits.get(ARENA_LIMIT, max(int(cap is not None),
                                                   limits[":stack-cells"] + limits[":data-cells"]))
        memory = MemoryPlan(cap, minimum_cells, requirements, runtime_limits)
    return Machine(name, manifest, limits, sealed, preload, warnings,
                   trait.name, vm.span, trait.sleep, trait.typed, trait.locations, registers, memory)


def machine_resources(machine):
    """Report host provisioning independently of target qualification."""
    data = {
        "name": machine.name, "sealed": machine.sealed, "trait": machine.trait_name,
        "interface_id": machine.manifest.interface_id,
        "signature": {"input": ["type.u32"], "result": ["type.u32"]},
        "native_count": len(machine.manifest.natives),
        "natives": [
            {"id": row.native.id,
             "args": [arg.value for arg in row.native.args],
             "result": row.native.result.value if row.native.result else None,
             "effects": row.native.effects.name.lower(),
             **({"object_arguments": [{"position": obj.position, "type_id": obj.type_id,
                                       "rights": "read" if obj.rights == READ else "read-write"}
                                      for obj in row.native.object_args]}
                if row.native.object_args else {}),
             **({"text_argument": "ascii"} if row.native.text_arg else {})}
            for row in sorted(machine.manifest.natives, key=lambda row: row.native.id)],
        "capacities": machine.limits,
        "preload_requirements": machine_requirements(
            machine.preload, compact=ARENA_LIMIT in machine.limits) if machine.preload else None,
    }
    if machine.typed:
        entry, = machine.manifest.entries
        data["package_version"] = machine.package_version
        ordered = machine.locations.signature(entry.args) if machine.locations else entry.args
        data["signature"] = {"input": [
            {"type_id": t.wire.type_id, "authority_id": t.wire.authority_id,
             "rights": "read" if t.wire.rights == READ else "read-write"}
            if isinstance(t, LoanParameter) else t.value for t in ordered],
                             "result": [t.value for t in entry.results]}
    if machine.locations:
        data["native_locations"] = {
            "banks": 2, "slots_per_bank": machine.limits[LOCATION_LIMIT],
            "max_path_depth": MAX_LOCATION_DEPTH, "object_loan_records": len(machine.locations.objects),
            "type_count": len(machine.locations.types),
            "member_count": sum(len(t.members) for t in machine.locations.types.values()),
        }
        if machine.locations.lifetime:
            data["native_lifetimes"] = {
                "registers": [{"type_id": typ, "local": local, "persistent": persistent}
                              for typ, (local, persistent) in sorted(machine.registers.items())],
                "scope_slots": machine.scope_slots,
                "scope_index_bytes": 2,
                "typed_object_bytes": "target sizeof per provisioned object",
                "object_native_count": sum(bool(row.native.object_args) for row in machine.manifest.natives),
            }
            if machine.locations.indexed:
                data["native_lifetimes"]["selection_slots"] = machine.limits[SELECTION_LIMIT]
            if machine.preload is not None:
                data["native_lifetimes"]["preload"] = {
                    "registers": [{"type_id": typ, "local": local, "persistent": persistent}
                                  for typ, local, persistent in machine.preload.report.owned_registers],
                    "scope_depth": machine.preload.report.scope_depth,
                }
    if machine.sleep is not None:
        data["msleep"] = {
            "sleep_native_id": machine.sleep.sleep_native_id,
            "max_call_ms": machine.sleep.max_call_ms,
            "max_invocation_ms": machine.sleep.max_invocation_ms,
        }
        if machine.preload is not None:
            data["msleep"].update(
                sleep_calls=machine.preload.report.sleep_calls,
                reservation_ms=machine.preload.report.sleep_reservation_ms)
    if machine.memory is not None:
        l = machine.limits
        data["memory"] = {
            "private_cap_bytes": machine.memory.cap,
            "private_components": {
                "metadata": "sizeof(struct bvm_vm)",
                "arena_minimum_uint32_cells": machine.memory.minimum_cells,
                "binding_pointers": 2 * l[":binding-slots"],
                "location_plans": 2 * l.get(LOCATION_LIMIT, 0),
                "scope_uint16_indices": machine.scope_slots,
                "owned_objects": sum(map(sum, machine.registers.values())),
                "typed_sizes_and_padding": "target sizeof backing and metadata alignment",
            },
            "shared_minimum_bytes": l[":scratch-bytes"],
            "shared_accounting": "one workspace descriptor and lock plus max scratch bytes across members",
            "runtime_ceilings": {key: value for key, value in machine.memory.runtime_limits.items()
                                 if key != ":scratch-bytes"},
            "known_workloads": [{"behavior": name, "requirements": needs}
                                for name, needs in machine.memory.workloads],
        }
        if SELECTION_LIMIT in l:
            data["memory"]["private_components"]["selection_uint16_cells"] = l[SELECTION_LIMIT]
        if TEXT_BYTES in l:
            data["memory"]["private_components"]["text_bytes"] = l[TEXT_BYTES]
    return data


def _typed_invoke(prefix, object_symbol, entry, locations=None):
    """Generate a normal C prototype, plus packing/unpacking at the call site."""
    result = entry.results[0] if entry.results else None
    params = ["enum bvm_call_context context"]
    ordered = locations.signature(entry.args) if locations else entry.args
    scalar_values, loan_values = [], []
    for i, typ in enumerate(ordered):
        if isinstance(typ, LoanParameter):
            tag = locations.types[typ.type_name].c_struct
            const = typ.wire.rights == READ
            params.append(f"{'const ' if const else ''}struct {tag} *arg{i}")
            arm = "read" if const else "write"
            loan_values.append(f"        {{UINT32_C({typ.wire.type_id}), {typ.wire.rights}, "
                               f"{{.{arm} = arg{i}}}}},")
        else:
            params.append(f"{_c_type(typ)} arg{i}")
            scalar_values.append(f"(uint32_t)arg{i}")
    if result is not None:
        params.append(f"{_c_type(result)} *result")
    decl = f"enum bvm_status {prefix}_invoke({', '.join(params)})"
    signature = f"{prefix}_signature"
    body = [f"const struct bvm_signature {signature} = "
            f"{{{len(entry.args)}, {len(entry.results)}, "
            f"{prefix + '_types' if entry.args or entry.results else 'NULL'}}};",
            decl, "{"]
    if entry.args:
        # C defines signed -> unsigned conversion modulo 2^32. bool is 0 or 1.
        values = ", ".join(scalar_values)
        body.append(f"    const uint32_t args[] = {{{values}}};")
    call_args = "args" if entry.args else "NULL"
    if locations:
        if loan_values:
            body.extend(("    const struct bvm_object_loan objects[] = {", *loan_values, "    };"))
        call = (f"bvm_vm_invoke_locations_typed(&{object_symbol}, context, {signature}, {call_args}, "
                f"{'objects' if loan_values else 'NULL'}, {len(loan_values)},")
    else:
        call = f"bvm_vm_invoke(&{object_symbol}, context, {signature}, {call_args},"
    if result is None:
        body.append(f"    return {call} NULL);")
    elif locations:
        body.append(f"    return {call} result);")
    else:
        value = {Scalar.BOOL: "cell != 0u", Scalar.I32: "bvm_cell_as_i32(cell)",
                 Scalar.U32: "cell"}[result]
        body.extend(("    uint32_t cell;",
                     f"    const enum bvm_status status = {call} result != NULL ? &cell : NULL);",
                     "    if (status == BVM_OK) {", f"        *result = {value};", "    }",
                     "    return status;"))
    body.append("}")
    tags = sorted({locations.types[obj.type_name].c_struct for obj in locations.objects}) if locations else []
    return "\n".join((*(f"struct {tag};" for tag in tags),
                      f"extern const struct bvm_signature {signature};", f"{decl};")), "\n".join(body)


def build_vm(source, output_dir, *, declarations=None, tier="builtins",
             trait_path=None, behavior_source=None, plan_memory=False, known_behavior_sources=()):
    outputs, warnings = analyze_vm(source, declarations=declarations, tier=tier,
                                   trait_path=trait_path, behavior_source=behavior_source,
                                   plan_memory=plan_memory, known_behavior_sources=known_behavior_sources)
    write_outputs(output_dir, outputs)
    return warnings


def analyze_vm(source, *, declarations=None, tier="builtins", trait_path=None,
               behavior_source=None, plan_memory=False, known_behavior_sources=(),
               export_machine_contract=False) -> tuple[tuple[Output, ...], tuple]:
    """Run every check of build_vm() and return its files without writing them."""
    machine = read_machine(source, tier, trait_path=trait_path,
                           behavior_source=behavior_source, plan_memory=plan_memory,
                           known_behavior_sources=known_behavior_sources)
    declarations = _declaration_include(declarations)
    contract = ()
    if export_machine_contract:
        from .machine_contract import export_contract
        contract = (export_contract(machine),)
    prefix = f"bvm_machine_{machine.name}"
    users = ({machine.sleep.sleep_native_id: f"(void *)&{prefix}_msleep"}
             if machine.sleep else {})
    _, native_source = generate_c(machine.manifest, declarations, machine=True,
                                  machine_users=users, locations=machine.locations)
    object_symbol = machine_symbol(machine.name)
    # All helpers/arrays have internal linkage; each machine gets its own TU.
    header = f"""#ifndef {prefix.upper()}_H
#define {prefix.upper()}_H
#include "bvm_vm.h"
extern struct bvm_vm {object_symbol};
/* Call deinit before reinitializing. Backing remains private and fixed. */
#endif
"""
    lines = [f'#include "{prefix}.h"', f'#include "{declarations}"']
    if machine.sleep:
        sleep = machine.sleep
        header = header.replace('#include "bvm_vm.h"', '#include "bvm_zephyr.h"')
        header = header.replace("/* Call deinit", f"""struct bvm_vm_load_result {prefix}_init(const struct bvm_zephyr_policy *policy);
enum bvm_status {prefix}_run(void);
/* Call deinit""")
        lines.extend((
            '#include "bvm_zephyr.h"',
            f"static const struct bvm_msleep_config {prefix}_msleep = "
            f"{{UINT32_C({sleep.sleep_native_id}), UINT32_C({sleep.max_call_ms}), "
            f"UINT32_C({sleep.max_invocation_ms})}};"))
    if any(row.library == "std" for row in machine.manifest.natives):
        lines.append('#include "bvm_std.h"')
    lines.append(native_source)
    pointers = {}
    storage = PrivateArrays(prefix, machine.memory is not None)
    arrays = (("stack", "uint32_t", ":stack-cells"),
              ("data", "uint32_t", ":data-cells"),
              ("bindings0", "const struct bvm_native_authority *", ":binding-slots"),
              ("bindings1", "const struct bvm_native_authority *", ":binding-slots"),
              ("scratch", "uint8_t", ":scratch-bytes"))
    for name, typ, key in arrays:
        size = 0 if machine.memory is not None and name in ("stack", "data", "scratch") else machine.limits[key]
        pointers[name] = storage.array(lines, typ, f"{prefix}_{name}", size)
    entry, = machine.manifest.entries
    types = entry.args + entry.results
    types_pointer = f"{prefix}_types" if types else "NULL"
    if types:
        lines.append(f"static const uint8_t {prefix}_types[] = {{{_c_literal_types(types)}}};")
    if machine.typed:
        prototype, implementation = _typed_invoke(prefix, object_symbol, entry, machine.locations)
        header = header.replace("/* Call deinit", f"{prototype}\n/* Call deinit")
        lines.append(implementation)
    l = machine.limits
    sleep_field = f",\n    .msleep = &{prefix}_msleep" if machine.sleep else ""
    location_lines = []
    if machine.locations:
        location_lines = location_c(machine.locations, prefix, l[LOCATION_LIMIT], storage=storage,
                                    registers=machine.registers, natives=tuple(
                                        row.native for row in machine.manifest.natives),
                                    selections=l.get(SELECTION_LIMIT, 0), scope_slots=machine.scope_slots,
                                    text_bytes=l.get(TEXT_BYTES, 0), text_scopes=l.get(TEXT_SCOPES, 0))
        sleep_field = f",\n    .locations = &{prefix}_locations"
    alignment = ""
    actual = l
    scratch_size = l[":scratch-bytes"]
    if machine.memory is not None:
        layout, declarations_api, alignment = memory_c(
            prefix, storage, machine.memory.minimum_cells, scratch_size, machine.memory.cap,
            compact=ARENA_LIMIT in l)
        lines.extend(layout)
        header = header.replace("/* Call deinit", f"{declarations_api}\n/* Call deinit")
        actual = machine.memory.runtime_limits
        lines.append(f'_Static_assert(UINT32_C({actual[":package-bytes"]}) <= SIZE_MAX, '
                     '"VM package limit does not fit target size_t");')
        sleep_field += f",\n    .arena = &{prefix}_arena"
        scratch_size = 0
    lines.extend(location_lines)
    lines.append(f"""static const struct bvm_vm_config {prefix}_config = {{
    .interface_id = UINT32_C({machine.manifest.interface_id}),
    .signature = {{{len(entry.args)}, {len(entry.results)}, {types_pointer}}},
    .natives = {"bvm_manifest_natives" if machine.manifest.natives else "NULL"},
    .native_count = {len(machine.manifest.natives)},
    .fuel_ceiling = {l[":fuel"]},
    .package_limit = {actual[":package-bytes"]},
    .stack = {pointers["stack"]}, .stack_capacity = {actual[":stack-cells"]},
    .data = {pointers["data"]}, .data_capacity = {actual[":data-cells"]},
    .bindings = {{{pointers["bindings0"]}, {pointers["bindings1"]}}},
    .binding_capacity = {l[":binding-slots"]},
    .scratch = {pointers["scratch"]}, .scratch_size = {scratch_size},
    .sealed = {"true" if machine.sealed else "false"}{sleep_field}
}};""")
    initial = "NULL"
    if machine.preload is not None:
        data = ", ".join(f"0x{byte:02x}" for byte in machine.preload.data)
        lines.extend((f"static const uint8_t {prefix}_package[] = {{{data}}};",
                      f"static const struct bvm_behavior_image {prefix}_image = "
                      f"{{{prefix}_package, sizeof({prefix}_package)}};"))
        initial = f"&{prefix}_image"
    if machine.sleep:
        lines.append(f"""struct bvm_vm {object_symbol};
static const struct bvm_zephyr_policy *{prefix}_policy;
/* Same-thread reentry guard for the dedicated entry points. Policy hooks run
 * before the core marks the VM busy, so a hook that re-enters init or run must
 * still observe BUSY. Callers serialize; this is not a cross-thread lock. */
static bool {prefix}_entered;
struct bvm_vm_load_result {prefix}_init(const struct bvm_zephyr_policy *policy)
{{
    if ({prefix}_entered) {{
        return (struct bvm_vm_load_result){{BVM_ERR_BUSY, BVM_PACKAGE_ACCEPT}};
    }}
    {prefix}_entered = true;
    const struct bvm_vm_load_result result = bvm_zephyr_init(
        &{object_symbol}, &{prefix}_config, {initial}, policy);
    if (result.status == BVM_OK || result.status == BVM_ERR_ADMISSION) {{
        {prefix}_policy = policy;
    }}
    {prefix}_entered = false;
    return result;
}}
enum bvm_status {prefix}_run(void)
{{
    if ({prefix}_entered) {{
        return BVM_ERR_BUSY;
    }}
    /* Deinit releases the policy loan as well as the VM configuration.
     * Check lifecycle before even evaluating the possibly expired pointer. */
    if ({object_symbol}.private_self != &{object_symbol} ||
        {object_symbol}.private_config != &{prefix}_config) {{
        return BVM_ERR_ARGUMENT;
    }}
    {prefix}_entered = true;
    const enum bvm_status status = bvm_zephyr_run(&{object_symbol}, {prefix}_policy);
    {prefix}_entered = false;
    return status;
}}
""")
    else:
        mode = ", .private_typed = true" if machine.typed else ""
        lines.append(f"""static const struct bvm_vm_provision {prefix}_provision = {{
    &{object_symbol}, &{prefix}_config, {initial}
}};
{alignment}struct bvm_vm {object_symbol} = {{.private_provision = &{prefix}_provision{mode}}};
""")
    return ((
        (f"{prefix}.h", header, "ascii"),
        (f"{prefix}.c", "\n".join(lines), "ascii"),
        ("vm_resources.json",
         json.dumps(machine_resources(machine), indent=2, sort_keys=True) + "\n", "ascii"),
        *contract,
    ), machine.warnings)
