"""Firmware-side metadata and independent host/target admission test vectors."""
from dataclasses import replace
from pathlib import Path
import struct

from compiler import DIRECT, MANIFEST_VERSION, T, compile_body, contract, emit, isa, pkg
from reader import ListNode, Literal, Symbol, read
from experimental.lockfile.ledger import Request, resolve

HERE = Path(__file__).resolve().parent
# Published test-library IDs, independent of the order of declarations.
LIBRARIES = {
    "std": [(0x53544411, "+", "u32 u32", "u32", "bvm_std_u32_add"),
            (0x53544420, "u16.checked", "u32", "u16", "checked_u16")],
    "std.float": [(101, "f32", "u16", "f32", "to_float"),
                  (102, "*", "f32 f32", "f32", "mul_float"),
                  (103, "+", "f32 f32", "f32", "add_float")],
    "trial": [(201, "trial.require", "bool i32", "void", "require_value")],
}
CALLS = {("u16 f32 f32", "f32"): "lz_calibrate", ("u32", "u16"): "lz_checked",
         ("bool i32", "void"): "lz_validate"}
BOUNDS = (":package-bytes", ":stack-cells", ":data-cells", ":binding-slots", ":scratch-bytes", ":fuel")


def tags(sig):
    return ", ".join("BVM_LITERAL_" + t.name for t in (*sig.args, *sig.results))


def descriptor(sig):
    return f"{len(sig.args)}, {len(sig.results)}, {tags(sig)}"


def array(name, data):
    return f"static const uint8_t {name}[] = {{" + ",".join(map(str, data)) + "};"


def vectors(interface, image, resources):
    """A bad program must fail type flow even with a matching descriptor digest."""
    offset = pkg.analyze(image, interface.limits).entries[0].code_offset
    code = image[offset:]
    registry = interface.limits.natives
    imports = tuple(registry[i] for i in (101, 102, 103))
    unsigned = interface.operations["+", (T.U32, T.U32)]
    # Same ordinal and code, but last call now resolves to a granted integer op.
    wrong_add = emit(interface, (*imports[:2], unsigned), code, resources)
    yield "integer_add", wrong_add, "STACK_SHAPE"
    yield "legacy_magic", b"BVMP" + image[4:], "FORMAT"
    yield "version", image[:4] + b"\x02" + image[5:], "VERSION"
    yield "truncated", image[:-1], "FORMAT"
    yield "bad_id", image[:14] + bytes(4) + image[18:], "FORMAT"
    yield "bad_type", image[:63] + b"\xff" + image[64:], "FORMAT"
    yield "bad_u16_initializer", image[:68] + struct.pack("<I", 65536) + image[72:], "FORMAT"
    yield "bad_ordinal", image[:-3] + b"\xff\xff\x00", "CODE"
    if DIRECT:
        yield "stack_magic", b"BVMT" + image[4:], "FORMAT"
        yield "bad_slot_type", image[:67] + bytes([T.U32]) + image[68:], "CODE"
        yield "initialized_arg", image[:68] + struct.pack("<I", 1) + image[72:], "CODE"
        yield "missing_slot", image[:8] + b"\x02\x00" + image[10:77] + image[82:], "CODE"
        # Type-correct write on a conditional path. Set an exact stack/fuel
        # claim so that only the read-only policy prevents admission.
        write = isa.assemble("PUSH bool false\nJZ end\nLOAD 1\nSTORE 1\nend:\nLOAD 2\nHALT")
        yield "readonly", emit(interface, (), write, replace(resources, stack_cells=1, fuel=6)), "CODE"
    else:
        yield "slots_magic", b"BVMA" + image[4:], "FORMAT"
        yield "wrong_store", image[:offset + 1] + b"\x00\x00" + code[3:], "STACK_SHAPE"
    yield "stack_lie", emit(interface, imports, code, replace(resources, stack_cells=4)), "STACK_CLAIM"
    yield "fuel_lie", emit(interface, imports, code, replace(resources, fuel=1)), "FUEL_CLAIM"
    bad_sig = pkg.Signature((T.U32, T.F32, T.F32), (T.F32,))
    other = replace(interface, limits=replace(interface.limits, entries=(replace(interface.entry, signature=bad_sig),)))
    yield "wrong_input", emit(other, imports, code, resources), "INTERFACE"
    # Discard stack inputs only in the control. Both now start empty.
    discard = "" if DIRECT else "DROP\nDROP\nDROP\n"
    start = b"" if DIRECT else isa.assemble(discard)
    yield "wrong_return", emit(interface, (), start + isa.assemble("PUSH u32 0\nHALT"), resources), "STACK_SHAPE"
    literal = struct.pack("<BBI", isa.BY_NAME["PUSH"].code, T.U16, 65536)
    yield "bad_u16_literal", emit(interface, (), start + literal + b"\0", resources), "CODE"
    # The condition is constant but both forward paths must still agree.
    join = isa.assemble(discard + "PUSH bool true\nJZ other\nPUSH i32 0\n"
                        "JMP end\nother:\nPUSH u32 0\nend:\nHALT")
    yield "mixed_join", emit(interface, (), join, resources), "STACK_SHAPE"


def generate(out, include_alternative):
    forms = read((HERE / "machines.lizp").read_text(), "machines.lizp")
    traits, machines = {}, {}
    for form in forms:
        match form:
            case ListNode((Symbol("vm-trait"), Symbol(key), Symbol(":args"), ListNode(params),
                           Symbol(":returns"), Symbol(ret), Symbol(":libraries"), ListNode(libs))):
                args = " ".join(p.items[1].name for p in params)
                traits[key] = (args, ret, sorted(row for lib in libs for row in LIBRARIES[lib.name]))
            case ListNode((Symbol("vm"), Symbol(label), Symbol(":implements"), Symbol(key),
                           Symbol(":preload"), Symbol(preload), *rest)):
                if not all(isinstance(v, Literal) for v in rest[1::2]):
                    raise ValueError("expected literal limits")
                bounds = {k.name: v.value for k, v in zip(rest[::2], rest[1::2], strict=True)}
                machines[label.replace("-", "_")] = key, preload, bounds
            case _:
                raise ValueError("unsupported trial declaration")
    _, ids = resolve([], [Request("traits", key, f"{args} -> {ret}")
                          for key, (args, ret, _) in traits.items()])
    props, tables, payload = [], [], []
    for machine, (key, preload, bounds) in machines.items():
        args, ret, ops = traits[key]
        identity = ids["traits", key]
        limits = " ".join(str(bounds[k]) for k in BOUNDS)
        rows = [f"  ({label} {number} ({inputs}) {output} nonblocking)"
                for number, label, inputs, output, _ in ops]
        text = (f"(typed-manifest {MANIFEST_VERSION} {key} {identity} ({args}) {ret}\n  (limits {limits})\n"
                + "\n".join(rows) + ")\n")
        (out / f"{key}.manifest").write_text(text)
        interface = contract(text)
        label, image, report = compile_body(interface, (HERE / f"{preload}.lizp").read_text())
        if label != preload:
            raise ValueError("preload name mismatch")
        (out / f"{label}.bvm").write_bytes(image)
        print(label, len(image), report)
        prefix = f"#define LZ_VM_{machine}_"
        sig = interface.entry.signature
        types = tags(sig)
        props += [prefix + "OBJECT lz_machine_" + machine, prefix + "TRAIT " + key,
                  prefix + "RUN " + CALLS[args, ret], prefix + "INITIAL &" + machine + "_image",
                  prefix + "SEALED 0", prefix + "HAS_DATA_CELLS 1", prefix + "HAS_BINDING_SLOTS 1",
                  prefix + f"SIGNATURE {{{len(sig.args)}, {len(sig.results)}, (const uint8_t[]){{{types}}}}}"]
        for option in BOUNDS:
            props.append(prefix + option[1:].upper().replace("-", "_") + f" {bounds[option]}")
        payload.append(f"#define LZ_BYTES_{machine} " + ",".join(map(str, image)))
        rows = [f"fn({number}u, {symbol}, NONBLOCKING, {descriptor(interface.limits.natives[number].signature)})"
                for number, _, _, _, symbol in ops]
        tables += [f"#define LZ_ID_{key} {identity}u", f"#define LZ_HAS_TABLE_{key} 1",
                   f"#define LZ_ROWS_{key}(fn) " + " \\\n    ".join(rows)]
        if key == "calibration":
            negatives = []
            header = []
            for name, bad, reason in vectors(interface, image, report):
                try:
                    pkg.analyze(bad, interface.limits)
                except pkg.AnalysisError as exc:
                    if exc.outcome.name != reason:
                        raise ValueError(f"{name}: expected {reason}, got {exc.outcome.name}") from exc
                else:
                    raise ValueError(f"host admitted {name}")
                header.append(array(name, bad))
                negatives.append(f'  {{"{name}", {{{name}, sizeof({name})}}, BVM_PACKAGE_{reason}}},')
            header += ["static const struct { const char *name; lz_behavior image; "
                       "enum bvm_package_admission reason; } negative[] = {", *negatives, "};"]
            if include_alternative:
                _, alt, _ = compile_body(interface, (HERE / "alternative.lizp").read_text())
                header.append(array("alternative", alt))
            (out / "vectors.h").write_text("\n".join(header) + "\n")
    props.append("#define LZ_FOREACH_VM(fn) " + " ".join(f"fn({m})" for m in machines))
    tables.append("#define LZ_FOREACH_TABLE(fn) " + " ".join(f"fn({t})" for t in traits))
    for name, lines in (("lz_properties", props), ("lz_tables", tables), ("lz_payload", payload)):
        (out / f"{name}.h").write_text("\n".join(lines) + "\n")
