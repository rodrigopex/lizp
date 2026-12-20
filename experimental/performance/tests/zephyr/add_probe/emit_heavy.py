"""Compile the known heavy fixture, then opt in its selected checked i32 operations."""

import argparse
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from frontends.lizp.ir import Cell, Effects, Native, Op, Scalar
from frontends.lizp.native_build import (
    _report_json, _source_signatures, generate_c, parse_bindings,
)
from frontends.lizp.package import emit_package
from frontends.lizp.reloads import drop_discarded_reloads


def fuse_increments(code, slots):
    """Only fuse adjacent IR; intervening labels forbid the match."""
    out = []
    i = 0
    while i < len(code):
        window = code[i:i + 4]
        if tuple(ins.op for ins in window) == (Op.LOAD, Op.PUSH, Op.ADD_I32, Op.STORE):
            load, push, _, store = window
            slot = load.operand
            if (slot == store.operand and push.operand == Cell(Scalar.I32, 1)
                    and slots[slot].initial.type is Scalar.I32):
                out.append(replace(load, op=Op.INC_I32_SLOT))
                i += 4
                continue
        out.append(code[i])
        i += 1
    return tuple(out)


def fuse_slot_products(code, slots):
    """Fuse only adjacent, typed loads consumed by the checked multiply."""
    out = []
    i = 0
    while i < len(code):
        window = code[i:i + 3]
        if tuple(ins.op for ins in window) == (Op.LOAD, Op.LOAD, Op.MUL_I32):
            left, right, multiply = window
            source = (left.operand, right.operand)
            if all(slots[slot].initial.type is Scalar.I32 for slot in source):
                out.append(replace(multiply, op=Op.MUL_PUSH_I32, operand=source))
                i += 3
                continue
        out.append(code[i])
        i += 1
    return tuple(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("profile", choices=("add", "add-mul", "add-mul-inc", "hybrid"), nargs="?",
                        default="add")
    parser.add_argument("--trim-reloads", action="store_true")
    parser.add_argument("--prune-private-slots", action="store_true")
    parser.add_argument("--fuse-slot-products", action="store_true")
    args = parser.parse_args()
    if args.fuse_slot_products and args.profile != "hybrid":
        parser.error("--fuse-slot-products requires the private hybrid profile")
    path, output, profile = args.source, args.output, args.profile
    manifest, source = parse_bindings(path.read_text(), str(path))
    manifest, behavior, _ = _source_signatures(manifest, source, "builtins", source_name=str(path))
    i32 = Scalar.I32
    operations = [("add", 3, Op.ADD_I32)]
    if profile in ("add-mul", "add-mul-inc", "hybrid"):
        operations.append(("mul", 5, Op.MUL_I32))
    replacements = {}
    for name, native_id, opcode in operations:
        expected = Native(f"lizp.scalar.i32.{name}", native_id, (i32, i32), i32,
                          Effects.INLINE_SAFE)
        binding = next(row for row in manifest.natives if row.native.id == native_id)
        if (binding.native != expected or binding.binding_kind != "frame"
                or binding.symbol != f"heavy_{name}"):
            raise ValueError(f"not the benchmark's checked i32 {name}")
        replacements[expected] = opcode
    seen = set()

    def replace_native(ins):
        if ins.op is Op.NATIVE and ins.operand in replacements:
            seen.add(ins.operand)
            return replace(ins, op=replacements[ins.operand], operand=None)
        return ins

    entries = tuple(replace(entry, code=tuple(
        replace_native(ins) for ins in entry.code
    )) for entry in behavior.entries)
    if seen != replacements.keys():
        raise ValueError("fixture is missing one of the selected checked operations")
    if profile in ("add-mul-inc", "hybrid"):
        fused = tuple(replace(entry, code=fuse_increments(entry.code, behavior.slots))
                      for entry in entries)
        if fused == entries:
            raise ValueError("fixture has no eligible increments")
        entries = fused
    if args.trim_reloads:
        trimmed = tuple(replace(entry, code=drop_discarded_reloads(entry.code))
                        for entry in entries)
        if trimmed == entries:
            raise ValueError("fixture has no discarded assignment reloads")
        entries = trimmed
    if args.fuse_slot_products:
        mixed = tuple(replace(entry, code=fuse_slot_products(entry.code, behavior.slots))
                      for entry in entries)
        if mixed == entries:
            raise ValueError("fixture has no eligible slot products")
        entries = mixed
    compiled = emit_package(replace(behavior, entries=entries, imports=tuple(
        item for item in behavior.imports if item not in replacements)), scalar_experiment=profile,
        optimize_private_slots=args.prune_private_slots)
    fuel = {entry.id: entry.fuel for entry in compiled.report.entries}
    manifest = replace(manifest, entries=tuple(
        replace(entry, fuel_ceiling=fuel[entry.id]) for entry in manifest.entries),
        natives=tuple(row for row in manifest.natives if row.native not in replacements))
    name = "bvm_behavior_heavy"
    header, c_source = generate_c(manifest, "heavy_native.h", embedded=(
        name, compiled.report, [row.native.id for row in manifest.natives]))
    selectors = "".join(f"#define {name.upper()}_ENTRY_{e.name.upper()} UINT32_C({e.id})\n"
                        for e in entries if e.name is not None)
    output.mkdir(parents=True, exist_ok=True)
    for file, text in (
        ("package.inc", ", ".join(f"0x{x:02x}" for x in compiled.data)),
        ("bvm_manifest.h", header), ("bvm_manifest.c", c_source),
        (f"{name}.h", f'#include "bvm_behavior.h"\n{selectors}extern struct bvm_behavior {name};\n'),
    ):
        (output / file).write_text(text, encoding="ascii")
    (output / "package.bvmp").write_bytes(compiled.data)
    (output / "resources.json").write_bytes(_report_json(compiled))


if __name__ == "__main__":
    main()
