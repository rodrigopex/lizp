"""Hand-assembled package-v1 fixtures, independent of Lizp and BVM tooling."""

import hashlib
from pathlib import Path
import struct
import sys


def package(entries, slots, natives, interface=0x1007):
    metadata = bytearray()
    descriptor = bytearray(b"BVM-IFACE-v1\0" + struct.pack("<BIH", 0, interface, len(entries)))
    code = bytearray()
    for eid, instructions, stack, fuel, profile, args, results in entries:
        types = args + results
        metadata += struct.pack("<IHHHBBB", eid, len(instructions), stack, fuel, profile,
                                len(args), len(results)) + types
        descriptor += struct.pack("<IBBB", eid, profile, len(args), len(results)) + types
        code += instructions
    for kind, initial in slots:
        metadata += struct.pack("<BI", kind, initial)
    descriptor += struct.pack("<H", len(natives))
    for nid, effects, args, results in natives:
        record = struct.pack("<IBBB", nid, effects, len(args), len(results)) + args + results
        descriptor += record
        metadata += record
    header = struct.pack("<4sBBHHHHI32s", b"BVMP", 1, 0, len(entries), len(slots), len(natives),
                         len(code), interface, hashlib.sha256(descriptor).digest())
    return header + metadata + code


BOOL, I32, U32 = b"\x00", b"\x01", b"\x02"
VOID = b""
# DROP input; LOAD 0; NATIVE 0; STORE 0; LOAD 0; HALT.
# Two implementations of the same machine contract; input is a caller token.
counter = bytes.fromhex("04 02 00 00 07 00 00 03 00 00 02 00 00 00")
update = (7, counter, 1, 6, 0, U32, U32)
# A second body calls its native twice rather than once.
double_twice = bytes.fromhex("04 02 00 00 07 00 00 07 00 00 03 00 00 02 00 00 00")
read_entry = (42, bytes.fromhex("04 02 00 00 00"), 1, 3, 0, U32, U32)
slots_a = [(2, 5)]
slots_b = [(2, 90), (0, 1)]
native = (12, 2, U32, U32)
other = (13, 2, U32, U32)

fixtures = {
    "echo": package([(91, b"\x00", 1, 1, 0, U32, U32)], [], []),
    "input_native": package([(92, bytes.fromhex("07 00 00 00"), 1, 2, 0, U32, U32)],
                            [], [native]),
    "counter": package([update], slots_a, [native]),
    "different": package([(42, double_twice, 1, 7, 0, U32, U32)], slots_b, [other]),
    "read_only": package([read_entry], slots_b, []),
    "other_native": package([update], slots_a, [other]),
    "late_reject": package([(7, counter[:-1] + b"\xff", *update[2:])], slots_a, [other]),
    # Keep the package and entry lengths intact but end on a truncated PUSH.
    "truncated_operand": package([(7, counter[:-1] + b"\x01", *update[2:])], slots_a, [native]),
    "bad_import": package([update], slots_a, [(12, 2, I32, U32)]),
    "bad_effect": package([update], slots_a, [(12, 0, U32, U32)]),
    # These signatures and bodies are valid independently, not corrupted hashes.
    "input_i32": package([(7, read_entry[1], 1, 3, 0, I32, U32)], slots_a, []),
    "input_bool": package([(7, read_entry[1], 1, 3, 0, BOOL, U32)], slots_a, []),
    "output_i32": package([(7, bytes.fromhex("04 01 01 01 00 00 00 00"),
                              1, 3, 0, U32, I32)], [], []),
    "output_bool": package([(7, bytes.fromhex("04 01 00 01 00 00 00 00"),
                               1, 3, 0, U32, BOOL)], [], []),
    "no_input": package([(0, bytes.fromhex("02 00 00 00"), 1, 2, 0, VOID, U32)],
                        slots_a, []),
    "two_inputs": package([(7, b"\x04\x00", 2, 2, 0, U32 + U32, U32)], [], []),
    "no_output": package([(7, b"\x04\x00", 1, 2, 0, U32, VOID)], [], []),
    "two_outputs": package([(7, bytes.fromhex("02 00 00 00"), 2, 2, 0,
                             U32, U32 + U32)], slots_a, []),
    "multi_body": package([(7, b"\x00", 1, 1, 0, U32, U32),
                           (8, b"\x00", 1, 1, 0, U32, U32)], [], []),
    "bad_shape": package([(7, b"\x04\x00", 1, 2, 0, U32, U32)], [], []),
    # DROP; PUSH false; JZ into the middle of PUSH; PUSH u32; HALT.
    "bad_branch": package([(7, bytes.fromhex("04 01 00 00 00 00 00 06 0b 00 01 02 01 00 00 00 00"),
                            1, 5, 0, U32, U32)], [], []),
    "inline_only": package([(7, b"\x00", 1, 1, 1, U32, U32)], [], []),
    "malformed_inline": package([(7, b"\xff", 1, 1, 1, U32, U32)], [], []),
    "wrong_interface": package([read_entry], slots_a, [], interface=0x1008),
    "oversize_data": package([read_entry], [(2, 0)] * 3, []),
    "oversize_stack": package([(*update[:2], 3, *update[3:])], slots_a, [native]),
    "oversize_fuel": package([(*update[:3], 8, *update[4:])], slots_a, [native]),
}

# Compound faults pin the independent verifier's first-failing-stage policy.
fixtures["bad_fingerprint"] = fixtures["counter"][:18] + bytes(32) + fixtures["counter"][50:]
fixtures["malformed_multi"] = fixtures["multi_body"][:-1]
fixtures["mismatch_bad_code"] = package([(7, b"\xff", 1, 1, 0, I32, U32)], [], [])

# Deliberately forge a machine-compatible fingerprint over incompatible wire
# signatures. Explicit descriptor comparison, not digest equality, is authority.
machine_projection = (b"BVM-IFACE-v1\0" + struct.pack("<BIH", 0, 0x1007, 1)
                      + struct.pack("<IBBB", 7, 0, 1, 1) + U32 + U32
                      + struct.pack("<H", 0))
for source in ("input_i32", "output_i32", "two_inputs"):
    wire = fixtures[source]
    fixtures["machine_hash_" + source] = (
        wire[:18] + hashlib.sha256(machine_projection).digest() + wire[50:])

if __name__ == "__main__":
    with Path(sys.argv[1]).open("w", encoding="ascii") as out:
        for name, wire in fixtures.items():
            cells = ", ".join(f"0x{byte:02x}" for byte in wire)
            print(f"static const uint8_t {name}[] = {{{cells}}};", file=out)
