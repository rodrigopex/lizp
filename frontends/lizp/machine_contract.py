"""Public machine contracts: data only, with no firmware binding information."""

from dataclasses import dataclass, field, replace
from pathlib import Path
from tools.bvm_package import (
    INDEXED_PACKAGE_VERSION, LIFETIME_PACKAGE_VERSION, LOCATION_PACKAGE_VERSION, READ,
    TYPED_PACKAGE_VERSION,
)

from . import facts as _facts
from .macros import head
from .native_build import (
    ManifestError, NativeGrant, Output, _symbol, _uint, native_namespace_conflict,
    parse_binding_forms, parse_native_grant, planned_path_alias, read_source,
)
from .ir import Effects
from .native_locations import LoanParameter, parse_schema, public_structure_lines
from .native_lifetimes import parse_registers, require_registers, scope_capacity
from .options import (
    ARENA_LIMIT, LOCATION_LIMIT, OWNED_LIMIT, SCOPE_LIMIT, SELECTION_LIMIT,
    TEXT_LIMITS, TEXT_SCOPES, VM_LIMITS, vm_limits,
)
from .reader import Diagnostic, ListNode, Span, invalid_utf8, read
from .trait_build import (
    MACHINE_ENTRY_ID, Trait, _name, _options, add_trait_libraries, compile_trait_behavior,
    package_outputs, text_option, trait_binding_forms,
)
from .vm_build import Machine, machine_name, machine_requirements


CONTRACT_FILE = "machine-contract.lizp"
_FIELDS = frozenset((":version", ":package-version", ":trait", ":interface-id",
                     ":entry-id", ":profile", ":result", *VM_LIMITS))
_NATIVE_FIELDS = frozenset((":id", ":args", ":returns", ":effects"))


@dataclass(frozen=True)
class MachineContract:
    trait: Trait
    limits: dict[str, tuple[int, Span]]
    registers: dict[int, tuple[int, int]] = field(default_factory=dict)


def check_contract_paths(output_dir: Path, outputs: tuple[Output, ...], *inputs: Path | None):
    """Preflight contract-related artifacts before any of them are written."""
    try:
        sources = [(path, path.resolve()) for path in inputs if path is not None]
        destinations = []
        for name, _, _ in outputs:
            output = output_dir / name
            resolved = output.resolve()
            for source, identity in sources:
                if planned_path_alias(resolved, identity):
                    raise Diagnostic(f"output {output} would replace its input",
                                     Span(str(source), 0, 0, 1, 1))
            for previous, identity in destinations:
                if planned_path_alias(resolved, identity):
                    raise Diagnostic(f"outputs alias one another: {previous} and {output}")
            destinations.append((output, resolved))
    except (OSError, RuntimeError) as exc:
        raise Diagnostic(f"cannot check machine contract paths: {exc}") from exc


def _native_line(row: NativeGrant, schema=None):
    native = row.native
    ordered = ["text"] if native.text_arg else [arg.value for arg in native.args]
    if native.object_args:
        names = {t.id: name for name, t in schema.types.items()}
        for obj in native.object_args:
            ordered.insert(obj.position, f"({'const' if obj.rights == READ else 'mut'} {names[obj.type_id]})")
    args = " ".join(ordered)
    result = native.result.value if native.result else "void"
    effects = native.effects.name.lower().replace("_", "-")
    return (f"(native {native.name} :id {native.id} :args ({args})"
            f" :returns {result} :effects {effects})")


def export_contract(machine: Machine) -> Output:
    """Project the public contract from the exact machine used to generate C."""
    version = machine.package_version - 1 if machine.typed else 1
    if machine.sealed or machine.sleep is not None:
        raise Diagnostic(f"machine contract v{version} requires a replaceable machine without sleep",
                         machine.span)
    entry, = machine.manifest.entries
    ordered = machine.locations.signature(entry.args) if machine.locations else entry.args
    types = " ".join(t.annotation(authority=True) if isinstance(t, LoanParameter) else t.value
                     for t in ordered)
    args = (f":args ({types})"
            if machine.typed else f":input {entry.args[0].value}")
    result = entry.results[0].value if entry.results else "void"
    package_version = machine.package_version
    lines = [f"(machine-contract {machine.name} :version {version}"
             f" :package-version {package_version}",
             f"  :trait {machine.trait_name} :interface-id {machine.manifest.interface_id}"
             f" :entry-id {entry.id}",
             f"  :profile {entry.profile.name.lower()} {args} :result {result}"]
    lines.extend(f"  {key} {machine.limits[key]}" for key in VM_LIMITS)
    for key in (ARENA_LIMIT, SCOPE_LIMIT):
        if key in machine.limits:
            lines.append(f"  {key} {machine.limits[key]}")
    if machine.locations:
        lines.append(f"  {LOCATION_LIMIT} {machine.limits[LOCATION_LIMIT]}")
        if machine.locations.indexed:
            lines.append(f"  {SELECTION_LIMIT} {machine.limits[SELECTION_LIMIT]}")
        if machine.locations.text:
            lines.append("  :text ascii")
            lines.extend(f"  {key} {machine.limits[key]}" for key in TEXT_LIMITS)
        if machine.locations.lifetime:
            names = {t.id: name for name, t in machine.locations.types.items()}
            rows = " ".join(f"({names[t]} {local} {persistent})"
                            for t, (local, persistent) in sorted(machine.registers.items()))
            lines.append(f"  {OWNED_LIMIT} ({rows})")
        lines.extend(public_structure_lines(machine.locations))
    libraries: dict[str, list[NativeGrant]] = {}
    for row in sorted(machine.manifest.natives, key=lambda row: row.native.id):
        if row.library is None:
            lines.append(f"  {_native_line(row, machine.locations)}")
        else:
            libraries.setdefault(row.library, []).append(row)
    for library, rows in sorted(libraries.items()):
        lines.append(f"  (library {library}")
        lines.extend(f"    {_native_line(row)}" for row in rows)
        lines.append("  )")
    data = "\n".join([*lines, ")", ""])
    # Do not distribute an export that exceeds the bounded consumer reader.
    try:
        read(data, allow_strings=False)
    except Diagnostic as exc:
        raise Diagnostic(f"machine contract export: {exc.message}", machine.span) from exc
    return CONTRACT_FILE, data.encode("ascii"), None


def _read_grants(forms, schema=None):
    """Return the grants and their declaration/name locations in input order."""
    grants = {}
    ids = set()
    for form in forms:
        if head(form) != "native" or len(form.items) < 2:
            raise Diagnostic("expected (native NAME :id ID :args (...) :returns TYPE :effects EFFECT)",
                             form.span)
        name = form.items[1]
        fields, children = _options(form.items[2:], _NATIVE_FIELDS, _NATIVE_FIELDS, form)
        if children:
            raise Diagnostic("native grant permits only its four options", children[0].span)
        ident = _uint(fields[":id"], 0xFFFFFFFF, "native ID", 1)
        if ident in ids:
            raise Diagnostic("duplicate native ID", fields[":id"].span)
        try:
            native = parse_native_grant(name, fields[":args"], fields[":returns"], fields[":effects"],
                                        ident, locations=schema)
        except ManifestError as exc:
            raise Diagnostic(str(exc), name.span) from exc
        if native.name in grants:
            raise Diagnostic("duplicate native name", name.span)
        ids.add(ident)
        grants[native.name] = (NativeGrant(native), form.span, name.span)
    return grants


def read_contract(path) -> MachineContract:
    source = str(path)
    start = Span(source, 0, 0, 1, 1)
    try:
        text = read_source(path)
    except UnicodeDecodeError as exc:
        raise invalid_utf8(source, exc, "machine contract is not valid UTF-8") from exc
    except ManifestError as exc:
        raise Diagnostic(str(exc), start) from exc
    forms = read(text, source, allow_strings=False)
    if not forms or head(forms[0]) != "machine-contract" or len(forms[0].items) < 2:
        raise Diagnostic("expected one (machine-contract NAME ...) form",
                         forms[0].span if forms else start)
    if len(forms) != 1:
        raise Diagnostic("expected only one machine-contract form", forms[1].span)
    form = forms[0]
    machine_name(form.items[1])
    fields, children = _options(form.items[2:], _FIELDS | {
        ":input", ":args", LOCATION_LIMIT, OWNED_LIMIT, SELECTION_LIMIT, ":text", *TEXT_LIMITS,
        ARENA_LIMIT, SCOPE_LIMIT},
                                _FIELDS, form)
    version = _uint(fields[":version"], 5, ":version", 1)
    typed = version >= 2
    lifetime = version >= 4
    indexed = version == 5
    text = text_option(fields, indexed)
    for key in TEXT_LIMITS:
        if text and key not in fields:
            raise Diagnostic(f"machine-contract :text ascii requires {key}", form.span)
        if not text and key in fields:
            raise Diagnostic(f"{key} requires :text ascii", fields[key].span)
    if indexed and SELECTION_LIMIT not in fields:
        raise Diagnostic(f"machine-contract requires {SELECTION_LIMIT}", form.span)
    if not indexed and SELECTION_LIMIT in fields:
        raise Diagnostic(f"{SELECTION_LIMIT} requires machine contract v5", fields[SELECTION_LIMIT].span)
    package_version = (INDEXED_PACKAGE_VERSION if indexed else
                       LIFETIME_PACKAGE_VERSION if lifetime else LOCATION_PACKAGE_VERSION
                       if version == 3 else TYPED_PACKAGE_VERSION if typed else 1)
    for key, expected in ((":package-version", package_version),
                          (":entry-id", MACHINE_ENTRY_ID)):
        _uint(fields[key], expected, key, expected)
    parameter_key, other_key = (":args", ":input") if typed else (":input", ":args")
    if other_key in fields:
        raise Diagnostic(f"unknown or duplicate declaration option: {other_key}",
                         fields[other_key].span)
    if parameter_key not in fields:
        raise Diagnostic(f"machine-contract requires {parameter_key}", form.span)
    if _symbol(fields[":profile"], "thread profile") != "thread":
        raise Diagnostic("machine contract requires the thread profile", fields[":profile"].span)
    name = _name(fields[":trait"], "trait name")
    location_schema, parameters = None, fields[parameter_key]
    if version >= 3:
        if LOCATION_LIMIT not in fields:
            raise Diagnostic(f"machine-contract requires {LOCATION_LIMIT}", form.span)
        structures = [child for child in children if head(child) == "native-struct"]
        children = [child for child in children if head(child) != "native-struct"]
        location_schema, parameters = parse_schema(structures, parameters, public=True,
                                                   lifetime=lifetime, indexed=indexed, text=text)
    elif LOCATION_LIMIT in fields:
        raise Diagnostic(f"{LOCATION_LIMIT} requires machine contract v3", fields[LOCATION_LIMIT].span)
    binding_forms = trait_binding_forms(form.span, fields[":interface-id"],
                                        parameters, fields[":result"], typed=typed)
    manifest, _ = parse_binding_forms("", binding_forms)
    registers = parse_registers(fields.get(OWNED_LIMIT), location_schema)
    limits = {key: (_uint(fields[key], maximum, key, minimum), fields[key].span)
              for key, (maximum, minimum) in vm_limits(
                  typed, len(manifest.entries[0].args),
                  len(location_schema.objects) if location_schema else 0, lifetime, indexed, text).items()}
    if ARENA_LIMIT in fields:
        stack, data = limits[":stack-cells"][0], limits[":data-cells"][0]
        node = fields[ARENA_LIMIT]
        minimum = len(manifest.entries[0].args) if typed else 1
        limits[ARENA_LIMIT] = (_uint(node, stack + data, ARENA_LIMIT, minimum), node.span)
    if (SCOPE_LIMIT in fields) != (lifetime and ARENA_LIMIT in fields):
        raise Diagnostic(":scope-slots must accompany :arena-cells exactly for lifetime contracts", form.span)
    if SCOPE_LIMIT in fields:
        node = fields[SCOPE_LIMIT]
        minimum = limits[TEXT_SCOPES][0] if text else 0
        limits[SCOPE_LIMIT] = (_uint(node, 65535, SCOPE_LIMIT, minimum), node.span)
    elif indexed:
        capacity, span = limits[SELECTION_LIMIT]
        scope_capacity(registers, capacity, span, text_scopes=limits[TEXT_SCOPES][0] if text else 0)

    libraries, custom = [], []
    for child in children:
        if head(child) == "library" and len(child.items) >= 2:
            libraries.append(child)
        else:
            custom.append(child)
    grants = _read_grants(custom, location_schema)
    if typed:
        for row, span, _ in grants.values():
            if row.native.effects is Effects.MAY_BLOCK:
                raise Diagnostic("typed machine contracts cannot grant blocking natives", span)
    if conflict := native_namespace_conflict(grants):
        raise Diagnostic(f"native export conflicts with namespace: {conflict}", grants[conflict][2])
    manifest = replace(manifest, natives=tuple(row for row, _, _ in grants.values()))
    selection = ListNode(tuple(child.items[1] for child in libraries), form.span)
    manifest, _ = add_trait_libraries(manifest, selection, contract_version=version)

    # Library selection is explicit and the supplied descriptors must match
    # the maintained library exactly; do not infer any additional grants.
    expected = {}
    for row in manifest.natives:
        if row.library is not None:
            expected.setdefault(row.library, {})[row.native.name] = row
    for library_form in libraries:
        library = library_form.items[1].name  # Validated by add_trait_libraries.
        catalog = expected[library]
        supplied = _read_grants(library_form.items[2:])
        for native_name, (row, span, _) in supplied.items():
            expected_row = catalog.get(native_name)
            if expected_row is None or row.native != expected_row.native:
                raise Diagnostic(f"incompatible {library} library grant: {native_name}", span)
        if missing := catalog.keys() - supplied.keys():
            raise Diagnostic(f"incomplete {library} library grants; missing {min(missing)}",
                             library_form.span)
        grants.update(supplied)

    if (recorder := _facts.active()) is not None:
        recorder.traits[name] = fields[":trait"].span
        for row in manifest.natives:
            _, span, name_span = grants[row.native.name]
            recorder.native(row, span, name_span)
    return MachineContract(Trait(name, manifest, typed=typed, locations=location_schema), limits, registers)


def analyze_contract(source, *, contract_path, behavior_name=None, tier="builtins"):
    contract = read_contract(contract_path)
    compiled, warnings = compile_trait_behavior(
        source, contract.trait, behavior_name=behavior_name, tier=tier,
        required_package_version=contract.trait.package_version)
    for key, required in machine_requirements(compiled, compact=ARENA_LIMIT in contract.limits).items():
        limit, span = contract.limits[key]
        if required > limit:
            raise Diagnostic(f"{key}: behavior requires {required}, machine limit is {limit}", span)
    schema = contract.trait.locations
    if schema is not None and schema.lifetime:
        require_registers(compiled, contract.registers, schema, contract.limits[LOCATION_LIMIT][1])
    return package_outputs(compiled), warnings
