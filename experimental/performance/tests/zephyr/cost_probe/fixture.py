"""Emit identical hand-authored ISA-v0 entries for both deployment modes."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from frontends.lizp.ir import Behavior, Cell, Effects, Entry, Instruction, Native, Op, Profile, Scalar, Slot
from frontends.lizp.native_build import (
    EntryDescriptor, Manifest, NativeDescriptor, _check_linked_package, _report_json, generate_c,
)
from frontends.lizp.package import emit_package
from frontends.lizp.reader import Span


SPAN = Span("cost probe", 0, 0, 1, 1)
U32, I32, BOOL = Scalar.U32, Scalar.I32, Scalar.BOOL
GATE, VALUE, ZERO, ONE = 0, 1, 2, 3
ADD = Native("probe.add", 1, (I32, I32), I32, Effects.INLINE_SAFE)
OBSERVE = Native("probe.observe", 2, (I32,), None, Effects.INLINE_SAFE)
NOOP = Native("probe.noop", 3, (), None, Effects.INLINE_SAFE)
PASS = Native("probe.pass", 4, (I32, I32), I32, Effects.INLINE_SAFE)
MUL = Native("probe.mul", 5, (I32, I32), I32, Effects.INLINE_SAFE)


def ins(op, operand=None):
    return Instruction(op, operand, SPAN)


def branch(pairs):
    # Both paths are verifier-reachable. The timed taken path is LOAD, JZ, HALT.
    return [ins(Op.LOAD, GATE), ins(Op.JZ, 0)] + [
        ins(Op.PUSH, Cell(U32, 0)), ins(Op.DROP)
    ] * pairs + [ins(Op.LABEL, 0)]


def scalar(operation, right=ZERO):
    # Add zero and multiply by one leave the observed value unchanged.
    return [ins(Op.LOAD, VALUE), ins(Op.LOAD, right), operation, ins(Op.STORE, VALUE)] * 32


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("mode", choices=("trusted", "verified"))
    args = parser.parse_args()
    streams = [
        ("empty", []),
        *((f"branch_{n}", branch(n)) for n in (0, 8, 32, 128)),
        ("gate_on", [ins(Op.PUSH, Cell(BOOL, 1)), ins(Op.STORE, GATE)]),
        ("gate_off", [ins(Op.PUSH, Cell(BOOL, 0)), ins(Op.STORE, GATE)]),
        ("drop", scalar(ins(Op.DROP))),
        ("add", scalar(ins(Op.NATIVE, ADD))),
        ("observe", [ins(Op.LOAD, VALUE), ins(Op.NATIVE, OBSERVE)]),
        ("noop", [ins(Op.NATIVE, NOOP)] * 32),
        ("pass", scalar(ins(Op.NATIVE, PASS))),
        ("load_store", [ins(Op.LOAD, VALUE), ins(Op.STORE, VALUE)] * 32),
        ("mul_pass", scalar(ins(Op.NATIVE, PASS), ONE)),
        ("mul", scalar(ins(Op.NATIVE, MUL), ONE)),
    ]
    entries = tuple(Entry(name, i, Profile.THREAD, (), None, tuple(code + [ins(Op.HALT)]))
                    for i, (name, code) in enumerate(streams))
    slots = (Slot(Cell(BOOL, 0), "gate", SPAN), Slot(Cell(I32, 7), "value", SPAN),
             Slot(Cell(I32, 0), "zero", SPAN), Slot(Cell(I32, 1), "one", SPAN))
    natives = (ADD, OBSERVE, NOOP, PASS, MUL)
    behavior = Behavior("cost_probe", 93, entries, slots, natives)
    compiled = emit_package(behavior)
    manifest = Manifest(
        behavior.interface_id, behavior.name,
        tuple(EntryDescriptor(e.id, e.name, (), (), e.profile, r.fuel)
              for e, r in zip(entries, compiled.report.entries, strict=True)),
        tuple(NativeDescriptor(native, "frame", wrapper) for native, wrapper in
              zip(natives, ("cost_add", "probe_observe", "probe_noop", "probe_pass", "cost_mul"),
                  strict=True)),
    )
    grants = [native.id for native in natives]
    # The trusted embedding path uses the normal build-time package check.
    analysis = _check_linked_package(manifest, compiled, set(grants))
    linked = (compiled.data, analysis, slots) if args.mode == "trusted" else None
    name = "bvm_behavior_cost_probe"
    header, source = generate_c(manifest, "bindings.h",
                                embedded=(name, compiled.report, grants), linked=linked)
    selectors = "".join(f"#define PROBE_{e.name.upper()} UINT32_C({e.id})\n" for e in entries)
    declaration = f'#include "bvm_behavior.h"\n{selectors}extern struct bvm_behavior {name};\n'
    args.output.mkdir(parents=True, exist_ok=True)
    for file, text in (("bvm_manifest.h", header), ("bvm_manifest.c", source),
                       ("bvm_behavior_cost_probe.h", declaration),
                       ("package.inc", ", ".join(f"0x{x:02x}" for x in compiled.data))):
        (args.output / file).write_text(text, encoding="ascii")
    (args.output / "package.bvmp").write_bytes(compiled.data)
    (args.output / "resources.json").write_bytes(_report_json(compiled))


if __name__ == "__main__":
    main()
