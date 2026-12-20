"""Report source-based Clang execution counts for the heavy workload."""

import argparse
import json
from pathlib import Path


def statement_count(lines: list[str], segments: list[list], statement: str) -> int:
    matches = [(i, len(line) - len(line.lstrip()) + 1)
               for i, line in enumerate(lines, 1) if line.strip() == statement]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one statement: {statement!r}")
    position = matches[0]
    for row, col, count, has_count, _, is_gap in reversed(segments):
        if (row, col) <= position:
            if has_count and not is_gap:
                return count
            break
    raise ValueError(f"no executable coverage region for {statement!r} at {position}")


def collect(source: Path, coverage: dict) -> dict:
    lines = source.read_text().splitlines()
    files = [record for data in coverage["data"] for record in data["files"]
             if Path(record["filename"]).resolve() == source.resolve()]
    if len(files) != 1:
        raise ValueError(f"expected exactly one covered file: {source}")
    segments = files[0]["segments"]

    statements = {
        "dispatches": "switch (op) {",
        "native_calls": "const enum bvm_status status = call_native(vm, bvm_read_u16(operand), &depth);",
        "taken_branches": "pc = target;",
        "branch_scan_decodes": "const size_t width = bvm_instruction_width(*next);",
        "push": "vm->stack[depth] = cell;",
        "load": "vm->stack[depth] = vm->data[slot];",
        "store": "vm->data[slot] = vm->stack[depth];",
        "drop": "pc += bvm_instruction_width(BVM_OP_DROP); /* No operands. */",
        "branch": "const size_t offset = bvm_read_u16(operand);",
        "jz": "const uint32_t condition = vm->stack[depth];",
        "halt": "*result_count = depth;",
    }
    counts = {name: statement_count(lines, segments, statement)
              for name, statement in statements.items()}
    callbacks = ("heavy_add", "heavy_sub", "heavy_mul", "heavy_equal",
                 "heavy_less", "heavy_even", "heavy_publish")
    functions = [row for data in coverage["data"] for row in data["functions"]
                 if row["name"] in callbacks]
    native_mix = {row["name"]: row["count"] for row in functions}
    if (len(functions) != len(callbacks) or native_mix.keys() != set(callbacks)
            or sum(native_mix.values()) != counts["native_calls"]):
        raise ValueError(f"callback coverage does not account for all NATIVE dispatches: {native_mix}")
    mix = {name: counts.pop(name) for name in ("push", "load", "store", "drop", "jz", "halt")}
    mix["jmp"] = counts.pop("branch") - mix["jz"]
    mix["native"] = counts["native_calls"]
    if any(n < 0 for n in mix.values()) or sum(mix.values()) != counts["dispatches"]:
        raise ValueError(f"opcode coverage does not account for all dispatches: {mix}")
    return {**counts, "opcode_mix": mix, "native_mix": native_mix}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("verified", "trusted"))
    parser.add_argument("source", type=Path)
    parser.add_argument("coverage", type=Path)
    args = parser.parse_args()
    counts = collect(args.source, json.loads(args.coverage.read_text()))
    if not 0 < counts["native_calls"] < counts["dispatches"] or not counts["taken_branches"]:
        raise ValueError(f"unexpected instruction mix: {counts}")
    if args.mode == "verified" and counts["branch_scan_decodes"] != 0:
        raise ValueError(f"unexpected branch scans for {args.mode}: {counts}")
    print(json.dumps({"mode": args.mode, **counts}))


if __name__ == "__main__":
    main()
