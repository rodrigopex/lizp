"""Emit equivalent hand-authored store and native-consumer packages."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from frontends.lizp.ir import Behavior, Cell, Effects, Entry, Instruction, Native, Op, Profile, Scalar, Slot
from frontends.lizp.native_build import EntryDescriptor, Manifest, NativeDescriptor, _report_json, generate_c
from frontends.lizp.package import emit_package
from frontends.lizp.reader import Span


SPAN = Span("MUL_PUSH board probe", 0, 0, 1, 1)
I32 = Scalar.I32
OBSERVE = Native("probe.observe", 1, (I32, I32), None, Effects.INLINE_SAFE)
REPETITIONS = 32


def ins(op, operand=None):
    return Instruction(op, operand, SPAN)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("mode", choices=("stack", "mixed"))
    args = parser.parse_args()

    product = ([ins(Op.LOAD, 0), ins(Op.LOAD, 1), ins(Op.MUL_I32)]
               if args.mode == "stack" else [ins(Op.MUL_PUSH_I32, (0, 1))])
    sentinel = ins(Op.PUSH, Cell(I32, 37))
    slots = tuple(Slot(Cell(I32, value), name, SPAN)
                  for name, value in (("left", -13), ("right", 7), ("result", 0)))
    bodies = (
        ("store", (product + [ins(Op.STORE, 2)]) * REPETITIONS),
        ("native", ([sentinel, *product, ins(Op.NATIVE, OBSERVE)]) * REPETITIONS),
        ("observe", [sentinel, ins(Op.LOAD, 2), ins(Op.NATIVE, OBSERVE)]),
    )
    entries = tuple(Entry(name, i, Profile.THREAD, (), None, tuple(code + [ins(Op.HALT)]))
                    for i, (name, code) in enumerate(bodies))
    compiled = emit_package(Behavior("mul_probe", 151, entries, slots, (OBSERVE,)),
                            scalar_experiment="hybrid")
    manifest = Manifest(
        151, "mul_probe",
        tuple(EntryDescriptor(e.id, e.name, (), (), e.profile, r.fuel)
              for e, r in zip(entries, compiled.report.entries, strict=True)),
        (NativeDescriptor(OBSERVE, "frame", "observe_pair"),),
    )
    name = "bvm_behavior_mul_probe"
    header, source = generate_c(manifest, "bindings.h", embedded=(name, compiled.report, [1]))
    selectors = "".join(f"#define MUL_PROBE_{entry.name.upper()} UINT32_C({entry.id})\n"
                        for entry in entries)
    selectors += f"#define MUL_PROBE_REPETITIONS {REPETITIONS}u\n"
    args.output.mkdir(parents=True, exist_ok=True)
    for file, text in (
        ("bvm_manifest.h", header), ("bvm_manifest.c", source),
        (f"{name}.h", f'#include "bvm_behavior.h"\n{selectors}extern struct bvm_behavior {name};\n'),
        ("package.inc", ", ".join(f"0x{byte:02x}" for byte in compiled.data)),
    ):
        (args.output / file).write_text(text, encoding="ascii")
    (args.output / "package.bvmp").write_bytes(compiled.data)
    (args.output / "resources.json").write_bytes(_report_json(compiled))


if __name__ == "__main__":
    main()
