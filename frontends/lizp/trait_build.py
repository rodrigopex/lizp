"""Host-only portable behavior selection over the existing package pipeline."""

from dataclasses import dataclass, replace
from tools.bvm_package import (
    INDEXED_PACKAGE_VERSION, LOCATION_PACKAGE_VERSION, LIFETIME_PACKAGE_VERSION,
    SleepContract, TYPED_PACKAGE_VERSION,
    validate_sleep_contract,
)

from . import facts as _facts
from .lower import split_behavior_constants
from .macros import head
from .native_build import (
    Manifest, ManifestError, NativeDescriptor, NativeGrant, _report_json, _symbol, _uint, _unqualified,
    Output, parse_binding_forms, read_source, scalar_type, _source_signatures, write_outputs,
)
from .native_libraries import LIBRARIES
from .native_locations import LoanParameter, LocationSchema, parse_schema
from .options import (
    BEHAVIOR_OPTIONS, BEHAVIOR_REQUIRED, MSLEEP_OPTIONS, PACKAGE_VERSIONS, TRAIT_OPTIONS,
    TRAIT_REQUIRED,
)
from .ir import Effects
from .package import CompiledPackage, emit_package
from .reader import Diagnostic, ListNode, Literal, Span, Symbol, read
from .vm_build import _form


@dataclass(frozen=True)
class Trait:
    name: str
    manifest: Manifest[NativeGrant]
    sleep: SleepContract | None = None
    typed: bool = False
    locations: LocationSchema | None = None

    @property
    def package_version(self):
        return self.locations.package_version if self.locations else TYPED_PACKAGE_VERSION if self.typed else 1


MACHINE_ENTRY_ID = 1


def _name(node, label):
    try:
        return _unqualified(_symbol(node, label), label)
    except ManifestError as exc:
        raise Diagnostic(str(exc), node.span) from exc


def _options(items, allowed, required, owner):
    fields, children = {}, []
    index = 0
    while index < len(items):
        item = items[index]
        if not isinstance(item, Symbol) or not item.name.startswith(":"):
            children.extend(items[index:])
            break
        key = _symbol(item, "a declaration option")
        if key not in allowed or key in fields:
            raise Diagnostic(f"unknown or duplicate declaration option: {key}", item.span)
        if index + 1 == len(items):
            raise Diagnostic(f"missing value for {key}", item.span)
        fields[key] = items[index + 1]
        index += 2
    missing = required - fields.keys()
    if missing:
        raise Diagnostic(f"{owner.items[0].name} requires {', '.join(sorted(missing))}",
                         owner.span)
    return fields, children


def trait_binding_forms(span, interface_id, input_type, result_type, *, typed=False):
    """Shared fixed machine signature; synthesize only the lowering fixture."""
    _uint(interface_id, 0xFFFFFFFF, "interface ID", 1)
    if not typed:
        for node in (input_type, result_type):
            if _symbol(node, "u32") not in ("u32", "type.u32"):
                raise Diagnostic("trait contract supports only u32 input and result", node.span)
    else:
        if not isinstance(input_type, ListNode) or len(input_type.items) > 255:
            raise Diagnostic(":args requires a list with at most 255 scalar types", input_type.span)
    args = input_type if typed else ListNode((input_type,), span)
    return (
        _form(span, "interface", interface_id),
        _form(span, "entry-abi", Symbol("machine_run", span), Literal(MACHINE_ENTRY_ID, span),
              args, result_type, Symbol("thread", span)),
        _form(span, "behavior", Symbol("machine_body", span)),
    )


def add_trait_libraries(manifest, selection, *, contract_version=None):
    if not isinstance(selection, ListNode):
        raise Diagnostic(":libraries requires a list of library names", selection.span)
    selected = set()
    combined = list(manifest.natives)
    ids = {row.native.id for row in combined}
    names = {row.native.name for row in combined}
    roots = {name.partition(".")[0] for name in names}
    for item in selection.items:
        library = _name(item, "library name")
        if library not in LIBRARIES or library in selected:
            raise Diagnostic(f"unknown or duplicate library: {library}", item.span)
        if contract_version is not None and library == "zephyr":
            raise Diagnostic(f"machine contract v{contract_version} does not support the zephyr sleep library",
                             item.span)
        if library in roots:
            raise Diagnostic(f"library namespace conflicts with native declarations: {library}",
                             item.span)
        if any(isinstance(row, NativeDescriptor) and row.symbol.startswith(f"bvm_{library}_")
               for row in manifest.natives):
            raise Diagnostic(f"native symbol conflicts with library C namespace: {library}",
                             item.span)
        selected.add(library)
        for row in LIBRARIES[library]:
            if row.native.id in ids or row.native.name in names:
                raise Diagnostic(f"library native ID or name conflicts: {row.native.name}",
                                 item.span)
            ids.add(row.native.id)
            names.add(row.native.name)
            combined.append(NativeGrant(row.native, library=library) if contract_version else row)
    if len(combined) > 0xFFFF:
        raise Diagnostic("package mode supports at most 65535 native declarations",
                         selection.span)
    return replace(manifest, natives=tuple(combined)), selected


def text_option(fields, indexed):
    node = fields.get(":text")
    if node is not None and (not indexed or not isinstance(node, Symbol) or node.name != "ascii"):
        raise Diagnostic(":text ascii requires package v6", node.span)
    return node is not None


def read_trait(path):
    text = read_source(path)
    forms = read(text, str(path), allow_strings=False)
    if not forms or head(forms[0]) != "vm-trait" or len(forms[0].items) < 2:
        raise Diagnostic("expected exactly one (vm-trait NAME ...) declaration",
                         forms[0].span if forms else Span(str(path), 0, 0, 1, 1))
    if len(forms) != 1:
        raise Diagnostic("expected exactly one (vm-trait NAME ...) declaration", forms[1].span)
    form = forms[0]
    name = _name(form.items[1], "trait name")
    if (recorder := _facts.active()) is not None:
        recorder.traits[name] = form.items[1].span
    fields, natives = _options(form.items[2:], TRAIT_OPTIONS, TRAIT_REQUIRED, form)
    parameters = _parameter_option(form, fields)
    typed = parameters == ":args"
    lifetime = ":package-version" in fields
    indexed = False
    if lifetime:
        version = _uint(fields[":package-version"], INDEXED_PACKAGE_VERSION, ":package-version",
                        LIFETIME_PACKAGE_VERSION)
        indexed = version == INDEXED_PACKAGE_VERSION
        if not typed:
            raise Diagnostic(f"package v{version} requires :args", fields[":package-version"].span)
    if typed and ":msleep" in fields:
        raise Diagnostic("typed machine traits do not support :msleep", fields[":msleep"].span)
    ascii_text = text_option(fields, indexed)
    structures = [node for node in natives if head(node) == "native-struct"]
    natives = [node for node in natives if head(node) != "native-struct"]
    locations, scalar_args = None, fields[parameters]
    if structures or lifetime:
        if not typed:
            raise Diagnostic("native structures require :args", structures[0].span)
        locations, scalar_args = parse_schema(structures, scalar_args, public=False,
                                              lifetime=lifetime, indexed=indexed, text=ascii_text)
    contract = trait_binding_forms(form.span, fields[":id"], scalar_args, fields[":result"],
                                   typed=typed)
    for native in natives:
        if head(native) != "defnative":
            forms_label = "keyword defnative and native-struct" if locations else "keyword defnative"
            raise Diagnostic(f"vm-trait permits only {forms_label} declarations", native.span)
    # Attribute legacy declaration validation errors to the original native,
    # including C spelling and intrinsic validation, before collective checks.
    for native in natives:
        try:
            parse_binding_forms(text, (*contract, native), locations=locations)
        except ManifestError as exc:
            raise Diagnostic(str(exc), native.span) from exc
    try:
        manifest, _ = parse_binding_forms(text, (*contract, *natives), locations=locations)
    except ManifestError as exc:
        raise Diagnostic(str(exc), form.span) from exc
    selected = set()
    if ":libraries" in fields:
        manifest, selected = add_trait_libraries(manifest, fields[":libraries"])
    if typed:
        if "zephyr" in selected:
            raise Diagnostic("typed machine traits cannot grant the zephyr sleep library",
                             fields[":libraries"].span)
        for row, node in zip(manifest.natives, natives):
            if row.native.effects is Effects.MAY_BLOCK:
                raise Diagnostic("typed machine traits cannot grant blocking natives", node.span)
    if ("zephyr" in selected) != (":msleep" in fields):
        raise Diagnostic(":libraries (zephyr) and :msleep must occur together", form.span)
    sleep = None
    if ":msleep" in fields:
        node = fields[":msleep"]
        if not isinstance(node, ListNode):
            raise Diagnostic(":msleep requires a complete option tuple", node.span)
        options, children = _options(node.items, MSLEEP_OPTIONS, MSLEEP_OPTIONS, form)
        if children:
            raise Diagnostic(":msleep permits only its three options", node.span)
        sleep = SleepContract(
            _uint(options[":id"], 0xFFFFFFFF, "msleep native ID", 1),
            _uint(options[":max-call-ms"], 0x7FFFFFFF, "max-call-ms", 1),
            _uint(options[":max-invocation-ms"], 0xFFFFFFFF, "max-invocation-ms", 1))
        try:
            validate_sleep_contract(sleep)
        except ValueError as exc:
            raise Diagnostic(str(exc), node.span) from exc
    if (recorder := _facts.active()) is not None:
        for descriptor in manifest.natives:
            recorder.native(descriptor)
    return Trait(name, manifest, sleep, typed, locations)


def _parameter_option(form, fields):
    if ":args" in fields:
        if ":input" in fields:
            raise Diagnostic(":args and :input are mutually exclusive", fields[":args"].span)
        return ":args"
    if ":input" not in fields:
        raise Diagnostic(f"{head(form)} requires :input or :args", form.span)
    return ":input"


def _typed_behavior_args(node, expected):
    if not isinstance(node, ListNode):
        raise Diagnostic(":args requires a list of (name type) parameters", node.span)
    if len(node.items) != len(expected):
        raise Diagnostic(f"behavior requires {len(expected)} parameter(s), got {len(node.items)}",
                         node.span)
    for row, typ in zip(node.items, expected):
        if not isinstance(row, ListNode) or len(row.items) != 2:
            raise Diagnostic("expected (name type) machine parameter", row.span)
        name, annotation = row.items
        _name(name, "machine parameter name")
        actual = scalar_type(annotation)
        if actual != typ:
            raise Diagnostic(f"machine parameter {name.name} requires {typ.value}, got {actual.value}",
                             annotation.span)
    return node


def _location_behavior_args(node, expected):
    if not isinstance(node, ListNode) or len(node.items) != len(expected):
        raise Diagnostic(f"behavior requires {len(expected)} ordered (name type) parameters", node.span)
    names, scalars, objects = set(), [], []
    for row, typ in zip(node.items, expected):
        if not isinstance(row, ListNode) or len(row.items) != 2:
            raise Diagnostic("expected (name type) machine parameter", row.span)
        name, annotation = row.items
        ident = _name(name, "machine parameter name")
        if ident in names:
            raise Diagnostic(f"duplicate machine parameter: {ident}", name.span)
        names.add(ident)
        if isinstance(typ, LoanParameter):
            expected_type = typ.annotation()
            actual = (annotation.name if isinstance(annotation, Symbol) else
                      f"(const {annotation.items[1].name})"
                      if isinstance(annotation, ListNode) and head(annotation) == "const" and
                      len(annotation.items) == 2 and isinstance(annotation.items[1], Symbol)
                      else None)
            if actual != expected_type:
                raise Diagnostic(f"machine parameter {ident} requires {expected_type}", annotation.span)
            objects.append((name, typ))
        else:
            _typed_behavior_args(ListNode((row,), row.span), (typ,))
            scalars.append(row)
    return ListNode(tuple(scalars), node.span), tuple(objects)


def _read_behaviors(source):
    text = read_source(source)
    # Other traits can share one source. Restrict strings at expansion of
    # the selected body and its shared declarations, not before selection.
    source_forms = read(text, str(source))
    constants, forms = split_behavior_constants(source_forms)
    behaviors, prelude = {}, []
    for form in forms:
        if head(form) in ("import", "use", "defmacro"):
            prelude.append(form)
            continue
        if head(form) != "behavior" or len(form.items) < 2:
            raise Diagnostic("portable source permits behavior, import, use, defmacro and defconst",
                             form.span)
        name = _name(form.items[1], "behavior name")
        if name in behaviors:
            raise Diagnostic(f"duplicate behavior name: {name}", form.items[1].span)
        fields, body = _options(form.items[2:], BEHAVIOR_OPTIONS, BEHAVIOR_REQUIRED, form)
        parameters = _parameter_option(form, fields)
        if ":package-version" in fields:
            version = fields[":package-version"]
            if (not isinstance(version, Literal) or type(version.value) is not int or
                    version.value not in PACKAGE_VERSIONS):
                supported = ", ".join(map(str, PACKAGE_VERSIONS))
                raise Diagnostic(f":package-version requires one of these integer literals: {supported}",
                                 version.span)
        _name(fields[":requires"], "required trait")
        if parameters == ":input":
            _name(fields[":input"], "input binding")
        behaviors[name] = (form, fields, body, parameters)
    location = source_forms[0].span if source_forms else Span(str(source), 0, 0, 1, 1)
    if not behaviors:
        raise Diagnostic("portable source requires at least one behavior", location)
    return text, constants, prelude, behaviors, location


def _behavior_version(trait, fields, parameters):
    return fields[":package-version"].value if ":package-version" in fields else (
        trait.package_version if parameters == ":args" else 1)


def compile_trait_behavior(source, trait, *, behavior_name=None, tier="builtins",
                           required_package_version=None):
    """Compile selected source once, shared by standalone and VM preload builds."""
    text, constants, prelude, behaviors, location = _read_behaviors(source)
    if behavior_name is None:
        if len(behaviors) != 1:
            raise Diagnostic("select --behavior NAME when source does not contain exactly one behavior",
                             location)
        behavior_name = next(iter(behaviors))
    # Lizp source identifiers are case-insensitive, including CLI selection.
    behavior_name = behavior_name.lower()
    if behavior_name not in behaviors:
        raise Diagnostic(f"unknown behavior: {behavior_name}", location)
    return _compile_behavior(source, trait, text, constants, prelude, behaviors[behavior_name],
                             tier, required_package_version)


def compile_known_behaviors(source, trait, *, tier, exclude=None):
    """Compile matching declarations, not unrelated traits or wire profiles."""
    text, constants, prelude, behaviors, _ = _read_behaviors(source)
    for name, row in behaviors.items():
        _, fields, _, parameters = row
        if (name != exclude and fields[":requires"].name == trait.name and
                (parameters == ":args") == trait.typed and
                _behavior_version(trait, fields, parameters) == trait.package_version):
            compiled, warnings = _compile_behavior(source, trait, text, constants, prelude, row,
                                                   tier, trait.package_version)
            yield name, compiled, warnings


def _compile_behavior(source, trait, text, constants, prelude, row, tier, required_package_version):
    form, fields, body, parameters = row
    version = _behavior_version(trait, fields, parameters)
    if required_package_version is not None and version != required_package_version:
        raise Diagnostic(f"machine contract requires package v{required_package_version}",
                         fields.get(":package-version", form).span)
    if version == 2 and trait.sleep is None:
        raise Diagnostic("package v2 requires an msleep-enabled trait", form.span)
    if trait.locations is not None or version >= LOCATION_PACKAGE_VERSION:
        if trait.locations is None or version != trait.package_version or parameters != ":args":
            expected = trait.package_version if trait.locations else version
            raise Diagnostic(f"package v{expected} requires a native-location trait and matching :args",
                             fields[parameters].span)
    elif trait.typed != (parameters == ":args") or trait.typed != (version == TYPED_PACKAGE_VERSION):
        raise Diagnostic("package v3 requires :args in both behavior and trait; "
                         "legacy machines use :input and package v1/v2", fields[parameters].span)
    # Namespace directives are file-wide, but the normal expander registers
    # macros sequentially. Later definitions cannot rewrite an earlier body.
    trailing = tuple(directive for directive in prelude
                     if head(directive) == "defmacro" and directive.span.start > form.span.start)
    prelude = [directive for directive in prelude
               if head(directive) != "defmacro" or directive.span.start < form.span.start]
    if fields[":requires"].name != trait.name:
        raise Diagnostic(f"behavior requires {fields[':requires'].name}, supplied trait is {trait.name}",
                         fields[":requires"].span)
    # Import only namespaces exported by this supplied trait, in this selected
    # behavior's lowering input. No unselected body or declaration enters scope.
    namespaces = sorted({row.native.name.rpartition(".")[0] for row in trait.manifest.natives
                         if row.library is None and not row.native.name.startswith("lizp.scalar.")})
    imports = tuple(_form(fields[":requires"].span, "import",
                          Symbol(ns, fields[":requires"].span)) for ns in namespaces)
    declarations, expressions = [], []
    for node in body:
        if head(node) in ("defvar", "defun"):
            declarations.append(node)
        elif head(node) in ("defentry", "defentry-default", "on", "behavior",
                            "native", "defnative", "interface", "entry-abi", "vm"):
            raise Diagnostic("behavior cannot redeclare its contract or public entries", node.span)
        else:
            expressions.append(node)
    if not expressions:
        raise Diagnostic("behavior requires a result expression", form.span)
    # Avoid private declarations and symbols appearing inside macro templates.
    names, pending = set(), [*imports, *prelude, form]
    while pending:
        node = pending.pop()
        if isinstance(node, Symbol):
            names.add(node.name)
        elif isinstance(node, ListNode):
            pending.extend(node.items)
    entry_name, suffix = "machine_run", 0
    while entry_name in names:
        suffix += 1
        entry_name = f"machine_run_{suffix}"
    param, span = fields[parameters], form.span
    descriptor, = trait.manifest.entries
    object_names = ()
    if trait.locations:
        args, object_names = _location_behavior_args(param, trait.locations.signature(descriptor.args))
    else:
        args = (_typed_behavior_args(param, descriptor.args) if trait.typed else
                ListNode((ListNode((param, Symbol("u32", param.span)), param.span),), param.span))
    result_name = descriptor.results[0].value if descriptor.results else "void"
    if not trait.typed:
        result_name = "u32"
    entry = _form(span, "defentry", Symbol(entry_name, span), args,
                  Symbol(":returns", span), Symbol(result_name, span), *expressions)
    behavior = _form(span, "behavior", Symbol("machine_body", span), *declarations, entry)
    manifest = trait.manifest
    manifest = replace(manifest, entries=(replace(manifest.entries[0], name=entry_name),))
    _, lowered, warnings = _source_signatures(
        manifest, text, tier, source_name=str(source),
        forms=(*constants, *imports, *prelude, behavior, *trailing),
        sleep_native=next((row.native for row in manifest.natives if row.library == "zephyr"),
                          None) if version == 2 else None,
        argument_slots=trait.typed, locations=trait.locations, object_names=object_names)
    try:
        compiled = emit_package(lowered, package_version=version, sleep=trait.sleep,
                                objects=tuple(p.wire for p in trait.locations.objects)
                                if trait.locations else (), text=bool(trait.locations and trait.locations.text))
    except ValueError as exc:
        if (required_package_version is None and not trait.typed) or isinstance(exc, Diagnostic):
            raise
        raise Diagnostic(str(exc), form.span) from exc
    return compiled, tuple(warnings)


def build_trait(source, output_dir, *, trait_path, behavior_name=None, tier="builtins"):
    outputs, warnings = analyze_trait(
        source, trait_path=trait_path, behavior_name=behavior_name, tier=tier)
    write_outputs(output_dir, outputs)
    return warnings


def analyze_trait(source, *, trait_path, behavior_name=None,
                  tier="builtins") -> tuple[tuple[Output, ...], object]:
    """Run every check of build_trait() and return its files without writing them."""
    compiled, warnings = compile_trait_behavior(
        source, read_trait(trait_path), behavior_name=behavior_name, tier=tier)
    return package_outputs(compiled), warnings


def package_outputs(compiled: CompiledPackage) -> tuple[Output, ...]:
    return (
        ("package.bvmp", compiled.data, None),
        ("package.inc", ", ".join(f"0x{byte:02x}" for byte in compiled.data) + "\n", "ascii"),
        ("resources.json", _report_json(compiled), None),
    )
