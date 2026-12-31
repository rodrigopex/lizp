"""Run matched native vs resolved-slot experiments on copies of the core."""
from collections import Counter
from dataclasses import replace
import argparse
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run as banks
from frontends.lizp import trait_build
from frontends.lizp.ir import Cell, Op, Slot
from frontends.lizp.package import emit_package


def programs():
    path = HERE.parent / "workload.lizp"
    forms = [banks.unpack(f) for f in banks.read(path.read_text(), str(path))]
    structs, fields = banks.declarations([f for f in forms if f[0] == "defctype"])
    bodies, sizes = {}, Counter()
    for kind, name, *body in forms:
        # STORE to a single scalar is NOT a constructor for a whole packet.
        if kind not in ("behavior", "replacement") or name == "transmit":
            continue
        bodies[name], peak = banks.lower(body, banks.INDIVIDUAL, fields)
        if kind == "behavior":
            sizes |= peak
    banks.provision(forms, "reserved", banks.INDIVIDUAL, sizes)
    bodies.update(
        scalar="(defvar x 0 :type u32) (setf x input) (+ x x)",
        control="""(reg.sample0-init input)
          (let ((high (> (reg.sample0-read) (settings.limit))))
            (alarm.store high)
            (fan.store (if high 90 0))
            (fan.read))""",
        stale="(reg.sample0-read)",
        overflow="(fan.store input) (fan.read)",
        denied="(settings.write input) input",
    )
    # Stable field keys. Init and read are two native operations but one slot.
    operations = {
        10: ("settings.limit", "", "u32", 10),
        11: ("settings.write", "u32", "void", 10),  # never granted
        12: ("alarm.store", "bool", "void", 12),
        14: ("fan.store", "u32", "void", 14),
        15: ("fan.read", "", "u32", 14),
    }
    members, grants = [], []
    for b, t in enumerate(banks.SMALL):
        members.append(f"    struct {t} {t}[{sizes[b]}];")
        for i in range(max(sizes[b], 4)):  # includes replacement-only imports
            key = banks.TYPES[t] * 100 + 2 * i
            operations[key] = (f"reg.{t}{i}-init", "u32", "void", key)
            operations[key + 1] = (f"reg.{t}{i}-read", "", "u32", key)
            if i < sizes[b]:
                grants.append(f"X({key}, {t}, {i}, {fields[t]}, {len(grants)})")
    header = [*structs, "struct storage {", *members, "};",
              f"#define REGISTER_COUNT {len(grants)}",
              "#define REGISTERS(X) " + " \\\n    ".join(grants)]
    return bodies, operations, header


def generate(out, unified):
    bodies, operations, header = programs()
    interface = 9402 if unified else 9401
    header.append(f"#define INTERFACE_ID {interface}")
    declarations = [f"(vm-trait banks :id {interface} :input u32 :result u32 :libraries (std)"]
    for number, (name, arg, result, _) in operations.items():
        declarations.append(f"(defnative {name} :id {number} :args ({arg}) :returns {result} "
                            f":effects nonblocking :binding frame :c-function op_{number})")
    trait = out / "trait.lizp"
    trait.write_text("\n".join(declarations) + ")\n")

    def emit_slots(ir, **kwargs):
        """Replace only known 0→1 reads / 1→0 writes, preserving stack effects."""
        entry, = ir.entries
        fields = {}
        for native in ir.imports:
            if native.id in operations:
                key = operations[native.id][3]
                fields[key] = native.result or native.args[0]
        ids = sorted(fields)
        slots = tuple(Slot(Cell(fields[key], 0), None, entry.code[0].span) for key in ids)
        code = []
        for op in entry.code:
            if op.op is Op.NATIVE and op.operand.id in operations:
                key = operations[op.operand.id][3]
                op = replace(op, op=Op.LOAD if op.operand.result else Op.STORE,
                             operand=len(ir.slots) + ids.index(key))
            code.append(op)
        compiled = emit_package(replace(ir, slots=ir.slots + slots,
                                        entries=(replace(entry, code=tuple(code)),),
                                        imports=tuple(n for n in ir.imports if n.id not in operations)),
                                **kwargs)
        prefix = b"LS1" + bytes([len(ids), *ids])
        return replace(compiled, data=prefix + compiled.data)

    # A local test hook at the typed IR boundary, not a release compiler flag.
    with patch.object(trait_build, "emit_package", emit_slots if unified else emit_package):
        for name, body in bodies.items():
            policy = out / f"{name}.lizp"
            policy.write_text(f"(import std)\n(behavior {name} :requires banks :input input\n {body})\n")
            compiled, _ = trait_build.compile_trait_behavior(policy, trait_build.read_trait(trait))
            (out / f"{name}.bin").write_bytes(compiled.data)
            header.append(f"static const uint8_t {name}[] = {{" +
                          ", ".join(map(str, compiled.data)) + "};")
    (out / "workload.h").write_text("\n".join(header) + "\n")


def build(out, unified, sanitize):
    core = out / "core"
    shutil.copytree(banks.ROOT / "core", core, dirs_exist_ok=True)
    if unified:
        subprocess.run(["patch", "-f", "-p1", "-i", HERE / "runtime.patch"], cwd=core, check=True)
    generate(out, unified)
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wpedantic", "-Wconversion", "-Werror"]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    sources = [core / f"{name}.c" for name in
               ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    binary = out / "compare"
    subprocess.run([os.environ.get("CC", "cc"), *flags, f"-DUNIFIED={int(unified)}",
                    "-I", core, "-I", out, "-I", HERE, "-I", banks.ROOT / "libraries/std",
                    HERE / "compare.c", *sources, "-o", binary], check=True)
    return binary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    root = banks.ROOT / "build" / ("slots-san" if args.sanitize else "slots")
    bins = [build(root / name, mode, args.sanitize)
            for name, mode in (("native", False), ("unified", True))]
    results = {binary: [] for binary in bins}
    for trial in range(1 if args.sanitize else 11):
        for binary in bins[::(-1 if trial % 2 else 1)]:
            rows = subprocess.check_output([binary], text=True).splitlines()
            if not trial:
                print(binary.parent.name, rows[0])
            results[binary].append([float(n) for n in rows[1].split()])
    for binary, runs in results.items():
        print(binary.parent.name, "ns: median [min,max]")
        for label, values in zip(("measure", "control", "scalar", "replace"),
                                 zip(*runs), strict=True):
            print(f"  {label}: {statistics.median(values)} [{min(values)},{max(values)}]")


if __name__ == "__main__":
    main()
