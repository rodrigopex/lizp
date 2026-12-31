"""Build two C layouts, then deliver the same independent BVMU packages to both."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DISCOVERY = HERE.parent / "native_discovery"
sys.path.insert(0, str(ROOT))
from experimental.typed import run as typed


def prepare(out, direct=False, plans=False, arrays=""):
    typed.prepare(out, direct=True)
    subprocess.run(["patch", "-f", "-p1", "-i", HERE / "places.patch"], cwd=out, check=True)
    if direct or plans:
        spec = out / "spec/isa-v0.json"
        data = json.loads(spec.read_text())
        names = ("ENTER", "LEAVE") if plans else ("ENTER_CAL", "CLONE_CAL", "LEAVE_CAL")
        for name in names:
            data["opcodes"].append([name, len(data["opcodes"]), "u8" if name == "ENTER" else "none"])
        if arrays == "indexed":
            for name in ("ALOAD", "ASTORE"):
                data["opcodes"].append([name, len(data["opcodes"]), "u16"])
        if arrays == "records":
            data["record_plans"] = [3, 4]  # 2 remains reserved for make-alarm.
        spec.write_text(json.dumps(data))
        patch = "plans.patch" if plans else "direct.patch"
        subprocess.run(["patch", "-f", "-p1", "-i", HERE / patch], cwd=out, check=True)
        if arrays in ("indexed", "places", "records"):
            subprocess.run(["patch", "-f", "-p1", "-i", HERE / "arrays.patch"], cwd=out, check=True)
        if arrays == "records":
            subprocess.run(["patch", "-f", "-p1", "-i", HERE / "records.patch"], cwd=out, check=True)
        subprocess.run([sys.executable, "-B", "tools/bvm_asm.py", "generate-header"], cwd=out, check=True)


def discover(out, sdk, revised, records=False):
    header = (DISCOVERY / "sensor.h").read_text()
    if records:
        prefix = "uint32_t revision;" if revised else ""
        header = header.replace("struct sensor_sample {", f"""typedef struct channel {{
    {prefix}
    uint16_t duty;
    uint16_t limit;
    bool enabled;
}} channel_t;

struct sensor_sample {{""")
        header = header.replace("    union {", "    channel_t channels[SENSOR_COUNT];\n    union {")
    if revised:
        header = header.replace("    sensor_id_t id;", "    uint32_t sequence;\n    sensor_id_t id;")
    (out / "sensor.h").write_text(header)
    flags = [f"-DWITH_HUMIDITY={int(revised)}"]
    if sdk:
        flags.append("-fshort-enums")
        from experimental.native_discovery.discover import SDK, extract
        tools = SDK(sdk)
        api, abi = extract(tools, "clang", out, flags)
        if extract(tools, "dwarf", out, flags) != (api, abi):
            raise ValueError("C discovery disagreement")
    else:
        # The host-only path requires neither an SDK nor pyelftools.
        api = json.loads((DISCOVERY / "expected.json").read_text())
        sample = api["types"]["struct sensor_sample"]
        if records:
            sample.insert(-1, ["channels", ["array", "struct channel", 8]])
            channel = ["struct", ["duty", "u16"], ["limit", "u16"], ["enabled", "bool"]]
            if revised:
                channel.insert(1, ["revision", "u32"])
            api["types"]["struct channel"] = channel
        if revised:
            sample.insert(1, ["sequence", "u32"])
        else:
            sample.remove(["humidity", "f32"])
    return api, flags


def export(root, out, api, locals_enabled=False, scoped=False, state=False, arrays="", text_mode=False):
    from compile_places import CHANNEL_COUNT, CHANNEL_FIELDS, HISTORY_COUNT, Schema
    from experimental.lockfile.ledger import Request, build
    from reader import ListNode, Literal, Symbol, read
    # Under test: the existing transfer trait and one reviewed public subset.
    source = (HERE.parent / "integrated/trait.lizp").read_text()
    match read(source, "trait"):
        case [ListNode((Symbol("vm-trait"), Symbol("transfer"), Symbol(":args"), ListNode((
                ListNode((Symbol(_), ListNode((Symbol("const"), Symbol("sensor-sample"))))),
                ListNode((Symbol(_), Symbol("sensor-sample"))),
                ListNode((Symbol(_), Symbol("u32"))))),
                Symbol(":returns"), Symbol("u32"), Symbol(":libraries"), ListNode((Symbol("std"),)),
                ListNode((Symbol("import"), Literal("sensor.h"), ListNode((Symbol(":struct"),
                          ListNode((Symbol("sensor-sample"), Symbol("sensor_sample")))))))))]:
            pass
        case _:
            raise ValueError("unsupported transfer fixture")
    types = api["types"]
    sample = dict(types["struct sensor_sample"][1:])
    cal = dict(types["struct calibration"][1:])
    if arrays and sample.get("history") != ["array", "u16", HISTORY_COUNT]:
        raise ValueError("incompatible history shape")
    if text_mode and sample.get("temperature") != "i32":
        raise ValueError("expected signed 32-bit temperature")
    if sample["id"] != "u16" or sample["calibration"] != "struct calibration" or cal["scale"] != "u16":
        raise ValueError("incompatible field contract")
    if locals_enabled and types["struct calibration"] != ["struct", ["offset", "i16"], ["scale", "u16"]]:
        raise ValueError("whole-object calibration grant requires the reviewed value type")
    requests = [Request("traits", "transfer", "const sample, sample, u32 -> u32"),
                Request("types", "sensor-sample", "struct"), Request("types", "calibration", "struct")]
    for owner, members in (("sample", sample), ("calibration", cal)):
        requests.extend(Request(owner, name, json.dumps(shape)) for name, shape in members.items())
    if arrays == "records":
        channel = dict(types["struct channel"][1:])
        if (sample.get("channels") != ["array", "struct channel", CHANNEL_COUNT] or
                [channel.get(k) for k in CHANNEL_FIELDS] != ["u16", "u16", "bool"]):
            raise ValueError("incompatible channel shape")
        requests.append(Request("types", "channel", "struct"))
        requests.extend(Request("channel", name, json.dumps(channel[name])) for name in CHANNEL_FIELDS)

    def emit(ids, sealed):
        record = ()
        if arrays == "records":
            record = (ids["sample", "channels"], ids["types", "channel"],
                      *(ids["channel", name] for name in CHANNEL_FIELDS))
        schema = Schema(ids["traits", "transfer"], ids["types", "sensor-sample"], ids["sample", "id"],
                        ids["sample", "calibration"], ids["types", "calibration"], ids["calibration", "scale"],
                        locals_enabled, scoped, state, ids["sample", "history"] if arrays else 0, arrays, record,
                        ids["sample", "temperature"] if text_mode else 0)
        text = schema.render()
        if Schema.parse(text) != schema or sealed:
            raise ValueError("invalid generated schema")
        (out / "transfer.manifest").write_text(text)
        (out / "catalog.h").write_text(f"""#define SAMPLE_TYPE {schema.sample}
#define ID_FIELD {schema.identifier}
#define CAL_FIELD {schema.calibration}
#define CAL_TYPE {schema.nested}
#define SCALE_FIELD {schema.scale}
#define HISTORY_FIELD {schema.history}
#define HISTORY_COUNT {HISTORY_COUNT}u
""")
        if record:
            with (out / "catalog.h").open("a") as h:
                for name, number in zip(("CHANNELS_FIELD", "CHANNEL_TYPE", "DUTY", "LIMIT", "ENABLED"), record):
                    h.write(f"#define {name} {number}u\n")
        return schema

    return build(root / "lizp.lock", "auto", requests, emit)


def negatives(program, nested):
    """Re-encode descriptors with matching fingerprints unless testing the digest."""
    from compile_places import isa
    root, src, dst = program.rows

    def change(row, index, value):
        return row[:index] + bytes([value]) + row[index + 1:]

    def rows(*records):
        return replace(program, rows=records).encode()

    yield "wrong root type", rows(change(root, 1, 0), src, dst), "CAPABILITY"
    yield "escalate root", rows(change(root, 2, 3), src, dst), "CAPABILITY"
    yield "unknown argument", rows(root, src, change(dst, 1, 2)), "CAPABILITY"
    yield "missing member", rows(root, src, change(dst, 2, 0)), "CAPABILITY"
    yield "wrong nested type", rows(root, change(nested.rows[1], 3, 0), dst), "CAPABILITY"
    yield "wrong leaf", rows(root, change(nested.rows[1], 4, 0), dst), "CAPABILITY"
    yield "wrong native width", rows(root, src, change(dst, 5, 2)), "CAPABILITY"
    yield "wrong computation type", rows(root, src, change(dst, 0, 1)), "CAPABILITY"
    yield "const escalation", rows(root, change(src, 6, 3), dst), "CAPABILITY"
    yield "undeclared write", rows(root, src, change(dst, 6, 1)), "CAPABILITY"
    yield "undeclared reload", rows(root, src, change(dst, 6, 2)), "CAPABILITY"
    yield "duplicate", rows(root, src, src), "CAPABILITY"
    yield "unsorted", rows(root, dst, src), "CAPABILITY"
    yield "too many places", rows(root, src, dst, src, dst, src), "FORMAT"
    yield "slot out of range", rows(root, src), "CODE"
    # The conditional path must be checked even though the condition is false.
    code = isa.assemble("PUSH bool false\nJZ end\nLOAD 0\nSTORE 1\nend:\nLOAD 1\nHALT")
    branch = replace(program, code=code, resources=replace(program.resources, stack_cells=1, fuel=6))
    yield "conditional const write", branch.encode(), "CAPABILITY"
    yield "scalar write", replace(branch, code=code.replace(isa.assemble("STORE 1"),
                                                           isa.assemble("STORE 0"))).encode(), "CODE"
    data = program.encode()
    yield "truncated", data[:-1], "FORMAT"
    yield "old magic", b"BVMA" + data[4:], "FORMAT"
    yield "different valid plan with stale digest", nested.encode()[:18] + data[18:50] + nested.encode()[50:], "INTERFACE"


def local_negatives(copy, make, transfer):
    from compile_places import PUBLISH, isa
    root, field = copy.rows
    for label, init in (("missing initializer", b"\0\0"), ("bad type", b"\0\2"),
                        ("bad operation", bytes((root[5], 3)))):
        yield label, replace(copy, rows=(root[:5] + init, field)).encode(), "CAPABILITY"
    yield "second register", replace(copy, rows=(root, field[:1] + b"\3" + field[2:])).encode(), "CAPABILITY"
    wrong_path = field[:2] + transfer.rows[1][2:5] + field[5:]
    yield "sample id on calibration", replace(copy, rows=(root, wrong_path)).encode(), "CAPABILITY"
    # No local field access: the native import alone requires initialization.
    yield "publish without local", replace(make, rows=(root[:5] + b"\0\0",), imports=(PUBLISH,),
        code=isa.assemble("NATIVE 0\nHALT"), resources=replace(make.resources, fuel=2)).encode(), "CAPABILITY"


def scope_negatives(copy, state=False):
    """Valid scalar programs whose local lifetimes are invalid."""
    from compile_places import DIRECT, ENTER, ENTRY, LEAVE, PLANS, PUBLISH, WORD, isa, pkg
    imports = (PUBLISH,) if DIRECT else (PUBLISH, ENTER, LEAVE)
    vectors = [
        ("read before entry", "LOAD 1\nNATIVE 1\nNATIVE 2"),
        ("write before entry", "LOAD 0\nSTORE 1\nNATIVE 1\nNATIVE 2\nLOAD 0"),
        ("expired publish", "NATIVE 1\nNATIVE 2\nNATIVE 0"),
        ("exit underflow", "NATIVE 2\nLOAD 0"),
        ("unclosed scope", "NATIVE 1\nLOAD 0"),
        ("inconsistent join", "PUSH bool false\nJZ join\nNATIVE 1\njoin:\nNATIVE 2\nLOAD 0"),
        ("underreported peak", "NATIVE 1\nNATIVE 1\nNATIVE 2\nNATIVE 2\nLOAD 0"),
        ("bank overflow", "NATIVE 1\nNATIVE 1\nNATIVE 1\nNATIVE 2\nNATIVE 2\nNATIVE 2\nLOAD 0"),
    ]
    if PLANS:
        vectors.append(("unknown plan", "ENTER 255\nLEAVE\nLOAD 0"))
        if not state:
            vectors.append(("ungranted alarm", "ENTER 2\nLEAVE\nLOAD 0"))
    if state:
        vectors.extend([
            ("publish alarm as calibration", "ENTER 2\nNATIVE 0\nLEAVE"),
            ("scale on alarm", "ENTER 2\nLOAD 1\nLEAVE"),
            ("different types at join", "PUSH bool false\nJZ alt\nENTER 0\nJMP end\nalt:\nENTER 2\nend:\nLEAVE\nLOAD 0"),
            ("duplicate alarm", "ENTER 2\nENTER 2\nLEAVE\nLEAVE\nLOAD 0"),
        ])
    for label, asm in vectors:
        if PLANS:
            asm = asm.replace("NATIVE 1", "ENTER 0").replace("NATIVE 2", "LEAVE")
        elif DIRECT:
            asm = asm.replace("NATIVE 1", "ENTER_CAL").replace("NATIVE 2", "LEAVE_CAL")
        code = isa.assemble(asm + "\nHALT")
        report = pkg.analyze_code_resources(code, (WORD, WORD), imports, ENTRY.id,
                                            ENTRY.profile, ENTRY.signature)
        yield label, replace(copy, code=code, imports=imports, resources=report).encode(), "CAPABILITY"


def array_negatives(images, mode):
    from compile_places import isa
    read = images["read"]
    write = images["write"]
    # Preserve the final operation and HALT but remove or mistype its operands.
    for name, program in (("read", read), ("write", write)):
        for label, prefix in (("underflow", b""), ("bool index", isa.assemble("PUSH bool true"))):
            if name == "write":
                prefix += isa.assemble("LOAD 0")
            yield f"{name} {label}", replace(program, code=prefix + program.code[-4:]).encode(), "STACK_SHAPE"
    wrong_value = isa.assemble("LOAD 0\nPUSH bool true") + write.code[-4:]
    yield "bool value", replace(write, code=wrong_value).encode(), "STACK_SHAPE"
    if mode == "native":
        unknown = replace(write.imports[0], id=0x7fffffff)
        yield "ungranted writer", replace(write, imports=(unknown,)).encode(), "INTERFACE"
        return
    root, src = read.rows
    for label, pos, value in (("extent", 3, 7), ("rank", 4, 1), ("element", 5, 2),
                              ("const escalation", 6, 3), ("missing read", 6, 2)):
        row = src[:pos] + bytes([value]) + src[pos+1:]
        yield label, replace(read, rows=(root, row)).encode(), "CAPABILITY"
    dst = write.rows[-1]
    yield "missing write", replace(write, rows=(*write.rows[:-1], dst[:-1] + b"\1")).encode(), "CAPABILITY"
    if mode == "indexed":
        yield "indexed scalar", replace(read, rows=images["inspect"].rows).encode(), "CAPABILITY"
        yield "scalar array", replace(read, code=isa.assemble("LOAD 1\nHALT")).encode(), "CAPABILITY"


def record_negatives(program, schema):
    from compile_places import APPLY, ENTRY, PUBLISH, WORD, isa, pkg
    root = program.rows[0]
    duty = next(row for row in program.rows[1:] if row[1] == 2 and row[4] == schema.channel[2])
    source, dest = isa.SPEC["record_plans"]
    for label, member in (("write limit", schema.channel[3]), ("unknown channel member", 0)):
        row = duty[:4] + bytes([member]) + duty[5:]
        yield label, replace(program, rows=(root, row)).encode(), "CAPABILITY"

    def candidate(asm, imports=()):
        code = isa.assemble(asm + "\nHALT")
        report = pkg.analyze_code_resources(code, (WORD, WORD), imports, ENTRY.id,
                                            ENTRY.profile, ENTRY.signature)
        return replace(program, code=code, rows=(root, duty), imports=imports, resources=report).encode()

    for label, asm, imports in (
        ("const store", f"LOAD 0\nENTER {source}\nLOAD 0\nSTORE 1\nLOAD 1\nLEAVE", ()),
        ("const native", f"LOAD 0\nENTER {source}\nNATIVE 0\nLEAVE", (APPLY,)),
        ("expired native", f"LOAD 0\nENTER {dest}\nLEAVE\nNATIVE 0", (APPLY,)),
        ("expired field", f"LOAD 0\nENTER {dest}\nLEAVE\nLOAD 1", ()),
        ("channel on owned object", "ENTER 0\nLOAD 1\nLEAVE", ()),
        ("publish borrowed channel", f"LOAD 0\nENTER {dest}\nNATIVE 0\nLEAVE", (PUBLISH,)),
        ("merge different selections", f"PUSH bool true\nJZ alt\nLOAD 0\nENTER {dest}\nJMP join\n"
         f"alt:\nLOAD 0\nENTER {dest}\njoin:\nLOAD 1\nLEAVE", ()),
    ):
        yield label, candidate(asm, imports), "CAPABILITY"
    for label, prefix in (("missing record index", ""), ("bool record index", "PUSH bool true\n")):
        code = isa.assemble(prefix + f"ENTER {dest}\nLOAD 1\nLEAVE\nHALT")
        yield label, replace(program, rows=(root, duty), imports=(), code=code).encode(), "STACK_SHAPE"


def text_negatives(images):
    from compile_places import ENTRY, WORD, isa, pkg
    from text_plan import BUFFER_PLAN, DISPLAY, CONSTANT, literal, section
    report, notice = images["report"], images["notice"]
    for label, data in (
        ("embedded NUL", b"a\0b"), ("high bit", b"\x80"), ("multibyte literal", b"\xc2\xb0"),
    ):
        token = bytes((0, len(data))) + data + b"\0"
        yield label, replace(notice, text=section(0, [token])).encode(), "FORMAT"
    for label, text in (
        ("no terminator", notice.text[:-1] + b"!"),
        ("bad literal length", notice.text[:4] + b"\xff" + notice.text[5:]),
        ("section overrun", b"\xff" + notice.text[1:]),
        ("bad token count", notice.text[:2] + b"\x11" + notice.text[3:]),
        ("wrong argument order", section(8, [b"\2", b"\1"])),
        ("unrecognized token", section(8, [b"\1", b"\3"])),
        ("impossible minimum", section(3, [b"\1", literal(":"), b"\2"])),
        ("oversized buffer", section(65, [b"\1", b"\2"])),
    ):
        yield label, replace(report, text=text).encode(), "FORMAT"
    stale = notice.encode().replace(b"Alarme", b"alarme")
    yield "stale literal fingerprint", stale, "INTERFACE"
    yield "literal without section", replace(notice, text=b"\0").encode(), "CAPABILITY"
    yield "late rejection of new literal", replace(notice, resources=replace(notice.resources, fuel=3)).encode(), "FUEL_CLAIM"
    wrong_type = report.code.replace(isa.assemble("LOAD 2"), isa.assemble("LOAD 0"), 1)
    yield "unsigned temperature", replace(report, code=wrong_type).encode(), "STACK_SHAPE"
    for label, asm, native in (
        ("display before format", f"ENTER {BUFFER_PLAN}\nNATIVE 0\nLEAVE", DISPLAY),
        ("expired buffer", f"ENTER {BUFFER_PLAN}\nLEAVE\nNATIVE 0", DISPLAY),
        ("literal on buffer", f"ENTER {BUFFER_PLAN}\nNATIVE 0\nLEAVE", CONSTANT),
        ("wrong object", "ENTER 0\nNATIVE 0\nLEAVE", DISPLAY),
    ):
        code = isa.assemble(asm + "\nHALT")
        resources = pkg.analyze_code_resources(code, (WORD,), (native,), ENTRY.id, ENTRY.profile, ENTRY.signature)
        yield label, replace(report, rows=report.rows[:1], imports=(native,), code=code,
                             resources=resources).encode(), "CAPABILITY"


def provision(out, schema):
    from compile_places import ADD, COPY, MAKE, PUBLISH, CLONE, DIRECT, ENTER, LEAVE, ZERO, SCOPED, compile_body
    extra = ""
    if schema.locals_enabled:
        names = ["copy", "make"]
        if schema.scoped:
            names.append("scoped")
        if schema.state:
            names.append("state")
        known = [compile_body(schema, (HERE / f"{name}.lizp").read_text()) for name in names]
        count = max(program.local_count for program in known)
        (out / "locals.h").write_text(f"""#include "sensor.h"
#define LZ_LOCALS {count}
#define LZ_PUBLISH_ID {PUBLISH.id}u
#define MAKE_CAL {MAKE}
#define COPY_CAL {COPY}
""")
        extra = " fn(LZ_PUBLISH_ID, publish, INLINE_SAFE, 0, BVM_LITERAL_U32)"
        if schema.scoped:
            with (out / "locals.h").open("a") as h:
                from compile_places import ALARM_PLAN, COPY_PLAN, MAKE_PLAN, PERSIST, PLANS, STATE_ROOT
                if PLANS:
                    h.write(f"#define MAKE_PLAN {MAKE_PLAN}\n#define COPY_PLAN {COPY_PLAN}\n")
                if schema.state:
                    h.write(f"""#define LZ_STATE 1
#define STATE_FLAG {PERSIST}u
#define STATE_ROOT {STATE_ROOT}u
#define ALARM_PLAN {ALARM_PLAN}
#define LZ_EVENT_ID {ZERO.id + 1}u
""")
                h.write(f"""#define LZ_SCOPED {SCOPED}
#define LZ_ENTER_ID {ENTER.id}u
#define LZ_CLONE_ID {CLONE.id}u
#define LZ_LEAVE_ID {LEAVE.id}u
""")
            if not DIRECT:
                extra += (" SCOPE_ROW(LZ_ENTER_ID, enter_cal) SCOPE_ROW(LZ_CLONE_ID, clone_cal)"
                          " SCOPE_ROW(LZ_LEAVE_ID, leave_cal)")
            extra += f" fn({ZERO.id}u, zerop, INLINE_SAFE, 1, BVM_LITERAL_U32, BVM_LITERAL_BOOL)"
            if schema.temperature:
                from text_plan import (BUFFER_PLAN, CAPACITY, CONSTANT, DISPLAY, FORMAT, LITERAL,
                                       MAX_TOKENS, SIGNED, UNSIGNED)
                with (out / "locals.h").open("a") as h:
                    h.write(f"""#define LZ_TEXT 1
#define TEMPERATURE_FIELD {schema.temperature}u
#define BUFFER_PLAN {BUFFER_PLAN}u
#define LZ_BUFFER_ID {CONSTANT.id + 1}u
#define TEXT_CAPACITY {CAPACITY}u
#define TEXT_TOKENS {MAX_TOKENS}u
#define TEXT_LITERAL {LITERAL}u
#define TEXT_UNSIGNED {UNSIGNED}u
#define TEXT_SIGNED {SIGNED}u
#define FORMAT_ID {FORMAT.id}u
#define DISPLAY_ID {DISPLAY.id}u
#define CONSTANT_ID {CONSTANT.id}u
""")
                extra += (" fn(FORMAT_ID, text_format, INLINE_SAFE, 2, BVM_LITERAL_U32, BVM_LITERAL_I32, BVM_LITERAL_BOOL)"
                          " fn(DISPLAY_ID, text_display, INLINE_SAFE, 0, BVM_LITERAL_U32)"
                          " fn(CONSTANT_ID, literal_display, INLINE_SAFE, 0, BVM_LITERAL_U32)")
            if schema.arrays:
                from compile_places import PROBE, READ_SRC, READ_DST, WRITE_DST
                extra += f" fn({PROBE.id}u, probe_index, INLINE_SAFE, 1, BVM_LITERAL_U32, BVM_LITERAL_U32)"
                if schema.channel:
                    from compile_places import APPLY, CHANNEL_COUNT, MINIMUM, isa
                    source, destination = isa.SPEC["record_plans"]
                    with (out / "locals.h").open("a") as h:
                        h.write(f"""#define LZ_RECORDS 1
#define CHANNEL_COUNT {CHANNEL_COUNT}u
#define SOURCE_PLAN {source}u
#define DEST_PLAN {destination}u
#define APPLY_ID {APPLY.id}u
""")
                    extra += (f" fn({MINIMUM.id}u, minimum, INLINE_SAFE, 2, BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32)"
                              " fn(APPLY_ID, apply_channel, INLINE_SAFE, 0, BVM_LITERAL_U32)")
                if schema.arrays == "native":
                    for native, adapter in ((READ_SRC, "read_src"), (READ_DST, "read_dst"), (WRITE_DST, "write_dst")):
                        argc = len(native.signature.args)
                        types = ", ".join(["BVM_LITERAL_U32"] * (argc + 1))
                        extra += f" fn({native.id}u, {adapter}, INLINE_SAFE, {argc}, {types})"
                    with (out / "locals.h").open("a") as h:
                        h.write(f"#define FIRST_ARRAY_ID {READ_SRC.id}u\n")
    (out / "lz_properties.h").write_text("""#define LZ_FOREACH_VM(fn) fn(transfer_vm)
#define LZ_VM_transfer_vm_OBJECT lz_transfer
#define LZ_VM_transfer_vm_TRAIT transfer
#define LZ_VM_transfer_vm_RUN transfer_run
#define LZ_VM_transfer_vm_INITIAL NULL
#define LZ_VM_transfer_vm_SEALED 0
#define LZ_VM_transfer_vm_HAS_DATA_CELLS 1
#define LZ_VM_transfer_vm_HAS_BINDING_SLOTS 1
""" + "".join(f"#define LZ_VM_transfer_vm_{k} {v}\n" for k, v in schema.limits.items()))
    (out / "lz_tables.h").write_text(f"""#define LZ_ID_transfer {schema.interface}u
#define LZ_HAS_TABLE_transfer 1
#define LZ_ROWS_transfer(fn) fn({ADD.id}u, bvm_std_u32_add, INLINE_SAFE, 2, BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32){extra}
#define LZ_FOREACH_TABLE(fn) fn(transfer)
""")


def firmware(root, out, sdk, cpu, flags, schema):
    cc, options, runner = typed.toolchain(root, sdk, cpu)
    dest = out / cpu
    dest.mkdir()
    elf = dest / "bench"
    sources = [root / "core" / f"{n}.c" for n in
               ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    if schema.scoped:
        sources.append(HERE / "scopes.c")
    if schema.channel:
        sources.append(HERE / "records.c")
    if schema.temperature:
        sources.append(HERE / "text.c")
    subprocess.run([cc, "-I", HERE.parent / "typed", *options, *flags, "-I", out, "-I", HERE,
                    HERE / "bench.c", HERE / "places.c", *sources, "-o", elf], cwd=dest, check=True)
    if sdk:
        size = subprocess.check_output([str(cc).removesuffix("gcc") + "size", "-A", elf], text=True)
        sections = {s[0]: int(s[1]) for s in map(str.split, size.splitlines()) if s and s[0].startswith(".")}
        print(out.name, cpu, "flash", sum(sections[k] for k in (".init", ".text", ".rodata", ".data")),
              "static RAM", sections[".data"] + sections[".bss"])
    return [*runner, elf]


def packages(root, schema):
    from compile_places import compile_body
    dest = root / "consumer"
    dest.mkdir()
    for path in (root / "tools", root / "spec"):
        shutil.copytree(path, dest / path.name)
    for path in (root / "reader.py", HERE / "compile_places.py", root / "original/transfer.manifest"):
        shutil.copyfile(path, dest / path.name)
    images = {}
    names = ["transfer", "nested", "inspect"]
    if schema.locals_enabled:
        names.extend(("copy", "make"))
    if schema.scoped:
        names.append("scoped")
    if schema.state:
        names.append("state")
    if schema.arrays:
        names.extend(("read", "write", "history"))
    if schema.channel:
        names.extend(("guard", "channel", "pair"))
    if schema.temperature:
        shutil.copyfile(HERE / "text_plan.py", dest / "text_plan.py")
        names.extend(("report", "notice", "fit"))
    for name in names:
        source = HERE / f"{name}.lizp"
        shutil.copyfile(source, dest / source.name)
        subprocess.run([sys.executable, "-I", "-S", "-B", "compile_places.py", "--manifest",
                        "transfer.manifest", source.name, "-o", f"{name}.bvm"], cwd=dest, env={}, check=True)
        program = compile_body(schema, source.read_text())
        if program.encode() != (dest / f"{name}.bvm").read_bytes():
            raise ValueError("independent package differs")
        images[name] = program
    return images


def main(sdk, pooled=False, locals_enabled=False, scoped=False, direct=False, plans=False,
         state=False, arrays="", text_mode=False):
    base = ROOT / "build/unified"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=base))
    print(root, flush=True)
    prepare(root, direct, plans, arrays)
    if text_mode:
        subprocess.run(["patch", "-f", "-p1", "-i", HERE / "text.patch"], cwd=root, check=True)
    if pooled:
        memory = HERE.parent / "memory"
        subprocess.run(["patch", "-f", "-p1", "-i", memory / "arena.patch"],
                       cwd=root / "core", check=True)
    runners = {}
    for revised, label in enumerate(("original", "revised")):
        out = root / label
        out.mkdir()
        api, flags = discover(out, sdk, revised, arrays == "records")
        schema = export(root, out, api, locals_enabled, scoped, state, arrays, text_mode)
        if not revised:
            original = schema
        elif schema != original:
            raise ValueError("layout change shifted public identities")
        provision(out, schema)
        if locals_enabled:
            flags += ["-include", out / "locals.h"]
        if direct or plans:
            flags.append("-DLZ_DIRECT")
        if plans:
            flags.append("-DLZ_PLANS")
        if arrays:
            flags.append("-DLZ_ARRAYS")
            if arrays == "native":
                flags.append("-DLZ_ARRAY_NATIVE")
            if arrays == "indexed":
                flags.append("-DLZ_INDEXED")
        if pooled:
            stack, scratch = schema.limits["STACK_CELLS"], schema.limits["SCRATCH_BYTES"]
            cells = schema.limits["DATA_CELLS"] + max(stack, 1 + (scratch + 3) // 4)
            print("pooled transfer workspace", cells * 4, "bytes")
            with (out / "lz_properties.h").open("a") as header:
                header.write(f"#define LZ_POOL_CELLS(n) {cells}u\n")
            flags += ["-I", memory, "-DLZ_UNIFIED_POOL", f"-DLZ_STACK_LIMIT={stack}u",
                      f"-DLZ_SCRATCH_LIMIT={scratch}u"]
        for cpu in (("m3", "m4f") if sdk else ("host",)):
            runners[cpu, label] = firmware(root, out, sdk, cpu, flags, schema)
    images = packages(root, original)
    bad = list(negatives(images["transfer"], images["nested"]))
    if locals_enabled:
        bad.extend(local_negatives(images["copy"], images["make"], images["transfer"]))
    if scoped:
        bad.extend(scope_negatives(images["copy"], state))
    if arrays:
        bad.extend(array_negatives(images, arrays))
    if original.channel:
        bad.extend(record_negatives(images["channel"], original))
    if text_mode:
        bad.extend(text_negatives(images))
    (root / "negative.txt").write_text("".join(f"{i}: {name}: {reason}\n" for i, (name, _, reason) in enumerate(bad)))
    def frame(blob):
        return struct.pack("<H", len(blob)) + blob

    # The expected rejection class is test transport metadata, not part of
    # the candidate. No behavior source or compiled bytes enter either ELF.
    reasons = ("CAPABILITY", "FORMAT", "CODE", "INTERFACE", "STACK_SHAPE", "FUEL_CLAIM")
    data = frame(images["transfer"].encode()) + frame(images["nested"].encode())
    if locals_enabled:
        data += frame(images["make"].encode())
        if scoped:
            data += frame(images["scoped"].encode())
        data += frame(images["copy"].encode())
    if text_mode:
        data += frame(images["report"].encode())
    data += bytes([len(bad)])
    data += b"".join(bytes([reasons.index(reason)]) + frame(blob) for _, blob, reason in bad)
    if state:
        program = images["state"]
        root_row, *fields = program.rows
        missing = replace(program, rows=(root_row, *fields[:-1]))
        # A different valid default must not be applied before verification commits.
        changed = fields[-1][:3] + struct.pack("<H", 65535) + fields[-1][5:]
        late = replace(program, rows=(root_row, *fields[:-1], changed),
                       resources=replace(program.resources, fuel=program.resources.fuel + 1))
        data += frame(program.encode()) + frame(missing.encode()) + frame(late.encode()) + frame(program.encode())
    if arrays:
        for name in ("read", "write", "history"):
            data += frame(images[name].encode())
    if original.channel:
        for name in ("guard", "channel", "pair"):
            data += frame(images[name].encode())
    if text_mode:
        from text_plan import BUFFER_PLAN, section, literal
        from compile_places import ENTRY, WORD, isa, pkg
        for name in ("notice", "fit"):
            data += frame(images[name].encode())
        fit = images["fit"]
        # Scalar-valid unguarded call: even on a forged branch path the
        # adapter must not display a truncated buffer.
        code = isa.assemble(f"ENTER {BUFFER_PLAN}\nLOAD 0\nLOAD 1\nNATIVE 0\nDROP\nNATIVE 1\nLEAVE\nHALT")
        resources = pkg.analyze_code_resources(code, (WORD, pkg.Type.I32), fit.imports,
                                               ENTRY.id, ENTRY.profile, ENTRY.signature)
        data += frame(replace(fit, code=code, resources=resources).encode())
        data += frame(replace(images["notice"], text=section(0, [literal("")])).encode())
    data += frame(images["inspect"].encode())
    size = 8192 if scoped else 4096
    if len(data) > size:
        raise ValueError("mailbox full")
    mailbox = data.ljust(size, b"\0")
    (root / "mailbox.bin").write_bytes(mailbox)
    offsets = {}
    for (cpu, label), command in runners.items():
        p = subprocess.run(command, cwd=root, capture_output=True, input=None if sdk else mailbox, timeout=15)
        output = (p.stdout + p.stderr).decode(errors="replace")
        match = re.search(r"PASS unified id@(\d+) scale@(\d+)", output)
        if p.returncode or not match:
            raise RuntimeError(f"{cpu} {label}: {output}")
        layout = match.groups()
        if original.channel:
            record = re.search(r"channels@(\d+) stride=(\d+) duty@(\d+)", output)
            if not record:
                raise ValueError("missing record layout")
            layout += record.groups()
        if label == "revised" and any(a == b for a, b in zip(offsets[cpu], layout)):
            raise ValueError("every tested offset and stride must change")
        offsets[cpu] = layout
        print(cpu, label, output.strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="SDK 1.x discovery and QEMU; omit for sanitized host")
    parser.add_argument("--pooled", action="store_true", help="share execution and admission workspace")
    parser.add_argument("--locals", action="store_true", help="grant typed calibration construction and copy")
    parser.add_argument("--scoped", action="store_true", help="initialize locals at lexical let entry")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--direct-scopes", action="store_true", help="trial dedicated lexical instructions")
    modes.add_argument("--plans", action="store_true", help="generic ENTER plan and LEAVE")
    modes.add_argument("--state", action="store_true", help="generic plans with persistent calibration and local alarm")
    modes.add_argument("--text", action="store_true", help="package literals and scoped string buffers")
    modes.add_argument("--arrays", choices=("native", "indexed", "places"), default="",
                       help="compare history access on the generic scope VM")
    modes.add_argument("--records", dest="arrays", action="store_const", const="records", default="",
                       help="bind borrowed channel elements using generic scope plans")
    args = parser.parse_args()
    plans = args.plans or args.state or bool(args.arrays) or args.text
    scoped = args.scoped or args.direct_scopes or plans
    main(args.sdk.resolve() if args.sdk else None, args.pooled, args.locals or scoped, scoped,
         args.direct_scopes, plans, args.state, args.arrays, args.text)
